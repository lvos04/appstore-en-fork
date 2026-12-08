"""Migraties: het schema na ``alembic upgrade head`` is gelijk aan de modellen (geen drift), en 0002 kan terug."""

from __future__ import annotations

import uuid

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text

from appstore import migrations
from appstore.models import Base

pytestmark = pytest.mark.integration


def test_models_match_migrations(database_url: str) -> None:
    engine = create_engine(database_url)
    try:
        with engine.connect() as conn:
            diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
        assert diff == [], diff
        assert "jwt_replay" in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_replay_table_migration_down_and_up(database_url: str) -> None:
    migrations.downgrade(database_url, "0001")
    engine = create_engine(database_url)
    try:
        assert "jwt_replay" not in inspect(engine).get_table_names()
        assert "hub_link" in inspect(engine).get_table_names()  # oude tabel blijft voor de eenmalige overzetting
    finally:
        engine.dispose()
    migrations.upgrade(database_url)
    engine = create_engine(database_url)
    try:
        assert "jwt_replay" in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_existing_apps_migration_down_and_up(database_url: str) -> None:
    """0003 (B08-002) voegt alleen twee tabellen toe; terug naar 0002 verwijdert alleen die twee."""
    migrations.downgrade(database_url, "0002")
    engine = create_engine(database_url)
    try:
        names = set(inspect(engine).get_table_names())
        assert "existing_app" not in names and "decision_record" not in names
        assert {"catalog_entry", "manifest_version", "jwt_replay", "evidence_record"} <= names
    finally:
        engine.dispose()
    migrations.upgrade(database_url)
    engine = create_engine(database_url)
    try:
        assert {"existing_app", "decision_record"} <= set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_forkregister_migration_down_and_up(database_url: str) -> None:
    """0004 (B08-005) voegt alleen twee tabellen toe; terug naar 0003 verwijdert alleen die twee."""
    migrations.downgrade(database_url, "0003")
    engine = create_engine(database_url)
    try:
        names = set(inspect(engine).get_table_names())
        assert "fork_repo" not in names and "fork_measurement" not in names
        assert {"existing_app", "decision_record", "catalog_entry"} <= names
    finally:
        engine.dispose()
    migrations.upgrade(database_url)
    engine = create_engine(database_url)
    try:
        assert {"fork_repo", "fork_measurement"} <= set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_fork_license_migration_keeps_fork_rows(database_url: str) -> None:
    """0005 (S-P5-71) voegt vier kolommen en ``fork_check`` toe; 0005 → 0004 → 0005 behoudt de ``fork_repo``-rij."""
    migrations.upgrade(database_url)
    engine = create_engine(database_url)
    try:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM fork_repo WHERE key = 'm5'"))
            conn.execute(
                text(
                    "INSERT INTO fork_repo (id, key, name, fork_repo, baseline_path, fork_ref, tracked_ref, status,"
                    " created_at, updated_at, row_version, license_upstream, license_baseline, license_missing)"
                    " VALUES (:id, 'm5', 'Migratie', '/lokaal/fork', 'baseline.json', 'HEAD', 'HEAD', 'nooit',"
                    " now(), now(), 1, 'GPL-3.0', 'GPL-3.0', '[\"LICENSE\"]')"
                ),
                {"id": uuid.uuid4()},
            )
        migrations.downgrade(database_url, "0004")
        with engine.connect() as conn:
            assert "fork_check" not in inspect(conn).get_table_names()
            assert "license_upstream" not in {c["name"] for c in inspect(conn).get_columns("fork_repo")}
            assert conn.execute(text("SELECT count(*) FROM fork_repo WHERE key = 'm5'")).scalar() == 1
        migrations.upgrade(database_url)
        with engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT name, license_upstream, license_baseline, license_missing, license_checked_at"
                    " FROM fork_repo WHERE key = 'm5'"
                )
            ).one()
        assert row == ("Migratie", None, None, None, None)
        assert "fork_check" in inspect(engine).get_table_names()
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM fork_repo WHERE key = 'm5'"))
        engine.dispose()
