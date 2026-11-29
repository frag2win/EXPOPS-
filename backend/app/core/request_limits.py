"""ASGI request-body limits for structured experiment endpoints."""

import re

from starlette.responses import JSONResponse


MAX_EXPERIMENT_DRAFT_BODY_BYTES = 32 * 1024
MAX_EXPERIMENT_SPECIFICATION_BODY_BYTES = 512 * 1024
MAX_PLAN_DECISION_BODY_BYTES = 16 * 1024

_EXACT_BODY_LIMITS = {
    "/api/v1/experiments/draft": MAX_EXPERIMENT_DRAFT_BODY_BYTES,
    "/api/v1/experiments/drafts": MAX_EXPERIMENT_DRAFT_BODY_BYTES,
    "/api/v1/experiments/validate": MAX_EXPERIMENT_SPECIFICATION_BODY_BYTES,
    "/api/v1/experiments/plan": MAX_EXPERIMENT_SPECIFICATION_BODY_BYTES,
    "/api/v1/experiments/plans": MAX_EXPERIMENT_SPECIFICATION_BODY_BYTES,
}
_PLAN_VERSION_PATH = re.compile(r"/api/v1/experiments/plans/[^/]+/versions")
_DECISION_PATH = re.compile(
    r"/api/v1/experiments/plans/[^/]+/versions/[0-9]+/(?:approve|reject|execute)"
)
_BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})


def _body_limit(scope: dict) -> int | None:
    if scope.get("type") != "http" or scope.get("method") not in _BODY_METHODS:
        return None
    path = scope.get("path", "").rstrip("/") or "/"
    if path in _EXACT_BODY_LIMITS:
        return _EXACT_BODY_LIMITS[path]
    if _DECISION_PATH.fullmatch(path):
        return MAX_PLAN_DECISION_BODY_BYTES
    if _PLAN_VERSION_PATH.fullmatch(path):
        return MAX_EXPERIMENT_SPECIFICATION_BODY_BYTES
    return None


class RequestBodySizeLimitMiddleware:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        max_bytes = _body_limit(scope)
        if max_bytes is None:
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "").rstrip("/")
        error_message = (
            "Experiment draft request exceeds the 32 KiB limit."
            if path in {
                "/api/v1/experiments/draft",
                "/api/v1/experiments/drafts",
            }
            else "Request body exceeds the maximum permitted size for this endpoint."
        )

        body = bytearray()
        while True:
            asgi_message = await receive()
            message_type = asgi_message.get("type")
            if message_type == "http.disconnect":
                return
            if message_type != "http.request":
                raise RuntimeError("Unexpected ASGI receive message while reading request body")

            chunk = asgi_message.get("body", b"")
            if len(body) + len(chunk) > max_bytes:
                response = JSONResponse(
                    status_code=413,
                    content={
                        "error": {
                            "code": "REQUEST_TOO_LARGE",
                            "message": error_message,
                        }
                    },
                )
                await response(scope, receive, send)
                return
            body.extend(chunk)
            if not asgi_message.get("more_body", False):
                break

        body_bytes = bytes(body)
        delivered = False

        async def replay_body():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {
                    "type": "http.request",
                    "body": body_bytes,
                    "more_body": False,
                }
            return await receive()

        await self.app(scope, replay_body, send)
