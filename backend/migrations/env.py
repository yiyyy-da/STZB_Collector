"""Alembic 入口；独立迁移凭据，不自动创建或更改业务表。"""

from alembic import context

from stzb.core.config import Settings
from stzb.storage import tables
from stzb.storage.database import create_mysql_engine

target_metadata = tables.season.metadata


def run_migrations_offline() -> None:
    url = Settings().migration_database_url
    if url is None:
        raise RuntimeError("执行迁移前必须设置 STZB_MIGRATION_DATABASE_URL")
    context.configure(
        url=url.get_secret_value(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url = Settings().migration_database_url
    if url is None:
        raise RuntimeError("执行迁移前必须设置 STZB_MIGRATION_DATABASE_URL")
    if not target_metadata.tables:
        raise RuntimeError("业务模型和首版迁移尚未建立，禁止对现有数据库执行迁移")
    engine = create_mysql_engine(url)
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
