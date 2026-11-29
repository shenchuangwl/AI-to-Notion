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


def env_root(d: Path) -> str:
    for line in (d / "config.env").read_text(encoding="utf-8").splitlines():
        if line.startswith("QA_PROJECT_ROOT="):
            return line.split("=", 1)[1]
    return ""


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
assert f"Read({rule(CENTRAL / 'projects')}/**/.env)" in settings["permissions"]["deny"], settings["permissions"]["deny"]  # 挡住所有项目的 .env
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
assert "Read(**/tools/qa_export/.env)" not in sB["permissions"]["deny"] and f"Read({rule(CENTRAL / 'projects')}/**/.env)" in sB["permissions"]["deny"]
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

# 6) 复核修正：路径里有空格时 JSON 仍然合法；Bash(...) 规则的前缀不被吞掉；改写失败时恢复原样；
#    改回按项目安装被拒绝；副本 Skill 认得出集中安装；项目移动后自动更新路径；--list
SP = tmp / "central with space"
(SP / "projects").mkdir(parents=True)
ENV2 = dict(ENV, NOTION_SYNC_CENTRAL=str(SP))
def setup2(*args, ok=True):
    r = subprocess.run([sys.executable, "-B", str(SETUP), *map(str, args)], capture_output=True, text=True, env=ENV2)
    assert (r.returncode == 0) == ok, r.stdout + r.stderr
    return r.stdout + r.stderr
E = new_project("proj-e")
setup(E, "--layout", "project", "--agent", "claude,codex", "--no-records")
oldE = E / "tools" / "qa_export"
st = json.loads((E / ".claude" / "settings.local.json").read_text(encoding="utf-8"))
st.setdefault("permissions", {}).setdefault("allow", []).append(f"Bash({sys.executable} {oldE / 'record_to_notion.py'}:*)")
(E / ".claude" / "settings.local.json").write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
(oldE / "custom.md").write_text("改过的说明\n", encoding="utf-8")
(oldE / "qa_to_notion.py").write_text((oldE / "qa_to_notion.py").read_text(encoding="utf-8") + "\n# 本地改动\n", encoding="utf-8")
out = setup2(E, "--layout", "shared", "--dry-run")
assert "和当前工具包不同的代码文件" in out and "qa_to_notion.py" in out, out
setup2(E, "--layout", "shared")
dataE = SP / "projects" / "proj-e"
sE = json.loads((E / ".claude" / "settings.local.json").read_text(encoding="utf-8"))  # 必须仍是合法 JSON
cE = json.loads((E / ".codex" / "hooks.json").read_text(encoding="utf-8"))
assert f'--home "{dataE}"' in sE["hooks"]["SessionEnd"][0]["hooks"][0]["command"], sE
assert f'--home "{dataE}"' in cE["hooks"]["SessionEnd"][0]["hooks"][0]["command"], cE
allow = sE["permissions"]["allow"][-1]
assert allow.startswith("Bash(") and "record_to_notion.py" in allow and "tools/qa_export" not in allow, allow
assert list((dataE / "migration-backup").glob("*/tools/qa_export/qa_to_notion.py")), "改过的代码文件要备份"
assert not (E / "tools").exists()
assert "这个项目已经集中安装：不支持改回" in setup2(E, "--layout", "project", ok=False)
# 改写过程中出错：恢复原样，旧目录和密钥都还在
F = new_project("proj-f")
setup(F, "--layout", "project", "--no-records")
oldF = F / "tools" / "qa_export"
(oldF / ".env").write_text("NOTION_TOKEN=ntn_另一个假密钥\n", encoding="utf-8")
(oldF / "MY_PROMPT.md").write_text(f"命令：{sys.executable} {oldF / 'record_to_notion.py'} --find x\n", encoding="utf-8")
md = F / "CLAUDE.md"
md_before = md.read_text(encoding="utf-8")
(F / ".claude").chmod(0o555)  # .claude/ 里写不进去：CLAUDE.md 已改写之后，apply_migration 中途失败
out = setup(F, "--layout", "shared", ok=False)
(F / ".claude").chmod(0o755)
assert md.read_text(encoding="utf-8") == md_before  # 已改写的 CLAUDE.md 也还原了
assert "已经恢复原样" in out and (oldF / ".env").read_text(encoding="utf-8").startswith("NOTION_TOKEN=ntn_另一个假密钥"), out
assert not (CENTRAL / "projects" / "proj-f" / ".env").exists()
assert str(oldF / "record_to_notion.py") in (oldF / "MY_PROMPT.md").read_text(encoding="utf-8")  # 搬回的约定文件是原样
# 用 Skill 的副本（不在仓库克隆里）运行：认得出项目已经集中安装，不会当成没装、重新按项目装
copy = tmp / "skill-copy" / "notion-project-sync"
shutil.copytree(SKILL, copy, ignore=shutil.ignore_patterns("__pycache__"))
ENV3 = {k: v for k, v in ENV.items() if k != "NOTION_SYNC_CENTRAL"}
r = subprocess.run([sys.executable, "-B", str(copy / "scripts" / "setup_project.py"), str(A), "--status"], capture_output=True, text=True, env=ENV3)
assert "已集中安装" in r.stdout and str(SETUP) in r.stdout, r.stdout + r.stderr
r = subprocess.run([sys.executable, "-B", str(copy / "scripts" / "setup_project.py"), str(A)], capture_output=True, text=True, env=ENV3)
assert r.returncode != 0 and "已经集中安装" in (r.stdout + r.stderr) and not (A / "tools").exists(), r.stdout + r.stderr
# 项目移动：hook 里的 --home 认出原来的配置，路径改成新的
A2 = tmp / "moved" / "proj-a"
A2.parent.mkdir()
shutil.move(str(A), str(A2))
r = tool("qa_to_notion.py", data, "--dry-run")
assert r.returncode != 0 and "项目移动或改名" in (r.stdout + r.stderr), r.stdout + r.stderr
out = setup(A2)
assert "项目从" in out and f"QA_PROJECT_ROOT={A2}" in (data / "config.env").read_text(encoding="utf-8"), out
assert str(tmp / "proj-a") + "/" not in (A2 / "CLAUDE.md").read_text(encoding="utf-8")
assert len([d for d in (CENTRAL / "projects").iterdir() if d.name.startswith("proj-a")]) == 2  # 没有多出一份配置
out = setup("--list")
assert "proj-a：" in out and "proj-b：" in out and "共 " in out, out
# 手改过、仍然有效的 hook 命令不被覆盖
sA = json.loads((A2 / ".claude" / "settings.local.json").read_text(encoding="utf-8"))
sA["hooks"]["SessionEnd"][0]["hooks"][0]["command"] = "nice -n 10 " + sA["hooks"]["SessionEnd"][0]["hooks"][0]["command"]
(A2 / ".claude" / "settings.local.json").write_text(json.dumps(sA), encoding="utf-8")
setup(A2)
assert json.loads((A2 / ".claude" / "settings.local.json").read_text(encoding="utf-8"))["hooks"]["SessionEnd"][0]["hooks"][0]["command"].startswith("nice -n 10 ")
# CLAUDE.md 里的记录约定标记不成对：不动它
mdA = (A2 / "CLAUDE.md").read_text(encoding="utf-8").replace("<!-- /notion-record-prompt -->", "")
(A2 / "CLAUDE.md").write_text(mdA, encoding="utf-8")
out = setup(A2)
assert "标记不成对" in out and (A2 / "CLAUDE.md").read_text(encoding="utf-8") == mdA
print("6 复核修正 OK：空格路径、Bash 前缀、出错恢复、拒绝改回、副本识别、项目移动、--list、保留手改命令、标记保护")

# 7) 第二轮复核：软链接、只有 AGENTS.md 的集中安装、各种命令写法、JSON 不乱改、非 git 项目、复制的项目、
#    中央目录移动、项目移到带空格的路径、hook 里的 $CLAUDE_PROJECT_DIR、kit 里不带 --home
# 软链接的 tools/qa_export：拒绝（按项目安装也不行）
L = new_project("proj-link")
(L / "tools").mkdir()
(L / "tools" / "qa_export").symlink_to(oldF)
assert "是软链接" in setup(L, "--layout", "project", ok=False)
# 只用 --agent other 集中安装（没有 hook）：副本也认得出
O = new_project("proj-other")
setup(O, "--agent", "other")
r = subprocess.run([sys.executable, "-B", str(copy / "scripts" / "setup_project.py"), str(O), "--status"], capture_output=True, text=True, env=ENV3)
assert "已集中安装" in r.stdout, r.stdout + r.stderr
# 各种命令写法：没有解释器、解释器带参数、相对路径带 ./；改不了的写法要报告；没提到旧路径的 JSON 不动
G = new_project("proj-g")
setup(G, "--layout", "project", "--no-records")
oldG = G / "tools" / "qa_export"
md = G / "CLAUDE.md"
md.write_text(md.read_text(encoding="utf-8") + f"\n- 记录：`{oldG / 'record_to_notion.py'} --find x`\n- 文档：`python3 -I {oldG / 'doc_to_notion.py'} --file d.md`\n"
              "- 检查：`./tools/qa_export/.venv/bin/python ./tools/qa_export/qa_to_notion.py --check`\n- 变量：`\"$CLAUDE_PROJECT_DIR\"/tools/qa_export/x`\n", encoding="utf-8")
team = G / ".claude" / "settings.json"
team.write_text('{\n    "env": {"A": "b"}\n}', encoding="utf-8")
(oldG / "config.env").write_text((oldG / "config.env").read_text(encoding="utf-8") + f"QA_TAGS_FILE={oldG / 'mytags.json'}\n", encoding="utf-8")
(oldG / "mytags.json").write_text("{}", encoding="utf-8")
out = setup(G, "--layout", "shared", "--dry-run")
assert "CLAUDE.md" in out.split("项目里还有这些文件提到旧路径")[1], out  # $CLAUDE_PROJECT_DIR 那一行改不了：要报告
setup(G, "--layout", "shared")
dataG = CENTRAL / "projects" / "proj-g"
mdG = (G / "CLAUDE.md").read_text(encoding="utf-8")
for sname in ("record_to_notion.py", "doc_to_notion.py", "qa_to_notion.py"):
    assert f"{sys.executable} {KIT / sname} --home {dataG}" in mdG, (sname, mdG[-800:])
assert "python3 -I" not in mdG and team.read_text(encoding="utf-8") == '{\n    "env": {"A": "b"}\n}'
assert f"QA_TAGS_FILE={dataG / 'mytags.json'}" in (dataG / "config.env").read_text(encoding="utf-8")
# 不是 git 仓库的项目：也能扫描到提到旧路径的文件
N = tmp / "proj-nogit"
N.mkdir()
setup(N, "--layout", "project", "--no-records")
(N / "runbook.md").write_text(f"检查：{N / 'tools' / 'qa_export' / '.venv' / 'bin' / 'python'} x\n", encoding="utf-8")
assert "runbook.md" in setup(N, "--layout", "shared", "--dry-run")
# 复制的项目：不接管原项目的配置，给自己新建一份
X = tmp / "proj-x"
shutil.copytree(A2, X)
out = setup(X, "--no-records")
assert "复制来的" in out, out
assert env_root(data) == str(A2) and f"--home {data}" not in (X / ".claude" / "settings.local.json").read_text(encoding="utf-8")
# 中央目录移动过：hook 指着不存在的旧位置 → 照常重装，并把命令改成现在的
sx = (X / ".claude" / "settings.local.json").read_text(encoding="utf-8")
(X / ".claude" / "settings.local.json").write_text(sx.replace(str(KIT), "/gone/central/skills/notion-project-sync/kit"), encoding="utf-8")
mx = (X / "CLAUDE.md").read_text(encoding="utf-8")
(X / "CLAUDE.md").write_text(mx.replace(str(KIT), "/gone/central/skills/notion-project-sync/kit"), encoding="utf-8")
out = setup(X, "--no-records")
assert "/gone/central" not in (X / "CLAUDE.md").read_text(encoding="utf-8") and "/gone/central" not in (X / ".claude" / "settings.local.json").read_text(encoding="utf-8"), out
# 项目移到带空格的路径：--project 加引号；配置目录里的记录约定也更新；--status 先提示
A3 = tmp / "moved again" / "proj-a"
A3.parent.mkdir()
shutil.move(str(A2), str(A3))
assert "移到这里" in setup(A3, "--status")
setup(A3)
assert f'--project "{A3}"' in (A3 / "CLAUDE.md").read_text(encoding="utf-8")
assert str(A2) not in (data / "RECORD_PROMPT.md").read_text(encoding="utf-8")
# 按项目安装时 hook 用 $CLAUDE_PROJECT_DIR（用户手改、有效）：保留
H = new_project("proj-h")
setup(H, "--layout", "project", "--no-records")
sh = json.loads((H / ".claude" / "settings.local.json").read_text(encoding="utf-8"))
sh["hooks"]["SessionEnd"][0]["hooks"][0]["command"] = '"$CLAUDE_PROJECT_DIR"/tools/qa_export/.venv/bin/python "$CLAUDE_PROJECT_DIR"/tools/qa_export/qa_to_notion.py --hook'
(H / ".claude" / "settings.local.json").write_text(json.dumps(sh), encoding="utf-8")
setup(H, "--no-records")
assert "$CLAUDE_PROJECT_DIR" in json.loads((H / ".claude" / "settings.local.json").read_text(encoding="utf-8"))["hooks"]["SessionEnd"][0]["hooks"][0]["command"]
# 集中安装在用时，在 Skill 的 kit 里直接运行、不带 --home：报错，不悄悄用错目录
r = subprocess.run([sys.executable, "-B", str(KIT / "record_to_notion.py"), "--list"], capture_output=True, text=True, env=ENV)
assert r.returncode != 0 and "--home" in (r.stdout + r.stderr), r.stdout + r.stderr
print("7 第二轮复核修正 OK")

shutil.rmtree(tmp, ignore_errors=True)
print("全部通过")
