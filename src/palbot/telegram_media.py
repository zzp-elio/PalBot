"""Telegram 入站媒体的筛选、限长下载和入库。"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import unquote

import av
import httpx
from PIL import Image
from telegram import Bot, Message

from palbot.media import (
    AUDIO_MIME_EXT_MAP,
    IMAGE_MIME_EXT_MAP,
    SUPPORTED_AUDIO_EXTS,
    SUPPORTED_IMAGE_EXTS,
    MediaStore,
    _convert_heic_to_jpeg_if_possible,
)

MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024
_ALBUM_LIMIT = 10
_AUDIO_FORMATS = {
    ".wav": "wav", ".mp3": "mp3", ".m4a": "mov", ".aac": "aac", ".caf": "caf",
    ".ogg": "ogg", ".oga": "ogg", ".opus": "ogg", ".flac": "flac",
}
_AUDIO_MIME = {
    **AUDIO_MIME_EXT_MAP,
    "application/ogg": ".oga", "audio/x-caf": ".caf", "audio/x-aac": ".aac",
    "audio/x-flac": ".flac", "audio/mp4a-latm": ".m4a", "audio/vnd.wave": ".wav",
}
_IMAGE_FORMATS = frozenset(("JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF", "HEIF"))
_UNSUPPORTED = "目前只支持图片、单独发送的语音或音频。普通文档和视频暂不支持。"
_TOO_LARGE = "附件超过 Telegram 的 20 MB 下载上限。"


class MediaRejected(ValueError):
    """可直接展示给 owner 的短提示。"""


@dataclass(frozen=True)
class _Attachment:
    file_id: str
    size: int | None
    name: str
    kind: str


def _attachment(message: Message) -> _Attachment:
    if message.photo:
        photo = max(message.photo, key=lambda item: item.width * item.height)
        return _Attachment(photo.file_id, photo.file_size, "相片.jpg", "image")
    if message.animation or message.video or message.video_note:
        raise MediaRejected(_UNSUPPORTED)
    media = message.voice or message.audio or message.document
    if media is None:
        raise MediaRejected(_UNSUPPORTED)

    mime = (media.mime_type or "").split(";", 1)[0].strip().lower()
    name = (getattr(media, "file_name", None) or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(char for char in name if char.isprintable()).strip()
    # 旧附件组装会识别 macOS 临时截图路径，下载文件名不触发该分支。
    name = name.replace("TemporaryItems", "附件").replace("NSIRD_screencaptureui", "截图")
    ext = Path(name).suffix.lower()
    if ext in SUPPORTED_IMAGE_EXTS and message.document:
        kind = "image"
    elif ext in SUPPORTED_AUDIO_EXTS or (not ext and not message.document):
        kind = "audio"
    elif not ext and (mime in IMAGE_MIME_EXT_MAP or mime in _AUDIO_MIME):
        kind = "image" if mime in IMAGE_MIME_EXT_MAP else "audio"
    else:
        raise MediaRejected(_UNSUPPORTED)

    known = IMAGE_MIME_EXT_MAP if kind == "image" else _AUDIO_MIME
    if mime and mime not in known and mime != "application/octet-stream":
        raise MediaRejected(_UNSUPPORTED)
    if not ext:
        ext = known.get(mime, ".oga" if message.voice else ".mp3")
        name = (name or ("语音" if message.voice else "附件")) + ext
    return _Attachment(media.file_id, media.file_size, name, kind)


def media_descriptor(message: Message) -> dict:
    """保存下载所需的文件 ID 和类型，不保存远端下载链接。"""
    return asdict(_attachment(message))


async def _download(bot: Bot, client: httpx.AsyncClient, item: _Attachment, target: Path) -> None:
    file = await bot.get_file(item.file_id)
    if file.file_size is not None and file.file_size > MAX_DOWNLOAD_BYTES:
        raise MediaRejected(_TOO_LARGE)
    url = file.file_path
    prefix = f"{bot.base_file_url}/"
    if not url or not url.startswith(prefix) or any(
        part in ("", ".", "..") for part in unquote(url[len(prefix):]).split("/")
    ):
        raise MediaRejected("Telegram 没有返回可下载的附件。")
    async with client.stream("GET", url) as response:
        response.raise_for_status()
        if response.headers.get("content-encoding", "identity").lower() != "identity":
            raise MediaRejected("附件下载格式无效。")
        length = response.headers.get("content-length")
        if length and int(length) > MAX_DOWNLOAD_BYTES:
            raise MediaRejected(_TOO_LARGE)
        size = 0
        with target.open("xb") as output:
            async for chunk in response.aiter_raw(chunk_size=64 * 1024):
                size += len(chunk)
                if size > MAX_DOWNLOAD_BYTES:
                    raise MediaRejected(_TOO_LARGE)
                output.write(chunk)
        expected = file.file_size if file.file_size is not None else item.size
        if not size or (expected is not None and size != expected):
            raise MediaRejected("附件下载不完整。")


def _validate(path: Path, kind: str) -> Path:
    ext = path.suffix.lower()
    try:
        if kind == "image":
            if ext in (".heic", ".heif"):
                data, converted = _convert_heic_to_jpeg_if_possible(path.read_bytes(), ext)
                if converted != ext:
                    path = path.with_suffix(converted)
                    path.write_bytes(data)
            with Image.open(path) as image:
                if image.format not in _IMAGE_FORMATS:
                    raise ValueError("unsupported image format")
                image.verify()
        else:
            # 明确使用相应音频容器，避免把任意文件当成 PyAV 的输入协议。
            with av.open(str(path), format=_AUDIO_FORMATS[ext]) as audio:
                if any(not stream.disposition & av.stream.Disposition.attached_pic
                       for stream in audio.streams.video):
                    raise ValueError("video stream")
                if next(audio.decode(audio=0), None) is None:
                    raise ValueError("empty audio")
    except (av.FFmpegError, OSError, ValueError, IndexError, SyntaxError,
            Image.DecompressionBombError):
        raise MediaRejected("附件内容与图片或音频类型不符，或文件已损坏。") from None
    return path


async def receive_attachments(bot: Bot, messages: list[Message]) -> list[Path]:
    """先完整下载、验证整批，再返回可通过现有附件篮提交的入库路径。"""
    return await download_attachments(
        bot, [media_descriptor(message) for message in messages],
        album=bool(messages[0].media_group_id),
    )


async def download_attachments(bot: Bot, descriptors: list[dict], *, album: bool) -> list[Path]:
    """用保存的媒体描述恢复准备，远端下载地址只留在当前请求。"""
    items = [_Attachment(**descriptor) for descriptor in descriptors]
    if album and (
        len(items) > _ALBUM_LIMIT or any(item.kind != "image" for item in items)
    ):
        raise MediaRejected("相册仅支持最多 10 张图片。")
    if any(item.size is not None and item.size > MAX_DOWNLOAD_BYTES for item in items):
        raise MediaRejected(_TOO_LARGE)

    with TemporaryDirectory(prefix="palbot-telegram-") as staging:
        root = Path(staging)
        paths = []
        async with httpx.AsyncClient(
            timeout=10, headers={"Accept-Encoding": "identity"},
        ) as client, asyncio.timeout(60):
            for index, item in enumerate(items):
                folder = root / str(index)
                folder.mkdir()
                # 保留扩展名，文件名避免超过文件系统字节长度限制。
                ext = Path(item.name).suffix.lower()
                stem = Path(item.name).stem[:50]
                path = folder / f"{stem}{ext}"
                await _download(bot, client, item, path)
                paths.append(await asyncio.to_thread(_validate, path, item.kind))
        store = MediaStore(durable=True)
        return [Path((await asyncio.to_thread(store.save_file, path, durable=True))["file_path"])
                for path in paths]
