"""TShark 生命周期、TCP 字段适配和协议消息入库。"""

import logging
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from functools import partial
from threading import RLock, Thread

from sqlalchemy import select

from stzb.api.inputs import CaptureStart
from stzb.capture.tshark import FIELDS, TsharkAdapter
from stzb.core.config import Settings
from stzb.core.errors import AppError
from stzb.core.events import EventBus
from stzb.core.files import managed_path
from stzb.domain.catalog import Data, now, require
from stzb.domain.ingestion import BattleIngestor, IngestMessage
from stzb.parser import PARSER_VERSION
from stzb.protocol import FrameDecoder
from stzb.protocol.pipeline import MessagePipeline, ProtocolMessage
from stzb.storage import tables as t
from stzb.storage.database import Database

logger = logging.getLogger(__name__)


class Capture:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        events: EventBus,
        ingestor: BattleIngestor | None = None,
    ) -> None:
        self.db, self.settings, self.events = db, settings, events
        self._ingestor = ingestor
        self._lock = RLock()
        self._process: subprocess.Popen[str] | None = None
        self._thread: Thread | None = None
        self._stopping = False
        self._state: Data = self._empty()
        self._pipeline = self._create_pipeline()
        self._adapter = TsharkAdapter()
        self._raw_retention_minutes = 0

    def _create_pipeline(self) -> MessagePipeline:
        return MessagePipeline(
            decoder_factory=partial(
                FrameDecoder,
                compressed_offsets=(self.settings.protocol_compressed_offset,),
                length_includes_prefix=self.settings.protocol_length_includes_prefix,
            )
        )

    @staticmethod
    def _empty() -> Data:
        return dict(
            status="stopped",
            session_id=None,
            season_id=None,
            source_type=None,
            interface_name=None,
            started_at=None,
            last_packet_at=None,
            last_message_at=None,
            packet_count=0,
            dropped_packet_count=None,
            gap_count=0,
            last_error=None,
            pipeline_status="packet_count_only",
            parser_version=None,
            parsed_message_count=0,
            partial_message_count=0,
            error_message_count=0,
            unknown_message_count=0,
            last_pipeline_error=None,
            capture_filter=None,
            display_filter=None,
        )

    def snapshot(self) -> Data:
        with self._lock:
            return dict(self._state)

    def executable(self) -> str:
        path = self.settings.tshark_path or shutil.which("tshark")
        if not path:
            raise AppError("capture_dependency_unavailable", "未找到 TShark", status_code=503)
        return path

    def interfaces(self) -> Data:
        try:
            result = subprocess.run(
                [self.executable(), "-D"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired):
            raise AppError(
                "capture_dependency_unavailable",
                "无法列举网卡，请检查 TShark 和 Npcap",
                status_code=503,
            ) from None
        if result.returncode:
            raise AppError(
                "capture_dependency_unavailable",
                "无法列举网卡，请检查 Npcap 和权限",
                status_code=503,
            )
        items = []
        for line in result.stdout.splitlines():
            match = re.match(r"^(\d+)\.\s+(\S+)(?:\s+\((.*)\))?$", line)
            if match:
                items.append(
                    dict(
                        name=match[2],
                        display_name=match[3] or match[2],
                        address=None,
                        is_up=None,
                        capture_available=None,
                        error=None,
                    )
                )
        return {"items": items, "explanation": "网卡列表不等于抓包权限已验证；实际启动后确认"}

    def start(self, data: CaptureStart) -> Data:
        with self._lock:
            if self._state["status"] in {"starting", "running"} or (
                self._thread is not None and self._thread.is_alive()
            ):
                raise AppError("capture_already_running", "已有运行中的采集会话", status_code=409)
            args = [self.executable(), "-l", "-n"]
            if data.source_type == "offline":
                path = managed_path(self.settings.data_dir, data.input_ref or "")
                if path.suffix.lower() not in {".pcap", ".pcapng"} or not path.is_file():
                    raise AppError("invalid_request", "离线文件不存在或不是 pcap/pcapng")
                args += ["-r", str(path)]
            else:
                if data.interface_name not in {item["name"] for item in self.interfaces()["items"]}:
                    raise AppError("invalid_request", "网卡不在可用列表中")
                args += ["-i", data.interface_name or ""]
                if capture_filter := data.connection_filter.get("capture_filter", "").strip():
                    args += ["-f", capture_filter]
            if display_filter := data.connection_filter.get("display_filter"):
                if len(display_filter) > 2048:
                    raise AppError("invalid_request", "连接筛选条件过长")
                args += ["-Y", display_filter]
            args += [
                "-T",
                "fields",
                "-E",
                "separator=\t",
                "-E",
                "occurrence=f",
                "-E",
                "quote=n",
                "-e",
                "frame.number",
                "-e",
                "frame.time_epoch",
                "-e",
                "tcp.stream",
                "-e",
                "ip.src",
                "-e",
                "ip.dst",
                "-e",
                "tcp.srcport",
                "-e",
                "tcp.dstport",
                "-e",
                "tcp.seq_raw",
                "-e",
                "tcp.flags.fin",
                "-e",
                "tcp.flags.reset",
                "-e",
                "tcp.payload",
                "-e",
                "tcp.flags.syn",
                "-e",
                "tcp.flags.ack",
                "-e",
                "ipv6.src",
                "-e",
                "ipv6.dst",
                "-e",
                "tcp.len",
            ]
            with self.db.transaction(serialized=True) as session:
                season = require(session, t.season, data.season_id)
                if season["status"] != "active" or not season["is_current"]:
                    raise AppError(
                        "season_state_conflict",
                        "仅当前选中的进行中赛季允许采集，请先在赛季管理中切换",
                        status_code=409,
                    )
                if session.scalar(
                    select(t.capture_session.c.id)
                    .where(t.capture_session.c.status.in_(["starting", "running"]))
                    .limit(1)
                ):
                    raise AppError(
                        "capture_already_running", "已有运行中的采集会话", status_code=409
                    )
                created = now()
                result = session.connection().execute(
                    t.capture_session.insert().values(
                        season_id=int(data.season_id),
                        source_type=data.source_type,
                        interface_name=data.interface_name,
                        input_ref=data.input_ref,
                        status="starting",
                        started_at=created,
                        created_at=created,
                    )
                )
                assert result.inserted_primary_key is not None
                identifier = str(result.inserted_primary_key[0])
            try:
                process = subprocess.Popen(
                    args,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except OSError:
                with self.db.transaction(serialized=True) as session:
                    session.execute(
                        t.capture_session.update()
                        .where(t.capture_session.c.id == int(identifier))
                        .values(status="error", ended_at=now(), error_code="tshark_start_failed")
                    )
                raise AppError(
                    "capture_dependency_unavailable", "无法启动 TShark", status_code=503
                ) from None
            self._process = process
            self._stopping = False
            self._state = self._empty()
            self._pipeline = self._create_pipeline()
            self._adapter = TsharkAdapter()
            self._raw_retention_minutes = data.raw_retention_minutes
            self._state.update(
                status="starting",
                session_id=identifier,
                season_id=data.season_id,
                source_type=data.source_type,
                interface_name=data.interface_name,
                started_at=created.replace(tzinfo=UTC),
                capture_filter=data.connection_filter.get("capture_filter", "").strip() or None,
                display_filter=data.connection_filter.get("display_filter", "").strip() or None,
            )
            self._thread = Thread(
                target=self._read,
                args=(process, identifier, data.season_id),
                daemon=True,
                name="tshark-reader",
            )
            self._thread.start()
        self.events.publish("capture.status", identifier, data.season_id)
        return {
            "session_id": identifier,
            "status": "starting",
            "started_at": created.replace(tzinfo=UTC),
        }

    def _read(self, process: subprocess.Popen[str], identifier: str, season_id: str) -> None:
        failure = False
        try:
            assert process.stdout is not None
            with self._lock:
                if not self._stopping:
                    self._state["status"] = "running"
            with self.db.transaction(serialized=True) as session:
                session.execute(
                    t.capture_session.update()
                    .where(t.capture_session.c.id == int(identifier))
                    .values(status="running")
                )
            self.events.publish("capture.status", identifier, season_id)
            for line in process.stdout:
                fields = line.rstrip("\r\n").split("\t")
                if len(fields) < 2:
                    continue
                try:
                    captured_at = datetime.fromtimestamp(float(fields[1]), UTC)
                except (ValueError, OverflowError, OSError):
                    continue
                with self._lock:
                    self._state["status"] = "running"
                    self._state["packet_count"] += 1
                    self._state["last_packet_at"] = captured_at
                if len(fields) == len(FIELDS):
                    self._ingest_tshark_fields(fields, captured_at)
            failure = process.wait() != 0
        except Exception as exc:
            failure = True
            logger.error("capture_read_failed exception_type=%s", type(exc).__name__)
        finally:
            self._pipeline.finish()
            self._record_pipeline_issues()
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            if process.stdout is not None:
                process.stdout.close()
            with self._lock:
                state = "error" if failure and not self._stopping else "stopped"
                self._state.update(
                    status=state, last_error="tshark_exited" if state == "error" else None
                )
                snapshot = dict(self._state)
            try:
                with self.db.transaction(serialized=True) as session:
                    session.execute(
                        t.capture_session.update()
                        .where(t.capture_session.c.id == int(identifier))
                        .values(
                            status=state,
                            ended_at=now(),
                            packet_count=snapshot["packet_count"],
                            last_packet_at=snapshot["last_packet_at"].replace(tzinfo=None)
                            if snapshot["last_packet_at"]
                            else None,
                            error_code=snapshot["last_error"],
                            gap_count=snapshot["gap_count"],
                        )
                    )
            except Exception as exc:
                logger.error("capture_state_persist_failed exception_type=%s", type(exc).__name__)
            self.events.publish("capture.status", identifier, season_id)

    def _record_pipeline_issues(self) -> None:
        issues = self._pipeline.take_issues()
        with self._lock:
            self._state["gap_count"] = self._pipeline.gap_count
            self._state["error_message_count"] += len(issues)
            if issues:
                self._state["last_pipeline_error"] = issues[-1].code

    def _ingest_tshark_fields(self, fields: list[str], captured_at: datetime) -> None:
        packet = self._adapter.parse(fields, captured_at)
        if packet.error_code:
            with self._lock:
                self._state["error_message_count"] += 1
                self._state["last_pipeline_error"] = packet.error_code
        if packet.segment is None:
            return
        messages = self._pipeline.feed(packet.segment, frame_no=packet.frame_no)
        self._record_pipeline_issues()
        for message in messages:
            self._handle_protocol_message(message)

    def _handle_protocol_message(self, message: ProtocolMessage) -> None:
        with self._lock:
            session_id = self._state["session_id"]
            season_id = self._state["season_id"]
            if message.frame.decode_status == "decoded":
                self._state["parser_version"] = PARSER_VERSION
            self._state["pipeline_status"] = "protocol_decoding"
        if self._ingestor is None or session_id is None or season_id is None:
            return
        try:
            outcome = self._ingestor.ingest(
                IngestMessage(
                    season_id=int(season_id),
                    capture_session_id=int(session_id),
                    direction=(
                        "server_to_client"
                        if message.direction == "server_to_client"
                        else "client_to_server"
                    ),
                    connection_key=message.connection_key,
                    captured_at=message.captured_at or datetime.now(UTC),
                    frame=message.frame,
                    frame_no=message.frame_no,
                    raw_payload=(
                        message.frame.frame_payload if self._raw_retention_minutes else None
                    ),
                    raw_retention_until=(
                        datetime.now(UTC) + timedelta(minutes=self._raw_retention_minutes)
                        if self._raw_retention_minutes
                        else None
                    ),
                )
            )
        except Exception as exc:
            logger.error("protocol_message_ingest_failed exception_type=%s", type(exc).__name__)
            with self._lock:
                self._state["error_message_count"] += 1
                self._state["last_pipeline_error"] = (
                    exc.code if isinstance(exc, AppError) else "message_ingest_failed"
                )
            return
        with self._lock:
            if outcome.source_parse_status == "parsed":
                self._state["parsed_message_count"] += 1
                self._state["last_message_at"] = message.captured_at
            elif outcome.source_parse_status == "partial":
                self._state["partial_message_count"] += 1
                self._state["last_message_at"] = message.captured_at
            elif outcome.source_parse_status == "error":
                self._state["error_message_count"] += 1
                self._state["last_pipeline_error"] = message.frame.error_code
            elif message.frame.decode_status == "unknown":
                self._state["unknown_message_count"] += 1

    def stop(self, identifier: str) -> Data:
        with self._lock:
            if self._state["session_id"] != identifier or self._state["status"] not in {
                "starting",
                "running",
            }:
                raise AppError("capture_not_running", "当前没有对应的运行会话", status_code=409)
            self._stopping = True
            process, thread = self._process, self._thread
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        if thread is not None:
            thread.join(timeout=10)
            if thread.is_alive():
                raise AppError("capture_stop_failed", "采集仍在停止，稍后重试", status_code=503)
        return {"session_id": identifier, "status": "stopped", "ended_at": datetime.now(UTC)}

    def stop_for_season(self, identifier: str) -> None:
        state = self.snapshot()
        if state["season_id"] == identifier and state["status"] in {"starting", "running"}:
            self.stop(state["session_id"])

    def shutdown(self) -> None:
        state = self.snapshot()
        if state["status"] in {"starting", "running"}:
            self.stop(state["session_id"])
        elif self._thread is not None:
            self._thread.join(timeout=10)
