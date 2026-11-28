"""TShark 字段输入；从握手识别客户端，连接标识使用摘要而非原始 IP。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from time import monotonic

from stzb.transport import Direction, TcpSegment

FIELDS = (
    "frame.number",
    "frame.time_epoch",
    "tcp.stream",
    "ip.src",
    "ip.dst",
    "tcp.srcport",
    "tcp.dstport",
    "tcp.seq_raw",
    "tcp.flags.fin",
    "tcp.flags.reset",
    "tcp.payload",
    "tcp.flags.syn",
    "tcp.flags.ack",
    "ipv6.src",
    "ipv6.dst",
    "tcp.len",
)


@dataclass(frozen=True, slots=True)
class PacketInput:
    segment: TcpSegment | None
    frame_no: int | None
    error_code: str | None = None


class TsharkAdapter:
    def __init__(self, *, max_connections: int = 128, idle_seconds: float = 120) -> None:
        self.max_connections, self.idle_seconds = max_connections, idle_seconds
        self._clients: dict[str, tuple[str, float]] = {}

    def parse(self, fields: list[str], captured_at: datetime) -> PacketInput:
        if len(fields) != len(FIELDS) or not fields[2]:
            return PacketInput(None, None)
        (
            frame,
            _,
            stream,
            source,
            target,
            sport,
            dport,
            sequence,
            fin,
            rst,
            hex_data,
            syn,
            ack,
            v6src,
            v6dst,
            payload_length,
        ) = fields
        source, target = source or v6src, target or v6dst
        if not all((source, target, sport, dport, sequence)):
            return PacketInput(None, None, "tcp_metadata_invalid")
        try:
            frame_no, sequence_no = int(frame), int(sequence)
            payload = bytes.fromhex(hex_data.replace(":", ""))
            expected_length = int(payload_length) if payload_length else 0
            if len(payload) != expected_length:
                return PacketInput(None, frame_no, "tcp_payload_truncated")
            if not 0 <= sequence_no < 2**32:
                raise ValueError
        except ValueError:
            return PacketInput(None, None, "tcp_fields_invalid")
        source_endpoint, target_endpoint = f"[{source}]:{sport}", f"[{target}]:{dport}"
        endpoints = (
            f"{min(source_endpoint, target_endpoint)}|{max(source_endpoint, target_endpoint)}"
        )
        connection = sha256(f"{stream}|{endpoints}".encode()).hexdigest()
        at = monotonic()
        for key, (_, seen_at) in list(self._clients.items()):
            if at - seen_at >= self.idle_seconds:
                self._clients.pop(key)
        is_syn = syn in {"1", "True"}
        if is_syn:
            client = target_endpoint if ack in {"1", "True"} else source_endpoint
            if connection not in self._clients and len(self._clients) >= self.max_connections:
                return PacketInput(None, frame_no, "tcp_connection_limit")
            self._clients[connection] = (client, at)
        origin = self._clients.get(connection)
        if origin is None:
            # ACK-only 的中途连接不逐包重复报警。
            return PacketInput(None, frame_no, "midstream_connection" if payload else None)
        self._clients[connection] = (origin[0], at)
        direction: Direction = (
            "client_to_server" if source_endpoint == origin[0] else "server_to_client"
        )
        return PacketInput(
            TcpSegment(
                connection,
                direction,
                sequence_no,
                payload,
                captured_at,
                fin=fin in {"1", "True"},
                rst=rst in {"1", "True"},
                syn=is_syn,
            ),
            frame_no,
        )
