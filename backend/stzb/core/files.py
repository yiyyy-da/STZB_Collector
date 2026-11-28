"""受管文件操作只允许在配置目录内，拒绝路径穿越和符号链接越界。"""

from pathlib import Path

from stzb.core.errors import AppError


def managed_path(root: Path, reference: str) -> Path:
    try:
        base = root.resolve()
        candidate = Path(reference)
        candidate = (candidate if candidate.is_absolute() else base / candidate).resolve()
    except (OSError, RuntimeError, ValueError):
        raise AppError("invalid_request", "文件路径无效", status_code=400) from None
    if candidate == base or not candidate.is_relative_to(base):
        raise AppError("invalid_request", "文件必须位于受控数据目录内", status_code=400)
    return candidate
