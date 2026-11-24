import os

from palbot.worker_progress import job_tail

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
