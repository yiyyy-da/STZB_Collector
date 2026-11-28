"""对 MuMu 候选端点做短时试探单 sniff，按流量与协议特征推荐游戏连接。"""

import re
import subprocess
import threading
import zlib
from datetime import UTC, datetime
from ipaddress import ip_address
from typing import Literal

from pydantic import BaseModel, Field

from stzb.capture.mumu import MumuProcess, find_mumu_connections, server_capture_filter
from stzb.core.errors import AppError

PROBE_FIELDS = (
    "frame.number",
    "ip.src",
    "ipv6.src",
    "ip.dst",
    "ipv6.dst",
    "tcp.srcport",
    "tcp.dstport",
    "tcp.len",
    "tcp.payload",
)

_MAX_ENDPOINTS = 20
_MAX_FILTER_LENGTH = 2048
_MAX_SCAN_BYTES = 64 * 1024
_DOMINANT_MIN_PAYLOAD = 512
_DOMINANT_RATIO = 3
# 游戏跑在安卓虚拟机里，流量经 VM 设备进程转发；启动器/服务进程的 TLS 连接只是平台噪声。
# 无法识别进程命名时（未来版本改了名）退回纯流量判断。
_VM_DEVICE_PATTERN = re.compile(r"(?i)(nxdevice|vmmheadless|nemu(?:headless|player|device))")

_PROBE_LOCK = threading.Lock()


class MumuProbeCandidate(BaseModel):
    remote_address: str
    remote_port: int
    capture_filter: str
    processes: list[MumuProcess]
    packet_count: int = 0
    payload_bytes: int = 0
    zlib_magic_hits: int = 0
    zlib_strong_hits: int = 0
    confidence: Literal["none", "low", "medium", "high"] = "none"


class MumuProbeResult(BaseModel):
    interface_name: str
    duration_seconds: int
    sampled_at: datetime
    candidates: list[MumuProbeCandidate] = Field(max_length=_MAX_ENDPOINTS)
    outcome: Literal["recommended", "traffic_only", "ambiguous", "no_traffic", "no_candidates"]
    recommended_capture_filter: str | None = None
    explanation: str
    candidates_truncated: bool = False


def combined_capture_filter(
    pairs: list[tuple[str, int]], max_length: int = _MAX_FILTER_LENGTH
) -> tuple[str, bool]:
    """把多个服务端端点合并为一条 BPF；返回 (过滤表达式, 是否截断)。"""
    unique = list(dict.fromkeys(pairs))
    if not unique:
        raise AppError("invalid_request", "没有可用的候选端点")
    truncated = len(unique) > _MAX_ENDPOINTS
    groups = []
    for address, port in unique[:_MAX_ENDPOINTS]:
        target = ip_address(address)
        groups.append(
            f"(dst host {target} and dst port {port}) or (src host {target} and src port {port})"
        )
    combined = "tcp and (" + " or ".join(f"({group})" for group in groups) + ")"
    if len(combined) > max_length:
        raise AppError("invalid_request", "候选端点过多，无法构造采集过滤")
    return combined, truncated


def _is_zlib_header(first: int, second: int) -> bool:
    # zlib 的 CMF/FLG 必须合法；谓词与 protocol 解码一致。
    return first & 15 == 8 and ((first << 8) + second) % 31 == 0


def _decompresses_to_json(body: bytes, offset: int) -> bool:
    try:
        head = zlib.decompressobj().decompress(body[offset:], 1_000_000)
    except zlib.error:
        return False
    return head.lstrip()[:1] in (b"{", b"[")


def _scan_payload(body: bytes) -> tuple[int, int]:
    """扫描单个 TCP 段；返回 (zlib 头命中数, 解压出 JSON 的命中数)。

    帧 zlib 体不总在段首偏移 17：多帧合并、拆包或中途开始捕获都会错位，
    因此对每个 zlib 头位置都尝试解压；解压出 JSON 才算强命中，
    TLS 噪声里的随机 zlib 头解不出 JSON，不会升级置信度。
    """
    magic = 0
    strong = 0
    for index in range(len(body) - 1):
        if not _is_zlib_header(body[index], body[index + 1]):
            continue
        magic += 1
        if _decompresses_to_json(body, index):
            strong += 1
    return magic, strong


def _confidence(candidate: MumuProbeCandidate) -> str:
    if candidate.zlib_strong_hits:
        return "high"
    if candidate.zlib_magic_hits:
        return "medium"
    if candidate.packet_count:
        return "low"
    return "none"


def _is_vm_device(candidate: MumuProbeCandidate) -> bool:
    return any(_VM_DEVICE_PATTERN.search(item.process_name) for item in candidate.processes)


def _recommend(
    candidates: list[MumuProbeCandidate],
) -> tuple[str, MumuProbeCandidate | None]:
    strong = [item for item in candidates if item.confidence == "high"]
    if len(strong) == 1:
        return "recommended", strong[0]
    if len(strong) > 1:
        ranked = sorted(strong, key=lambda item: (item.zlib_strong_hits, item.payload_bytes))
        top, runner_up = ranked[0], ranked[1]
        if (
            top.zlib_strong_hits > runner_up.zlib_strong_hits
            and top.payload_bytes > runner_up.payload_bytes
        ):
            return "recommended", top
        return "ambiguous", None
    with_traffic = [item for item in candidates if item.packet_count]
    if not with_traffic:
        return "no_traffic", None
    traffic = with_traffic
    if any(_is_vm_device(item) for item in candidates):
        # 能识别 VM 设备进程时，平台程序连接（启动器、RemoteBackend 等）不参与流量推荐。
        traffic = [item for item in with_traffic if _is_vm_device(item)]
        if not traffic:
            return "no_traffic", None
    if len(traffic) == 1:
        return "traffic_only", traffic[0]
    # 后台连接的零星流量不该抵消明显占主导的游戏连接；仅在流量接近均分时放弃。
    ranked = sorted(traffic, key=lambda item: item.payload_bytes, reverse=True)
    top = ranked[0]
    rest_bytes = sum(item.payload_bytes for item in traffic if item is not top)
    if top.payload_bytes >= _DOMINANT_MIN_PAYLOAD and top.payload_bytes >= _DOMINANT_RATIO * max(
        rest_bytes, 1
    ):
        return "traffic_only", top
    return "no_traffic", None


def _run_sniff(executable: str, interface_name: str, capture_filter: str, duration: int) -> str:
    command = [
        executable,
        "-l",
        "-n",
        "-i",
        interface_name,
        "-f",
        capture_filter,
        "-a",
        f"duration:{duration}",
        "-T",
        "fields",
        "-E",
        "separator=\t",
        "-E",
        "occurrence=f",
        "-E",
        "quote=n",
    ]
    for field in PROBE_FIELDS:
        command += ["-e", field]
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=duration + 5,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout
        text = output.decode("utf-8", "replace") if isinstance(output, bytes) else output
        return text or ""
    except OSError:
        raise AppError(
            "capture_dependency_unavailable",
            "无法启动 TShark，请检查 Npcap 与 TShark 配置",
            status_code=503,
        ) from None
    return result.stdout


def _parse_lines(lines: list[str], candidates: list[MumuProbeCandidate]) -> None:
    endpoints = {
        (str(ip_address(item.remote_address)), item.remote_port): item for item in candidates
    }
    for line in lines:
        parts = line.rstrip("\r\n").split("\t")
        if len(parts) < len(PROBE_FIELDS) - 1:
            continue
        source = parts[1] or parts[2]
        target = parts[3] or parts[4]
        try:
            source_port = int(parts[5])
            target_port = int(parts[6])
        except ValueError:
            continue
        try:
            pair = (str(ip_address(source)), source_port)
            reverse = (str(ip_address(target)), target_port)
        except ValueError:
            continue
        for endpoint in (pair, reverse):
            candidate = endpoints.get(endpoint)
            if candidate is None:
                continue
            candidate.packet_count += 1
            payload = parts[8] if len(parts) > len(PROBE_FIELDS) - 1 else ""
            payload = payload.replace(":", "")
            if not payload:
                break
            try:
                body = bytes.fromhex(payload)
            except ValueError:
                break
            candidate.payload_bytes += len(body)
            if candidate.payload_bytes > _MAX_SCAN_BYTES:
                break
            magic, strong = _scan_payload(body)
            candidate.zlib_magic_hits += magic
            candidate.zlib_strong_hits += strong
            break


def probe_mumu_connections(
    interface_name: str, duration: int, *, executable: str
) -> MumuProbeResult:
    if not _PROBE_LOCK.acquire(blocking=False):
        raise AppError("probe_already_running", "正在探测中，请稍候", status_code=409)
    try:
        discovery = find_mumu_connections()
        pairs = [(item.remote_address, item.remote_port) for item in discovery.items]
        if not pairs:
            return MumuProbeResult(
                interface_name=interface_name,
                duration_seconds=duration,
                sampled_at=datetime.now(UTC),
                candidates=[],
                outcome="no_candidates",
                explanation=discovery.explanation,
            )
        capture_filter, truncated = combined_capture_filter(pairs)
        merged: dict[tuple[str, int], MumuProbeCandidate] = {}
        for item in discovery.items:
            key = (str(ip_address(item.remote_address)), item.remote_port)
            candidate = merged.get(key)
            if candidate is None:
                candidate = MumuProbeCandidate(
                    remote_address=item.remote_address,
                    remote_port=item.remote_port,
                    capture_filter=server_capture_filter(item.remote_address, item.remote_port),
                    processes=[],
                )
                merged[key] = candidate
            candidate.processes.append(
                MumuProcess(process_id=item.process_id, process_name=item.process_name)
            )
        candidates = list(merged.values())
        output = _run_sniff(executable, interface_name, capture_filter, duration)
        _parse_lines(output.splitlines(), candidates)
        for candidate in candidates:
            candidate.confidence = _confidence(candidate)  # type: ignore[assignment]
        outcome, recommended = _recommend(candidates)
        explanations = {
            "recommended": (
                f"已按 {duration} 秒试探单识别出唯一游戏连接，可直接开始采集；"
                "开始后请打开战报核对解析结果。"
            ),
            "traffic_only": (
                "探测期间未捕捉到游戏协议特征（可能探测时未操作游戏），"
                "已按流量推荐最可能的候选；请开始采集后打开战报核对，"
                "不确定时在游戏内操作后重新识别。"
            ),
            "ambiguous": "多条候选同时具备协议特征，无法自动确定；请手动核对后选择。",
            "no_traffic": (
                "探测期间游戏候选连接无流量或仅有 MuMu 平台程序连接在活动；"
                "请确认游戏已打开，并在探测的约 10 秒内操作（如打开战报）后重试，"
                "或手动选择候选。"
            ),
        }
        return MumuProbeResult(
            interface_name=interface_name,
            duration_seconds=duration,
            sampled_at=datetime.now(UTC),
            candidates=candidates,
            outcome=outcome,  # type: ignore[arg-type]
            recommended_capture_filter=recommended.capture_filter if recommended else None,
            explanation=explanations[outcome],
            candidates_truncated=truncated,
        )
    finally:
        _PROBE_LOCK.release()
