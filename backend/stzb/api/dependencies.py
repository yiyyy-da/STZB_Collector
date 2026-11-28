"""请求范围数据库事务。同步业务路由使用 def，避免阻塞事件循环。"""

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy.orm import Session

from stzb.storage.database import Database


def get_database(request: Request) -> Database:
    database: Database = request.app.state.database
    return database


def get_session(request: Request) -> Iterator[Session]:
    """使用 Depends(get_session, scope="function")，确保提交失败发生在响应发送前。

    涉及提交后事件的服务应显式使用 Database.transaction()，在 with 块退出后发事件。
    """
    with get_database(request).transaction() as session:
        yield session
