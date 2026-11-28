"""有界长度分帧、zlib 和严格 JSON 解码；偏移以完整帧起点计算。"""

from __future__ import annotations

import json
import math
import zlib
from collections import deque
from dataclasses import dataclass
from time import monotonic
from typing import Any, Literal


@dataclass(frozen=True, slots=True)
class DecodeIssue:
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class DecodedFrame:
    frame_payload: bytes
    decode_status: Literal["decoded", "unknown", "error"]
    json_value: Any = None
    compression_offset: int | None = None
    error_code: str | None = None


class _InvalidJson(ValueError):
    pass


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _InvalidJson("duplicate_key")
        result[key] = value
    return result


def _constant(value: str) -> None:
    raise _InvalidJson("nonfinite_number")


def _finite_float(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise _InvalidJson("nonfinite_number")
    return result


def _json(value: bytes, depth_limit: int, node_limit: int) -> Any:
    # 在 json.loads 前检查引号外的嵌套，避免深度过大触发递归或 C 栈消耗。
    depth = nodes = 0
    quoted = escaped = False
    for byte in value:
        if quoted:
            if escaped:
                escaped = False
            elif byte == 92:
                escaped = True
            elif byte == 34:
                quoted = False
            continue
        if byte == 34:
            quoted = True
        elif byte in (91, 123):
            depth += 1
            if depth > depth_limit:
                raise _InvalidJson("json_depth_limit")
        elif byte in (93, 125):
            depth -= 1
        if byte in (44, 58, 91, 123):
            nodes += 1
            if nodes > node_limit:
                raise _InvalidJson("json_node_limit")
    result = json.loads(
        value.decode("utf-8"),
        object_pairs_hook=_unique_object,
        parse_constant=_constant,
        parse_float=_finite_float,
    )
    if not isinstance(result, (dict, list)):
        raise _InvalidJson("json_structure_invalid")
    return result


class FrameDecoder:
    """长度默认不含四字节前缀；zlib 默认在完整帧偏移 17。

    此布局只是候选 profile，调用方可显式配置长度口径和压缩偏移。
    未知帧保持 unknown，错误不携带原始载荷。失步后只接受 reset 后的新起点。
    """

    def __init__(
        self,
        *,
        max_frame_size: int = 1024 * 1024,
        max_decompressed_size: int = 4 * 1024 * 1024,
        max_json_depth: int = 32,
        # 完整同盟战报列表实测压缩后约 97KB，解压后节点数超过旧上限 10 万被整帧丢弃。
        max_json_nodes: int = 1000000,
        min_frame_size: int = 2,
        compressed_offsets: tuple[int, ...] = (17,),
        length_includes_prefix: bool = False,
        max_issues: int = 32,
        max_decode_seconds: float = 1.0,
        max_feed_bytes: int = 4 * 1024 * 1024,
    ) -> None:
        if not 0 < min_frame_size <= max_frame_size:
            raise ValueError("帧长度范围无效")
        if (
            min(max_decompressed_size, max_json_depth, max_json_nodes, max_issues, max_feed_bytes)
            < 1
            or max_decode_seconds <= 0
        ):
            raise ValueError("解码限制无效")
        if any(offset < 4 for offset in compressed_offsets):
            raise ValueError("压缩偏移从完整帧起点计算，必须至少为 4")
        self.max_frame_size, self.min_frame_size = max_frame_size, min_frame_size
        self.max_decompressed_size = max_decompressed_size
        self.max_json_depth, self.max_json_nodes = max_json_depth, max_json_nodes
        self.compressed_offsets = compressed_offsets
        self.length_includes_prefix = length_includes_prefix
        self.max_decode_seconds, self.max_feed_bytes = max_decode_seconds, max_feed_bytes
        self._buffer = bytearray()
        self.desynchronized = False
        self._issues: deque[DecodeIssue] = deque(maxlen=max_issues)

    @property
    def buffered_bytes(self) -> int:
        return len(self._buffer)

    @property
    def issues(self) -> tuple[DecodeIssue, ...]:
        return tuple(self._issues)

    def take_issues(self) -> tuple[DecodeIssue, ...]:
        result = tuple(self._issues)
        self._issues.clear()
        return result

    def reset(self) -> None:
        self._buffer.clear()
        self.desynchronized = False
        self._issues.clear()

    def _fail(self, code: str) -> None:
        self._issues.append(DecodeIssue(code, "帧校验失败，等待可靠连接起点"))
        self._buffer.clear()
        self.desynchronized = True

    def feed(self, data: bytes) -> tuple[DecodedFrame, ...]:
        if self.desynchronized:
            return ()
        if len(data) > self.max_feed_bytes:
            self._fail("frame_input_limit")
            return ()
        frames: list[DecodedFrame] = []
        position = 0
        # 一次只缓存当前帧；合法粘包的总长度可以超过单帧上限。
        while position < len(data):
            target = 4
            if len(self._buffer) >= 4:
                wire_length = int.from_bytes(self._buffer[:4], "big")
                length = wire_length - 4 if self.length_includes_prefix else wire_length
                if not self.min_frame_size <= length <= self.max_frame_size:
                    self._fail("invalid_length")
                    break
                target += length
            count = min(target - len(self._buffer), len(data) - position)
            self._buffer.extend(data[position : position + count])
            position += count
            if len(self._buffer) == target and target > 4:
                frames.append(self._decode(bytes(self._buffer[4:])))
                self._buffer.clear()
        # 长度头恰好位于输入末尾时也立即校验。
        if len(self._buffer) == 4:
            length = int.from_bytes(self._buffer, "big")
            if self.length_includes_prefix:
                length -= 4
            if not self.min_frame_size <= length <= self.max_frame_size:
                self._fail("invalid_length")
        return tuple(frames)

    def finish(self) -> DecodeIssue | None:
        if not self._buffer:
            return None
        issue = DecodeIssue("truncated_frame", "连接结束时仍有未完成帧")
        self._issues.append(issue)
        self._buffer.clear()
        self.desynchronized = True
        return issue

    def _decode(self, payload: bytes) -> DecodedFrame:
        started = monotonic()
        decoded = payload
        offset_used: int | None = None
        is_json = payload.lstrip().startswith((b"{", b"["))
        if not is_json:
            compressed = False
            for offset in self.compressed_offsets:
                body = payload[offset - 4 :]
                # zlib 的 CMF/FLG 必须合法；不扫描任意偏移。
                if len(body) < 2 or body[0] & 15 != 8 or ((body[0] << 8) + body[1]) % 31:
                    continue
                compressed = True
                try:
                    inflater = zlib.decompressobj()
                    decoded = inflater.decompress(body, self.max_decompressed_size + 1)
                    if len(decoded) > self.max_decompressed_size or inflater.unconsumed_tail:
                        return DecodedFrame(payload, "error", error_code="decompressed_size_limit")
                    if not inflater.eof or inflater.unused_data:
                        return DecodedFrame(payload, "error", error_code="compressed_frame_invalid")
                    offset_used = offset
                except zlib.error:
                    return DecodedFrame(payload, "error", error_code="compressed_frame_invalid")
                break
            if not compressed:
                return DecodedFrame(payload, "unknown", error_code="unknown_protocol")
        if len(decoded) > self.max_decompressed_size:
            return DecodedFrame(payload, "error", error_code="decompressed_size_limit")
        try:
            value = _json(decoded, self.max_json_depth, self.max_json_nodes)
        except _InvalidJson as exc:
            return DecodedFrame(payload, "error", error_code=str(exc))
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError):
            return DecodedFrame(payload, "error", error_code="invalid_json")
        if monotonic() - started > self.max_decode_seconds:
            return DecodedFrame(payload, "error", error_code="decode_time_limit")
        return DecodedFrame(payload, "decoded", value, offset_used)


__all__ = ["DecodeIssue", "DecodedFrame", "FrameDecoder"]
