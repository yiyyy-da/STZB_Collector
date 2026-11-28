"""截图输入受控，识别预览不依赖业务数据库。"""

from httpx import AsyncClient

from stzb.screenshot import MAX_IMAGE_BYTES


async def test_screenshot_preview_rejects_other_media_and_invalid_image(
    client: AsyncClient,
) -> None:
    media = await client.post("/api/screenshots/preview", content=b"not an image")
    assert media.status_code == 415
    invalid = await client.post(
        "/api/screenshots/preview", content=b"not an image", headers={"Content-Type": "image/png"}
    )
    assert invalid.status_code == 400
    assert invalid.json()["error"]["code"] == "invalid_image"


async def test_screenshot_preview_bounds_stream_without_content_length(client: AsyncClient) -> None:
    async def chunks():
        block = bytes(1024 * 1024)
        for _ in range(MAX_IMAGE_BYTES // len(block)):
            yield block
        yield b"!"

    response = await client.post(
        "/api/screenshots/preview", content=chunks(), headers={"Content-Type": "image/png"}
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "image_too_large"
