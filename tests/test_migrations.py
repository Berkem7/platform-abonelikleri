"""Alembic migration'ları modellerle birebir aynı şemayı üretiyor mu?"""

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, inspect, text

from app.config import get_settings
from app.models import Base
from tests.conftest import alembic_config

EXPECTED_TABLES = {
    "categories",
    "services",
    "service_extra_categories",
    "plans",
    "price_points",
    "check_runs",
    "announcements",
    "alert_subscriptions",
    "user_reports",
    "admin_users",
    "fx_rates",
    "news_alerts",
    "alert_tokens",
    "alert_deliveries",
    "job_marks",
}


def test_all_tables_exist(engine: Engine):
    tables = set(inspect(engine).get_table_names())
    assert EXPECTED_TABLES <= tables


def test_tables_use_turkish_collation(engine: Engine):
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT TABLE_NAME, TABLE_COLLATION, ENGINE FROM information_schema.TABLES "
                "WHERE TABLE_SCHEMA = :schema"
            ),
            {"schema": get_settings().test_db_name},
        ).all()
    by_name = {r.TABLE_NAME: r for r in rows}
    for table in EXPECTED_TABLES:
        assert by_name[table].TABLE_COLLATION == "utf8mb4_turkish_ci", table
        assert by_name[table].ENGINE == "InnoDB", table


def test_migrations_match_models(engine: Engine):
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": True})
        diff = compare_metadata(ctx, Base.metadata)
    assert diff == [], f"Modeller ile migration farklı, yeni migration gerekli: {diff}"


def test_downgrade_and_upgrade_again(engine: Engine):
    cfg = alembic_config()
    command.downgrade(cfg, "base")
    assert not EXPECTED_TABLES & set(inspect(engine).get_table_names())
    command.upgrade(cfg, "head")
    assert EXPECTED_TABLES <= set(inspect(engine).get_table_names())
