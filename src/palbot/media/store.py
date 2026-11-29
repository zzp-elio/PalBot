"""媒体资产管理器（MediaStore）：统一管理图片与音频资产的落盘、去重、元数据提取与安全压缩。"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import mimetypes
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from PIL import Image

from palbot.context.session import sync_directory

logger = logging.getLogger(__name__)

DEFAULT_MEDIA_DIR = Path.home() / ".palbot" / "media"
INLINE_IMAGE_BYTE_BUDGET = 1_000_000  # 1MB 软上限（参考 nanobot 与 letta-code）
MAX_IMAGE_DIMENSION = 1500  # 最大长边限制

SUPPORTED_IMAGE_EXTS = (
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tiff", ".tif", ".heic", ".heif"
)
SUPPORTED_AUDIO_EXTS = (
    ".wav", ".mp3", ".m4a", ".aac", ".caf", ".ogg", ".oga", ".opus", ".flac"
)
SUPPORTED_MEDIA_EXTS = SUPPORTED_IMAGE_EXTS + SUPPORTED_AUDIO_EXTS

IMAGE_MIME_EXT_MAP = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/bmp": ".bmp",
    "image/tiff": ".tiff",
    "image/heic": ".heic",
    "image/heif": ".heif",
}

AUDIO_MIME_EXT_MAP = {
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/aac": ".aac",
    "audio/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/flac": ".flac",
}


def detect_mime_type(data: bytes, filename: str | None = None) -> str:
    """结合魔数（Magic Bytes）和文件名后缀探测 MIME 类型。"""
    if len(data) >= 8:
        # PNG: 89 50 4E 47 0D 0A 1A 0A
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        # JPEG: FF D8 FF
        if data.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        # GIF: GIF87a or GIF89a
        if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
            return "image/gif"
        # WEBP: RIFF....WEBP
        if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
            return "image/webp"
        # BMP: BM
        if data.startswith(b"BM"):
            return "image/bmp"
        # TIFF: II*\0 or MM\0*
        if data.startswith(b"II*\x00") or data.startswith(b"MM\x00*"):
            return "image/tiff"
        # WAV: RIFF....WAVE
        if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
            return "audio/wav"
        # MP3: ID3 or sync word \xff\xfb / \xff\xf3 / \xff\xf2
        is_mp3_sync = len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0
        if data.startswith(b"ID3") or is_mp3_sync:
            return "audio/mpeg"

    if filename:
        ext = Path(filename).suffix.lower()
        if ext == ".m4a":
            return "audio/mp4"
        if ext in (".ogg", ".oga"):
            return "audio/ogg"
        if ext == ".opus":
            return "audio/opus"
        guessed, _ = mimetypes.guess_type(filename)
        if guessed:
            if guessed == "image/jpg":
                return "image/jpeg"
            return guessed
        if ext in (".jpg", ".jpeg"):
            return "image/jpeg"
        if ext == ".heic":
            return "image/heic"
        if ext == ".heif":
            return "image/heif"

    return "application/octet-stream"


def _convert_heic_to_jpeg_if_possible(data: bytes, ext: str) -> tuple[bytes, str]:
    """尝试将 Apple HEIC/HEIF 图片转换为 JPEG。优先跨平台库，次选系统 CLI。"""
    if ext.lower() not in (".heic", ".heif"):
        return data, ext

    # 尝试使用 macOS 原生 sips 工具加速转换
    sips_bin = shutil.which("sips")
    if sips_bin:
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as in_f:
            in_f.write(data)
            in_path = in_f.name
        out_path = in_path + ".jpg"
        try:
            res = subprocess.run(
                [sips_bin, "-s", "format", "jpeg", in_path, "--out", out_path],
                capture_output=True,
                check=False,
            )
            if res.returncode == 0 and os.path.exists(out_path):
                out_bytes = Path(out_path).read_bytes()
                return out_bytes, ".jpg"
        finally:
            if os.path.exists(in_path):
                os.remove(in_path)
            if os.path.exists(out_path):
                os.remove(out_path)

    return data, ext


class MediaStore:
    """媒体资产管理器。统一负责文件的 SHA-256 去重持久化、元数据提取与尺寸压缩。"""

    def __init__(self, base_dir: Path | str | None = None, *, durable: bool = False) -> None:
        self.base_dir = Path(base_dir) if base_dir else DEFAULT_MEDIA_DIR
        self.blobs_dir = self.base_dir / "blobs"
        self.meta_dir = self.base_dir / "meta"
        # 普通入箱和请求投影都可持有存储对象，媒体写入前无需创建目录。
        if durable:
            self._prepare_directories(durable=True)

    def _prepare_directories(self, *, durable: bool) -> None:
        if durable and any(path.is_symlink() for path in (
            self.base_dir, self.blobs_dir, self.meta_dir,
        )):
            raise OSError("媒体目录已被重定向")
        self.blobs_dir.mkdir(parents=True, exist_ok=True)
        self.meta_dir.mkdir(parents=True, exist_ok=True)

    def save_file(
        self,
        path_or_bytes: Path | str | bytes,
        filename: str | None = None,
        mime_type: str | None = None,
        *, durable: bool = False,
    ) -> dict[str, Any]:
        """保存媒体文件到资产库，自动计算 SHA-256 并去重，返回轻量 MediaRef 字典。"""
        if isinstance(path_or_bytes, (str, Path)):
            p = Path(path_or_bytes).expanduser().resolve()
            if not p.is_file():
                raise FileNotFoundError(f"媒体文件不存在: {p}")
            data = p.read_bytes()
            orig_filename = filename or p.name
        else:
            data = path_or_bytes
            orig_filename = filename or "attachment"

        ext = Path(orig_filename).suffix.lower()
        if not ext:
            ext = ".bin"

        # 尝试 Apple HEIC/HEIF 转换为 JPEG
        data, ext = _convert_heic_to_jpeg_if_possible(data, ext)

        digest = hashlib.sha256(data).hexdigest()
        detected_mime = mime_type or detect_mime_type(data, orig_filename)

        is_image = detected_mime.startswith("image/")
        is_audio = detected_mime.startswith("audio/")

        width: int | None = None
        height: int | None = None

        if is_image:
            try:
                with Image.open(io.BytesIO(data)) as img:
                    width, height = img.size
                    if detected_mime == "image/jpeg" and ext not in (".jpg", ".jpeg"):
                        ext = ".jpg"
            except Exception:
                logger.debug("event=media.dimensions_failed", exc_info=True)

        if is_audio and ext in (".wav", ".mp3"):
            if ext == ".wav":
                detected_mime = "audio/wav"
            elif ext == ".mp3":
                detected_mime = "audio/mpeg"

        self._prepare_directories(durable=durable)
        blob_path = self.blobs_dir / f"{digest}{ext}"
        if durable:
            self._publish(blob_path, data)
        elif not blob_path.exists():
            blob_path.write_bytes(data)

        media_ref: dict[str, Any] = {
            "media_id": f"sha256:{digest}",
            "file_path": str(blob_path),
            "file_name": orig_filename,
            "mime_type": detected_mime,
            "size_bytes": len(data),
            "width": width,
            "height": height,
            "kind": "image" if is_image else ("audio" if is_audio else "file"),
        }

        meta_path = self.meta_dir / f"{digest}.json"
        if durable:
            self._publish(meta_path, json.dumps(media_ref, ensure_ascii=False).encode())
            sync_directory(self.base_dir)
            sync_directory(self.base_dir.parent)
        elif not meta_path.exists():
            meta_str = json.dumps(media_ref, ensure_ascii=False, indent=2)
            meta_path.write_text(meta_str, encoding="utf-8")

        return media_ref

    def _publish(self, target: Path, data: bytes) -> None:
        if any(path.is_symlink() for path in (self.base_dir, target.parent, target)):
            raise OSError("媒体路径已被重定向")
        with NamedTemporaryFile(dir=target.parent, delete=False) as output:
            staging = Path(output.name)
            try:
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
                os.replace(staging, target)
                sync_directory(target.parent)
            finally:
                staging.unlink(missing_ok=True)

    def get_file(self, media_id: str) -> Path | None:
        """根据 media_id (sha256:...) 查询本地对应的文件路径。"""
        digest = media_id.removeprefix("sha256:")
        matches = list(self.blobs_dir.glob(f"{digest}.*"))
        if matches:
            return matches[0]
        return None

    def read_bytes(self, media_id: str) -> bytes | None:
        """根据 media_id 读取文件原始字节。"""
        path = self.get_file(media_id)
        if path and path.is_file():
            return path.read_bytes()
        return None

    @staticmethod
    def compress_image_if_needed(
        data: bytes,
        max_dim: int = MAX_IMAGE_DIMENSION,
        quality: int = 85,
        budget_bytes: int = INLINE_IMAGE_BYTE_BUDGET,
    ) -> tuple[bytes, str]:
        """若图像超过尺寸或体积预算，通过 Pillow 做等比下采样并压缩为高质量 JPEG。"""
        try:
            with Image.open(io.BytesIO(data)) as img:
                w, h = img.size
                needs_scale = w > max_dim or h > max_dim
                needs_compress = len(data) > budget_bytes or img.format in ("BMP", "TIFF")

                if not (needs_scale or needs_compress):
                    orig_format = (img.format or "PNG").lower()
                    mime = (
                        "image/jpeg"
                        if orig_format in ("jpeg", "jpg")
                        else f"image/{orig_format}"
                    )
                    return data, mime

                # 处理透明通道及色彩空间，转为标准 RGB
                if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
                    bg = Image.new("RGB", img.size, (255, 255, 255))
                    alpha_src = img.convert("RGBA")
                    bg.paste(alpha_src, mask=alpha_src.split()[3])
                    proc_img = bg
                elif img.mode != "RGB":
                    proc_img = img.convert("RGB")
                else:
                    proc_img = img.copy()

                if needs_scale:
                    proc_img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

                out = io.BytesIO()
                proc_img.save(out, format="JPEG", quality=quality, optimize=True)
                compressed = out.getvalue()
                return compressed, "image/jpeg"
        except Exception:
            logger.debug("event=media.compress_failed", exc_info=True)
            return data, "image/jpeg"


def create_multimodal_message(
    text: str,
    attachments: list[Path | str] | None = None,
    media_store: MediaStore | None = None,
) -> dict[str, Any]:
    """组装多模态用户消息（双篮子架构）：附件归附件，文本归文本。

    1. 强类型双篮子模式（优先）：显式传入 attachments 与 text，零正则、零切词。
    2. 显式命令快捷模式：/image <filepath> [prompt], /audio, /paste
    3. 纯文本模式：无 attachments 且非显式命令，纯文本原样返回。
    """
    store = media_store or MediaStore()

    # 1. 强类型双篮子模式：调用方（如 TUI/Agent）显式传入了 attachments 附件列表
    if attachments:
        prompt_text = text.strip()
        media_blocks: list[dict[str, Any]] = []
        img_idx = 0
        aud_idx = 0

        for att in attachments:
            cand_str = str(att)
            p = Path(att).expanduser()
            if not p.is_file() and isinstance(att, str) and r"\ " in att:
                p_cand = Path(att.replace(r"\ ", " ")).expanduser()
                if p_cand.is_file():
                    p = p_cand
            if "NSIRD_screencaptureui" in cand_str or "TemporaryItems" in cand_str:
                desktop_candidate = Path.home() / "Desktop" / p.name
                if desktop_candidate.is_file():
                    p = desktop_candidate
                else:
                    msg = (
                        "检测到你拖拽的是 macOS 正在悬浮预览的临时截屏（受系统沙箱保护无法读取）。"
                        "请等待右下角缩略图收起到桌面后从桌面拖拽，"
                        "或使用 Cmd+Ctrl+Shift+4 截屏后输入 /paste 粘贴！"
                    )
                    raise ValueError(msg)
            if not p.is_file():
                raise ValueError(f"指定的附件文件不存在: {att}")

            ref = store.save_file(p)
            kind = ref.get("kind")
            if kind == "image":
                img_idx += 1
                media_blocks.append({
                    "type": "input_image",
                    "media_id": ref["media_id"],
                    "file_name": ref["file_name"],
                    "file_path": str(p.resolve() if p.exists() else p),
                    "mime_type": ref["mime_type"],
                    "size_bytes": ref["size_bytes"],
                    "width": ref.get("width"),
                    "height": ref.get("height"),
                    "detail": "auto",
                    "label": f"[Image #{img_idx}]",
                    "envelope": True,
                })
            elif kind == "audio":
                aud_idx += 1
                media_blocks.append({
                    "type": "input_audio",
                    "media_id": ref["media_id"],
                    "file_name": ref["file_name"],
                    "file_path": str(p.resolve() if p.exists() else p),
                    "mime_type": ref["mime_type"],
                    "size_bytes": ref["size_bytes"],
                    "label": f"[Audio #{aud_idx}]",
                    "envelope": True,
                })
            else:
                raise ValueError(
                    f"不支持的媒体附件格式: '{p.name}'。"
                    "仅支持图片格式（PNG, JPEG 等）与音频格式（WAV, MP3 等）。"
                )

        content: list[dict[str, Any]] = list(media_blocks)
        if prompt_text:
            content.append({"type": "input_text", "text": prompt_text})
        return {"role": "user", "content": content}

    stripped = text.strip()
    if not stripped:
        return {"role": "user", "content": text}

    # 2. 显式命令快捷模式：/image, /audio, /paste
    if stripped.startswith(("/image", "/audio", "/paste", "/clip", "/clipboard")):
        tokens: list[str] = []
        try:
            import shlex
            tokens = shlex.split(stripped)
        except Exception:
            logger.debug("event=media.parse_fallback", exc_info=True)
            tokens = stripped.split()

        if tokens:
            # 显式命令：/image <filepath> [prompt]
            if tokens[0] == "/image" and len(tokens) > 1:
                filepath = tokens[1].strip("'\"")
                prompt = " ".join(tokens[2:]).strip()
                p = Path(filepath).expanduser()
                ref = store.save_file(filepath)
                content = []
                content.append({
                    "type": "input_image",
                    "media_id": ref["media_id"],
                    "file_name": ref["file_name"],
                    "file_path": str(p.resolve() if p.exists() else filepath),
                    "mime_type": ref["mime_type"],
                    "size_bytes": ref["size_bytes"],
                    "width": ref.get("width"),
                    "height": ref.get("height"),
                    "detail": "auto",
                    "label": "[Image #1]",
                    "envelope": True,
                })
                if prompt:
                    content.append({"type": "input_text", "text": prompt})
                return {"role": "user", "content": content}

            # 显式命令：/audio <filepath> [prompt]
            if tokens[0] == "/audio" and len(tokens) > 1:
                filepath = tokens[1].strip("'\"")
                prompt = " ".join(tokens[2:]).strip()
                p = Path(filepath).expanduser()
                ref = store.save_file(filepath)
                content = []
                content.append({
                    "type": "input_audio",
                    "media_id": ref["media_id"],
                    "file_name": ref["file_name"],
                    "file_path": str(p.resolve() if p.exists() else filepath),
                    "mime_type": ref["mime_type"],
                    "size_bytes": ref["size_bytes"],
                    "label": "[Audio #1]",
                    "envelope": True,
                })
                if prompt:
                    content.append({"type": "input_text", "text": prompt})
                return {"role": "user", "content": content}

            # 显式命令：/paste 或 /clipboard [prompt] 从系统剪贴板读取图片
            if tokens[0] in ("/paste", "/clip", "/clipboard"):
                prompt = " ".join(tokens[1:]).strip()
                from PIL import ImageGrab

                try:
                    clip_data = ImageGrab.grabclipboard()
                except Exception as e:
                    raise ValueError(f"读取系统剪贴板失败: {e}") from e

                if clip_data is None:
                    raise ValueError(
                        "当前剪贴板中没有图片。请使用 Cmd+Ctrl+Shift+4（Mac）或 "
                        "Win+Shift+S（Windows）截屏到剪贴板，或复制图片后再使用 /paste 发送。"
                    )

                clip_blocks: list[dict[str, Any]] = []
                if isinstance(clip_data, Image.Image):
                    buf = io.BytesIO()
                    clip_data.save(buf, format="PNG")
                    ref = store.save_file(buf.getvalue(), filename="clipboard.png")
                    clip_blocks.append({
                        "type": "input_image",
                        "media_id": ref["media_id"],
                        "file_name": ref["file_name"],
                        "mime_type": ref["mime_type"],
                        "size_bytes": ref["size_bytes"],
                        "width": ref.get("width"),
                        "height": ref.get("height"),
                        "detail": "auto",
                        "label": "[Image #1]",
                        "envelope": True,
                    })
                elif isinstance(clip_data, list):
                    for idx_c, item in enumerate(clip_data, 1):
                        p = Path(item).expanduser()
                        if p.is_file() and p.suffix.lower() in SUPPORTED_IMAGE_EXTS:
                            ref = store.save_file(p)
                            clip_blocks.append({
                                "type": "input_image",
                                "media_id": ref["media_id"],
                                "file_name": ref["file_name"],
                                "file_path": str(p.resolve() if p.exists() else p),
                                "mime_type": ref["mime_type"],
                                "size_bytes": ref["size_bytes"],
                                "width": ref.get("width"),
                                "height": ref.get("height"),
                                "detail": "auto",
                                "label": f"[Image #{idx_c}]",
                                "envelope": True,
                            })

                if not clip_blocks:
                    raise ValueError("剪贴板中的内容不是支持的图片格式。")

                content = list(clip_blocks)
                if prompt:
                    content.append({"type": "input_text", "text": prompt})
                return {"role": "user", "content": content}

    # 3. 纯文本模式：无 attachments 且非显式命令
    return {"role": "user", "content": text}

