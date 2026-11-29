"""Single-process Windows launcher for the FastAPI application.

Psycopg 3's asynchronous API does not support Windows' default Proactor loop.
This entry point runs Uvicorn's server coroutine with a scoped Selector loop;
it does not change asyncio's process-wide event-loop policy.
"""

import argparse
import ipaddress
import socket

from uvicorn import Config, Server

from app.db.asyncio_runner import run_with_database_event_loop


def validate_local_bind_host(host: str) -> str:
    error_message = (
        "ExperimentOps must bind to localhost resolving only to loopback addresses "
        "or a loopback IP address."
    )
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if host.casefold() != "localhost":
            raise ValueError(error_message) from None
        try:
            results = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
            addresses = [ipaddress.ip_address(result[4][0]) for result in results]
        except (IndexError, OSError, TypeError, ValueError):
            raise ValueError(error_message) from None
        if not addresses or any(not address.is_loopback for address in addresses):
            raise ValueError(error_message)
        return addresses[0].compressed.split("%", 1)[0]

    if not address.is_loopback:
        raise ValueError(error_message)
    return address.compressed.split("%", 1)[0]


def main() -> None:
    parser = argparse.ArgumentParser(description="Run ExperimentOps on Windows")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    try:
        host = validate_local_bind_host(args.host)
    except ValueError as error:
        parser.error(str(error))

    config = Config(
        "app.main:app",
        host=host,
        port=args.port,
        reload=False,
        workers=1,
    )
    server = Server(config)
    try:
        run_with_database_event_loop(server.serve())
    except KeyboardInterrupt:
        # Uvicorn has already completed lifespan shutdown on Ctrl+C.
        return


if __name__ == "__main__":
    main()
