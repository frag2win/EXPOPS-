"""Fail-closed identity checks for PostgreSQL integration-test targets."""

import ipaddress
import os
import re
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from urllib.parse import parse_qsl, unquote_to_bytes, urlsplit

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool


EXPECTED_DATABASE = "expops_m46c_test"
EXPECTED_HOSTS = frozenset({"127.0.0.1", "localhost"})
EXPECTED_PORT = 55432
EXPECTED_ROLE = "expops_m46c_test_role"
EXPECTED_SERVER_PORT = 5432
EXPECTED_CONNECT_HOST = "127.0.0.1"
INTEGRATION_OPT_IN = "EXPOPS_POSTGRES_INTEGRATION"
TEST_DATABASE_URL_ENV = "TEST_DATABASE_URL"

_MALFORMED_PERCENT_ESCAPE = re.compile(r"%(?![0-9a-fA-F]{2})")
_TARGET_OVERRIDE_QUERY_KEYS = frozenset(
    {"database", "dbname", "host", "hostaddr", "port", "service", "servicefile"}
)
_SKIP_REASON = (
    "Set EXPOPS_POSTGRES_INTEGRATION=1 and TEST_DATABASE_URL to opt in"
)
_POSTGRES_CLIENT_ENVIRONMENT = {
    "PGHOST": EXPECTED_CONNECT_HOST,
    "PGHOSTADDR": EXPECTED_CONNECT_HOST,
    "PGPORT": str(EXPECTED_PORT),
    "PGDATABASE": EXPECTED_DATABASE,
    "PGUSER": EXPECTED_ROLE,
    "PGCONNECT_TIMEOUT": "5",
}
_POSTGRES_ENVIRONMENT_TO_CLEAR = (
    "PGSERVICE",
    "PGSERVICEFILE",
    "PGOPTIONS",
    "PGTARGETSESSIONATTRS",
    "PGLOADBALANCEHOSTS",
)


class PostgreSQLTestDatabaseSafetyError(RuntimeError):
    """The configured PostgreSQL target could not be verified as test-only."""


@dataclass(frozen=True)
class DatabaseTarget:
    host: str
    port: int
    database: str


@dataclass(frozen=True)
class PostgreSQLServerIdentity:
    database: str
    role: str
    server_port: int | None
    server_version_num: int
    transaction_isolation: str
    is_superuser: bool
    can_create_database: bool
    can_create_roles: bool
    can_replicate: bool
    owns_database: bool
    can_execute_server_program: bool
    can_read_server_files: bool
    can_write_server_files: bool
    can_read_all_data: bool
    can_write_all_data: bool
    can_signal_backends: bool
    can_read_all_settings: bool
    can_read_all_stats: bool
    can_scan_all_tables: bool
    can_monitor: bool


SERVER_IDENTITY_QUERY = text(
    """
    SELECT current_database() AS database_name,
           current_user AS role_name,
           inet_server_port() AS server_port,
           role.rolsuper AS is_superuser,
           role.rolcreatedb AS can_create_database,
           role.rolcreaterole AS can_create_roles,
           role.rolreplication AS can_replicate,
           db.datdba = role.oid AS owns_database,
           pg_has_role(current_user, 'pg_execute_server_program', 'MEMBER')
               AS can_execute_server_program,
           pg_has_role(current_user, 'pg_read_server_files', 'MEMBER')
               AS can_read_server_files,
           pg_has_role(current_user, 'pg_write_server_files', 'MEMBER')
               AS can_write_server_files,
           pg_has_role(current_user, 'pg_read_all_data', 'MEMBER')
               AS can_read_all_data,
           pg_has_role(current_user, 'pg_write_all_data', 'MEMBER')
               AS can_write_all_data,
           pg_has_role(current_user, 'pg_signal_backend', 'MEMBER')
               AS can_signal_backends,
           pg_has_role(current_user, 'pg_read_all_settings', 'MEMBER')
               AS can_read_all_settings,
           pg_has_role(current_user, 'pg_read_all_stats', 'MEMBER')
               AS can_read_all_stats,
           pg_has_role(current_user, 'pg_stat_scan_tables', 'MEMBER')
               AS can_scan_all_tables,
           pg_has_role(current_user, 'pg_monitor', 'MEMBER')
               AS can_monitor
    FROM pg_roles AS role
    JOIN pg_database AS db
      ON db.datname = current_database()
    WHERE role.rolname = current_user
    """
)


def pin_postgres_client_environment(
    set_environment: Callable[[str, str], None],
    delete_environment: Callable[[str], None],
) -> None:
    for name, value in _POSTGRES_CLIENT_ENVIRONMENT.items():
        set_environment(name, value)
    for name in _POSTGRES_ENVIRONMENT_TO_CLEAR:
        delete_environment(name)


@contextmanager
def _without_libpq_environment_overrides() -> Iterator[None]:
    environment_names = tuple(_POSTGRES_CLIENT_ENVIRONMENT) + _POSTGRES_ENVIRONMENT_TO_CLEAR
    saved_values = {
        name: os.environ[name]
        for name in environment_names
        if name in os.environ
    }
    for name in environment_names:
        os.environ.pop(name, None)
    try:
        yield
    finally:
        for name in environment_names:
            os.environ.pop(name, None)
        os.environ.update(saved_values)


def integration_skip_reason(environment: Mapping[str, str]) -> str | None:
    """Return the existing opt-in skip reason without attempting a connection."""
    if (
        environment.get(INTEGRATION_OPT_IN) != "1"
        or not environment.get(TEST_DATABASE_URL_ENV)
    ):
        return _SKIP_REASON
    return None


def require_test_database_url(value: str | None) -> str:
    if not value:
        raise PostgreSQLTestDatabaseSafetyError(
            "TEST_DATABASE_URL is required; refusing to run PostgreSQL integration tests."
        )
    return value


def _validate_raw_url(
    value: str,
    label: str,
    *,
    allow_query: bool = False,
) -> None:
    if (
        not value
        or value != value.strip()
        or not value.isascii()
        or "\\" in value
        or (not allow_query and "?" in value)
        or "#" in value
        or _MALFORMED_PERCENT_ESCAPE.search(value)
        or any(ord(char) <= 32 or ord(char) == 127 for char in value)
    ):
        raise PostgreSQLTestDatabaseSafetyError(
            f"{label} is malformed or ambiguous; refusing to run PostgreSQL integration tests."
        )


def _canonical_host(host: str) -> str:
    candidate = host.rstrip(".").casefold()
    if candidate == "localhost":
        return "loopback"
    try:
        address = ipaddress.ip_address(candidate)
    except ValueError:
        try:
            return candidate.encode("idna").decode("ascii").casefold()
        except UnicodeError:
            raise PostgreSQLTestDatabaseSafetyError(
                "DATABASE_URL contains an invalid host; refusing to run PostgreSQL integration tests."
            ) from None
    return "loopback" if address.is_loopback else address.compressed


def parse_test_database_url(value: str | None) -> DatabaseTarget:
    raw_url = require_test_database_url(value)
    _validate_raw_url(raw_url, "TEST_DATABASE_URL")
    try:
        parsed = urlsplit(raw_url)
        port = parsed.port
        password = parsed.password
        password_bytes = (
            unquote_to_bytes(password) if password is not None else b""
        )
    except (UnicodeError, ValueError):
        raise PostgreSQLTestDatabaseSafetyError(
            "TEST_DATABASE_URL is malformed or ambiguous; refusing to run PostgreSQL integration tests."
        ) from None

    host = parsed.hostname
    if (
        parsed.scheme != "postgresql+psycopg"
        or not parsed.netloc
        or parsed.netloc.count("@") != 1
        or parsed.username != EXPECTED_ROLE
        or not password_bytes
        or any(byte <= 32 or byte == 127 for byte in password_bytes)
        or host not in EXPECTED_HOSTS
        or port != EXPECTED_PORT
        or parsed.path != f"/{EXPECTED_DATABASE}"
        or parsed.query
        or parsed.fragment
    ):
        raise PostgreSQLTestDatabaseSafetyError(
            "TEST_DATABASE_URL must target the dedicated localhost PostgreSQL test database; refusing to connect."
        )
    return DatabaseTarget(
        host="loopback",
        port=port,
        database=EXPECTED_DATABASE,
    )


def parse_application_database_target(value: str) -> DatabaseTarget:
    _validate_raw_url(value, "DATABASE_URL", allow_query=True)
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        port = parsed.port or 5432
        database_bytes = unquote_to_bytes(parsed.path[1:])
        database = database_bytes.decode("utf-8", errors="strict")
        query_pairs = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)
    except (UnicodeError, ValueError):
        raise PostgreSQLTestDatabaseSafetyError(
            "DATABASE_URL is malformed or ambiguous; refusing to run PostgreSQL integration tests."
        ) from None

    if (
        parsed.scheme not in {"postgres", "postgresql", "postgresql+psycopg"}
        or not parsed.netloc
        or parsed.netloc.count("@") > 1
        or not host
        or not database
        or "/" in database
        or parsed.fragment
        or any(key.casefold() in _TARGET_OVERRIDE_QUERY_KEYS for key, _ in query_pairs)
    ):
        raise PostgreSQLTestDatabaseSafetyError(
            "DATABASE_URL is malformed or ambiguous; refusing to run PostgreSQL integration tests."
        )
    return DatabaseTarget(
        host=_canonical_host(host),
        port=port,
        database=database,
    )


def ensure_application_database_is_separate(
    application_url: str | None,
    test_target: DatabaseTarget,
) -> None:
    if application_url is None:
        return
    application_target = parse_application_database_target(application_url)
    if application_target == test_target:
        raise PostgreSQLTestDatabaseSafetyError(
            "DATABASE_URL targets the PostgreSQL integration-test database; refusing to run."
        )


def validate_server_identity(identity: PostgreSQLServerIdentity) -> None:
    if type(identity) is not PostgreSQLServerIdentity:
        raise PostgreSQLTestDatabaseSafetyError(
            "PostgreSQL test database identity is malformed; refusing to run."
        )

    string_fields = (
        identity.database,
        identity.role,
        identity.transaction_isolation,
    )
    boolean_fields = (
        identity.is_superuser,
        identity.can_create_database,
        identity.can_create_roles,
        identity.can_replicate,
        identity.owns_database,
        identity.can_execute_server_program,
        identity.can_read_server_files,
        identity.can_write_server_files,
        identity.can_read_all_data,
        identity.can_write_all_data,
        identity.can_signal_backends,
        identity.can_read_all_settings,
        identity.can_read_all_stats,
        identity.can_scan_all_tables,
        identity.can_monitor,
    )
    if (
        any(type(value) is not str for value in string_fields)
        or type(identity.server_port) is not int
        or type(identity.server_version_num) is not int
        or any(type(value) is not bool for value in boolean_fields)
    ):
        raise PostgreSQLTestDatabaseSafetyError(
            "PostgreSQL test database identity is malformed; refusing to run."
        )

    checks = (
        (
            identity.database == EXPECTED_DATABASE,
            "Connected PostgreSQL database identity does not match the test database.",
        ),
        (
            identity.role == EXPECTED_ROLE,
            "Connected PostgreSQL role identity does not match the test role.",
        ),
        (
            identity.server_port == EXPECTED_SERVER_PORT,
            "Connected PostgreSQL server port is not the expected test port.",
        ),
        (
            160000 <= identity.server_version_num < 170000,
            "The PostgreSQL test server must be major version 16.",
        ),
        (
            identity.transaction_isolation == "read committed",
            "The PostgreSQL test server must use READ COMMITTED isolation.",
        ),
        (
            identity.is_superuser is False,
            "The PostgreSQL test role must not be a superuser.",
        ),
        (
            identity.can_create_database is False,
            "The PostgreSQL test role must not have CREATEDB.",
        ),
        (
            identity.can_create_roles is False,
            "The PostgreSQL test role must not have CREATEROLE.",
        ),
        (
            identity.can_replicate is False,
            "The PostgreSQL test role must not have replication privileges.",
        ),
        (
            identity.owns_database is True,
            "The PostgreSQL test role must own the dedicated test database.",
        ),
        (
            identity.can_execute_server_program is False,
            "The PostgreSQL test role must not execute server programs.",
        ),
        (
            identity.can_read_server_files is False,
            "The PostgreSQL test role must not read server files.",
        ),
        (
            identity.can_write_server_files is False,
            "The PostgreSQL test role must not write server files.",
        ),
        (
            identity.can_read_all_data is False,
            "The PostgreSQL test role must not read all database data.",
        ),
        (
            identity.can_write_all_data is False,
            "The PostgreSQL test role must not write all database data.",
        ),
        (
            identity.can_signal_backends is False,
            "The PostgreSQL test role must not signal other backends.",
        ),
        (
            identity.can_read_all_settings is False,
            "The PostgreSQL test role must not read all server settings.",
        ),
        (
            identity.can_read_all_stats is False,
            "The PostgreSQL test role must not read all server statistics.",
        ),
        (
            identity.can_scan_all_tables is False,
            "The PostgreSQL test role must not scan all tables.",
        ),
        (
            identity.can_monitor is False,
            "The PostgreSQL test role must not have pg_monitor membership.",
        ),
    )
    for passed, message in checks:
        if not passed:
            raise PostgreSQLTestDatabaseSafetyError(message)


async def verify_test_database_identity(
    test_database_url: str,
    application_database_url: str | None = None,
) -> None:
    target = parse_test_database_url(test_database_url)
    ensure_application_database_is_separate(application_database_url, target)

    engine = None
    try:
        with _without_libpq_environment_overrides():
            engine = create_async_engine(
                test_database_url,
                poolclass=NullPool,
                connect_args={
                    "connect_timeout": 5,
                    "host": EXPECTED_CONNECT_HOST,
                    "hostaddr": EXPECTED_CONNECT_HOST,
                    "port": EXPECTED_PORT,
                    "dbname": EXPECTED_DATABASE,
                    "user": EXPECTED_ROLE,
                    "options": "",
                },
                hide_parameters=True,
            )
            async with engine.connect() as connection:
                row = (
                    await connection.execute(SERVER_IDENTITY_QUERY)
                ).one_or_none()
                if row is None:
                    raise PostgreSQLTestDatabaseSafetyError(
                        "PostgreSQL test database identity could not be read; refusing to run."
                    )
                server_version_num = int(
                    (
                        await connection.exec_driver_sql(
                            "SHOW server_version_num"
                        )
                    ).scalar_one()
                )
                transaction_isolation = (
                    await connection.exec_driver_sql(
                        "SHOW transaction_isolation"
                    )
                ).scalar_one()
            validate_server_identity(
                PostgreSQLServerIdentity(
                    database=row._mapping["database_name"],
                    role=row._mapping["role_name"],
                    server_port=row._mapping["server_port"],
                    server_version_num=server_version_num,
                    transaction_isolation=transaction_isolation,
                    is_superuser=row._mapping["is_superuser"],
                    can_create_database=row._mapping["can_create_database"],
                    can_create_roles=row._mapping["can_create_roles"],
                    can_replicate=row._mapping["can_replicate"],
                    owns_database=row._mapping["owns_database"],
                    can_execute_server_program=row._mapping[
                        "can_execute_server_program"
                    ],
                    can_read_server_files=row._mapping["can_read_server_files"],
                    can_write_server_files=row._mapping["can_write_server_files"],
                    can_read_all_data=row._mapping["can_read_all_data"],
                    can_write_all_data=row._mapping["can_write_all_data"],
                    can_signal_backends=row._mapping["can_signal_backends"],
                    can_read_all_settings=row._mapping[
                        "can_read_all_settings"
                    ],
                    can_read_all_stats=row._mapping["can_read_all_stats"],
                    can_scan_all_tables=row._mapping["can_scan_all_tables"],
                    can_monitor=row._mapping["can_monitor"],
                )
            )
    except PostgreSQLTestDatabaseSafetyError:
        raise
    except Exception:
        raise PostgreSQLTestDatabaseSafetyError(
            "PostgreSQL test database identity verification failed; refusing to run."
        ) from None
    finally:
        if engine is not None:
            try:
                await engine.dispose()
            except Exception:
                raise PostgreSQLTestDatabaseSafetyError(
                    "PostgreSQL identity connection cleanup failed; refusing to run."
                ) from None
