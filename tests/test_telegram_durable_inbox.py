import asyncio
from types import SimpleNamespace

import pytest
from telegram import Update

from palbot.channels.telegram_media import MediaRejected, _Attachment, _download
from palbot.media.store import MediaStore
from tests.test_telegram import _OWNER, owner_update


def incoming(uid, text, *, owner=_OWNER):
    data = owner_update(text, chat_id=owner, user_id=owner).to_dict()
    data["update_id"] = uid
    data["message"]["message_id"] = uid + 100
    return Update.de_json(data, None)


def test_download_rejects_path_escape_without_transport(tmp_path):
    class Bot:
        base_file_url = "https://fixture.invalid/file"

        async def get_file(self, _file_id):
            return SimpleNamespace(file_size=None, file_path=f"{self.base_file_url}/x/%2e%2e/y")

    with pytest.raises(MediaRejected):
        asyncio.run(_download(Bot(), object(), _Attachment("id", None, "x.jpg", "image"),
                              tmp_path / "target"))
    assert not (tmp_path / "target").exists()


def test_media_atomic_publish_rejects_symlink_and_disk_full(tmp_path, monkeypatch):
    media = tmp_path / "media"
    media.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (media / "blobs").symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError, match="重定向"):
        MediaStore(media, durable=True)
    assert list(outside.iterdir()) == []
    (media / "blobs").unlink()
    store = MediaStore(media, durable=True)

    def full(_fd):
        raise OSError("fixture disk full")

    monkeypatch.setattr("palbot.media.store.os.fsync", full)
    with pytest.raises(OSError, match="disk full"):
        store.save_file(b"fixture", filename="fixture.png", durable=True)
    assert not list(store.blobs_dir.iterdir()) and not list(store.meta_dir.iterdir())
