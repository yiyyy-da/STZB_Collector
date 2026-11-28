"""框架数据库边界；MySQL 集成检查必须显式提供测试连接。"""

import os
import socket

import pytest
from pydantic import SecretStr
from sqlalchemy import text

from stzb.core.config import Settings
from stzb.core.errors import AppError
from stzb.storage.database import Database


def test_unconfigured_database_is_explicit_and_cannot_start_transaction() -> None:
    database = Database(None)
    assert database.check().status == "not_configured"
    with pytest.raises(AppError) as error, database.transaction():
        pytest.fail("不应产生数据库会话")
    assert error.value.status_code == 503
    database.dispose()


def test_unreachable_database_is_not_reported_ready() -> None:
    # 绑定但不监听的临时端口，避免误连本机 MySQL，也不修改数据库。
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
        database = Database(SecretStr(f"mysql+pymysql://unused:private@127.0.0.1:{port}/unused"))
        try:
            result = database.check()
            assert result.status == "unavailable"
            assert "private" not in result.model_dump_json()
            assert "unused" not in result.model_dump_json()
        finally:
            database.dispose()


@pytest.mark.mysql
def test_mysql_connection_session_settings() -> None:
    url = os.environ.get("STZB_TEST_DATABASE_URL")
    if not url:
        pytest.skip("未提供 STZB_TEST_DATABASE_URL；不连接开发或生产数据库")
    settings = Settings(_env_file=None, database_url=url)
    database = Database(settings.database_url)
    try:
        assert database.check().status == "ready"
        with database.transaction() as session:
            row = session.execute(
                text("SELECT @@session.time_zone, @@session.sql_mode, @@character_set_connection")
            ).one()
            assert row[0] == "+00:00"
            assert "STRICT_TRANS_TABLES" in row[1]
            assert "NO_ENGINE_SUBSTITUTION" in row[1]
            assert row[2] == "utf8mb4"
    finally:
        database.dispose()
