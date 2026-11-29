"""同步 SQLAlchemy + PyMySQL；不在启动时建表或执行迁移。"""

from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from typing import Any

from pydantic import SecretStr
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.exc import DBAPIError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from stzb.core.diagnostics import DependencyStatus
from stzb.core.errors import AppError


def _migration_head() -> str | None:
    """每次实时读取：后端运行期间新增迁移文件后，缓存的旧 head 会让 schema 检查永久失败。"""
    from alembic.script import ScriptDirectory

    try:
        root = Path(__file__).resolve().parents[2]
        return ScriptDirectory(str(root / "migrations")).get_current_head()
    except Exception:
        return None


def create_mysql_engine(url: SecretStr) -> Engine:
    engine = create_engine(
        url.get_secret_value(),
        pool_pre_ping=True,
        pool_recycle=1800,
        pool_size=5,
        max_overflow=5,
        pool_timeout=3,
        hide_parameters=True,
        connect_args={
            "charset": "utf8mb4",
            "connect_timeout": 3,
            "read_timeout": 3,
            "write_timeout": 3,
        },
    )

    @event.listens_for(engine, "connect")
    def configure_mysql_session(dbapi_connection: Any, _connection_record: Any) -> None:
        with dbapi_connection.cursor() as cursor:
            cursor.execute("SET SESSION time_zone = '+00:00'")
            cursor.execute("SET SESSION sql_mode = 'STRICT_TRANS_TABLES,NO_ENGINE_SUBSTITUTION'")

    return engine


class Database:
    def __init__(self, url: SecretStr | None) -> None:
        self.engine = create_mysql_engine(url) if url is not None else None
        self.session_factory = (
            sessionmaker(bind=self.engine, expire_on_commit=False) if self.engine else None
        )

    def check(self) -> DependencyStatus:
        if self.engine is None:
            return DependencyStatus(status="not_configured", reason="尚未配置 MySQL 连接")
        try:
            with self.engine.connect() as connection:
                version = str(connection.scalar(text("SELECT VERSION()")))
        except SQLAlchemyError:
            return DependencyStatus(
                status="unavailable", reason="MySQL 连接失败，请检查本机配置、实例和权限"
            )
        compatible = version.split("-", 1)[0] == "8.0.39"
        return DependencyStatus(
            status="ready" if compatible else "incompatible",
            version=version,
            reason=None if compatible else "当前项目要求 MySQL 8.0.39",
        )

    @contextmanager
    def transaction(self, *, serialized: bool = False) -> Iterator[Session]:
        if self.session_factory is None:
            raise AppError("database_unavailable", "尚未配置 MySQL 连接", status_code=503)
        try:
            if not serialized:
                with self.session_factory.begin() as session:
                    yield session
                return
            assert self.engine is not None
            # MySQL 命名锁也保护“当前没有活动赛季”的空表场景。
            lock_name = "stzb:" + sha256(str(self.engine.url.database).encode()).hexdigest()[:32]
            with self.engine.connect() as connection:
                acquired = connection.scalar(text("SELECT GET_LOCK(:name, 3)"), {"name": lock_name})
                connection.commit()
                if acquired != 1:
                    raise AppError("operation_in_progress", "其他写入操作正在执行", status_code=409)
                try:
                    with (
                        Session(bind=connection, expire_on_commit=False) as session,
                        session.begin(),
                    ):
                        yield session
                finally:
                    connection.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": lock_name})
                    connection.commit()
        except IntegrityError:
            raise AppError("data_conflict", "记录已存在或关联约束不满足", status_code=409) from None
        except DBAPIError:
            raise AppError(
                "database_unavailable", "数据库操作失败，请检查连接及迁移状态", status_code=503
            ) from None

    def schema_ready(self) -> bool:
        if self.engine is None:
            return False
        head = _migration_head()
        if head is None:
            return False
        try:
            with self.engine.connect() as connection:
                version = connection.scalar(text("SELECT version_num FROM alembic_version"))
                return bool(version == head)
        except SQLAlchemyError:
            return False

    def dispose(self) -> None:
        if self.engine is not None:
            self.engine.dispose()
