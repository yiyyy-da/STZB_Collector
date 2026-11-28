"""有界截图识别。图像通过标准输入交给本机 OCR，不创建截图文件。"""

import json
import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from threading import BoundedSemaphore
from typing import Final, Literal

from pydantic import BaseModel, ValidationError

from stzb.core.errors import AppError

MAX_IMAGE_BYTES = 8 * 1024 * 1024
OcrVersion = Literal["windows-ocr-zh-hans-1"]
OCR_VERSION: Final[OcrVersion] = "windows-ocr-zh-hans-1"
_SIGNATURES = {"image/png": b"\x89PNG\r\n\x1a\n", "image/jpeg": b"\xff\xd8\xff"}
_worker_slot = BoundedSemaphore(1)


class _OcrLines(BaseModel):
    lines: list[str]


class ScreenshotPreview(_OcrLines):
    image_sha256: str
    ocr_version: OcrVersion


def recognize(image: bytes, media_type: str) -> ScreenshotPreview:
    if not image or media_type not in _SIGNATURES or not image.startswith(_SIGNATURES[media_type]):
        raise AppError("invalid_image", "请选择有效的 PNG 或 JPEG 截图")
    if sys.platform != "win32":
        raise AppError("ocr_unavailable", "截图识别需要 Windows 中文 OCR", status_code=503)
    powershell = (
        Path(os.environ.get("SYSTEMROOT", r"C:\Windows"))
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    if not _worker_slot.acquire(blocking=False):
        raise AppError("ocr_busy", "有一张截图正在识别，请稍后重试", status_code=503)
    try:
        result = subprocess.run(
            [
                str(powershell),
                "-NoProfile",
                "-NonInteractive",
                "-File",
                str(Path(__file__).with_name("windows_ocr.ps1")),
            ],
            input=image,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise AppError("ocr_timeout", "截图识别超时，请先框选更小的区域", status_code=503) from None
    except OSError:
        raise AppError("ocr_unavailable", "无法启动 Windows 中文 OCR", status_code=503) from None
    finally:
        _worker_slot.release()
    if result.returncode == 2:
        raise AppError("invalid_image", "截图损坏或无法读取")
    if result.returncode == 3:
        raise AppError("ocr_unavailable", "Windows 尚未安装简体中文 OCR", status_code=503)
    if result.returncode == 4:
        raise AppError("image_too_large", "截图宽高须在 4096 像素内，请裁剪后重试", status_code=413)
    if result.returncode != 0:
        raise AppError("ocr_failed", "Windows 截图识别失败", status_code=503)
    try:
        output = _OcrLines.model_validate(json.loads(result.stdout))
    except (ValueError, ValidationError):
        raise AppError("ocr_failed", "Windows 截图识别未返回有效结果", status_code=503) from None
    return ScreenshotPreview(
        lines=[line.strip()[:512] for line in output.lines[:160] if line.strip()],
        image_sha256=sha256(image).hexdigest(),
        ocr_version=OCR_VERSION,
    )
