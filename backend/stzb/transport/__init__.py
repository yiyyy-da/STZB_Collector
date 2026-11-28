"""有界 TCP 重组；只有 SYN 或显式已知起点允许输出连续字节。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from time import monotonic
from typing import Literal

Direction = Literal["server_to_client", "client_to_server"]
_MODULUS = 2**32


@dataclass(frozen=True, slots=True)
class TcpSegment:
    connection_key: str
    direction: Direction
    sequence: int
    payload: bytes = b""
    captured_at: datetime | None = None
    fin: bool = False
    rst: bool = False
    syn: bool = False


@dataclass(frozen=True, slots=True)
class ReassembledChunk:
    connection_key: str
    direction: Direction
    data: bytes = b""
    sequence_start: int | None = None
    sequence_end: int | None = None
    complete: bool = True
    fin: bool = False
    reset: bool = False
    recovered_gap: bool = False
    error_code: str | None = None


@dataclass(frozen=True, slots=True)
class _Interval:
    start: int
    data: bytes

    @property
    def end(self) -> int:
        return self.start + len(self.data)


def _unwrap(sequence: int, reference: int) -> int:
    return reference + (sequence - reference + 2**31) % _MODULUS - 2**31


class TcpStream:
    """单连接方向。重叠字节冲突即停止；已输出字节保留有限回溯窗口。"""

    def __init__(
        self,
        connection_key: str,
        direction: Direction,
        *,
        start_sequence: int | None = None,
        max_buffer_bytes: int = 1024 * 1024,
        max_segments: int = 1024,
        max_gap_bytes: int = 16 * 1024 * 1024,
        history_bytes: int = 65536,
    ) -> None:
        if min(max_buffer_bytes, max_segments, max_gap_bytes, history_bytes) < 1:
            raise ValueError("TCP 限制必须为正数")
        self.connection_key, self.direction = connection_key, direction
        self.max_buffer_bytes, self.max_segments = max_buffer_bytes, max_segments
        self.max_gap_bytes, self.history_bytes = max_gap_bytes, history_bytes
        self._next = start_sequence
        self._syn: int | None = None
        self._fin: int | None = None
        self._intervals: list[_Interval] = []
        self._history = b""
        self._history_start = start_sequence
        self.closed = False
        self.gap_count = 0
        self.last_activity = monotonic()

    @property
    def next_sequence(self) -> int | None:
        return self._next

    @property
    def buffered_bytes(self) -> int:
        return sum(len(item.data) for item in self._intervals)

    def _failure(self, code: str) -> tuple[ReassembledChunk, ...]:
        self.closed = True
        self._intervals.clear()
        self._history = b""
        return (
            ReassembledChunk(self.connection_key, self.direction, complete=False, error_code=code),
        )

    def feed(self, segment: TcpSegment) -> tuple[ReassembledChunk, ...]:
        if segment.connection_key != self.connection_key or segment.direction != self.direction:
            raise ValueError("TCP 段不属于当前连接方向")
        if not 0 <= segment.sequence < _MODULUS:
            raise ValueError("TCP 序列号超限")
        self.last_activity = monotonic()
        if self.closed:
            return ()
        if segment.rst:
            return self._failure("connection_reset")
        if segment.syn:
            if self._syn is not None and self._syn != segment.sequence:
                return self._failure("connection_reused")
            self._syn = segment.sequence
            if self._next is None:
                self._next = segment.sequence + 1
                self._history_start = self._next
        if self._next is None:
            return self._failure("midstream_connection")

        start = _unwrap((segment.sequence + int(segment.syn)) % _MODULUS, self._next)
        payload = segment.payload
        end = start + len(payload)
        if segment.fin:
            if self._fin is not None and self._fin != end:
                return self._failure("conflicting_fin")
            self._fin = end
        if self._fin is not None and end > self._fin:
            return self._failure("data_after_fin")
        if len(payload) > self.max_buffer_bytes or start - self._next > self.max_gap_bytes:
            return self._failure("tcp_buffer_limit")

        # 比较最近输出的重传字节。更早的完整重传仅丢弃，不能覆盖历史数据。
        if self._history_start is not None and payload:
            left, right = max(start, self._history_start), min(end, self._next)
            if left < right and (
                payload[left - start : right - start]
                != self._history[left - self._history_start : right - self._history_start]
            ):
                return self._failure("tcp_overlap_conflict")
        if end > self._next and payload:
            if start < self._next:
                payload, start = payload[self._next - start :], self._next
            if start > self._next and not self._intervals:
                self.gap_count += 1
            pieces = [_Interval(start, payload)]
            for old in self._intervals:
                remaining: list[_Interval] = []
                for piece in pieces:
                    left, right = max(old.start, piece.start), min(old.end, piece.end)
                    if left >= right:
                        remaining.append(piece)
                        continue
                    if (
                        old.data[left - old.start : right - old.start]
                        != (piece.data[left - piece.start : right - piece.start])
                    ):
                        return self._failure("tcp_overlap_conflict")
                    if piece.start < left:
                        remaining.append(_Interval(piece.start, piece.data[: left - piece.start]))
                    if piece.end > right:
                        remaining.append(_Interval(right, piece.data[right - piece.start :]))
                pieces = remaining
            intervals = sorted([*self._intervals, *pieces], key=lambda item: item.start)
            if sum(len(item.data) for item in intervals) > self.max_buffer_bytes:
                return self._failure("tcp_buffer_limit")
            if len(intervals) > self.max_segments:
                return self._failure("tcp_segment_limit")
            self._intervals = intervals

        output = bytearray()
        output_start = self._next
        while self._intervals and self._intervals[0].start == self._next:
            interval = self._intervals.pop(0)
            output.extend(interval.data)
            self._next = interval.end
        finished = self._fin == self._next
        if finished:
            self.closed = True
        if not output and not finished:
            return ()
        if output:
            self._history = (self._history + bytes(output))[-self.history_bytes :]
            self._history_start = self._next - len(self._history)
        return (
            ReassembledChunk(
                self.connection_key,
                self.direction,
                bytes(output),
                output_start,
                self._next,
                fin=finished,
                recovered_gap=self.gap_count > 0,
            ),
        )

    def finish(self, reason: str = "stream_ended") -> tuple[ReassembledChunk, ...]:
        if self.closed:
            return ()
        if self._intervals or (self._fin is not None and self._fin != self._next):
            return self._failure("tcp_gap")
        self.closed = True
        self._history = b""
        return (ReassembledChunk(self.connection_key, self.direction, fin=True),)


class TcpReassembler:
    """方向独立、生命周期独立；关闭/失步状态保留至过期，避免从中间重新开始。"""

    def __init__(
        self,
        *,
        max_streams: int = 128,
        max_buffer_bytes: int = 1024 * 1024,
        max_segments: int = 1024,
        idle_seconds: float = 120,
    ) -> None:
        if max_streams < 1 or idle_seconds <= 0:
            raise ValueError("TCP 生命周期限制无效")
        self.max_streams = max_streams
        self.max_buffer_bytes, self.max_segments = max_buffer_bytes, max_segments
        self.idle_seconds = idle_seconds
        self._streams: dict[tuple[str, Direction], TcpStream] = {}
        self.gap_count = 0

    def feed(self, segment: TcpSegment) -> tuple[ReassembledChunk, ...]:
        key = (segment.connection_key, segment.direction)
        stream = self._streams.get(key)
        if stream is not None and segment.syn and stream._syn != segment.sequence:
            # 新 SYN 是新生命周期；旧尾部必须先报告，不能拼入新连接。
            previous = stream.finish("connection_reused")
            self._streams.pop(key)
            return previous + self.feed(segment)
        if stream is None:
            if len(self._streams) >= self.max_streams:
                return (ReassembledChunk(*key, complete=False, error_code="tcp_stream_limit"),)
            stream = self._streams[key] = TcpStream(
                *key, max_buffer_bytes=self.max_buffer_bytes, max_segments=self.max_segments
            )
        gaps_before = stream.gap_count
        result = stream.feed(segment)
        self.gap_count += stream.gap_count - gaps_before
        return result

    def expire(self, at: float | None = None) -> tuple[ReassembledChunk, ...]:
        at = monotonic() if at is None else at
        result: list[ReassembledChunk] = []
        for key, stream in list(self._streams.items()):
            if at - stream.last_activity >= self.idle_seconds:
                result.extend(
                    stream.finish("stream_expired") or (ReassembledChunk(*key, fin=True),)
                )
                self._streams.pop(key)
        return tuple(result)

    def close(self, connection_key: str, direction: Direction) -> tuple[ReassembledChunk, ...]:
        stream = self._streams.pop((connection_key, direction), None)
        return stream.finish() if stream else ()

    def finish(self) -> tuple[ReassembledChunk, ...]:
        result = tuple(chunk for stream in self._streams.values() for chunk in stream.finish())
        self._streams.clear()
        return result


__all__ = ["Direction", "ReassembledChunk", "TcpReassembler", "TcpSegment", "TcpStream"]
