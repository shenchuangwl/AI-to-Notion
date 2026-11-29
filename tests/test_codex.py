"""Codex 支持：会话解析（rollout-*.jsonl）、查找本项目的会话、--agent codex / other 安装、hook 找回已归档的会话。

测试用的会话是按 Codex 0.172 的记录结构手写的假数据（结构取自真实记录的字段名，内容是虚构的）。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "notion-project-sync"
tmp = Path(tempfile.mkdtemp())
CODEX = tmp / "codex-home"
os.environ.update(CLAUDE_CONFIG_DIR=str(tmp / "claude-home"), CODEX_HOME=str(CODEX), QA_AGENTS="claude,codex")
sys.path.insert(0, str(SKILL / "kit"))
import qa_to_notion as qa  # noqa: E402

PROJ = tmp / "proj"
(PROJ / "web").mkdir(parents=True)


def line(kind, payload, ts="2026-11-29T01:00:00.000Z"):
    return json.dumps({"timestamp": ts, "type": kind, "payload": payload, "ordinal": 0}, ensure_ascii=False)


def ev(ptype, ts="2026-11-29T01:00:00.000Z", **k):
    return line("event_msg", dict(type=ptype, **k), ts)


def item(kind, ts="2026-11-29T01:00:00.000Z", **k):
    return ev("item_completed", ts, item=dict(type=kind, id="i", **k), thread_id="t", turn_id="u")


def user(text, ts):
    return item("UserMessage", ts, content=[{"type": "text", "text": text, "text_elements": []}], client_id="c")


def agent(text, phase):
    return item("AgentMessage", content=[{"type": "Text", "text": text}], phase=phase, delivery=None)


def meta(sid, cwd, source="vscode", **k):
    return line("session_meta", dict(id=sid, session_id=sid, cwd=str(cwd), source=source, originator="codex_vscode",
                                     cli_version="0.172.0", base_instructions={"text": "系统提示不应导出"}, **k))


def ctx(model="gpt-6.2-astra", effort="xhigh"):
    return line("turn_context", {"cwd": "x", "model": model, "effort": effort})


SID = "019dd6a1-0000-7000-8000-00000000c0de"  # UUIDv7（第 15 位是 7）
rows = [
    meta(SID, PROJ / "web"),
    # 第 1 轮：过程说明、命令、改文件、思考 → 只导出最终回答
    ev("task_started", turn_id="u1"), ctx(),
    line("response_item", {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "<environment_context>不应导出</environment_context>"}]}),
    user("第一问：登录接口为什么超时？", "2026-11-29T01:00:01.000Z"),
    item("Reasoning", summary_text=["思考不应导出"], raw_content=[]),
    agent("我先看一下日志（过程说明，不应导出）", "commentary"),
    item("CommandExecution", command="cat app.log", aggregated_output="命令输出不应导出", exit_code=0),
    item("FileChange", changes={str(PROJ / "web" / "app.py"): {"type": "update", "unified_diff": "-a\n+b"}}),
    agent("原因是连接池太小，已改成 20。", "final_answer"),
    ev("task_complete", turn_id="u1", last_agent_message="原因是连接池太小，已改成 20。"),
    '{"timestamp": "2026-11-29T01:00:02Z", "type": "event_msg", "payload": {"type": "bad\x01line"}}',  # 含控制字符的行
    "这一行不是 JSON",
    # 第 2 轮：工作中途补发的消息并入问题
    ev("task_started", turn_id="u2"), ctx(),
    user("第二问：加个重试", "2026-11-29T01:01:00.000Z"),
    agent("好的，正在加", "commentary"),
    user("重试最多 3 次", "2026-11-29T01:01:05.000Z"),
    agent("已加重试，最多 3 次。", "final_answer"),
    ev("task_complete", turn_id="u2", last_agent_message="已加重试，最多 3 次。"),
    # 第 3 轮：被中断，之后没等新提问自动续跑 → 回答仍属于这一轮
    ev("task_started", turn_id="u3"),
    user("第三问：跑一下测试", "2026-11-29T01:02:00.000Z"),
    ev("turn_aborted", turn_id="u3", reason="interrupted"),
    ev("task_started", turn_id="u3b"), line("compacted", {"message": ""}),
    ev("task_complete", turn_id="u3b", last_agent_message="测试全部通过。"),
    # 第 4 轮：被中断、没有最终回答 → 不导出
    ev("task_started", turn_id="u4"),
    user("第四问：被中断的", "2026-11-29T01:03:00.000Z"),
    agent("正在处理", "commentary"),
    ev("turn_aborted", turn_id="u4", reason="interrupted"),
    # 第 5 轮：进行中（还没有 task_complete）→ 这次不导出，下次再同步
    ev("task_started", turn_id="u5"),
    user("第五问：进行中的", "2026-11-29T01:04:00.000Z"),
    agent("处理中", "commentary"),
]
sess_dir = CODEX / "sessions" / "2026" / "11" / "29"
sess_dir.mkdir(parents=True)
main_file = sess_dir / f"rollout-2026-11-29T08-00-00-{SID}.jsonl"
main_file.write_text("\n".join(rows) + "\n", encoding="utf-8")

# 1) 解析
s = qa.parse_transcript(main_file)
assert s["session_id"] == SID and s["cwd"] == str(PROJ / "web") and s["agent"] == "codex"
qs = [t["q"] for t in s["turns"]]
assert qs == ["第一问：登录接口为什么超时？", "第二问：加个重试\n\n【补充】\n重试最多 3 次", "第三问：跑一下测试"], qs
assert [t["a"] for t in s["turns"]] == ["原因是连接池太小，已改成 20。", "已加重试，最多 3 次。", "测试全部通过。"]
dump = json.dumps(s, ensure_ascii=False)
for leak in ("不应导出", "environment_context", "命令输出"):
    assert leak not in dump, leak
t1 = s["turns"][0]
assert t1["files"] == ["app.py"] and t1["model"] == "gpt-6.2-astra" and t1["effort"] == "xhigh" and t1["thinking"]
assert qa.model_label(t1) == "#  Codex-GPT-6.2-astra (xhigh)", qa.model_label(t1)
assert qa.model_label({"agent": "codex"}) == "#  Codex"  # 没有模型名
assert qa.model_label({"model": "claude-opus-5-5", "thinking": True}) == "#  Claude-Claude Opus 5.5 (Thinking)"
assert len({t["key"] for t in s["turns"]}) == 3
assert qa.parse_transcript(main_file)["turns"][0]["key"] == t1["key"]  # 去重键稳定
full = qa.parse_transcript(main_file, full=True)["turns"][0]["a"]
assert full.startswith("我先看一下日志") and full.endswith("已改成 20。"), full
print("1 Codex 解析 OK：最终回答、补充消息、中断后续跑、未完成轮次、坏行、过程说明/命令输出/思考不导出")

# 2) 旧版本格式（event_msg 里的 user_message / agent_message）
old = [meta("old-1", PROJ), ev("task_started"), ev("user_message", "2026-01-01T00:00:00Z", message="旧格式的问题"),
       ev("agent_message", message="旧格式的回答"), ev("task_complete", last_agent_message=None)]
of = sess_dir / "rollout-2026-01-01T00-00-00-old-1.jsonl"
of.write_text("\n".join(old) + "\n", encoding="utf-8")
o = qa.parse_transcript(of)
assert [(t["q"], t["a"]) for t in o["turns"]] == [("旧格式的问题", "旧格式的回答")], o["turns"]
print("2 旧版本格式 OK")

# 3) 子代理的会话不归档；查找按项目目录和 QA_AGENTS 过滤；归档（archived_sessions）的会话也能找到
sub = sess_dir / "rollout-2026-11-29T08-00-01-sub.jsonl"
sub.write_text("\n".join([meta("sub-1", PROJ, source={"subagent": {"kind": "x"}}, parent_thread_id=SID)] + rows[1:]) + "\n", encoding="utf-8")
assert qa.parse_transcript(sub)["turns"] == []
other = sess_dir / "rollout-2026-11-29T08-00-02-other.jsonl"
other.write_text("\n".join([meta("other-1", tmp / "proj-2")] + rows[1:]) + "\n", encoding="utf-8")
arch = CODEX / "archived_sessions"
arch.mkdir()
(arch / "rollout-2026-01-02T00-00-00-arch.jsonl").write_text(of.read_text(encoding="utf-8").replace("old-1", "arch-1"), encoding="utf-8")
found = {f.name for f in qa.find_transcripts(str(PROJ))}
assert found == {main_file.name, of.name, "rollout-2026-01-02T00-00-00-arch.jsonl"}, found
dup = arch / "rollout-2026-01-01T00-00-00-old-1.jsonl"  # 同一会话两处都有：只算一次
shutil.copy(of, dup)
assert sum(f.name.endswith("old-1.jsonl") for f in qa.find_transcripts(str(PROJ))) == 1
dup.unlink()
assert qa.find_transcripts(str(PROJ), agents=["claude"]) == []
os.environ["QA_AGENTS"] = ""
assert qa.qa_agents() == ["claude"]  # 旧版本没有 QA_AGENTS：只归档 Claude Code
os.environ["QA_AGENTS"] = "other"
assert qa.qa_agents() == []
os.environ["QA_AGENTS"] = "Claude，Codex"
assert qa.qa_agents() == ["claude", "codex"]
print("3 查找 OK：子代理跳过、按项目过滤、archived_sessions、QA_AGENTS 开关")

# 4) 本地副本文件名：Codex 会话 ID 是 UUIDv7，取后 8 位，避免同一分钟内的会话重名
assert qa.short_id(SID) == "0000c0de" and qa.short_id("53c1aaaa-0000-4000-8000-000000000000") == "53c1aaaa"

# 5) hook：Codex 在会话归档时把文件移到 archived_sessions，hook 拿到的旧路径要能找回
launched = []
real_popen = qa.subprocess.Popen
qa.subprocess.Popen = lambda cmd, **k: launched.append(cmd)
gone = sess_dir / "rollout-2026-01-02T00-00-00-arch.jsonl"
sys.stdin = __import__("io").StringIO(json.dumps({"hook_event_name": "SessionEnd", "reason": "other", "transcript_path": str(gone)}))
qa.run_hook()
qa.subprocess.Popen = real_popen
assert launched and launched[0][-1] == str(arch / gone.name), launched
print("4 短 ID / 5 hook 找回已归档的会话 OK")

# 6) --title 配 --transcript（Codex 文件）时，标题作用到这个会话（会话 ID 不是文件名）
env = dict(os.environ, QA_AGENTS="codex")
r = subprocess.run([sys.executable, "-B", str(SKILL / "kit" / "qa_to_notion.py"), "--project", str(PROJ), "--dry-run"],
                   capture_output=True, text=True, env=env)
assert r.returncode == 0 and "3 个会话，共 5 轮问答" in r.stdout and "其中待上传 5 轮" in r.stdout, r.stdout + r.stderr
r = subprocess.run([sys.executable, "-B", str(SKILL / "kit" / "qa_to_notion.py"), "--project", str(PROJ), "--current", "codex",
                    "--title", "测试", "--dry-run"], capture_output=True, text=True, env=env)
assert r.returncode == 0 and "找不到当前会话" not in r.stdout, r.stdout + r.stderr
print("6 补传预览 / --current codex OK")

# 7) 安装：--agent codex / other / claude,codex（需要 notion-client）
try:
    import notion_client  # noqa: F401
except ImportError:
    print("7 SKIP：没有安装 notion-client")
else:
    def install(proj, *args):
        kit = proj / "tools" / "qa_export"
        if not kit.exists():
            shutil.copytree(SKILL / "kit", kit, ignore=shutil.ignore_patterns("__pycache__"))
        env = dict(os.environ, CLAUDE_CONFIG_DIR=str(tmp / "claude-home"))
        env.pop("QA_AGENTS", None)
        r = subprocess.run([sys.executable, "-B", str(kit / "install.py"), *args], capture_output=True, text=True, env=env)
        assert r.returncode == 0, r.stdout + r.stderr
        return kit, r.stdout

    p1 = tmp / "p-codex"
    p1.mkdir()
    kit, out = install(p1, "--agent", "codex")
    hooks = json.loads((p1 / ".codex" / "hooks.json").read_text(encoding="utf-8"))
    h = hooks["hooks"]["SessionEnd"][0]["hooks"][0]
    assert h["command"].endswith("qa_to_notion.py --hook") and h["timeout"] == 3
    assert not (p1 / ".claude").exists() and not (p1 / "CLAUDE.md").exists()
    md = (p1 / "AGENTS.md").read_text(encoding="utf-8")
    assert "<!-- notion-project-sync -->" in md and "--current codex" in md and "RECORD_PROMPT.md" in md and "{{" not in md
    assert "QA_AGENTS=codex" in (kit / "config.env").read_text(encoding="utf-8")
    gi = (p1 / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "/.codex/hooks.json" in gi and "/AGENTS.md" in gi and ".claude/settings.local.json" not in gi
    assert "/hooks" in out
    # 再装一次（不带 --agent）：沿用 codex，不重复写
    kit, out = install(p1)
    hooks = json.loads((p1 / ".codex" / "hooks.json").read_text(encoding="utf-8"))
    assert len(hooks["hooks"]["SessionEnd"]) == 1
    assert (p1 / "AGENTS.md").read_text(encoding="utf-8").count("<!-- notion-project-sync -->") == 1
    assert not (p1 / ".claude").exists()

    p2 = tmp / "p-other"
    p2.mkdir()
    (p2 / "AGENTS.md").write_text("# 团队已有的说明\n", encoding="utf-8")
    kit, out = install(p2, "--agent", "other")
    md = (p2 / "AGENTS.md").read_text(encoding="utf-8")
    assert md.startswith("# 团队已有的说明") and "没有问答自动归档" in md and "--current codex" not in md
    assert not (p2 / ".codex").exists() and not (p2 / ".claude").exists()
    # 改成 codex：AGENTS.md 那一节原地更新，其他内容不动
    kit, out = install(p2, "--agent", "codex,other")
    md = (p2 / "AGENTS.md").read_text(encoding="utf-8")
    assert md.startswith("# 团队已有的说明") and md.count("<!-- notion-project-sync -->") == 1 and "--current codex" in md
    assert "其他工具（不是 Codex）没有问答自动归档" in md and (p2 / ".codex" / "hooks.json").exists()

    p3 = tmp / "p-both"
    p3.mkdir()
    kit, out = install(p3, "--agent", "claude,codex")
    assert (p3 / ".claude" / "settings.local.json").exists() and (p3 / "CLAUDE.md").exists()
    assert (p3 / ".codex" / "hooks.json").exists() and (p3 / "AGENTS.md").exists()

    p4 = tmp / "p-bad"
    p4.mkdir()
    shutil.copytree(SKILL / "kit", p4 / "tools" / "qa_export", ignore=shutil.ignore_patterns("__pycache__"))
    r = subprocess.run([sys.executable, "-B", str(p4 / "tools" / "qa_export" / "install.py"), "--agent", "gemini"],
                       capture_output=True, text=True, env=dict(os.environ, CLAUDE_CONFIG_DIR=str(tmp / "claude-home")))
    assert r.returncode != 0 and "不认识：gemini" in (r.stdout + r.stderr)
    r = subprocess.run([sys.executable, "-B", str(p4 / "tools" / "qa_export" / "install.py"), "--agent", "codex", "--scope", "user"],
                       capture_output=True, text=True, env=dict(os.environ, CLAUDE_CONFIG_DIR=str(tmp / "claude-home")))
    assert r.returncode != 0 and "--scope user 只支持 Claude Code" in (r.stdout + r.stderr)
    print("7 安装 OK：codex（.codex/hooks.json + AGENTS.md）、other（只有 AGENTS.md）、claude,codex、重复安装、错误参数")

shutil.rmtree(tmp, ignore_errors=True)
print("全部通过")
