"""假渠道/模型通过生产装配驱动真实 Worker 及受管 Shell。"""

import asyncio
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from telegram import Update

from palbot import runtime as runtime_module
from palbot.context.session import append_items, load_history
from palbot.logs import setup_logging
from palbot.runtime import TurnView, open_runtime
from palbot.tasks.worker_shell import group_alive
from tests.test_logs import log_home as log_home
from tests.test_runtime import reply, turn, until
from tests.test_telegram import attach_fake_bot
from tests.test_telegram_durable_inbox import incoming
from tests.test_v1_entrypoints import install_worker_fixture, messages
from tests.test_v1_worker import call, model_input_without_started, run_status


class Secretary:
    def __init__(self):
        self.responses = self
        self.requests = []
        self.task_id = ""

    def create(self, **request):
        self.requests.append(request)
        inputs = model_input_without_started(request)
        if not inputs:
            return turn()
        last = inputs[-1]
        if last.get("type") == "function_call_output":
            result = json.loads(last["output"])
            message = "已交给原 Worker" if self.task_id else "已登记调研"
            self.task_id = result["task_id"]
            return turn(reply(message))
        text = str(last["content"])
        if "请派工" in text:
            return turn(call(
                "delegate_task", title="调研", description="长期范围", message="先写初稿",
                agents_md="按已确认范围调研", progress_md="先写草稿，范围待确认",
                task_md="记录调研依据、写出初稿并交回秘书",
            ))
        if "闲聊" in text:
            return turn(reply("秘书仍在线"))
        if "用户回答范围" in text:
            assert "Telegram 引用" in text and "请确认调研范围" in text
            return turn(call("send_worker_message", task_id=self.task_id, message="已确认范围"))
        if "初稿已保存，请确认调研范围" in text:
            assert last["role"] == "user" and "run_result" in text
            return turn(reply("初稿完成，请确认调研范围。"))
        if "状态 stopped" in text:
            return turn(reply("已核实停写"))
        raise AssertionError("意外的秘书请求")


def test_tui_and_telegram_share_production_runtime_and_real_worker(tmp_path, monkeypatch, log_home):
    fixture = tmp_path.resolve()
    secretary = Secretary()
    install_worker_fixture(monkeypatch, fixture, "workflow", secretary)
    monkeypatch.setattr(runtime_module, "setup_logging", setup_logging)

    async def drive():
        with open_runtime("tui", task_db_path=fixture / "v1.sqlite",
                          task_root=fixture / "tasks") as runtime:
            local = []
            view = TurnView(reply=local.append)
            bot, adapter = attach_fake_bot(runtime)
            runtime.start(view)
            tasks = runtime.v1_tasks
            store = runtime.agent_inbox.store
            runtime.submit("请派工", view)
            await until(lambda: local == ["已登记调研"], timeout=10)
            local_request = secretary.requests[0]
            task = tasks.get_task(secretary.task_id)
            task_id, sub_id = task["task_id"], task["sub_id"]
            original_run = task["latest_run"]["run_id"]
            artifact = fixture / "tasks" / task_id / "draft.txt"
            try:
                await until(artifact.is_file, timeout=10)
                assert artifact.read_text() == "初稿"
                assert store.get_run(original_run)["status"] == "running"
                await adapter.on_message(incoming(21, "闲聊"), None)
                await until(lambda: "秘书仍在线" in bot.texts)
                telegram_request = secretary.requests[-1]
                assert "闲聊" in str(telegram_request["input"][-1])
                for model_request in (local_request, telegram_request):
                    assert "已落盘的公开 JSONL" in model_request["instructions"]
                    exposed = {tool["name"]: tool for tool in model_request["tools"]}
                    assert "history_path" in exposed["read_file"]["description"]
                    assert "history_available" in exposed["get_task"]["description"]
                    assert exposed["send_worker_message"]["parameters"]["required"] == [
                        "task_id", "message",
                    ]
                assert store.get_run(original_run)["status"] == "running"
            finally:
                (fixture / "release-first").touch()
            await until(lambda: "初稿完成，请确认调研范围。" in bot.texts, timeout=12)
            raw = incoming(22, "用户回答范围").to_dict()
            raw["message"]["reply_to_message"] = incoming(
                18, "初稿完成，请确认调研范围。",
            ).message.to_dict()
            await adapter.on_message(Update.de_json(raw, None), None)
            await until(lambda: "已交给原 Worker" in bot.texts, timeout=10)
            await until((fixture / "successor-shell").is_file, timeout=12)
            detail = tasks.get_task(task_id)
            successor = detail["active_run"]["run_id"]
            assert successor != original_run and detail["sub_id"] == sub_id
            assert detail["last_finished_run"]["run_id"] == original_run

            def owned_job():
                with store._database() as db:
                    return db.execute("SELECT * FROM shell_jobs WHERE run_id=?", (successor,)
                                      ).fetchone()

            await until(lambda: owned_job() is not None and owned_job()["background"])
            job_row = owned_job()
            pid = job_row["pgid"]
            command = incoming(24, f"/task_stop {task_id} {successor}")
            await adapter.on_message(command, None)
            await until(lambda: run_status(store, successor, "stopped"), timeout=12)
            assert not group_alive(pid)
            await until(lambda: "已请求停止，等待核实停写。" in bot.texts)
            await adapter.on_message(command, None)
            await adapter.on_message(incoming(25, "/task_approve something old"), None)
            await until(lambda: any("旧命令已退役" in text for text in bot.texts))
            assert sum("已请求停止" in text for text in bot.texts) == 1
            assert task_id in runtime.command("/tasks", view)
            assert successor in runtime.command(f"/task {task_id}", view)
            lookup = list((fixture / "workers").glob("*.jsonl"))
            assert [item.name for item in lookup] == [f"{sub_id}.jsonl"]
            assert artifact.read_text() == "初稿"
            assert any("初稿完成" in str(item.get("content", "")) for item in load_history(
                runtime.session_path, durable=True,
            ))
            controls = [item for item in messages(store) if item["kind"] == "control"]
            assert len(controls) == 2 and {item["state"] for item in controls} == {"handled"}

        log_root = log_home / ".palbot" / "logs"
        log = (log_root / "palbot.log").read_text().splitlines()

        def find(name, **fields):
            return next(line for line in log if f"event={name} " in line and all(
                f"{key}={value}" in line for key, value in fields.items()
            ))

        local_input = find("inbox.accepted", source="local")
        local_id = re.search(r"message_id=(\d+)", local_input)[1]
        claim = find("inbox.claimed", message_ids=f"[{local_id}]", recipient_id="secretary")
        delegation = find("worker.delegate_receipt", run_id=original_run)
        settle = find("inbox.settled", message_ids=f"[{local_id}]", status="handled")
        turn_id = re.search(r"turn=([a-f0-9]{12})", claim)[1]
        assert all(f"turn={turn_id}" in line for line in (delegation, settle))
        find("worker.claimed", run_id=original_run)
        find("worker.permitted", run_id=original_run)
        notice = find("worker.settled", run_id=original_run, status="completed")
        notice_id = re.search(r"message_id=(\d+)", notice)[1]
        find("inbox.claimed", message_ids=f"[{notice_id}]", recipient_id="secretary")
        find("worker.stop_receipt", run_id=successor, status="stopping")
        job = find("job.background", job_id=job_row["job_id"], run_id=successor)
        worker_turn = re.search(r"origin_turn=([a-f0-9]{12})", job)[1]
        assert f"turn={worker_turn}" in (log_root / "workers" / f"{successor}.log").read_text()
        find("job.settled", job_id=job_row["job_id"], status="stopped")
        find("worker.settled", run_id=successor, status="stopped", stop_confirmed="True")
        receive = find("telegram.receipt", outcome="accepted", state="pending")
        received_id = re.search(r"message_id=(\d+)", receive)[1]
        telegram_claim = find("inbox.claimed", message_ids=f"[{received_id}]")
        telegram_turn = re.search(r"turn=([a-f0-9]{12})", telegram_claim)[1]
        queued = find("telegram.delivery_queued", turn=telegram_turn)
        delivery_id = re.search(r"delivery_id=([a-f0-9]{12})", queued)[1]
        find("telegram.delivery_finished", turn=telegram_turn, delivery_id=delivery_id,
             outcome="confirmed", fragments_confirmed=1)

    asyncio.run(drive())


def seed_queue_before_restart(path):
    fixture = Path(path)
    with pytest.MonkeyPatch.context() as patch:
        install_worker_fixture(patch, fixture, "shell")
        append_items(fixture / "main.jsonl", [{"role": "user", "content": "先前聊天"}])
        with open_runtime("tui", task_db_path=fixture / "v1.sqlite",
                          task_root=fixture / "tasks") as runtime:
            task = runtime.v1_tasks.delegate_task(
                "待执行", "长期", "开工", operation_id="before-restart", workspace=fixture,
                agents_md="仅在任务目录工作", progress_md="待执行", task_md="运行并报告结果",
            )
            queued = runtime.v1_tasks.get_task(task["task_id"])["queued_run"]
            assert queued["run_id"] == task["run_id"]
            (fixture / "queued-id").write_text(task["run_id"])


def test_production_boot_resumes_same_queued_id_without_replaying_history(tmp_path, monkeypatch):
    fixture = tmp_path.resolve()
    subprocess.run([sys.executable, "-c", (
        "from tests.test_v1_workflow import seed_queue_before_restart; "
        f"seed_queue_before_restart({str(fixture)!r})"
    )], check=True, timeout=12)
    run_id = (fixture / "queued-id").read_text()
    install_worker_fixture(monkeypatch, fixture, "shell", SimpleNamespace(
        responses=SimpleNamespace(create=lambda **_: turn(reply("收到后台结果"))),
    ))
    with open_runtime("telegram", task_db_path=fixture / "v1.sqlite",
                      task_root=fixture / "tasks") as runtime:
        assert [item["content"] for item in runtime.history] == ["先前聊天"]
        assert not runtime.agent_inbox.pending()
        runtime.start(TurnView())

        async def verify():
            store = runtime.agent_inbox.store
            await until(lambda: run_status(store, run_id, "completed"), timeout=12)
            with sqlite3.connect(store.db_path) as check:
                assert check.execute("SELECT count(*) FROM task_runs").fetchone()[0] == 1
            assert len(list((fixture / "workers").glob("*.jsonl"))) == 1

        asyncio.run(verify())
