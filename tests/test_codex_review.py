"""Codex 支持的复核修正（回归测试）：新旧格式混在一个会话里、坏数据不拖垮整次同步、QA_AGENTS 开关、
被拒绝的安装不留改动、hook 后文件被移走、MCP 来源的会话、推理强度不串轮、AGENTS.md 标记保护、禁读规则。"""
import io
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
PROJ.mkdir()
SESS = CODEX / "sessions" / "2026" / "11" / "29"
SESS.mkdir(parents=True)
TS = "2026-11-29T01:00:00.000Z"


def L(kind, payload, ts=TS):
    return json.dumps({"timestamp": ts, "type": kind, "payload": payload}, ensure_ascii=False)


def ev(ptype, ts=TS, **k):
    return L("event_msg", dict(type=ptype, **k), ts)


def item(kind, ts=TS, **k):
    return ev("item_completed", ts, item=dict(type=kind, **k))


def meta(sid, source="vscode", **k):
    return L("session_meta", dict(id=sid, cwd=str(PROJ), source=source, **k))


def write(name, rows):
    f = SESS / f"rollout-2026-11-29T08-00-00-{name}.jsonl"
    f.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return f


def qa_of(f):
    return [(t["q"], t["a"]) for t in qa.parse_transcript(f)["turns"]]


# 1) 旧版本里开始、升级后续接的会话：两种格式的轮次都保留
mixed = write("mixed", [
    meta("mixed"),
    ev("task_started"), ev("user_message", "2026-01-01T00:00:00Z", message="旧问题", kind="plain"),
    ev("agent_message", message="旧回答"), ev("task_complete", last_agent_message="旧回答"),
    ev("task_started"), item("UserMessage", "2026-11-29T02:00:00Z", content=[{"type": "text", "text": "新问题"}]),
    ev("user_message", "2026-11-29T02:00:00Z", message="新问题"),  # 新版本同时写的旧事件：不能重复算
    item("AgentMessage", content=[{"type": "Text", "text": "新回答"}], phase="final_answer"),
    ev("agent_message", message="新回答"),
    ev("task_complete", last_agent_message="新回答"),
])
assert qa_of(mixed) == [("旧问题", "旧回答"), ("新问题", "新回答")], qa_of(mixed)
print("1 新旧格式混在一个会话里 OK")

# 2) 类型不对的字段：跳过，不崩溃
bad = write("bad", [
    meta("bad"),
    ev("task_started"), ev("item_completed", item="不是对象"),
    item("UserMessage", content=[{"type": "text", "text": {"不是": "字符串"}}, {"type": "text", "text": "正常的问题"}]),
    item("FileChange", changes={"a.py": {}, 5: {}}),
    ev("task_complete", last_agent_message={"不是": "字符串"}),
    ev("task_started"), item("UserMessage", content=[{"type": "text", "text": "第二问"}]),
    L("turn_context", {"model": ["x"], "effort": 3}),
    ev("task_complete", last_agent_message="第二答"),
])
assert qa_of(bad) == [("第二问", "第二答")], qa_of(bad)  # 第一轮的回答类型不对、又没有别的最终回答：不导出
# 读不了的文件在查找时就被跳过；解析时出错（例如文件刚被移走）也只跳过这一个，不影响其他会话
locked = write("locked", [meta("locked")])
locked.chmod(0)
if not os.access(locked, os.R_OK):
    assert all(f.name != locked.name for f in qa.codex_sessions(str(PROJ)))
locked.chmod(0o644)
locked.unlink()
r = subprocess.run([sys.executable, "-B", str(SKILL / "kit" / "qa_to_notion.py"), "--project", str(PROJ), "--dry-run"],
                   capture_output=True, text=True, env=dict(os.environ, QA_AGENTS="codex"))
assert r.returncode == 0 and "2 个会话，共 3 轮问答" in r.stdout, r.stdout + r.stderr
real_parse = qa.parse_transcript
qa.parse_transcript = lambda f, full=False: (_ for _ in ()).throw(ValueError("格式变了"))
assert qa.safe_parse(mixed)["turns"] == []
qa.parse_transcript = real_parse
r = subprocess.run([sys.executable, "-B", str(SKILL / "kit" / "qa_to_notion.py"), "--transcript", str(SESS / "rollout-gone.jsonl"), "--dry-run"],
                   capture_output=True, text=True, env=dict(os.environ))
assert r.returncode == 0 and "跳过无法解析的会话文件" in r.stdout, r.stdout + r.stderr
print("2 坏数据 / 解析出错只跳过一个文件 OK")

# 3) 注入内容和 MCP 来源的会话不归档；推理强度不串到下一轮
inj = write("inj", [
    meta("inj"),
    ev("task_started"), ev("user_message", message="# AGENTS.md instructions for /x\n不应导出", kind="user_instructions"),
    ev("user_message", message="<environment_context>不应导出</environment_context>"),
    ev("user_message", message="真正的问题"), ev("task_complete", last_agent_message="回答"),
])
assert qa_of(inj) == [("真正的问题", "回答")], qa_of(inj)
mcp = write("mcp", [meta("mcp", source="mcp"), ev("task_started"),
                    item("UserMessage", content=[{"type": "text", "text": "别的程序的提示"}]), ev("task_complete", last_agent_message="x")])
assert qa_of(mcp) == [] and all(f.name != mcp.name for f in qa.codex_sessions(str(PROJ)))
eff = write("eff", [
    meta("eff"),
    ev("task_started"), L("turn_context", {"model": "gpt-6", "effort": "xhigh"}),
    item("UserMessage", content=[{"type": "text", "text": "一"}]), ev("task_complete", last_agent_message="a"),
    ev("task_started"), L("turn_context", {"model": "gpt-4.1", "effort": None}),
    item("UserMessage", content=[{"type": "text", "text": "二"}]), ev("task_complete", last_agent_message="b"),
])
labels = [qa.model_label(t) for t in qa.parse_transcript(eff)["turns"]]
assert labels == ["#  Codex-GPT-6 (xhigh)", "#  Codex-GPT-4.1"], labels
print("3 注入内容 / MCP 来源 / 推理强度 OK")

# 4) QA_AGENTS：shell 里已有的 AGENTS 变量不影响；hook 按 QA_AGENTS 过滤
os.environ["AGENTS"] = "planner,coder"
os.environ["QA_AGENTS"] = ""
assert qa.qa_agents() == ["claude"]
os.environ.pop("AGENTS")
launched = []
real_popen = qa.subprocess.Popen
qa.subprocess.Popen = lambda cmd, **k: launched.append(cmd)
for agents, want in (("claude", 0), ("claude,codex", 1)):
    os.environ["QA_AGENTS"] = agents
    sys.stdin = io.StringIO(json.dumps({"hook_event_name": "SessionEnd", "transcript_path": str(eff)}))
    qa.run_hook()
    assert len(launched) == want, (agents, launched)
qa.subprocess.Popen = real_popen
os.environ["QA_AGENTS"] = "claude,codex"
print("4 QA_AGENTS 不和 AGENTS 冲突、hook 按它过滤 OK")

# 5) hook 启动后台上传之后，Codex 才把文件移到 archived_sessions：后台进程自己找回
arch = CODEX / "archived_sessions"
arch.mkdir()
gone = SESS / eff.name
shutil.move(str(eff), str(arch / eff.name))
r = subprocess.run([sys.executable, "-B", str(SKILL / "kit" / "qa_to_notion.py"), "--transcript", str(gone), "--dry-run"],
                   capture_output=True, text=True, env=dict(os.environ))
assert r.returncode == 0 and "2 轮" in r.stdout, r.stdout + r.stderr
print("5 文件被移走后续传 OK")

# 5b) 当前会话还没有完成的轮次时 --title：先记下，第一次建页时使用（以前会悄悄丢掉）
qa.time.sleep = lambda x: None
PARENT = "aaaabbbbccccddddeeeeffff00001111"
os.environ["NOTION_PARENT_PAGE_ID"] = PARENT


class Fake:
    def __init__(s):
        s.kids = {PARENT: []}; s.titles = {}
        s.pages = s; s.blocks = s; s.children = s
    def list(s, block_id, page_size=100, start_cursor=None):
        return {"results": s.kids.get(block_id, []), "has_more": False}
    def create(s, parent, properties):
        pid = f"p{len(s.titles)}"; s.titles[pid] = properties["title"][0]["text"]["content"]
        s.kids[parent["page_id"]].append({"type": "child_page", "id": pid, "child_page": {"title": s.titles[pid]}}); s.kids[pid] = []
        return {"id": pid, "url": "u"}
    def retrieve(s, page_id): return {"id": page_id, "archived": False}
    def update(s, page_id, properties=None, archived=None):
        if properties: s.titles[page_id] = properties["title"][0]["text"]["content"]
    def append(s, block_id, children, **k): s.kids[block_id] += children; return {"results": [{"id": "b"}]}


F = Fake()
st = qa.load_state()
st["pending_titles"] = {"sid-new": "Codex 实测：开启归档"}
sess = {"session_id": "sid-new", "cwd": str(PROJ), "turns": [{"key": "k1", "ts": TS, "q": "问", "a": "答", "files": [], "model": "", "thinking": False}]}
qa.upload(F, sess, st)
assert list(F.titles.values()) == ["0. Codex 实测：开启归档"], F.titles
assert "sid-new" not in st["pending_titles"] and st["pages"]["p0"]["auto"] is False
cur = write("cur", [meta("cur-1"), ev("task_started"), item("UserMessage", content=[{"type": "text", "text": "第一轮还在进行"}])])
r = subprocess.run([sys.executable, "-B", str(SKILL / "kit" / "qa_to_notion.py"), "--project", str(PROJ), "--current", "codex",
                    "--title", "我的标题", "--dry-run"], capture_output=True, text=True, env=dict(os.environ, QA_AGENTS="codex"))
assert r.returncode == 0 and "当前会话还没有可归档的轮次：标题「我的标题」（预览，没有记下）" in r.stdout, r.stdout + r.stderr
cur.unlink()
print("5b 先记下标题、第一次建页时使用 OK")

# 6) 安装相关（需要 notion-client）
try:
    import notion_client  # noqa: F401
except ImportError:
    print("6 SKIP：没有安装 notion-client")
else:
    def kit_in(proj):
        kit = proj / "tools" / "qa_export"
        if not kit.exists():
            proj.mkdir(parents=True, exist_ok=True)
            shutil.copytree(SKILL / "kit", kit, ignore=shutil.ignore_patterns("__pycache__"))
        return kit

    def install(proj, *args, **envx):
        env = dict(os.environ, CLAUDE_CONFIG_DIR=str(tmp / "claude-home"), **envx)
        env.pop("QA_AGENTS", None)
        return subprocess.run([sys.executable, "-B", str(kit_in(proj) / "install.py"), *args], capture_output=True, text=True, env=env)

    # 被拒绝的命令不改 config.env
    p = tmp / "p1"
    assert install(p).returncode == 0
    conf = kit_in(p) / "config.env"
    assert "QA_AGENTS=claude" in conf.read_text(encoding="utf-8")
    r = install(p, "--scope", "user", "--agent", "codex")
    assert r.returncode != 0 and "QA_AGENTS=claude" in conf.read_text(encoding="utf-8"), conf.read_text(encoding="utf-8")
    # config.env 里的旧值有认不出的名字：不挡住这次的 --agent
    conf.write_text(conf.read_text(encoding="utf-8").replace("QA_AGENTS=claude", "QA_AGENTS=claude,gemini"), encoding="utf-8")
    r = install(p, "--agent", "claude,codex")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "QA_AGENTS=claude,codex" in conf.read_text(encoding="utf-8")
    # 同时用 Claude Code 和 Codex：Claude Code 也禁读 Codex 的会话记录；AGENTS.md 写了 archived_sessions
    deny = json.loads((p / ".claude" / "settings.local.json").read_text(encoding="utf-8"))["permissions"]["deny"]
    assert "Read(~/.codex/sessions/**)" in deny and "Read(~/.codex/archived_sessions/**)" in deny, deny
    assert "archived_sessions" in (p / "AGENTS.md").read_text(encoding="utf-8")
    # 只用 Claude Code：不加 Codex 的规则（和旧版本一致）
    p0 = tmp / "p0"
    assert install(p0).returncode == 0
    deny0 = json.loads((p0 / ".claude" / "settings.local.json").read_text(encoding="utf-8"))["permissions"]["deny"]
    assert {"Read(~/.claude/projects/**/*.jsonl)", "Read(**/tools/qa_export/.env)"} <= set(deny0) and not any(".codex" in r for r in deny0), deny0

    # AGENTS.md 标记不成对：不动文件
    p2 = tmp / "p2"
    kit_in(p2)
    md = "# 团队说明\n<!-- notion-project-sync -->\n旧的一节（结束标记被删了）\n## 团队规则\n不要删\n"
    (p2 / "AGENTS.md").write_text(md, encoding="utf-8")
    r = install(p2, "--agent", "codex")
    assert r.returncode == 0 and "标记不成对" in r.stdout and (p2 / "AGENTS.md").read_text(encoding="utf-8") == md
    # AGENTS.md 太大：提醒 Codex 只读前 32 KiB
    p3 = tmp / "p3"
    kit_in(p3)
    (p3 / "AGENTS.md").write_text("# 很长的说明\n" + "x" * 40000 + "\n", encoding="utf-8")
    r = install(p3, "--agent", "codex")
    assert r.returncode == 0 and "超过 32 KiB" in r.stdout, r.stdout
    print("6 安装 OK：被拒绝不留改动、旧值有误不挡路、禁读 Codex 记录、标记保护、大小提醒")

shutil.rmtree(tmp, ignore_errors=True)
print("全部通过")
