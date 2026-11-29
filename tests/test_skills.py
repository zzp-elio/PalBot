"""用户级技能加载、启动和提示词的验收。"""

import asyncio
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from openai.types.responses import ResponseFunctionToolCall

from palbot import runtime as runtime_module
from palbot.channels import cli, tui
from palbot.core.agent import SYSTEM_PROMPT, agent_loop, build_system_prompt
from palbot.tooling import tools
from palbot.tooling.skills import (
    MAX_CATALOG_CHARS,
    Skill,
    default_skills_dir,
    format_skills_catalog,
    install_builtin_skills,
    load_skills,
    prepare_skills,
)


def _skill(root, directory, metadata):
    path = root / directory / "SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text(f"---\n{metadata}\n---\nSKILL_BODY_MARK\n", encoding="utf-8")
    return path.resolve()


def test_scan_only_visible_skill_directories(tmp_path):
    for name in ("gamma", "alpha"):
        _skill(tmp_path, name, f"name: {name}\ndescription: 普通描述")
    _skill(tmp_path, "beta", "description: >\n  第一段\n  第二段")
    _skill(tmp_path, ".hidden", "description: 隐藏")
    _skill(tmp_path, "parent/nested", "description: 不递归发现")
    (tmp_path / "no-skill").mkdir()
    assert load_skills(tmp_path / "missing") == ([], [])

    skills, warnings = load_skills(tmp_path)
    assert not warnings
    assert [skill.name for skill in skills] == ["alpha", "beta", "gamma"]
    assert skills[1].description == "第一段 第二段"
    assert all(skill.path.is_absolute() for skill in skills)


def test_invalid_skills_do_not_hide_valid_or_warn_only_skills(tmp_path):
    cases = {
        "Upper_Name": ("name: Upper_Name\ndescription: 可以加载", "命名规则"),
        "mismatch": ("name: other\ndescription: 可以加载", "目录名"),
        "long": ("description: " + "长" * 1500, "1024"),
        "missing-description": ("name: missing-description", "description"),
        "empty-description": ('description: " "', "description"),
        "bad-yaml": ("description: a: b", "YAML frontmatter 解析失败"),
        "not-a-mapping": ("- description", "映射"),
    }
    expected = {
        _skill(tmp_path, name, metadata): reason for name, (metadata, reason) in cases.items()
    }
    no_metadata = tmp_path / "no-metadata" / "SKILL.md"
    no_metadata.parent.mkdir()
    no_metadata.write_text("# 正文\n")
    expected[no_metadata] = "缺少 YAML frontmatter"
    _skill(tmp_path, "healthy", "description: 正常")
    skills, warnings = load_skills(tmp_path)
    assert [skill.name for skill in skills] == ["Upper_Name", "healthy", "long", "other"]
    for path, reason in expected.items():
        matching = [warning for warning in warnings if warning.startswith(f"{path.resolve()}：")]
        assert len(matching) == 1 and reason in matching[0]


def test_link_boundaries_and_duplicate_order(tmp_path):
    root = tmp_path / "skills"
    external = _skill(tmp_path, "external", "name: external\ndescription: 不加载")
    first = _skill(root, "a", "name: shared\ndescription: 最先")
    _skill(root, "b", "name: shared\ndescription: 跳过")
    (root / "linked-directory").symlink_to(external.parent, target_is_directory=True)
    (root / "linked-file").mkdir()
    (root / "linked-file" / "SKILL.md").symlink_to(external)
    skills, warnings = load_skills(root)
    assert skills == [Skill("shared", "最先", first)]
    assert sum("符号链接" in warning for warning in warnings) == 2
    assert any(str((root / "b").resolve()) in warning and "同名" in warning for warning in warnings)


def test_catalog_is_stable_and_escapes_fields(tmp_path):
    skills = [
        Skill("a<&", "use <&", tmp_path / "<&" / "SKILL.md"),
        Skill("b", "plain", tmp_path / "b" / "SKILL.md"),
    ]
    catalog = format_skills_catalog(skills)
    assert format_skills_catalog([]) == ""
    assert catalog == format_skills_catalog(skills)
    assert "read_file" in catalog and "run_shell" in catalog and "绝对路径" in catalog
    assert catalog.count("<skill>") == 2 and "<available_skills>" in catalog
    assert "<name>a&lt;&amp;</name>" in catalog
    assert "<description>use &lt;&amp;</description>" in catalog
    assert "<location>" in catalog and "/&lt;&amp;/SKILL.md</location>" in catalog


def test_catalog_budget_and_startup_warning(caplog):
    root = default_skills_dir()
    for index in range(50):
        _skill(root, f"skill-{index:02}", "description: " + "长" * 980)
    skills, _ = load_skills(root)
    catalog = format_skills_catalog(skills)
    omitted = 50 - catalog.count("<skill>")
    assert 0 < omitted < 50 and len(catalog) <= MAX_CATALOG_CHARS
    assert catalog.endswith(f"另有 {omitted} 个 skill 因清单长度上限未列出")
    assert f"<name>skill-{49 - omitted:02}</name>" in catalog
    assert len(prepare_skills(False)) == 1
    assert [record.msg for record in caplog.records] == ["skills.invalid"]


def test_builtin_skill_is_installed_once_and_meets_content_requirements():
    root = default_skills_dir()
    install_builtin_skills(root)
    skills, warnings = load_skills(root)
    assert not warnings and [skill.name for skill in skills] == ["skill-creator"]
    skill = skills[0]
    assert all(trigger in skill.description for trigger in (
        "新建 skill", "修改 skill", "把刚才这套流程存成 skill",
        "create a skill", "update a skill", "save this as a skill",
    ))
    assert len(skill.path.read_text().split("\n---\n", 1)[1].splitlines()) <= 150
    skill.path.write_text("用户改过的内容")
    install_builtin_skills(root)
    assert skill.path.read_text() == "用户改过的内容"


@pytest.mark.parametrize("change", [False, True])
def test_catalog_is_rescanned_between_turns_but_stable_within_turn(
    tmp_path, monkeypatch, shell_jobs, change,
):
    root = default_skills_dir()
    prompt = build_system_prompt({}, root)
    assert prompt.startswith(SYSTEM_PROMPT) and "<available_skills>" not in prompt
    path = _skill(root, "first", "description: 读已有技能")
    monkeypatch.setattr(tools, "_WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "_PERMISSION_MODE", "default")
    monkeypatch.setattr(tools, "_SANDBOX_TERMINAL", False)
    calls = []
    read = ResponseFunctionToolCall(
        type="function_call", call_id="read-skill", name="read_file",
        arguments=json.dumps({"path": str(path)}),
    )

    def create(**request):
        calls.append(request)
        if len(calls) == 1:
            if change:
                _skill(root, "second", "description: 新增技能")
            return iter([
                SimpleNamespace(type="response.output_item.done", item=read),
                SimpleNamespace(type="response.completed"),
            ])
        return iter([SimpleNamespace(type="response.completed")])

    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    history = []
    for _ in range(2):
        agent_loop(
            client, "fake", history, lambda _: None, lambda *_: None, lambda _: None,
            cache_key="skill-test", drain_steer=list, jobs=shell_jobs,
        )
    assert len(calls) == 3
    assert calls[0]["instructions"] == calls[1]["instructions"]
    assert ("<name>second</name>" in calls[2]["instructions"]) == change
    assert (calls[2]["instructions"] != calls[0]["instructions"]) == change
    assert all(call["prompt_cache_key"] == "skill-test" for call in calls)
    assert str(path) in calls[0]["instructions"]
    assert "SKILL_BODY_MARK" not in calls[0]["instructions"]
    assert any("SKILL_BODY_MARK" in str(item.get("output")) for item in calls[1]["input"])


@pytest.mark.parametrize("entry", [cli, tui], ids=["cli", "tui"])
def test_startup_warnings_with_builtin_disabled(entry, tmp_path, monkeypatch, caplog, capsys):
    home = Path.home()
    config = home / ".palbot" / "config.toml"
    config.parent.mkdir()
    config.write_text(
        'model = "fake"\nbase_url = "https://example.invalid"\nbuiltin_skills = false',
    )
    monkeypatch.setenv("PALBOT_API_KEY", "fake-key")
    monkeypatch.setenv("PALBOT_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("PALBOT_PERMISSION_MODE", "default")
    monkeypatch.setenv("PALBOT_SANDBOX_TERMINAL", "false")
    for name in ("_WORKSPACE", "_PERMISSION_MODE", "_SANDBOX_TERMINAL", "_APPROVAL_HANDLER",
                 "_APPROVAL_MEMORY"):
        monkeypatch.setattr(tools, name, getattr(tools, name))
    monkeypatch.setattr(runtime_module, "load_environment", dict)
    monkeypatch.setattr(runtime_module, "setup_logging", lambda *_, **__: None)
    monkeypatch.setattr(runtime_module, "OpenAI", lambda **_: None)
    root = default_skills_dir()
    for name in ("bad-one", "bad-two"):
        _skill(root, name, "description: a: b")
    with caplog.at_level(logging.WARNING):
        if entry is cli:
            monkeypatch.setattr(cli, "input_reader", lambda queue: queue.put(None))
        else:
            def run(app):
                async def check():
                    async with app.run_test():
                        notice = list(app.query(tui.SystemNoticeCard))[0]
                        rendered = str(notice.render())
                        assert "bad-one" in rendered and "bad-two" in rendered
                asyncio.run(check())

            monkeypatch.setattr(tui.PalBotApp, "run", run)
        entry.main()
        for _ in range(2):
            build_system_prompt({})
    if entry is cli:
        console = capsys.readouterr().out
        assert "技能告警" in console and "bad-one" in console and "bad-two" in console
    assert sum(record.msg == "skills.invalid" for record in caplog.records) == 2
    assert not (root / "skill-creator").exists()
