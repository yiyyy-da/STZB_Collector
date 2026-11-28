"""统一配置；本机凭据不写入代码或配置 repr。"""

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="STZB_",
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    port: int = Field(default=8000, ge=1024, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    database_url: SecretStr | None = Field(default=None, repr=False)
    migration_database_url: SecretStr | None = Field(default=None, repr=False)
    tshark_path: str | None = None
    data_dir: Path = PROJECT_ROOT / ".local" / "data"
    web_dist_dir: Path = PROJECT_ROOT / "web" / "dist"
    export_limit: int = Field(default=50000, ge=1, le=200000)
    sse_max_clients: int = Field(default=32, ge=1, le=256)
    sse_queue_size: int = Field(default=128, ge=1, le=4096)
    protocol_length_includes_prefix: bool = False
    protocol_compressed_offset: int = Field(default=17, ge=4, le=256)

    @field_validator("database_url", "migration_database_url", "tshark_path", mode="before")
    @classmethod
    def empty_as_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("database_url", "migration_database_url")
    @classmethod
    def mysql_only(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        try:
            url = make_url(value.get_secret_value())
            if url.drivername != "mysql+pymysql" or not url.database:
                raise ValueError("数据库必须使用 mysql+pymysql 并指定数据库名")
        except ArgumentError:
            raise ValueError("数据库连接串格式无效") from None
        return value
