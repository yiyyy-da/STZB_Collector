"""只读查询 MuMu 候选进程的 TCP 连接；进程名和端点不是游戏身份凭证。"""

import os
import subprocess
import sys
from datetime import UTC, datetime
from ipaddress import ip_address
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from stzb.core.errors import AppError


class MumuProcess(BaseModel):
    process_id: str = Field(pattern=r"^[1-9][0-9]{0,9}$")
    process_name: str = Field(pattern=r"(?i)^(MuMu|Nemu)[a-z0-9_-]*\.exe$")


class _Connection(MumuProcess):
    local_address: str = Field(max_length=64)
    local_port: int = Field(ge=1, le=65535)
    remote_address: str = Field(max_length=64)
    remote_port: int = Field(ge=1, le=65535)


class MumuConnection(_Connection):
    capture_filter: str
    game_identity_status: Literal["unverified"] = "unverified"


class _Snapshot(BaseModel):
    processes: list[MumuProcess] = Field(max_length=128)
    connections: list[_Connection] = Field(max_length=256)
    truncated: bool = False


class MumuConnections(BaseModel):
    processes: list[MumuProcess]
    items: list[MumuConnection]
    sampled_at: datetime
    truncated: bool
    explanation: str


def server_capture_filter(address: str, port: int) -> str:
    """限定服务端 IP 和端口，双向保留握手，允许重连后的客户端端口变化。"""
    target = ip_address(address)
    if target.is_unspecified or target.is_multicast or not 1 <= port <= 65535:
        raise ValueError("无效的服务端端点")
    # 带作用域的 IPv6 地址不用于生成 BPF，避免接口名进入过滤表达式。
    if "%" in address:
        raise ValueError("不支持带作用域的地址")
    return (
        f"tcp and ((dst host {target} and dst port {port}) "
        f"or (src host {target} and src port {port}))"
    )


def find_mumu_connections() -> MumuConnections:
    if sys.platform != "win32":
        raise AppError(
            "connection_discovery_unavailable", "MuMu 连接查询需要 Windows", status_code=503
        )
    powershell = (
        Path(os.environ.get("SYSTEMROOT", r"C:\Windows"))
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    try:
        result = subprocess.run(
            [
                str(powershell),
                "-NoProfile",
                "-NonInteractive",
                "-File",
                str(Path(__file__).with_name("mumu_connections.ps1")),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        raise AppError(
            "connection_discovery_unavailable",
            "无法读取 MuMu 连接或查询超时，请检查进程和读取权限",
            status_code=503,
        ) from None
    if result.returncode:
        raise AppError(
            "connection_discovery_unavailable",
            "无法读取 MuMu 连接，请检查读取权限",
            status_code=503,
        )
    try:
        snapshot = _Snapshot.model_validate_json(result.stdout)
        known = {(p.process_id, p.process_name) for p in snapshot.processes}
        items = []
        skipped = 0
        for connection in snapshot.connections:
            if (connection.process_id, connection.process_name) not in known:
                raise ValueError("连接不属于候选进程")
            try:
                local = ip_address(connection.local_address)
                remote = ip_address(connection.remote_address)
                if local.version != remote.version:
                    raise ValueError
                capture = server_capture_filter(connection.remote_address, connection.remote_port)
            except ValueError:
                # 单条候选不可用（地址无法解析、带作用域等）只跳过该条，不影响其余候选。
                skipped += 1
                continue
            if remote.is_loopback or remote.is_unspecified or remote.is_multicast:
                continue
            items.append(MumuConnection(**connection.model_dump(), capture_filter=capture))
    except (ValueError, ValidationError):
        raise AppError(
            "connection_discovery_failed", "MuMu 连接查询返回无效结果", status_code=503
        ) from None
    ignored = f"已忽略 {skipped} 条无法用于抓包过滤的候选连接。" if skipped else ""
    return MumuConnections(
        processes=snapshot.processes,
        items=items,
        sampled_at=datetime.now(UTC),
        truncated=snapshot.truncated,
        explanation=(
            "按 MuMu/Nemu 进程名查询的外部 TCP 连接，仅为候选，可能包含登录、更新和其他应用。"
            "过滤限定所选服务端 IP/端口，不持续按 PID 隔离；共享端点的其他流量仍可能匹配。"
            "请通过打开战报核对游戏来源。无候选时不会自动改用全网卡采集；"
            "虚拟机转发可能无法映射到宿主进程，可手动填写过滤条件。服务器变化后需重新选择。"
            + ignored
        ),
    )
