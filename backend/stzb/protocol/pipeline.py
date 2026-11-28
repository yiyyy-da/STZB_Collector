"""TCP 重组、候选帧解码和有界诊断的共同入口。"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from stzb.protocol import DecodedFrame, FrameDecoder
from stzb.transport import Direction, ReassembledChunk, TcpReassembler, TcpSegment


@dataclass(frozen=True, slots=True)
class ProtocolMessage:
    connection_key: str
    direction: Direction
    frame: DecodedFrame
    captured_at: datetime | None
    frame_no: int | None


@dataclass(frozen=True, slots=True)
class PipelineIssue:
    code: str
    connection_key: str
    direction: Direction


class MessagePipeline:
    def __init__(
        self,
        *,
        max_streams: int = 128,
        max_buffer_bytes: int = 1024 * 1024,
        max_segments: int = 1024,
        idle_seconds: float = 120,
        decoder_factory: Callable[[], FrameDecoder] = FrameDecoder,
    ) -> None:
        self._reassembler = TcpReassembler(
            max_streams=max_streams,
            max_buffer_bytes=max_buffer_bytes,
            max_segments=max_segments,
            idle_seconds=idle_seconds,
        )
        self._factory = decoder_factory
        self._max_streams = max_streams
        self._decoders: dict[tuple[str, Direction], FrameDecoder] = {}
        self._syns: dict[tuple[str, Direction], int] = {}
        self._issues: deque[PipelineIssue] = deque(maxlen=64)

    @property
    def gap_count(self) -> int:
        return self._reassembler.gap_count

    def take_issues(self) -> tuple[PipelineIssue, ...]:
        result = tuple(self._issues)
        self._issues.clear()
        return result

    def feed(
        self, segment: TcpSegment, *, frame_no: int | None = None
    ) -> tuple[ProtocolMessage, ...]:
        self.expire()
        key = (segment.connection_key, segment.direction)
        messages: list[ProtocolMessage] = []
        if segment.syn and self._syns.get(key) != segment.sequence:
            if key not in self._syns and len(self._syns) >= self._max_streams:
                self._issues.append(PipelineIssue("tcp_stream_limit", *key))
                return ()
            self.close(*key)
            self._syns[key] = segment.sequence
        for chunk in self._reassembler.feed(segment):
            if not chunk.complete:
                self._issues.append(PipelineIssue(chunk.error_code or "tcp_incomplete", *key))
                self._close_decoder(*key)
                continue
            decoder = self._decoders.get(key)
            if chunk.data:
                if decoder is None:
                    decoder = self._decoders[key] = self._factory()
                for frame in decoder.feed(chunk.data):
                    messages.append(ProtocolMessage(*key, frame, segment.captured_at, frame_no))
                for issue in decoder.take_issues():
                    self._issues.append(PipelineIssue(issue.code, *key))
            if chunk.fin:
                self._close_decoder(*key)
        return tuple(messages)

    def _close_decoder(self, connection_key: str, direction: Direction) -> None:
        decoder = self._decoders.pop((connection_key, direction), None)
        if decoder is not None:
            issue = decoder.finish()
            if issue is not None:
                self._issues.append(PipelineIssue(issue.code, connection_key, direction))

    def expire(self, at: float | None = None) -> None:
        for chunk in self._reassembler.expire(at):
            self._end(chunk)

    def _end(self, chunk: ReassembledChunk) -> None:
        if chunk.error_code:
            self._issues.append(
                PipelineIssue(chunk.error_code, chunk.connection_key, chunk.direction)
            )
        self._close_decoder(chunk.connection_key, chunk.direction)
        self._syns.pop((chunk.connection_key, chunk.direction), None)

    def close(self, connection_key: str, direction: Direction) -> None:
        for chunk in self._reassembler.close(connection_key, direction):
            self._end(chunk)
        self._close_decoder(connection_key, direction)
        self._syns.pop((connection_key, direction), None)

    def finish(self) -> None:
        for chunk in self._reassembler.finish():
            self._end(chunk)
        for key in list(self._decoders):
            self._close_decoder(*key)
        self._syns.clear()


__all__ = ["MessagePipeline", "ProtocolMessage", "PipelineIssue"]
