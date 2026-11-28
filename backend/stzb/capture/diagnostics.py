"""只检查 TShark 版本，不启动抓包、不修改系统。"""

import re
import shutil
import subprocess

from stzb.core.diagnostics import DependencyStatus


def check_tshark(configured_path: str | None) -> DependencyStatus:
    executable = configured_path or shutil.which("tshark")
    if executable is None:
        return DependencyStatus(status="unavailable", reason="未找到 TShark，请配置路径或加入 PATH")
    try:
        result = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return DependencyStatus(status="unavailable", reason="TShark 无法运行或版本检查超时")
    match = re.search(r"TShark[^\r\n]*?\b(\d+\.\d+\.\d+)\b", result.stdout)
    if result.returncode != 0 or match is None:
        return DependencyStatus(status="unavailable", reason="无法识别 TShark 版本")
    return DependencyStatus(status="ready", version=match.group(1))
