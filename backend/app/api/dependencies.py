"""Application dependency providers."""

from fastapi import HTTPException, Request

from app.core.config import Settings
from app.domain.identity import Principal
from app.integrations.flagsmith.adapter import FlagsmithAdapter
from app.integrations.flagsmith.write_adapter import FlagsmithWriteAdapter
from app.integrations.flagsmith.write_client import FlagsmithWriteClient


def build_flagsmith_write_adapter(config: Settings) -> FlagsmithWriteAdapter:
    """Explicitly wire FLAGSMITH_WRITE_API_KEY or the configured Management API token."""
    write_secret = config.flagsmith_write_api_key or config.flagsmith_api_key
    write_api_key = write_secret.get_secret_value() if write_secret else None
    return FlagsmithWriteAdapter(
        FlagsmithWriteClient(
            config.flagsmith_api_url,
            write_api_key,
            config.flagsmith_timeout_seconds,
        )
    )


def get_flagsmith_adapter(request: Request) -> FlagsmithAdapter:
    return request.app.state.flagsmith_adapter


def get_flagsmith_write_adapter(request: Request) -> FlagsmithWriteAdapter:
    return request.app.state.flagsmith_write_adapter


def get_current_principal(request: Request) -> Principal:
    if "owner_subject" in request.query_params:
        raise HTTPException(
            status_code=422,
            detail="The plan owner is determined by server configuration.",
        )
    settings = getattr(request.app.state, "settings", None)
    subject = getattr(settings, "local_owner_subject", None)
    if subject is None:
        raise HTTPException(
            status_code=503,
            detail="The local principal is not configured.",
        )
    try:
        return Principal(subject=subject)
    except ValueError:
        raise HTTPException(
            status_code=503,
            detail="The local principal is unavailable.",
        ) from None
