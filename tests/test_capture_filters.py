"""连接来源仅作为候选；合成包验证双向 BPF，不能代替真实 MuMu 协议验收。"""

import ctypes
import json
import os
import socket
import struct
import subprocess
import sys
import zlib
from datetime import UTC, datetime
from pathlib import Path

import pytest
from httpx import AsyncClient

from stzb.capture import mumu, probe
from stzb.capture.mumu import MumuConnection, MumuConnections, MumuProcess, server_capture_filter
from stzb.capture.probe import combined_capture_filter, probe_mumu_connections
from stzb.core.errors import AppError


@pytest.mark.parametrize("value", [{"capture_filter": "x" * 2049}, {"unknown": "tcp"}])
async def test_invalid_filters_rejected_before_start(
    client: AsyncClient, value: dict[str, str]
) -> None:
    response = await client.post(
        "/api/capture/start",
        json={
            "season_id": "1",
            "interface_name": "test",
            "connection_filter": value,
        },
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"


async def test_capture_filter_is_not_silently_ignored_for_offline(client: AsyncClient) -> None:
    response = await client.post(
        "/api/capture/start",
        json={
            "season_id": "1",
            "source_type": "offline",
            "input_ref": "test.pcap",
            "connection_filter": {"capture_filter": "tcp"},
        },
    )
    assert response.status_code == 400


async def test_mumu_candidates_keep_process_origin_and_unverified_game_status(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mumu.sys, "platform", "win32")
    process = {"process_id": "123", "process_name": "MuMuNxMain.exe"}
    connection = {
        **process,
        "local_address": "192.0.2.1",
        "local_port": 50000,
        "remote_address": "198.51.100.10",
        "remote_port": 10000,
    }
    snapshot = {
        "processes": [process],
        "connections": [
            connection,
            {
                **connection,
                "remote_address": "127.0.0.1",
            },
        ],
        "truncated": False,
    }

    def query(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        assert "-File" in args
        assert kwargs["timeout"] == 15
        assert "shell" not in kwargs
        return subprocess.CompletedProcess(args, 0, json.dumps(snapshot).encode())

    monkeypatch.setattr(mumu.subprocess, "run", query)
    response = await client.get("/api/capture/mumu-connections")
    assert response.status_code == 200
    data = response.json()
    assert data["processes"] == [process]
    assert len(data["items"]) == 1  # 模拟器内部回环连接不作为游戏服务端建议。
    candidate = data["items"][0]
    assert candidate["process_id"] == "123"
    assert candidate["game_identity_status"] == "unverified"
    assert "50000" not in candidate["capture_filter"]  # 不锁死重连前的客户端端口。
    assert data["sampled_at"].endswith("Z")
    snapshot["connections"] = [{**connection, "process_id": "456"}]
    assert (await client.get("/api/capture/mumu-connections")).status_code == 503
    snapshot.update(processes=[], connections=[])
    empty = (await client.get("/api/capture/mumu-connections")).json()
    assert empty["items"] == []
    assert "不会自动" in empty["explanation"]


async def test_mumu_candidates_skip_unusable_connections(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mumu.sys, "platform", "win32")
    process = {"process_id": "123", "process_name": "MuMuNxDevice.exe"}
    connection = {
        **process,
        "local_address": "192.0.2.1",
        "local_port": 50000,
        "remote_address": "198.51.100.10",
        "remote_port": 10000,
    }
    snapshot = {
        "processes": [process],
        "connections": [
            connection,
            {**connection, "remote_address": "fe80::1%12"},  # 带作用域，无法生成 BPF
            {**connection, "remote_address": "not-an-ip"},
            {**connection, "local_address": "2001:db8::1", "remote_address": "198.51.100.11"},
        ],
        "truncated": False,
    }

    def query(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(args, 0, json.dumps(snapshot).encode())

    monkeypatch.setattr(mumu.subprocess, "run", query)
    response = await client.get("/api/capture/mumu-connections")
    assert response.status_code == 200
    data = response.json()
    assert [item["remote_address"] for item in data["items"]] == ["198.51.100.10"]
    assert "已忽略 3 条" in data["explanation"]


async def test_mumu_query_failure_is_visible(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mumu.sys, "platform", "win32")

    def timeout(*args: object, **kwargs: object) -> None:
        raise subprocess.TimeoutExpired("hidden-query", 15)

    monkeypatch.setattr(mumu.subprocess, "run", timeout)
    response = await client.get("/api/capture/mumu-connections")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "connection_discovery_unavailable"
    assert response.json()["error"]["request_id"]


@pytest.mark.parametrize(
    "address,port",
    [
        ("0.0.0.0", 80),
        ("224.0.0.1", 80),
        ("fe80::1%injected", 80),
        ("192.0.2.1 or host 1.1.1.1", 80),
        ("192.0.2.1", 0),
        ("192.0.2.1", 65536),
    ],
)
def test_generated_filter_rejects_invalid_endpoints(address: str, port: int) -> None:
    with pytest.raises(ValueError):
        server_capture_filter(address, port)


def test_real_npcap_bpf_preserves_handshake_reconnect_and_excludes_other_endpoints() -> None:
    """使用已安装 Npcap 的离线过滤器执行合成包，不打开网卡。"""
    directory = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32/Npcap"
    if sys.platform != "win32" or not (directory / "wpcap.dll").is_file():
        pytest.skip("需要已安装的 Windows Npcap")

    class Program(ctypes.Structure):
        _fields_ = [("length", ctypes.c_uint), ("instructions", ctypes.c_void_p)]

    class Header(ctypes.Structure):
        _fields_ = [
            ("seconds", ctypes.c_long),
            ("micros", ctypes.c_long),
            ("caplen", ctypes.c_uint),
            ("length", ctypes.c_uint),
        ]

    with os.add_dll_directory(str(directory)):
        pcap = ctypes.CDLL(str(directory / "wpcap.dll"))
        pcap.pcap_open_dead.argtypes = [ctypes.c_int, ctypes.c_int]
        pcap.pcap_open_dead.restype = ctypes.c_void_p
        pcap.pcap_compile.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(Program),
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        pcap.pcap_offline_filter.argtypes = [
            ctypes.POINTER(Program),
            ctypes.POINTER(Header),
            ctypes.c_char_p,
        ]
        pcap.pcap_freecode.argtypes = [ctypes.POINTER(Program)]
        pcap.pcap_close.argtypes = [ctypes.c_void_p]

        for client, server, other, family in [
            ("192.0.2.1", "198.51.100.10", "198.51.100.11", socket.AF_INET),
            ("2001:db8::1", "2001:db8::10", "2001:db8::11", socket.AF_INET6),
        ]:
            handle = pcap.pcap_open_dead(1, 65535)
            assert handle
            program = Program()
            compiled = False
            try:
                assert (
                    pcap.pcap_compile(
                        handle,
                        ctypes.byref(program),
                        server_capture_filter(server, 10000).encode(),
                        1,
                        0xFFFFFFFF,
                    )
                    == 0
                )
                compiled = True

                def matches(
                    source: str,
                    target: str,
                    sport: int,
                    dport: int,
                    flags: int,
                    packet_family: int = family,
                    compiled_program: Program = program,
                ) -> bool:
                    tcp = struct.pack(
                        "!HHIIBBHHH", sport, dport, 100, 101, 5 << 4, flags, 65535, 0, 0
                    )
                    src, dst = (
                        socket.inet_pton(packet_family, source),
                        socket.inet_pton(packet_family, target),
                    )
                    if packet_family == socket.AF_INET:
                        network = struct.pack(
                            "!BBHHHBBH4s4s", 0x45, 0, 40, 1, 0, 64, 6, 0, src, dst
                        )
                        kind = b"\x08\x00"
                    else:
                        network = struct.pack("!IHBB16s16s", 6 << 28, 20, 6, 64, src, dst)
                        kind = b"\x86\xdd"
                    packet = b"\x01" * 12 + kind + network + tcp
                    header = Header(0, 0, len(packet), len(packet))
                    return bool(
                        pcap.pcap_offline_filter(
                            ctypes.byref(compiled_program), ctypes.byref(header), packet
                        )
                    )

                assert matches(client, server, 50000, 10000, 0x02)  # SYN
                assert matches(server, client, 10000, 50000, 0x12)  # SYN-ACK
                assert matches(client, server, 50001, 10000, 0x10)  # 重连新客户端端口
                assert matches(server, client, 10000, 50001, 0x19)  # 数据/FIN
                assert not matches(client, server, 50000, 443, 0x02)
                assert not matches(client, other, 50000, 10000, 0x02)
                assert not matches(server, client, 443, 10000, 0x02)  # 不能混配主机和另一端端口
            finally:
                if compiled:
                    pcap.pcap_freecode(ctypes.byref(program))
                pcap.pcap_close(handle)


def _discovery(
    items: list[dict[str, object]], process_name: str = "MuMuNxDevice.exe"
) -> MumuConnections:
    names = sorted({str(item.get("process_name", process_name)) for item in items})
    owner = {name: str(100 + index) for index, name in enumerate(names)}
    return MumuConnections(
        processes=[MumuProcess(process_id=owner[name], process_name=name) for name in names],
        items=[
            MumuConnection(
                process_id=owner[str(item.get("process_name", process_name))],
                process_name=str(item.get("process_name", process_name)),
                local_address="192.0.2.1",
                local_port=50000 + index,
                remote_address=str(item["remote_address"]),
                remote_port=int(item["remote_port"]),  # type: ignore[arg-type]
                capture_filter=server_capture_filter(
                    str(item["remote_address"]),
                    int(item["remote_port"]),  # type: ignore[arg-type]
                ),
            )
            for index, item in enumerate(items)
        ],
        sampled_at=datetime.now(UTC),
        truncated=False,
        explanation="测试发现结果",
    )


def _sniff_line(source: str, target: str, sport: int, dport: int, payload: bytes = b"") -> str:
    fields = [
        "1",
        source,
        "",
        target,
        "",
        str(sport),
        str(dport),
        str(len(payload)),
        ":".join(f"{byte:02x}" for byte in payload),
    ]
    return "\t".join(fields)


def _zlib_segment() -> bytes:
    frame = b"\x00" * 17 + zlib.compress(b'{"battle_id":1}')
    return frame


def test_combined_capture_filter_dedupes_and_truncates() -> None:
    pairs = [("198.51.100.10", 8001), ("198.51.100.10", 8001), ("198.51.100.11", 443)]
    combined, truncated = combined_capture_filter(pairs)
    assert not truncated
    assert combined.startswith("tcp and (")
    assert combined.count("dst host 198.51.100.10") == 1
    assert combined.count("dst host 198.51.100.11") == 1
    many = [(f"198.51.100.{index}", 8000 + index) for index in range(25)]
    combined, truncated = combined_capture_filter(many)
    assert truncated
    assert combined.count("dst host") == 20
    with pytest.raises(AppError):
        combined_capture_filter([])


def test_combined_capture_filter_rejects_overlong_filter() -> None:
    long_ipv6 = "2001:0db8:85a3:0000:0000:8a2e:0370:7334"
    pairs = [(long_ipv6, 8000 + index) for index in range(20)]
    with pytest.raises(AppError):
        combined_capture_filter(pairs)


def test_probe_recommends_unique_protocol_match(monkeypatch: pytest.MonkeyPatch) -> None:
    game = ("198.51.100.10", 8001)
    other = ("198.51.100.11", 443)
    monkeypatch.setattr(
        probe,
        "find_mumu_connections",
        lambda: _discovery(
            [  # type: ignore[arg-type]
                {"remote_address": game[0], "remote_port": game[1]},
                {"remote_address": other[0], "remote_port": other[1]},
            ]
        ),
    )

    def sniff(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        output = "\n".join(
            [
                _sniff_line("192.0.2.1", game[0], 50000, game[1], _zlib_segment()),
                _sniff_line(other[0], "192.0.2.1", other[1], 50001),
            ]
        )
        assert "-a" in command
        assert "duration:10" in command
        return subprocess.CompletedProcess(command, 0, output)

    monkeypatch.setattr(probe.subprocess, "run", sniff)
    result = probe_mumu_connections("test", 10, executable="tshark-probe")
    assert result.outcome == "recommended"
    assert result.recommended_capture_filter == server_capture_filter(*game)
    assert [item.confidence for item in result.candidates] == ["high", "low"]
    winner = result.candidates[0]
    assert winner.packet_count == 1
    assert winner.payload_bytes == len(_zlib_segment())
    assert winner.zlib_strong_hits == 1


def test_probe_recognizes_zlib_stream_not_aligned_at_offset_17(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """多帧合并或中途开始捕获时 zlib 体不在偏移 17，仍应识别为强特征。"""
    endpoint = ("198.51.100.10", 8001)
    monkeypatch.setattr(
        probe,
        "find_mumu_connections",
        lambda: _discovery(
            [  # type: ignore[arg-type]
                {"remote_address": endpoint[0], "remote_port": endpoint[1]},
            ]
        ),
    )
    unaligned = b"\x00" * 20 + zlib.compress(b'{"battle_id":2}')
    coalesced = _zlib_segment() + _zlib_segment() + unaligned
    monkeypatch.setattr(
        probe.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(
            command,
            0,
            _sniff_line("192.0.2.1", endpoint[0], 50000, endpoint[1], coalesced),
        ),
    )
    result = probe_mumu_connections("test", 10, executable="tshark-probe")
    assert result.outcome == "recommended"
    assert result.candidates[0].confidence == "high"
    assert result.candidates[0].zlib_strong_hits == 3


def test_probe_requires_json_output_for_strong_hit(monkeypatch: pytest.MonkeyPatch) -> None:
    """能解压但不是 JSON 的 zlib 流只是噪声，不升级为强特征。"""
    endpoint = ("198.51.100.10", 8001)
    monkeypatch.setattr(
        probe,
        "find_mumu_connections",
        lambda: _discovery(
            [  # type: ignore[arg-type]
                {"remote_address": endpoint[0], "remote_port": endpoint[1]},
            ]
        ),
    )
    plain_text = b"\x00" * 17 + zlib.compress(b"plain text, not json at all")
    monkeypatch.setattr(
        probe.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(
            command,
            0,
            _sniff_line("192.0.2.1", endpoint[0], 50000, endpoint[1], plain_text),
        ),
    )
    result = probe_mumu_connections("test", 10, executable="tshark-probe")
    assert result.candidates[0].confidence == "medium"
    assert result.candidates[0].zlib_strong_hits == 0
    assert result.outcome == "traffic_only"


def test_probe_dominance_ignores_platform_noise_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    """平台进程连接的更大流量不该否决 VM 设备进程承载的游戏连接。"""
    game = ("198.51.100.10", 8001)
    launcher = ("198.51.100.11", 443)
    monkeypatch.setattr(
        probe,
        "find_mumu_connections",
        lambda: _discovery(
            [  # type: ignore[arg-type]
                {"remote_address": game[0], "remote_port": game[1]},
                {
                    "remote_address": launcher[0],
                    "remote_port": launcher[1],
                    "process_name": "MuMuNxMain.exe",
                },
            ]
        ),
    )
    game_payload = b"\x78\x9c" + b"\x00" * 598  # 600 字节，仅 magic 命中
    launcher_payload = b"\x16\x03" + b"\x00" * 4998  # 5000 字节平台 TLS 噪声
    output = "\n".join(
        [_sniff_line("192.0.2.1", game[0], 50000, game[1], game_payload) for _ in range(3)]
        + [_sniff_line(launcher[0], "192.0.2.2", 443, 50001, launcher_payload) for _ in range(4)]
    )
    monkeypatch.setattr(
        probe.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 0, output),
    )
    result = probe_mumu_connections("test", 10, executable="tshark-probe")
    assert result.outcome == "traffic_only"
    assert result.recommended_capture_filter == server_capture_filter(*game)


def test_probe_is_ambiguous_when_two_candidates_match(monkeypatch: pytest.MonkeyPatch) -> None:
    first = ("198.51.100.10", 8001)
    second = ("198.51.100.11", 8001)
    monkeypatch.setattr(
        probe,
        "find_mumu_connections",
        lambda: _discovery(
            [  # type: ignore[arg-type]
                {"remote_address": first[0], "remote_port": first[1]},
                {"remote_address": second[0], "remote_port": second[1]},
            ]
        ),
    )
    monkeypatch.setattr(
        probe.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(
            command,
            0,
            "\n".join(
                [
                    _sniff_line("192.0.2.1", first[0], 50000, first[1], _zlib_segment()),
                    _sniff_line("192.0.2.2", second[0], 50001, second[1], _zlib_segment()),
                ]
            ),
        ),
    )
    result = probe_mumu_connections("test", 10, executable="tshark-probe")
    assert result.outcome == "ambiguous"
    assert result.recommended_capture_filter is None


def test_probe_reports_no_traffic_when_sniff_is_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    endpoint = ("198.51.100.10", 8001)
    monkeypatch.setattr(
        probe,
        "find_mumu_connections",
        lambda: _discovery(
            [  # type: ignore[arg-type]
                {"remote_address": endpoint[0], "remote_port": endpoint[1]},
            ]
        ),
    )
    monkeypatch.setattr(
        probe.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 0, ""),
    )
    result = probe_mumu_connections("test", 10, executable="tshark-probe")
    assert result.outcome == "no_traffic"
    assert result.recommended_capture_filter is None


def test_probe_falls_back_to_sole_traffic_candidate(monkeypatch: pytest.MonkeyPatch) -> None:
    endpoint = ("198.51.100.10", 8001)
    monkeypatch.setattr(
        probe,
        "find_mumu_connections",
        lambda: _discovery(
            [  # type: ignore[arg-type]
                {"remote_address": endpoint[0], "remote_port": endpoint[1]},
            ]
        ),
    )
    monkeypatch.setattr(
        probe.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(
            command, 0, _sniff_line("192.0.2.1", endpoint[0], 50000, endpoint[1])
        ),
    )
    result = probe_mumu_connections("test", 10, executable="tshark-probe")
    assert result.outcome == "traffic_only"
    assert result.recommended_capture_filter == server_capture_filter(*endpoint)


def test_probe_falls_back_to_dominant_traffic_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """游戏连接流量占主导时，后台连接的零星流量不应让识别整体失败。"""
    game = ("198.51.100.10", 8001)
    noise = ("198.51.100.11", 443)
    monkeypatch.setattr(
        probe,
        "find_mumu_connections",
        lambda: _discovery(
            [  # type: ignore[arg-type]
                {"remote_address": game[0], "remote_port": game[1]},
                {"remote_address": noise[0], "remote_port": noise[1]},
            ]
        ),
    )
    game_payload = b"\x78\x9c" + b"\x00" * 2342  # 仅 magic 命中，无强特征
    noise_payload = b"\x16\x03" + b"\x00" * 176
    output = "\n".join(
        [_sniff_line("192.0.2.1", game[0], 50000, game[1], game_payload) for _ in range(10)]
        + [_sniff_line(noise[0], "192.0.2.2", 443, 50001, noise_payload) for _ in range(4)]
    )
    monkeypatch.setattr(
        probe.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 0, output),
    )
    result = probe_mumu_connections("test", 10, executable="tshark-probe")
    assert result.outcome == "traffic_only"
    assert result.recommended_capture_filter == server_capture_filter(*game)


def test_probe_ignores_platform_process_traffic(monkeypatch: pytest.MonkeyPatch) -> None:
    """只有启动器等平台进程的连接有流量时，不按流量推荐，避免误选 MuMu 平台 TLS。"""
    game = ("198.51.100.10", 8001)
    launcher = ("198.51.100.11", 443)
    monkeypatch.setattr(
        probe,
        "find_mumu_connections",
        lambda: _discovery(
            [  # type: ignore[arg-type]
                {"remote_address": game[0], "remote_port": game[1]},
                {
                    "remote_address": launcher[0],
                    "remote_port": launcher[1],
                    "process_name": "MuMuNxMain.exe",
                },
            ]
        ),
    )
    payload = b"\x16\x03" + b"\x00" * 2000
    output = "\n".join(
        [
            _sniff_line(launcher[0], "192.0.2.2", 443, 50001, payload),
            _sniff_line(launcher[0], "192.0.2.2", 443, 50001, payload),
        ]
    )
    monkeypatch.setattr(
        probe.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 0, output),
    )
    result = probe_mumu_connections("test", 10, executable="tshark-probe")
    assert result.outcome == "no_traffic"
    assert result.recommended_capture_filter is None


def test_probe_keeps_traffic_rules_for_unknown_process_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        probe,
        "find_mumu_connections",
        lambda: _discovery(
            [  # type: ignore[arg-type]
                {"remote_address": "198.51.100.10", "remote_port": 8001},
            ],
            process_name="MuMuFuture.exe",
        ),
    )
    monkeypatch.setattr(
        probe.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(
            command,
            0,
            _sniff_line("192.0.2.1", "198.51.100.10", 50000, 8001),
        ),
    )
    result = probe_mumu_connections("test", 10, executable="tshark-probe")
    assert result.outcome == "traffic_only"
    assert result.recommended_capture_filter == server_capture_filter("198.51.100.10", 8001)


def test_probe_gives_up_when_traffic_is_evenly_split(monkeypatch: pytest.MonkeyPatch) -> None:
    first = ("198.51.100.10", 8001)
    second = ("198.51.100.11", 443)
    monkeypatch.setattr(
        probe,
        "find_mumu_connections",
        lambda: _discovery(
            [  # type: ignore[arg-type]
                {"remote_address": first[0], "remote_port": first[1]},
                {"remote_address": second[0], "remote_port": second[1]},
            ]
        ),
    )
    payload = b"\x78\x9c" + b"\x00" * 600
    output = "\n".join(
        [
            _sniff_line("192.0.2.1", first[0], 50000, first[1], payload),
            _sniff_line(second[0], "192.0.2.2", 443, 50001, payload),
        ]
    )
    monkeypatch.setattr(
        probe.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 0, output),
    )
    result = probe_mumu_connections("test", 10, executable="tshark-probe")
    assert result.outcome == "no_traffic"
    assert result.recommended_capture_filter is None


def test_probe_parses_partial_output_after_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    endpoint = ("198.51.100.10", 8001)
    monkeypatch.setattr(
        probe,
        "find_mumu_connections",
        lambda: _discovery(
            [  # type: ignore[arg-type]
                {"remote_address": endpoint[0], "remote_port": endpoint[1]},
            ]
        ),
    )
    partial = _sniff_line("192.0.2.1", endpoint[0], 50000, endpoint[1], _zlib_segment())

    def timeout(command: list[str], **kwargs: object) -> None:
        raise subprocess.TimeoutExpired(command[0], 15, output=partial)

    monkeypatch.setattr(probe.subprocess, "run", timeout)
    result = probe_mumu_connections("test", 10, executable="tshark-probe")
    assert result.outcome == "recommended"
    assert result.candidates[0].zlib_strong_hits == 1


def test_probe_maps_spawn_failure_to_dependency_error(monkeypatch: pytest.MonkeyPatch) -> None:
    endpoint = ("198.51.100.10", 8001)
    monkeypatch.setattr(
        probe,
        "find_mumu_connections",
        lambda: _discovery(
            [  # type: ignore[arg-type]
                {"remote_address": endpoint[0], "remote_port": endpoint[1]},
            ]
        ),
    )

    def fail(command: list[str], **kwargs: object) -> None:
        raise OSError("missing executable")

    monkeypatch.setattr(probe.subprocess, "run", fail)
    with pytest.raises(AppError) as excinfo:
        probe_mumu_connections("test", 10, executable="tshark-probe")
    assert excinfo.value.status_code == 503
    assert excinfo.value.code == "capture_dependency_unavailable"


def test_probe_rejects_concurrent_invocations(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(probe, "find_mumu_connections", lambda: _discovery([]))
    with probe._PROBE_LOCK, pytest.raises(AppError) as excinfo:
        probe_mumu_connections("test", 10, executable="tshark-probe")
    assert excinfo.value.code == "probe_already_running"


async def test_mumu_probe_endpoint_validation(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    interfaces = {"items": [{"name": "\\Device\\NPF_Test", "display_name": "测试网卡"}]}
    from stzb.capture.service import Capture

    monkeypatch.setattr(Capture, "interfaces", lambda self: interfaces)
    missing = await client.post(
        "/api/capture/mumu-probe", json={"interface_name": "\\Device\\NPF_Other"}
    )
    assert missing.status_code == 400
    assert missing.json()["error"]["code"] == "invalid_request"
    short = await client.post(
        "/api/capture/mumu-probe", json={"interface_name": "\\Device\\NPF_Test", "duration": 4}
    )
    assert short.status_code == 400

    endpoint = ("198.51.100.10", 8001)
    monkeypatch.setattr(
        probe,
        "find_mumu_connections",
        lambda: _discovery(
            [  # type: ignore[arg-type]
                {"remote_address": endpoint[0], "remote_port": endpoint[1]},
            ]
        ),
    )
    monkeypatch.setattr(
        probe.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(
            command, 0, _sniff_line("192.0.2.1", endpoint[0], 50000, endpoint[1], _zlib_segment())
        ),
    )
    response = await client.post(
        "/api/capture/mumu-probe", json={"interface_name": "\\Device\\NPF_Test"}
    )
    assert response.status_code == 200
    data = response.json()
    assert data["outcome"] == "recommended"
    assert data["recommended_capture_filter"] == server_capture_filter(*endpoint)
    assert data["candidates"][0]["processes"][0]["process_name"] == "MuMuNxDevice.exe"
