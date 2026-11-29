"""集中安装（--layout shared）：代码只有一份，每个项目的配置在 <中央目录>/projects/<项目>/；
以及从按项目安装（<项目>/tools/qa_export/）迁移过去。全部在临时目录里进行，不访问网络和 Notion。"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "notion-project-sync"
SETUP = SKILL / "scripts" / "setup_project.py"
KIT = SKILL / "kit"
try:
    import notion_client  # noqa: F401
except ImportError:
    print("SKIP：没有安装 notion-client")
    sys.exit(0)

tmp = Path(tempfile.mkdtemp())
CENTRAL = tmp / "central"
(CENTRAL / "projects").mkdir(parents=True)
ENV = dict(os.environ, NOTION_SYNC_CENTRAL=str(CENTRAL), NOTION_SYNC_PYTHON=sys.executable,
           CLAUDE_CONFIG_DIR=str(tmp / "claude-home"), CODEX_HOME=str(tmp / "codex-home"))
for k in ("QA_AGENTS", "QA_PROJECT_ROOT", "QA_HOME", "NOTION_TOKEN", "NOTION_PARENT_PAGE_ID"):
    ENV.pop(k, None)


def setup(*args, ok=True):
    r = subprocess.run([sys.executable, "-B", str(SETUP), *map(str, args)], capture_output=True, text=True, env=ENV)
    assert (r.returncode == 0) == ok, r.stdout + r.stderr
    return r.stdout + r.stderr


def tool(script, home, *args, stdin=None):
    return subprocess.run([sys.executable, "-B", str(KIT / script), "--home", str(home), *map(str, args)],
                          capture_output=True, text=True, env=ENV, input=stdin)


def rule(p: Path) -> str:  # 和 install.rule_path 一样：家目录外的绝对路径写成 //…
    sys.path.insert(0, str(KIT))
    import install  # noqa: E402
    return install.rule_path(p)


def new_project(name):
    p = tmp / name
    p.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(p)], check=True)
    return p


# 1) 新项目集中安装：项目里没有 tools/，配置在 <中央目录>/projects/<项目>/
A = new_project("proj-a")
out = setup(A, "--agent", "claude,codex", "--modules", "前端、后端、其他")
data = CENTRAL / "projects" / "proj-a"
assert "安装方式：集中安装" in out and not (A / "tools").exists(), out
assert stat.S_IMODE((data / ".env").stat().st_mode) == 0o600
conf = (data / "config.env").read_text(encoding="utf-8")
assert f"QA_PROJECT_ROOT={A}" in conf and "QA_AGENTS=claude,codex" in conf and "REQ_MODULES=前端、后端、其他" in conf
settings = json.loads((A / ".claude" / "settings.local.json").read_text(encoding="utf-8"))
cmd = settings["hooks"]["SessionEnd"][0]["hooks"][0]["command"]
assert cmd == f"{sys.executable} {KIT / 'qa_to_notion.py'} --home {data} --hook", cmd
assert f"Read({rule(data)}/.env)" in settings["permissions"]["deny"], settings["permissions"]["deny"]
codex_cmd = json.loads((A / ".codex" / "hooks.json").read_text(encoding="utf-8"))["hooks"]["SessionEnd"][0]["hooks"][0]["command"]
assert codex_cmd.endswith(f"--home {data} --hook"), codex_cmd
md = (A / "CLAUDE.md").read_text(encoding="utf-8")
assert "<!-- notion-record-prompt file=RECORD_PROMPT.md" in md and "<!-- /notion-record-prompt -->" in md, md
assert "\n@" not in md and "需求 / 问题 / 决策 自动记录约定" in md  # 记录约定原文写进去了，不用项目外的 @ 引入
assert f"--home {data}" in md and "tools/qa_export" not in md
for f in (A / ".claude" / "commands" / "save-qa.md", A / ".claude" / "commands" / "save-req.md", A / "AGENTS.md", data / "RECORD_PROMPT.md"):
    t = f.read_text(encoding="utf-8")
    assert "tools/qa_export" not in t and "{{" not in t, (f, t[:300])
assert "/tools/qa_export/" not in (A / ".gitignore").read_text(encoding="utf-8")
assert "已集中安装" in setup(A, "--status")
print("1 新项目集中安装 OK")

# 2) 各个脚本用 --home 都能工作
r = tool("qa_to_notion.py", data, "--dry-run")
assert r.returncode == 0 and "没有找到该项目的会话记录" in r.stdout, r.stdout + r.stderr
r = tool("qa_to_notion.py", data, "--check")
assert r.returncode != 0 and str(data / ".env") in (r.stdout + r.stderr), r.stdout + r.stderr
rec = "---\n类型: 需求\n标题: 集中安装的测试需求\n模块: 前端\n---\n## 背景\n测试。\n## 需求内容\n测试。\n## 方案要点\n无。\n## 验收标准\n通过。\n## 风险与待负责人决定\n无。\n"
r = tool("record_to_notion.py", data, "--file", "-", "--dry-run", stdin=rec)
assert r.returncode == 0 and "校验通过" in r.stdout, r.stdout + r.stderr
doc = tmp / "doc.md"
doc.write_text("# 测试文档\n\n正文。\n", encoding="utf-8")
r = tool("doc_to_notion.py", data, "--file", doc, "--parent", "aaaabbbbccccddddeeeeffff00001111", "--dry-run")
assert r.returncode == 0 and "写入预览" in r.stdout, r.stdout + r.stderr
r = subprocess.run([sys.executable, "-B", str(KIT / "code_sync.py"), "--home", str(data), str(doc), "--dry-run"],
                   capture_output=True, text=True, env=ENV, cwd=str(tmp))
assert r.returncode == 0 and "[预览]" in r.stdout, r.stdout + r.stderr
# 配置目录缺 QA_PROJECT_ROOT：说清楚，而不是悄悄用错项目
bad = tmp / "bad-home"
bad.mkdir()
r = tool("qa_to_notion.py", bad, "--dry-run")
assert r.returncode != 0 and "QA_PROJECT_ROOT" in (r.stdout + r.stderr)
print("2 --home：问答 / 记录 / 文档 / 代码同步 / 检查 OK")

# 3) 改了记录约定，重新运行一次：CLAUDE.md 里那一节跟着更新；重复运行不重复写
(data / "RECORD_PROMPT.md").write_text((data / "RECORD_PROMPT.md").read_text(encoding="utf-8") + "\n补充：测试用的新规则。\n", encoding="utf-8")
setup(A)
md = (A / "CLAUDE.md").read_text(encoding="utf-8")
assert "补充：测试用的新规则。" in md and md.count("<!-- notion-record-prompt") == 1
settings = json.loads((A / ".claude" / "settings.local.json").read_text(encoding="utf-8"))
assert len(settings["hooks"]["SessionEnd"]) == 1 and "QA_AGENTS=claude,codex" in (data / "config.env").read_text(encoding="utf-8")
print("3 记录约定同步、重复安装 OK")

# 4) 迁移：按项目安装（含自定义的记录约定、旧路径的命令和规则）→ 集中安装
B = new_project("proj-b")
setup(B, "--layout", "project", "--no-records")
old = B / "tools" / "qa_export"
(old / ".env").write_text("NOTION_TOKEN=ntn_测试用假密钥\nNOTION_PARENT_PAGE_ID=\n", encoding="utf-8")
secret = (old / ".env").read_bytes()
(old / "config.env").write_text((old / "config.env").read_text(encoding="utf-8") + "REQ_PROMPT_FILE=CUSTOM_PROMPT.md\n", encoding="utf-8")
old_cmd = f"{sys.executable} {old / 'record_to_notion.py'}"
(old / "CUSTOM_PROMPT.md").write_text(f"# 自定义记录约定\n\n查重：{old_cmd} --find \"关键词\"\n\n不记录：`tools/qa_export` 这类工具；禁止读取 `tools/qa_export/.env`。\n", encoding="utf-8")
(old / "tags.json").write_text('{"测试": ["测试"]}', encoding="utf-8")
(old / "NOTES.md").write_text("项目自己的说明\n", encoding="utf-8")
md = (B / "CLAUDE.md").read_text(encoding="utf-8")
(B / "CLAUDE.md").write_text(md + "\n<!-- standin-record -->\n## 自定义记录\n\n@tools/qa_export/CUSTOM_PROMPT.md\n", encoding="utf-8")
(B / ".gitignore").write_text((B / ".gitignore").read_text(encoding="utf-8").replace("/tools/qa_export/\n", "") + "/tools/qa_export/\n", encoding="utf-8")
assert "按项目安装" in setup(B, "--status")
out = setup(B, "--layout", "shared", "--dry-run")
assert "迁移" in out and "CUSTOM_PROMPT.md" in out and old.exists(), out
out = setup(B, "--layout", "shared")
dataB = CENTRAL / "projects" / "proj-b"
assert not (B / "tools").exists(), out
assert (dataB / ".env").read_bytes() == secret and stat.S_IMODE((dataB / ".env").stat().st_mode) == 0o600
assert (dataB / "tags.json").exists() and (dataB / "NOTES.md").exists() and not (dataB / "qa_to_notion.py").exists()
assert f"QA_PROJECT_ROOT={B}" in (dataB / "config.env").read_text(encoding="utf-8")
cp = (dataB / "CUSTOM_PROMPT.md").read_text(encoding="utf-8")
assert f"{sys.executable} {KIT / 'record_to_notion.py'} --home {dataB} --find" in cp and "tools/qa_export" not in cp, cp
mdB = (B / "CLAUDE.md").read_text(encoding="utf-8")
assert "tools/qa_export" not in mdB and f"{KIT / 'qa_to_notion.py'} --home {dataB}" in mdB, mdB
assert "<!-- notion-record-prompt file=CUSTOM_PROMPT.md" in mdB and "# 自定义记录约定" in mdB and "\n@" not in mdB
sB = json.loads((B / ".claude" / "settings.local.json").read_text(encoding="utf-8"))
assert sB["hooks"]["SessionEnd"][0]["hooks"][0]["command"] == f"{sys.executable} {KIT / 'qa_to_notion.py'} --home {dataB} --hook"
assert "Read(**/tools/qa_export/.env)" not in sB["permissions"]["deny"] and f"Read({rule(dataB)}/.env)" in sB["permissions"]["deny"]
assert "/tools/qa_export/" not in (B / ".gitignore").read_text(encoding="utf-8").splitlines()
assert list((dataB / "migration-backup").glob("*/CLAUDE.md"))
assert "已集中安装" in setup(B, "--status")
print("4 迁移 OK：配置和密钥搬走、路径改写、记录约定写进 CLAUDE.md、旧目录删除、有备份")

# 5) 同名的另一个项目用带哈希的目录；不允许装进中央目录自己
C = tmp / "other" / "proj-a"
C.mkdir(parents=True)
subprocess.run(["git", "init", "-q", str(C)], check=True)
setup(C, "--no-records")
dirs = sorted(d.name for d in (CENTRAL / "projects").iterdir())
assert len([d for d in dirs if d.startswith("proj-a")]) == 2 and any(d.startswith("proj-a-") for d in dirs), dirs
assert "在本 Skill 的仓库里" in setup(CENTRAL / "projects", ok=False)
# 迁移时目标目录里已有同名文件：停下，不覆盖
D = new_project("proj-d")
setup(D, "--layout", "project", "--no-records")
(CENTRAL / "projects" / "proj-d").mkdir()
(CENTRAL / "projects" / "proj-d" / "config.env").write_text(f"QA_PROJECT_ROOT={tmp / 'elsewhere'}\n", encoding="utf-8")
(CENTRAL / "projects" / "proj-d" / ".env").write_text("x\n", encoding="utf-8")
out = setup(D, "--layout", "shared")  # 名字被占了：换成带哈希的目录，不碰别人的
assert not (D / "tools").exists() and (CENTRAL / "projects" / "proj-d" / ".env").read_text() == "x\n"
print("5 同名项目 / 保护 OK")

shutil.rmtree(tmp, ignore_errors=True)
print("全部通过")
