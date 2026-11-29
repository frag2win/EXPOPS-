import asyncio
import os
from dataclasses import replace

import pytest

import postgres_identity_guard as identity_guard
from postgres_identity_guard import (
    DatabaseTarget,
    PostgreSQLServerIdentity,
    PostgreSQLTestDatabaseSafetyError,
    SERVER_IDENTITY_QUERY,
    ensure_application_database_is_separate,
    integration_skip_reason,
    parse_test_database_url,
    pin_postgres_client_environment,
    require_test_database_url,
    validate_server_identity,
    verify_test_database_identity,
)


VALID_URL = (
    "postgresql+psycopg://expops_m46c_test_role:unit-test-password"
    "@127.0.0.1:55432/expops_m46c_test"
)


def _valid_identity() -> PostgreSQLServerIdentity:
    return PostgreSQLServerIdentity(
        database="expops_m46c_test",
        role="expops_m46c_test_role",
        server_port=5432,
        server_version_num=160016,
        transaction_isolation="read committed",
        is_superuser=False,
        can_create_database=False,
        can_create_roles=False,
        can_replicate=False,
        owns_database=True,
        can_execute_server_program=False,
        can_read_server_files=False,
        can_write_server_files=False,
        can_read_all_data=False,
        can_write_all_data=False,
        can_signal_backends=False,
        can_read_all_settings=False,
        can_read_all_stats=False,
        can_scan_all_tables=False,
        can_monitor=False,
    )


def test_missing_or_incorrect_opt_in_preserves_safe_skip():
    assert integration_skip_reason({}) is not None
    assert integration_skip_reason({
        "EXPOPS_POSTGRES_INTEGRATION": "true",
        "TEST_DATABASE_URL": VALID_URL,
    }) is not None


def test_missing_test_url_preserves_safe_skip_and_guard_rejects_it():
    assert integration_skip_reason({
        "EXPOPS_POSTGRES_INTEGRATION": "1",
    }) is not None
    with pytest.raises(PostgreSQLTestDatabaseSafetyError, match="TEST_DATABASE_URL is required"):
        require_test_database_url(None)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://expops_m46c_test_role:unit-test-password"
        "@127.0.0.1:55432/not-the-test-db",
        "postgresql+psycopg://other-role:unit-test-password"
        "@127.0.0.1:55432/expops_m46c_test",
        "postgresql+psycopg://expops_m46c_test_role:unit-test-password"
        "@0.0.0.0:55432/expops_m46c_test",
        "postgresql+psycopg://expops_m46c_test_role:unit-test-password"
        "@127.0.0.1:5432/expops_m46c_test",
        "postgres://expops_m46c_test_role:unit-test-password"
        "@127.0.0.1:55432/expops_m46c_test",
        "postgresql+psycopg://expops_m46c_test_role:unit-test-password"
        "@[::1:55432/expops_m46c_test",
        "postgresql+psycopg://expops_m46c_test_role:unit-test-password"
        "@127.0.0.1:55432/expops_m46c_test?host=other",
    ],
)
def test_test_database_url_rejects_wrong_or_malformed_targets(url):
    with pytest.raises(PostgreSQLTestDatabaseSafetyError) as error:
        parse_test_database_url(url)
    assert "unit-test-password" not in str(error.value)
    assert url not in str(error.value)


def test_test_database_url_accepts_exact_dedicated_target_without_retaining_password():
    target = parse_test_database_url(VALID_URL)
    assert target == DatabaseTarget(
        host="loopback",
        port=55432,
        database="expops_m46c_test",
    )
    assert "unit-test-password" not in repr(target)


@pytest.mark.parametrize(
    "application_url",
    [
        "postgresql+psycopg://different-user:application-secret"
        "@localhost:55432/expops_m46c_test",
        "postgresql://different-user:application-secret"
        "@[::1]:55432/expops_m46c_test",
        "postgresql+psycopg://different-user:application-secret"
        "@localhost:55432/expops_m46c_test?sslmode=require",
    ],
)
def test_application_url_collision_is_rejected_without_disclosing_urls(application_url):
    target = parse_test_database_url(VALID_URL)

    with pytest.raises(PostgreSQLTestDatabaseSafetyError) as error:
        ensure_application_database_is_separate(application_url, target)

    assert "application-secret" not in str(error.value)
    assert application_url not in str(error.value)
    assert VALID_URL not in str(error.value)


def test_malformed_application_url_fails_closed():
    target = parse_test_database_url(VALID_URL)

    with pytest.raises(PostgreSQLTestDatabaseSafetyError, match="DATABASE_URL is malformed"):
        ensure_application_database_is_separate(
            "postgresql+psycopg://app:secret@localhost:not-a-port/app",
            target,
        )


def test_empty_application_url_fails_closed():
    target = parse_test_database_url(VALID_URL)

    with pytest.raises(PostgreSQLTestDatabaseSafetyError, match="DATABASE_URL is malformed"):
        ensure_application_database_is_separate("", target)


def test_application_url_with_target_override_query_fails_closed():
    target = parse_test_database_url(VALID_URL)

    with pytest.raises(PostgreSQLTestDatabaseSafetyError, match="DATABASE_URL is malformed"):
        ensure_application_database_is_separate(
            "postgresql+psycopg://app:secret@localhost/app?host=127.0.0.1",
            target,
        )


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("database", "other_db", "database identity"),
        ("role", "other_role", "role identity"),
        ("server_port", 5433, "server port"),
        ("server_version_num", 150000, "major version 16"),
        ("transaction_isolation", "serializable", "READ COMMITTED"),
        ("is_superuser", True, "superuser"),
        ("can_create_database", True, "CREATEDB"),
        ("can_create_roles", True, "CREATEROLE"),
        ("can_replicate", True, "replication privileges"),
        ("owns_database", False, "must own"),
    ],
)
def test_server_identity_rejects_unsafe_properties(field, value, message):
    with pytest.raises(PostgreSQLTestDatabaseSafetyError, match=message):
        validate_server_identity(replace(_valid_identity(), **{field: value}))


@pytest.mark.parametrize(
    ("role", "field", "message"),
    [
        (
            "pg_execute_server_program",
            "can_execute_server_program",
            "must not execute server programs",
        ),
        (
            "pg_read_server_files",
            "can_read_server_files",
            "must not read server files",
        ),
        (
            "pg_write_server_files",
            "can_write_server_files",
            "must not write server files",
        ),
        (
            "pg_read_all_data",
            "can_read_all_data",
            "must not read all database data",
        ),
        (
            "pg_write_all_data",
            "can_write_all_data",
            "must not write all database data",
        ),
        (
            "pg_signal_backend",
            "can_signal_backends",
            "must not signal other backends",
        ),
        (
            "pg_read_all_settings",
            "can_read_all_settings",
            "must not read all server settings",
        ),
        (
            "pg_read_all_stats",
            "can_read_all_stats",
            "must not read all server statistics",
        ),
        (
            "pg_stat_scan_tables",
            "can_scan_all_tables",
            "must not scan all tables",
        ),
        (
            "pg_monitor",
            "can_monitor",
            "must not have pg_monitor membership",
        ),
    ],
)
def test_dangerous_role_membership_uses_member_semantics_and_is_rejected(
    role, field, message
):
    assert f"pg_has_role(current_user, '{role}', 'MEMBER')" in str(
        SERVER_IDENTITY_QUERY
    )
    with pytest.raises(PostgreSQLTestDatabaseSafetyError, match=message):
        validate_server_identity(replace(_valid_identity(), **{field: True}))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("database", 4),
        ("database", None),
        ("role", None),
        ("server_port", None),
        ("server_port", True),
        ("server_version_num", None),
        ("server_version_num", True),
        ("transaction_isolation", None),
        ("is_superuser", None),
        ("is_superuser", 0),
        ("can_create_database", None),
        ("can_create_roles", None),
        ("can_replicate", None),
        ("owns_database", None),
        ("can_execute_server_program", None),
        ("can_read_server_files", None),
        ("can_write_server_files", None),
        ("can_read_all_data", None),
        ("can_write_all_data", None),
        ("can_signal_backends", None),
        ("can_read_all_settings", None),
        ("can_read_all_stats", None),
        ("can_scan_all_tables", None),
        ("can_monitor", None),
    ],
)
def test_server_identity_rejects_null_or_malformed_values(field, value):
    with pytest.raises(
        PostgreSQLTestDatabaseSafetyError,
        match="identity is malformed",
    ):
        validate_server_identity(replace(_valid_identity(), **{field: value}))


def test_server_identity_rejects_non_identity_objects():
    with pytest.raises(
        PostgreSQLTestDatabaseSafetyError,
        match="identity is malformed",
    ):
        validate_server_identity(None)


def test_valid_server_identity_passes_pure_identity_decision():
    validate_server_identity(_valid_identity())


def test_postgres_environment_policy_overrides_routing_and_clears_defaults():
    environment = {
        "PGHOST": "remote.example.invalid",
        "PGHOSTADDR": "192.0.2.10",
        "PGPORT": "5432",
        "PGDATABASE": "production",
        "PGUSER": "admin",
        "PGSERVICE": "unexpected-service",
        "PGSERVICEFILE": "C:\\unexpected\\pg_service.conf",
        "PGOPTIONS": "-c session_replication_role=replica",
        "PGTARGETSESSIONATTRS": "prefer-standby",
    }

    def set_environment(name, value):
        environment[name] = value

    def delete_environment(name):
        environment.pop(name, None)

    pin_postgres_client_environment(set_environment, delete_environment)

    assert {
        name: environment[name]
        for name in (
            "PGHOST",
            "PGHOSTADDR",
            "PGPORT",
            "PGDATABASE",
            "PGUSER",
            "PGCONNECT_TIMEOUT",
        )
    } == {
        "PGHOST": "127.0.0.1",
        "PGHOSTADDR": "127.0.0.1",
        "PGPORT": "55432",
        "PGDATABASE": "expops_m46c_test",
        "PGUSER": "expops_m46c_test_role",
        "PGCONNECT_TIMEOUT": "5",
    }
    assert not {
        "PGSERVICE",
        "PGSERVICEFILE",
        "PGOPTIONS",
        "PGTARGETSESSIONATTRS",
        "PGLOADBALANCEHOSTS",
    }.intersection(environment)


def test_verifier_pins_libpq_routing_despite_environment_defaults(monkeypatch):
    environment_overrides = {
        "PGHOST": "remote.example.invalid",
        "PGHOSTADDR": "192.0.2.10",
        "PGSERVICE": "unexpected-service",
        "PGSERVICEFILE": "C:\\unexpected\\pg_service.conf",
        "PGOPTIONS": "-c session_replication_role=replica",
    }
    for name, value in environment_overrides.items():
        monkeypatch.setenv(name, value)

    captured = {}
    create_async_engine = identity_guard.create_async_engine

    def create_engine(url, **kwargs):
        engine = create_async_engine(url, **kwargs)

        def capture_driver_connect(*args, **driver_kwargs):
            captured["driver_kwargs"] = driver_kwargs
            captured["environment"] = {
                name: os.environ.get(name)
                for name in (
                    "PGHOST",
                    "PGHOSTADDR",
                    "PGPORT",
                    "PGDATABASE",
                    "PGUSER",
                    "PGSERVICE",
                    "PGSERVICEFILE",
                    "PGOPTIONS",
                )
            }
            raise RuntimeError("connection intentionally not attempted")

        engine.sync_engine.dialect.connect = capture_driver_connect
        return engine

    monkeypatch.setattr(identity_guard, "create_async_engine", create_engine)

    with pytest.raises(
        PostgreSQLTestDatabaseSafetyError,
        match="identity verification failed",
    ):
        asyncio.run(verify_test_database_identity(VALID_URL))

    driver_kwargs = captured["driver_kwargs"]
    assert {
        key: driver_kwargs[key]
        for key in (
            "host",
            "hostaddr",
            "port",
            "dbname",
            "user",
            "options",
            "connect_timeout",
        )
    } == {
        "host": "127.0.0.1",
        "hostaddr": "127.0.0.1",
        "port": 55432,
        "dbname": "expops_m46c_test",
        "user": "expops_m46c_test_role",
        "options": "",
        "connect_timeout": 5,
    }
    assert "service" not in driver_kwargs
    assert all(value is None for value in captured["environment"].values())


def test_verifier_omits_empty_libpq_service_parameter(monkeypatch):
    monkeypatch.setenv("PGSERVICE", "unexpected-service")
    monkeypatch.setenv("PGSERVICEFILE", "C:\\unexpected\\pg_service.conf")

    captured = {}
    create_async_engine = identity_guard.create_async_engine

    def create_engine(url, **kwargs):
        captured["connect_args"] = dict(kwargs.get("connect_args", {}))
        engine = create_async_engine(url, **kwargs)

        def capture_driver_connect(*args, **driver_kwargs):
            captured["driver_kwargs"] = dict(driver_kwargs)
            captured["pgservice"] = os.environ.get("PGSERVICE")
            captured["pgservicefile"] = os.environ.get("PGSERVICEFILE")
            raise RuntimeError("connection intentionally not attempted")

        engine.sync_engine.dialect.connect = capture_driver_connect
        return engine

    monkeypatch.setattr(identity_guard, "create_async_engine", create_engine)

    with pytest.raises(
        PostgreSQLTestDatabaseSafetyError,
        match="identity verification failed",
    ):
        asyncio.run(verify_test_database_identity(VALID_URL))

    assert "service" not in captured["connect_args"]
    assert "service" not in captured["driver_kwargs"]
    assert captured["pgservice"] is None
    assert captured["pgservicefile"] is None
