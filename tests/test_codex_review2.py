"""Codex 支持第二轮复核的修正（回归测试）。"""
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
CLAUDE = tmp / "claude-home"
os.environ.update(CLAUDE_CONFIG_DIR=str(CLAUDE), CODEX_HOME=str(CODEX), QA_AGENTS="claude,codex")
sys.path.insert(0, str(SKILL / "kit"))
import qa_to_notion as qa  # noqa: E402
import install as inst  # noqa: E402  只用 rule_path / show_path 算预期的路径写法

PROJ = tmp / "proj"
PROJ.mkdir()
SESS = CODEX / "sessions" / "2026" / "11" / "29"
SESS.mkdir(parents=True)
TS = "2026-11-29T01:00:00.000Z"
L = lambda kind, payload: json.dumps({"timestamp": TS, "type": kind, "payload": payload}, ensure_ascii=False)
ev = lambda ptype, **k: L("event_msg", dict(type=ptype, **k))
item = lambda kind, **k: ev("item_completed", item=dict(type=kind, **k))
user = lambda text: item("UserMessage", content=[{"type": "text", "text": text}] if text else [{"type": "local_image", "path": "/x.png"}])
meta = lambda sid, cwd=PROJ, **k: L("session_meta", dict(id=sid, cwd=str(cwd) if isinstance(cwd, Path) else cwd, source="vscode", **k))


def write(name, rows, where=SESS):
    f = where / f"rollout-2026-11-29T08-00-00-{name}.jsonl"
    f.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return f


qa_of = lambda f: [(t["q"], t["a"]) for t in qa.parse_transcript(f)["turns"]]

# 1) 被中断的一轮之后，用户只发了图片（或 /review）：回答不能算到被中断的问题上
img = write("img", [meta("img"), ev("task_started"), user("帮我看看这个报错"), item("AgentMessage", content=[{"type": "Text", "text": "先看看"}], phase="commentary"),
                    ev("turn_aborted"), ev("task_started"), user(""), ev("task_complete", last_agent_message="截图里是一只猫。")])
assert qa_of(img) == [], qa_of(img)
rev = write("rev", [meta("rev"), ev("task_started"), user("问G"), ev("turn_aborted"),
                    ev("task_started"), ev("entered_review_mode"), ev("task_complete", last_agent_message="审查结果：没问题")])
assert qa_of(rev) == [], qa_of(rev)
cont = write("cont", [meta("cont"), ev("task_started"), user("真的续跑"), ev("turn_aborted"), ev("task_started"), ev("task_complete", last_agent_message="续跑完成")])
assert qa_of(cont) == [("真的续跑", "续跑完成")]
print("1 中断后只发图片 / review 不串到上一问；真正的续跑照常 OK")

# 2) 别的项目里有一个 session_meta 格式奇怪的文件：查找不崩溃，只跳过它
other = tmp / "other"
other.mkdir()
write("odd1", [L("session_meta", ["x"])])
write("odd2", [meta("odd2", cwd={"path": "/elsewhere"})])
write("odd3", [meta("odd3", cwd=5)])
names = {f.name for f in qa.find_transcripts(str(PROJ))}
assert not any("odd" in n for n in names) and any("cont" in n for n in names), names
print("2 奇怪的 session_meta 不拖垮查找 OK")

# 3) 等锁期间文件被移到 archived_sessions：解析时再找一次
arch = CODEX / "archived_sessions"
arch.mkdir()
moved = SESS / cont.name
shutil.move(str(cont), str(arch / cont.name))
assert qa.safe_parse(moved)["turns"][0]["a"] == "续跑完成"
shutil.move(str(arch / cont.name), str(cont))
print("3 解析时找回被移走的文件 OK")

# 4) --dry-run 不写 ~/.claude/ 下的锁文件；QA_AGENTS 里没有 codex 时 --current codex 不归档
lock = CLAUDE / "qa_notion.lock"
r = subprocess.run([sys.executable, "-B", str(SKILL / "kit" / "qa_to_notion.py"), "--project", str(PROJ), "--dry-run"],
                   capture_output=True, text=True, env=dict(os.environ))
assert r.returncode == 0 and not lock.exists(), (r.stdout + r.stderr, lock.exists())
r = subprocess.run([sys.executable, "-B", str(SKILL / "kit" / "qa_to_notion.py"), "--project", str(PROJ), "--current", "codex",
                    "--title", "x", "--dry-run"], capture_output=True, text=True, env=dict(os.environ, QA_AGENTS="claude"))
assert "QA_AGENTS 里没有 codex" in r.stdout, r.stdout + r.stderr
# --agents 覆盖 config.env（全局 hook 用）
launched = []
real = qa.subprocess.Popen
qa.subprocess.Popen = lambda cmd, **k: launched.append(cmd)
os.environ["QA_AGENTS"] = "codex"
qa.AGENTS_OVERRIDE = "claude"
claude_t = tmp / "c.jsonl"
claude_t.write_text(json.dumps({"type": "user", "cwd": str(PROJ), "sessionId": "S", "message": {"role": "user", "content": "hi"}}) + "\n")
sys.stdin = __import__("io").StringIO(json.dumps({"transcript_path": str(claude_t)}))
qa.run_hook()
assert launched, "--agents claude 应覆盖 QA_AGENTS=codex"
qa.subprocess.Popen, qa.AGENTS_OVERRIDE = real, ""
os.environ["QA_AGENTS"] = "claude,codex"
print("4 预览不写锁、--current 按 QA_AGENTS、--agents 覆盖 OK")

# 5) 安装（需要 notion-client）
try:
    import notion_client  # noqa: F401
except ImportError:
    print("5 SKIP：没有安装 notion-client")
else:
    def kit_in(proj):
        kit = proj / "tools" / "qa_export"
        if not kit.exists():
            proj.mkdir(parents=True, exist_ok=True)
            shutil.copytree(SKILL / "kit", kit, ignore=shutil.ignore_patterns("__pycache__"))
        return kit

    def install(proj, *args, **envx):
        env = dict(os.environ, **envx)
        env.pop("QA_AGENTS", None)
        r = subprocess.run([sys.executable, "-B", str(kit_in(proj) / "install.py"), *args], capture_output=True, text=True, env=env)
        assert r.returncode == 0, r.stdout + r.stderr
        return r.stdout

    # 第一次安装：不说「从 Claude Code 换成」；升级补配置项时不带文件开头的总说明
    p = tmp / "p1"
    out = install(p, "--agent", "codex")
    assert "使用的工具：Codex" in out and "→" not in out.split("使用的工具")[1].splitlines()[0], out
    conf = kit_in(p) / "config.env"
    text = conf.read_text(encoding="utf-8").replace("QA_AGENTS=codex\n", "")
    conf.write_text(text, encoding="utf-8")
    install(p)
    added = conf.read_text(encoding="utf-8").split("升级时补充的新配置项")[1]
    assert "QA_AGENTS=" in added and "每行「名称=值」" not in added, added

    # .codex/hooks.json 坏了：不崩溃、给出提示，.gitignore 照样写好
    p2 = tmp / "p2"
    (p2 / ".codex").mkdir(parents=True)
    (p2 / ".codex" / "hooks.json").write_text("{坏的 JSON", encoding="utf-8")
    out = install(p2, "--agent", "codex")
    assert "无法解析" in out and (p2 / ".codex" / "hooks.json").read_text(encoding="utf-8") == "{坏的 JSON"
    assert "/tools/qa_export/" in (p2 / ".gitignore").read_text(encoding="utf-8")

    # 去掉一个 hook 还在的工具：明确提醒；AGENTS.md 那一节随之去掉
    p3 = tmp / "p3"
    install(p3, "--agent", "claude,codex")
    md = (p3 / "AGENTS.md").read_text(encoding="utf-8")
    assert "只在 Codex 里" in md and "在 Claude Code 里" in md
    out = install(p3, "--agent", "claude")
    assert "Codex 的 hook 还在" in out and "--agent claude,codex" in out, out
    assert "notion-project-sync" not in (p3 / "AGENTS.md").read_text(encoding="utf-8")

    # codex,other：给其他工具单独一条，不让它运行 --current codex
    p4 = tmp / "p4"
    install(p4, "--agent", "codex,other", "--no-records")
    md = (p4 / "AGENTS.md").read_text(encoding="utf-8")
    assert "其他工具（不是 Codex）没有问答自动归档，不要运行 `--current codex`；完整记录文档照常可用" in md, md

    # CRLF 的 AGENTS.md：保留换行符
    p5 = tmp / "p5"
    kit_in(p5)
    (p5 / "AGENTS.md").write_bytes("# 团队说明\r\n规则一\r\n".encode("utf-8"))
    install(p5, "--agent", "codex")
    raw = (p5 / "AGENTS.md").read_bytes().decode("utf-8")
    assert raw.startswith("# 团队说明\r\n规则一\r\n") and "\n" not in raw.replace("\r\n", ""), repr(raw[:80])

    # QA_AGENTS 里全是认不出的名字：提示并改正
    p6 = tmp / "p6"
    install(p6)
    c6 = kit_in(p6) / "config.env"
    c6.write_text(c6.read_text(encoding="utf-8").replace("QA_AGENTS=claude", "QA_AGENTS=gemini"), encoding="utf-8")
    out = install(p6)
    assert "没有认得的工具" in out and "QA_AGENTS=claude" in c6.read_text(encoding="utf-8")

    # 旧版本写的 CLAUDE.md / RECORD_PROMPT.md 没提 Codex：提醒补上；自定义 CODEX_HOME 也写进禁读规则
    p7 = tmp / "p7"
    out = install(p7, "--agent", "claude,codex")
    assert "旧版本" not in out, out  # 新装的文件已经写了真实目录，不该提醒
    shown = inst.show_path(CODEX)
    for f in (p7 / "CLAUDE.md", kit_in(p7) / "RECORD_PROMPT.md"):
        f.write_text(f.read_text(encoding="utf-8").replace(f"{shown}/", "~/.xx/"), encoding="utf-8")
    out = install(p7, "--agent", "claude,codex")
    assert "CLAUDE.md 里的问答归档约定是旧版本写的" in out and "RECORD_PROMPT.md 是旧版本生成的" in out, out
    deny = json.loads((p7 / ".claude" / "settings.local.json").read_text(encoding="utf-8"))["permissions"]["deny"]
    assert f"Read({inst.rule_path(CODEX)}/sessions/**)" in deny and "Read(~/.codex/sessions/**)" in deny, deny  # 家目录外写成 //…
    assert f"Read({inst.rule_path(CLAUDE / 'projects')}/**/*.jsonl)" in deny, deny  # CLAUDE_CONFIG_DIR 下的会话记录
    for cmd in ("save-qa.md", "save-req.md"):
        assert f"{inst.show_path(CLAUDE)}/projects/" in (p7 / ".claude" / "commands" / cmd).read_text(encoding="utf-8"), cmd

    # --scope user：不改项目的 QA_AGENTS，全局 hook 写死 --agents claude
    p8 = tmp / "p8"
    install(p8, "--agent", "codex")
    c8 = (kit_in(p8) / "config.env").read_text(encoding="utf-8")
    install(p8, "--scope", "user")
    assert (kit_in(p8) / "config.env").read_text(encoding="utf-8") == c8
    g = json.loads((CLAUDE / "settings.json").read_text(encoding="utf-8"))
    assert g["hooks"]["SessionEnd"][0]["hooks"][0]["command"].endswith("--hook --agents claude")
    print("5 安装 OK：首装提示、升级补项、坏 JSON、去掉工具的提醒、按工具标明、CRLF、旧约定提醒、CODEX_HOME、--scope user")

# 6) 收尾复核：IDE 上下文不进问题、预览不改状态文件、Python 版本检查、填写提示、AGENTS.md 措辞
ide = write("ide", [meta("ide"), ev("task_started"),
                    user("# Context from my IDE setup:\n## Active file: /x/secret.py\n## Active selection of the file:\nAPI_KEY=1\n## Open tabs:\n- a: /x/a.py\n## My request for Codex:\n这个函数为什么慢？"),
                    ev("task_complete", last_agent_message="因为循环里查数据库。"),
                    ev("task_started"), user("# Context from my IDE setup:\n## Active file: /x/only.py\n"), ev("task_complete", last_agent_message="x")])
assert qa_of(ide) == [("这个函数为什么慢？", "因为循环里查数据库。")], qa_of(ide)
cli = write("cli", [meta("cli"), ev("task_started"), user("背景：接口很慢\n## My request:\n帮我优化"), ev("task_complete", last_agent_message="好")])
assert qa_of(cli) == [("背景：接口很慢\n## My request:\n帮我优化", "好")], qa_of(cli)  # 普通提问里的同名标题不截
interim = write("interim", [meta("interim"), ev("task_started"), user("改一下"),
                            item("AgentMessage", content=[{"type": "Text", "text": "先改了 a.py"}], phase="final_answer"),
                            ev("turn_aborted"), ev("task_started"), ev("task_complete", last_agent_message="a.py 和 b.py 都改好了")])
assert qa_of(interim) == [("改一下", "a.py 和 b.py 都改好了")], qa_of(interim)  # 续跑的最终回答优先于中断前的中间回复
aborted_only = write("ab", [meta("ab"), ev("task_started"), user("问"),
                            item("AgentMessage", content=[{"type": "Text", "text": "中间回复"}], phase="final_answer"), ev("turn_aborted"),
                            ev("task_started"), user("下一问"), ev("task_complete", last_agent_message="下一答")])
assert qa_of(aborted_only) == [("问", "中间回复"), ("下一问", "下一答")], qa_of(aborted_only)
state = CLAUDE / "qa_notion_state.json"
state.write_text("{坏了", encoding="utf-8")
r = subprocess.run([sys.executable, "-B", str(SKILL / "kit" / "qa_to_notion.py"), "--project", str(PROJ), "--dry-run"],
                   capture_output=True, text=True, env=dict(os.environ))
assert r.returncode == 0 and state.read_text(encoding="utf-8") == "{坏了" and not list(CLAUDE.glob("*.corrupt-*.json")), r.stdout + r.stderr
assert qa.load_state()["version"] == 2 and list(CLAUDE.glob("qa_notion_state.corrupt-*.json"))  # 非预览：坏文件留作备份
r = subprocess.run([sys.executable, "-c", "import sys, runpy; sys.version_info = (3, 9, 6); sys.argv = ['setup_project.py', '--help'];"
                    f"runpy.run_path({str(SKILL / 'scripts' / 'setup_project.py')!r}, run_name='__main__')"], capture_output=True, text=True)
assert r.returncode != 0 and "需要 Python 3.10" in (r.stdout + r.stderr), r.stdout + r.stderr
print("6 IDE 上下文 / 预览不改状态 / Python 版本检查 OK")
try:
    import notion_client  # noqa: F401
except ImportError:
    pass
else:
    p9 = tmp / "p9"
    out = install(p9, "--agent", "claude,other")
    md = (p9 / "AGENTS.md").read_text(encoding="utf-8")
    assert "按 CLAUDE.md 里的约定。" in md and "上面 Codex" not in md and "其他工具（不是 Claude Code）没有问答自动归档" in md, md
    assert "NOTION_TOKEN（内部集成的密钥，ntn_ 开头）" in out and "（「问答汇总」页面链接）；" not in out.split("NOTION_TOKEN")[1][:40], out
    print("6b AGENTS.md 措辞 / 填写提示 OK")

shutil.rmtree(tmp, ignore_errors=True)
print("全部通过")
