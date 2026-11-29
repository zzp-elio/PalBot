import json
import os

from palbot.tasks.worker_progress import PREVIEW_BYTES, WorkerProgress, job_tail, preview

SECRET = "fake-tail-secret"


def test_tail_counts_lines_and_rejects_linked_outputs(tmp_path):
    log = tmp_path / "owned.log"
    log.write_text("\n".join(f"公开第 {i} 行" for i in range(30)) + f" {SECRET}\n")
    tail = job_tail(log, {SECRET: "PALBOT_API_KEY"})
    assert len(tail.splitlines()) == 10 and "公开第 29 行" in tail and SECRET not in tail
    link = tmp_path / "link"
    link.symlink_to(log)
    assert job_tail(link, {}) is None
    link.unlink()
    os.link(log, link)
    assert job_tail(log, {}) is None


def test_public_summary_shares_item_and_utf8_byte_limits():
    scene = WorkerProgress()
    scene.start("task", "sub", "run", None, {})
    for index in range(23):
        scene.add_exchange("reasoning_summary", f"公开 {index}")
    assert [entry["text"] for entry in scene.snapshot()["recent_exchange"]] == [
        f"公开 {index}" for index in range(15, 23)
    ]
    assert [entry["text"] for entry in scene.snapshot(include_recent=True)["recent_exchange"]] == [
        f"公开 {index}" for index in range(3, 23)
    ]
    for index in range(24):
        scene.add_exchange("reasoning_summary", preview(f"摘要 {index} " + "长" * 300, {}))
    summary = scene.snapshot(include_recent=True)["recent_exchange"]
    assert 0 < len(summary) < 8
    assert len(json.dumps(summary, ensure_ascii=False).encode()) <= PREVIEW_BYTES
    assert [entry["text"].split()[1] for entry in summary] == [
        str(index) for index in range(24 - len(summary), 24)
    ]
