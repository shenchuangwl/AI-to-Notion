#!/usr/bin/env python3
"""
setup_project.py：给一个项目开启 notion-project-sync（或升级、迁移、查看状态）。

  python3 <Skill 目录>/scripts/setup_project.py [项目目录] [选项]

两种安装方式（--layout）：
  shared   集中安装：代码只有一份（就是本 Skill 的 kit/），运行环境共用 <中央目录>/.venv，
           每个项目的配置和密钥放在 <中央目录>/projects/<项目名>/，项目里只写 hook、命令和约定。
           <中央目录> 是本 Skill 所在的仓库克隆（skills/notion-project-sync 往上两级）。
  project  按项目安装：把工具包复制到 <项目>/tools/qa_export/（代码、虚拟环境、配置都在项目里）。
  不写时：项目已经集中安装过 → shared；项目里已有 tools/qa_export → project；
          <中央目录>/projects/ 存在 → shared；否则 project。
  已按项目安装的项目加 --layout shared：迁移到集中安装（配置和密钥搬过去、改写项目里的路径、删掉 tools/qa_export）。

  项目目录               默认当前目录
  --status                只显示这个项目装在哪里、用什么命令，不做改动
  --list                  列出 <中央目录>/projects/ 下集中安装的全部项目
  --parent 页面链接       「问答汇总」页面（写入 .env 的 NOTION_PARENT_PAGE_ID）
  --env-from 路径         从另一个已配好的 .env 复制 NOTION_TOKEN（没给 --parent 时也复制 NOTION_PARENT_PAGE_ID）；
                          只在本项目还没填时复制，不显示内容
  --agent 工具            claude（Claude Code，默认）/ codex / other（其他支持 Agent Skills 的工具），可用逗号连写，
                          如 claude,codex（整体替换上次的选择）；不给时沿用这个项目上次安装时的选择
  --no-records            不装需求 / 问题 / 决策记录
  --dir-title / --scope-text / --modules / --signals / --excludes
                          首次安装时的记录配置，传给 install.py
  --dry-run               只显示会做什么

密钥只在文件之间复制或移动，不会打印出来。
"""
from __future__ import annotations

import argparse
import filecmp
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent  # 软链接会被解析到真实位置
KIT = SKILL / "kit"
CENTRAL = Path(os.environ.get("NOTION_SYNC_CENTRAL") or SKILL.parent.parent)  # 仓库根目录：skills/notion-project-sync 往上两级
CENTRAL_OK = bool(os.environ.get("NOTION_SYNC_CENTRAL")) or (SKILL.parent.name == "skills" and (CENTRAL / "tools" / "build_zip.py").is_file())
PROJECTS = CENTRAL / "projects"
KIT_FILES = ["qa_to_notion.py", "record_to_notion.py", "doc_to_notion.py", "install.py", "code_sync.py",
             "README.md", "requirements.txt", "env.example", "config.env.example", "RECORD_PROMPT.template.md",
             "claude_md_snippet.md", "claude_md_records.md", "save-qa.md", "save-req.md"]
SCRIPTS = ("qa_to_notion.py", "record_to_notion.py", "doc_to_notion.py", "code_sync.py", "install.py")
NOT_DATA = set(KIT_FILES) | {".venv", "__pycache__", ".env.example"}  # 迁移时不搬的（代码、模板、旧环境）


def env_value(path: Path, key: str) -> str:
    if not path.exists():
        return ""
    for line in path.read_text(encoding="utf-8").splitlines():
        k, sep, v = line.strip().partition("=")
        if sep and k.strip() == key:  # 也认得「KEY = value」
            return v.strip().strip('"').strip("'")
    return ""


def set_env(path: Path, key: str, value: str) -> None:
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    for i, line in enumerate(lines):
        k, sep, _ = line.strip().partition("=")
        if sep and k.strip() == key:
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(path, 0o600)


def page_id(value: str) -> str:
    v = (value or "").strip().split("?")[0].split("#")[0]
    m = re.search(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", v)
    if m:
        return m.group(0).replace("-", "").lower()
    ids = re.findall(r"(?<![0-9a-fA-F])[0-9a-fA-F]{32}(?![0-9a-fA-F])", v)
    return ids[-1].lower() if ids else ""


def run(cmd: list[str], cwd: Path | None = None, env: dict | None = None) -> int:
    print("$ " + " ".join(cmd))
    return subprocess.call(cmd, cwd=str(cwd) if cwd else None, env=env)


def q(p) -> str:
    s = str(p)
    return f'"{s}"' if " " in s else s


def show(p: Path) -> str:
    p = Path(p).resolve()
    try:
        return "~/" + p.relative_to(Path.home().resolve()).as_posix()
    except ValueError:
        return p.as_posix()


def venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


# ───────────────────────── 集中安装：项目 ↔ 配置目录 ─────────────────────────
PY_TOKEN = r'(?:"[^"]*python[^"/\\]*"|[^\s"`(\[]*python[\d.]*(?:\.exe)?)'   # 命令里的 Python（不吞掉 Bash( 之类的前缀）
BOUND = r'(?=[\s"`)\]:,;]|$)'


def hook_commands(proj: Path) -> list[str]:
    """项目里已有的、我们的 hook 命令（Claude Code 和 Codex）。"""
    out = []
    for f in (proj / ".claude" / "settings.local.json", proj / ".codex" / "hooks.json"):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        groups = (data.get("hooks") or {}).get("SessionEnd") if isinstance(data, dict) else None
        for g in groups if isinstance(groups, list) else []:
            for h in (g.get("hooks") if isinstance(g, dict) else None) or []:
                cmd = str(h.get("command", "")) if isinstance(h, dict) else ""
                if "qa_to_notion.py" in cmd:
                    out.append(cmd)
    return out


CMD_RE = re.compile(r'("[^"]*(?:qa|record|doc)_to_notion\.py"|[^\s"`(]*(?:qa|record|doc)_to_notion\.py)\s+--home\s+("([^"]+)"|([^\s"`]+))')


def hook_profile(proj: Path) -> tuple[Path | None, Path | None]:
    """从项目里已有的命令认出集中安装：先看 hook，再看 CLAUDE.md / AGENTS.md（--agent other 时没有 hook）。
    返回（配置目录，管理它的 setup_project.py）。"""
    texts = hook_commands(proj)
    for f in (proj / "CLAUDE.md", proj / "AGENTS.md"):
        try:
            texts.append(f.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            pass
    for t in texts:
        m = CMD_RE.search(t)
        if m:
            kit = Path(m.group(1).strip('"')).expanduser().parent
            return Path(m.group(3) or m.group(4)).expanduser(), kit.parent / "scripts" / "setup_project.py"
    return None, None


def hooked_commands(proj: Path) -> tuple[str, str, str]:
    """项目 hook 里的（Python，kit 目录，--home）；没有就是空字符串。"""
    for cmd in hook_commands(proj):
        m = re.search(r'("[^"]+"|\S+)\s+("[^"]*qa_to_notion\.py"|\S*qa_to_notion\.py)', cmd)  # 前面可能还有 nice 之类的前缀
        home = re.search(r'--home\s+("([^"]+)"|(\S+))', cmd)
        if m:
            return (m.group(1).strip('"'), str(Path(m.group(2).strip('"')).parent),
                    (home.group(2) or home.group(3)) if home else "")
    return "", "", ""


def find_profile(proj: Path) -> Path | None:
    """已经集中安装过的项目：先按 config.env 的 QA_PROJECT_ROOT 找；找不到再看项目 hook 里的 --home（项目移动过）。"""
    if PROJECTS.is_dir():
        for conf in sorted(PROJECTS.glob("*/config.env")):
            root = env_value(conf, "QA_PROJECT_ROOT")
            if root and Path(root).expanduser().resolve() == proj:
                return conf.parent
    home, _ = hook_profile(proj)  # 项目移动过：hook 里的 --home 还指着原来的配置
    if home and (home / "config.env").is_file() and home.resolve().parent == PROJECTS.resolve():
        root = env_value(home / "config.env", "QA_PROJECT_ROOT")
        if not root or not Path(root).expanduser().is_dir():  # 原来的项目目录还在 = 这是复制来的项目，不接管别人的配置
            return home.resolve()
    return None


def new_profile(proj: Path) -> Path:
    d = PROJECTS / proj.name
    if d.exists() and env_value(d / "config.env", "QA_PROJECT_ROOT") not in ("", str(proj)):
        d = PROJECTS / f"{proj.name}-{hashlib.sha1(str(proj).encode()).hexdigest()[:6]}"  # 同名的另一个项目
    return d


def choose_layout(proj: Path, want: str) -> str:
    home, other_setup = hook_profile(proj)
    if (home and other_setup and other_setup.is_file() and (home / "config.env").is_file()
            and other_setup.resolve() != Path(__file__).resolve()
            and not (CENTRAL_OK and home.resolve().parent == PROJECTS.resolve())):
        # 项目是用另一份（集中目录里的）Skill 装的；这一份是副本（例如 claude.ai 同步下来的）
        sys.exit(f"这个项目已经集中安装（配置目录 {home}）。请用那一份的安装脚本：python3 {other_setup} {proj}")
    if want == "shared" and not CENTRAL_OK:
        sys.exit(f"集中安装需要本 Skill 位于仓库克隆的 skills/ 目录里（或软链接到那里）：现在在 {SKILL}")
    if CENTRAL_OK and find_profile(proj):
        if want == "project":
            sys.exit("这个项目已经集中安装：不支持改回按项目安装（会出现两套配置）。如确实需要，请先手动移除集中安装")
        return "shared"
    if want:
        return want
    if (proj / "tools" / "qa_export" / "qa_to_notion.py").exists():
        return "project"
    return "shared" if CENTRAL_OK and PROJECTS.is_dir() else "project"


def ensure_venv(venv: Path, requirements: Path) -> Path:
    if os.environ.get("NOTION_SYNC_PYTHON"):  # 用现成的 Python（已装 notion-client），不建虚拟环境；测试用
        return Path(os.environ["NOTION_SYNC_PYTHON"])
    py = venv_python(venv)
    quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if py.exists() and subprocess.call([str(py), "-m", "pip", "--version"], **quiet) != 0:
        print("- 虚拟环境不完整（没有 pip），重新创建")
        shutil.rmtree(venv, ignore_errors=True)
    elif py.exists() and subprocess.call([str(py), "-c", "import sys; sys.exit(sys.version_info < (3, 10))"], **quiet) != 0:
        print("- 虚拟环境的 Python 低于 3.10，用当前的 Python 重新创建")
        shutil.rmtree(venv, ignore_errors=True)
    if not py.exists():
        if run([sys.executable, "-m", "venv", str(venv)]) != 0:
            shutil.rmtree(venv, ignore_errors=True)  # 删掉半成品，装好 venv 模块后重跑即可
            sys.exit("创建虚拟环境失败：Ubuntu 请先 sudo apt install python3-venv，然后重新运行本命令")
    if subprocess.call([str(py), "-c", "import notion_client"], **quiet) != 0:
        if run([str(py), "-m", "pip", "install", "-q", "-r", str(requirements)]) != 0:
            sys.exit("安装 notion-client 失败，请检查网络（能否访问 PyPI）后重新运行本命令")
    return py


# ───────────────────────── 迁移：按项目安装 → 集中安装 ─────────────────────────
def integration_files(proj: Path) -> list[Path]:
    files = [proj / "CLAUDE.md", proj / "CLAUDE.local.md", proj / "AGENTS.md",
             proj / ".claude" / "settings.local.json", proj / ".claude" / "settings.json", proj / ".codex" / "hooks.json"]
    for d in ("commands", "agents"):
        files += sorted((proj / ".claude" / d).rglob("*.md"))
    return [f for f in files if f.is_file()]


def rewrite_text(text: str, old: Path, data: Path, py: Path, is_json: bool = False) -> str:
    """把指向旧工具目录的命令和路径改成集中安装的：代码 → Skill 的 kit/，Python → 共用的，其余 → 配置目录。"""
    rel = r'(?<![\w./~-])(?:\./)?tools/qa_export/'
    interp = r'(?:(?:(?<![\w./~-])(?:\./)?tools/qa_export/\.venv/bin/python3?|' + re.escape(str(old / ".venv")) + r'/bin/python3?|'\
             + PY_TOKEN + r')(?:\s+-[A-Za-z]+)*\s+)?'                         # 可选的解释器（可带 -I 之类的参数）
    for s in SCRIPTS:  # 「[<Python>] <旧目录>/<脚本>」→「<共用 Python> <kit>/<脚本> --home <配置目录>」
        new = f"{q(py)} {q(KIT / s)} --home {q(data)}"
        script = r'(?:"?' + re.escape(str(old / s)) + r'"?|' + rel + re.escape(s) + r')'
        text = re.sub(interp + script + BOUND, lambda m: new, text)
    for f in KIT_FILES:  # 其他地方提到的代码文件（说明、模板）：指向 kit/
        if f in SCRIPTS:
            continue
        text = re.sub(re.escape(str(old / f)) + BOUND, lambda m: str(KIT / f), text)
        text = re.sub(rel + re.escape(f) + BOUND, lambda m: str(KIT / f), text)
    text = re.sub(re.escape(str(old / ".venv")) + r'/bin/python3?' + BOUND, lambda m: q(py), text)
    text = re.sub(re.escape(str(old)) + r'(?=[/\\"`\s)\]]|$)', lambda m: str(data), text)  # 其余绝对路径 → 配置目录
    if is_json:  # 权限规则里的相对路径不改（改成单斜杠的绝对路径会被 Claude Code 当成相对项目）
        return text
    text = re.sub(r'(?m)^@(?:\./)?tools/qa_export/', lambda m: f"@{data.as_posix()}/", text)
    text = re.sub(r'(?<![\w./~-])`(?:\./)?tools/qa_export`', lambda m: f"notion-project-sync（`{show(data)}`）", text)
    return re.sub(rel, lambda m: f"{show(data)}/", text)


def rewrite_json(obj, fn):
    if isinstance(obj, str):
        return fn(obj)
    if isinstance(obj, list):
        return [rewrite_json(x, fn) for x in obj]
    if isinstance(obj, dict):
        return {k: rewrite_json(v, fn) for k, v in obj.items()}
    return obj


def rewrite_file(text: str, is_json: bool, fn) -> str:
    """JSON 文件先解析再逐个字符串改写（路径里有空格、引号也不会把 JSON 弄坏）；没有字符串变化就原样返回。"""
    if not is_json:
        return fn(text)
    obj = json.loads(text)
    new = rewrite_json(obj, fn)
    return text if new == obj else json.dumps(new, ensure_ascii=False, indent=2) + "\n"


def project_refs(proj: Path, needles: list[str], skip: list[Path]) -> list[str]:
    """项目里（git 跟踪的和未跟踪未忽略的文件）还提到旧路径的地方：只列出来，请用户自己看。"""
    try:
        r = subprocess.run(["git", "-C", str(proj), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                           capture_output=True, timeout=60)
        names = [n for n in r.stdout.decode("utf-8", "replace").split("\0") if n] if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        names = None
    if names is None:  # 不是 git 仓库：直接走目录（跳过常见的大目录）
        names = []
        for root, dirs, files in os.walk(proj):
            dirs[:] = [d for d in dirs if d not in (".git", "node_modules", ".venv", "venv", "__pycache__")]
            names += [str(Path(root, f).relative_to(proj)) for f in files]
            if len(names) > 20000:
                break
    hits = []
    for n in names:
        f = proj / n
        if any(f == x or x in f.parents for x in skip) or not f.is_file() or f.stat().st_size > 2_000_000:
            continue
        try:
            t = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if any(x in t for x in needles):
            hits.append(n)
    return hits[:50]


def plan_migration(proj: Path, old: Path, data: Path, py: Path) -> dict:
    tools = proj / "tools"
    if old.is_symlink() or tools.is_symlink() or old.resolve() != (proj.resolve() / "tools" / "qa_export"):
        sys.exit(f"{old} 是软链接（或在软链接目录里）：不能迁移。请先把它换成真实的目录，或直接集中安装")
    move = sorted(f for f in old.iterdir() if f.name not in NOT_DATA)
    clash = [f.name for f in move if (data / f.name).exists()]
    if clash:
        sys.exit(f"{data} 里已经有同名文件：{', '.join(clash)}。请先手动处理，再重新运行")
    modified = [f for f in KIT_FILES if (old / f).is_file() and not filecmp.cmp(KIT / f, old / f, shallow=False)]
    fn = lambda t: rewrite_text(t, old, data, py)
    fj = lambda t: rewrite_text(t, old, data, py, is_json=True)
    writes, skipped, leftover = {}, [], []
    for f in integration_files(proj):  # 项目里要改的文件：先在内存里算好、检查过
        try:
            text = f.read_text(encoding="utf-8")
            new = rewrite_file(text, f.suffix == ".json", fj if f.suffix == ".json" else fn)
        except (UnicodeDecodeError, ValueError) as e:
            if "tools/qa_export" in f.read_text(encoding="utf-8", errors="replace") or str(old) in f.read_text(encoding="utf-8", errors="replace"):
                skipped.append(f"{f.relative_to(proj)}（{type(e).__name__}）")
            continue
        if new != text:
            writes[f] = new
        if "tools/qa_export" in new or str(old) in new:  # 改写不了的写法（例如 $CLAUDE_PROJECT_DIR/tools/qa_export）
            leftover.append(str(f.relative_to(proj)))
    moved_texts = {}
    for top in move:  # 搬过去的文本文件（记录约定、config.env 里的路径值，子目录里的也算）
        for f in ([top] if top.is_file() else sorted(top.rglob("*"))):
            if not f.is_file() or not (f.suffix in (".md", ".txt") or f.name == "config.env"):
                continue
            try:
                text = f.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                skipped.append(f"{f.relative_to(old)}（不是 UTF-8）")
                continue
            if fn(text) != text:
                moved_texts[str(f.relative_to(old))] = fn(text)
    others = leftover + project_refs(proj, [str(old), "tools/qa_export"], [old, proj / ".gitignore"] + list(writes) + integration_files(proj))
    return {"old": old, "data": data, "move": move, "modified": modified, "writes": writes,
            "moved_texts": moved_texts, "skipped": skipped, "others": others}


def print_plan(proj: Path, plan: dict) -> None:
    print(f"- 迁移：{plan['old']} → {plan['data']}")
    print(f"  搬过去的配置和数据：{', '.join(f.name for f in plan['move']) or '无'}（.env 只移动，不显示）")
    print(f"  改写路径的文件：{', '.join(str(f.relative_to(proj)) for f in plan['writes']) or '无'}"
          f"{'；以及搬过去的 ' + ', '.join(plan['moved_texts']) if plan['moved_texts'] else ''}")
    if plan["modified"]:
        print(f"  ! 和当前工具包不同的代码文件（会备份后删除）：{', '.join(plan['modified'])}")
    if plan["skipped"]:
        print(f"  ! 读不了、没有改写的文件（请迁移后手动改）：{', '.join(plan['skipped'])}")
    if plan["others"]:
        print(f"  ! 项目里还有这些文件提到旧路径（不自动改，请自己看）：{', '.join(plan['others'])}")
    print(f"  删除：{plan['old']}（代码、旧虚拟环境；在安装成功之后才删）")


def apply_migration(proj: Path, plan: dict) -> Path:
    """搬配置、改写路径；中途出错就全部恢复原样。旧目录留到安装成功后再删（finish_migration）。"""
    old, data = plan["old"], plan["data"]
    made_data = not data.exists()
    data.mkdir(parents=True, exist_ok=True)
    made_conf = not (data / "config.env").exists() and not (old / "config.env").exists()
    backup = data / "migration-backup" / time.strftime("%Y%m%d-%H%M%S")
    for f in list(plan["writes"]) + [old / m for m in plan["modified"]] + [old / n for n in plan["moved_texts"]]:  # noqa: E501
        dst = backup / f.relative_to(proj)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dst)
    moved, written = [], []
    try:
        for f in plan["move"]:
            shutil.move(str(f), str(data / f.name))
            moved.append(f)
        for name, text in plan["moved_texts"].items():
            tmp = data / (name + ".migrating")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, data / name)
        set_env(data / "config.env", "QA_PROJECT_ROOT", str(proj))  # 马上记下属于哪个项目
        os.chmod(data / "config.env", 0o644)
        for f, text in plan["writes"].items():
            written.append(f)  # 先记下：写到一半失败也要从备份还原
            tmp = f.with_name(f.name + ".migrating")
            tmp.write_text(text, encoding="utf-8")
            shutil.copymode(f, tmp)
            os.replace(tmp, f)
    except Exception as e:
        problems = []
        for f in moved:  # 搬回去；改写过的文本文件用备份还原成原样
            try:
                shutil.move(str(data / f.name), str(f))
            except OSError as x:
                problems.append(f"{f.name}：{x}")
        for name in plan["moved_texts"]:
            try:
                if (old / name).exists():
                    shutil.copy2(backup / (old / name).relative_to(proj), old / name)
            except OSError as x:
                problems.append(f"{name}：{x}")
        for f in written:
            try:
                shutil.copy2(backup / f.relative_to(proj), f)
            except OSError as x:
                problems.append(f"{f.relative_to(proj)}：{x}")
        if not problems and made_conf:
            (data / "config.env").unlink(missing_ok=True)
        if not problems and made_data:
            shutil.rmtree(data, ignore_errors=True)  # 原样都恢复了：这次新建的配置目录（连同备份）不再需要
        if problems:
            print(f"✗ 迁移中途出错（{type(e).__name__}: {e}），恢复时又有问题，请按备份 {backup} 手动处理：{'；'.join(problems)}")
        else:
            print(f"✗ 迁移中途出错（{type(e).__name__}: {e}），已经恢复原样；{plan['old']} 没有动")
        sys.exit(1)
    gi = proj / ".gitignore"
    if gi.exists():
        lines = gi.read_text(encoding="utf-8").splitlines()
        if "/tools/qa_export/" in lines:
            gi.write_text("\n".join(x for x in lines if x != "/tools/qa_export/") + "\n", encoding="utf-8")
    print(f"✓ 配置已搬到 {data}；改动前的项目文件备份在 {backup}")
    return backup


def finish_migration(proj: Path, old: Path) -> None:
    shutil.rmtree(old)
    tools = proj / "tools"
    if tools.is_dir() and not any(tools.iterdir()):
        tools.rmdir()
    print(f"✓ 已删除 {old}")
    print("! 这个会话里已经加载的 CLAUDE.md / AGENTS.md 还是旧路径：本会话剩下的操作请用 --status 给出的新命令；"
          "重新加载窗口后，在新会话里说一次「存一下问答」，把这个会话补齐")


def replace_in(files: list[Path], pairs: list[tuple[str, str]], project_opt: tuple[str, str] | None = None) -> list[Path]:
    """把文件里的旧路径换成新的（JSON 安全；作为完整参数出现时，路径里有空格会加引号）。返回改过的文件。"""
    def fn(t: str) -> str:
        if project_opt:
            o, n = project_opt
            t = re.sub(r'--project\s+"?' + re.escape(o) + r'"?(?=[\s`)]|$)', lambda m: f"--project {q(n)}", t)
        for o, n in sorted(pairs, key=lambda x: -len(x[0])):
            t = re.sub(r'"' + re.escape(o) + r'"', lambda m: q(n) if " " in n else f'"{n}"', t)
            t = re.sub(re.escape(o) + r'(?=[\s`)\]]|$)', lambda m: q(n), t)          # 完整的参数
            t = re.sub(re.escape(o) + r'(?=[/\\])', lambda m: n, t)                    # 路径的前缀
        return t
    changed = []
    for f in files:
        try:
            text = f.read_text(encoding="utf-8")
            new = rewrite_file(text, f.suffix == ".json", fn)
        except (UnicodeDecodeError, ValueError, OSError):
            continue
        if new != text:
            f.write_text(new, encoding="utf-8")
            changed.append(f)
    return changed


def profile_texts(data: Path) -> list[Path]:
    return [f for f in sorted(data.glob("*")) if f.is_file() and f.suffix in (".md", ".txt")]


def update_moved_root(proj: Path, data: Path) -> None:
    """项目移动或改名过：把配置里的 QA_PROJECT_ROOT、项目文件和配置目录里记录约定中的旧项目路径改成现在的。"""
    old_root = env_value(data / "config.env", "QA_PROJECT_ROOT")
    if not old_root or Path(old_root).expanduser().resolve() == proj or Path(old_root).expanduser().is_dir():
        return  # 原来的目录还在：不是移动（复制来的项目会另建配置目录）
    replace_in(integration_files(proj) + profile_texts(data), [(old_root, str(proj))], (old_root, str(proj)))
    set_env(data / "config.env", "QA_PROJECT_ROOT", str(proj))
    os.chmod(data / "config.env", 0o644)
    print(f"✓ 项目从 {old_root} 移到了 {proj}：已更新配置和项目文件里的路径")


def retarget(proj: Path, data: Path, py: Path) -> None:
    """项目里的命令指向的 Python / kit / 配置目录和现在的不同（中央目录移动过、项目是复制来的）：改成现在的。"""
    old_py, old_kit, old_home = hooked_commands(proj)
    pairs = []
    if old_kit and Path(old_kit).expanduser().resolve() != KIT.resolve() and not Path(old_kit).expanduser().is_dir():
        pairs.append((old_kit, str(KIT)))
    if old_home and Path(old_home).expanduser().resolve() != data.resolve():
        pairs.append((old_home, str(data)))
        if Path(old_home).expanduser().is_dir():
            print(f"! 这个项目的命令指向另一个项目的配置目录 {old_home}（项目是复制来的？）：已改成它自己的 {data}")
    if old_py and Path(old_py).expanduser() != py and not Path(old_py).expanduser().exists():
        pairs.append((old_py, str(py)))
    if pairs and replace_in(integration_files(proj), pairs):
        print("✓ 已把项目里指向旧位置的命令改成现在的：" + "；".join(f"{o} → {n}" for o, n in pairs))


# ───────────────────────── 主流程 ─────────────────────────
def commands(py: Path, code: Path, home: str) -> list[str]:
    return [f"{label}{q(py)} {q(code / name)}{home}" for label, name in
            (("问答归档：", "qa_to_notion.py"), ("记录：    ", "record_to_notion.py"),
             ("文档：    ", "doc_to_notion.py"), ("代码同步：", "code_sync.py"))]


def status(proj: Path) -> None:
    prof = find_profile(proj) if CENTRAL_OK else None
    old = proj / "tools" / "qa_export"
    home, other_setup = hook_profile(proj)
    if prof:
        root = env_value(prof / "config.env", "QA_PROJECT_ROOT")
        if root and Path(root).expanduser().resolve() != proj:
            print(f"! 项目已从 {root} 移到这里：请重新运行一次安装命令（会自动更新路径），在那之前下面的命令和 hook 都会报错")
        print(f"已集中安装：配置目录 {prof}\n使用的工具：{env_value(prof / 'config.env', 'QA_AGENTS') or 'claude'}")
        print("\n".join(commands(venv_python(CENTRAL / ".venv"), KIT, f" --home {q(prof)}")))
    elif home:
        print(f"已集中安装（配置目录 {home}），但不是用这一份 Skill 装的：请用 python3 {other_setup} {proj} --status")
    elif (old / "qa_to_notion.py").exists():
        print(f"已按项目安装：{old}\n使用的工具：{env_value(old / 'config.env', 'QA_AGENTS') or 'claude'}")
        print("\n".join(commands(venv_python(old / ".venv"), old, "")))
        if CENTRAL_OK:
            print("（可以加 --layout shared 迁移到集中安装，先用 --dry-run 看计划）")
    else:
        how = choose_layout(proj, "")
        print(f"还没安装。安装后的方式：{how}" + (f"（配置目录 {new_profile(proj)}）" if how == "shared" else f"（{old}）"))


def list_profiles() -> None:
    if not (CENTRAL_OK and PROJECTS.is_dir()):
        print("没有集中安装的项目（本 Skill 不在仓库克隆里，或 <中央目录>/projects/ 不存在）")
        return
    rows = [(d.name, env_value(d / "config.env", "QA_PROJECT_ROOT"), env_value(d / "config.env", "QA_AGENTS") or "claude")
            for d in sorted(PROJECTS.iterdir()) if (d / "config.env").is_file()]
    for name, root, agents in rows:
        flag = "" if root and Path(root).is_dir() else "  ← 项目目录不存在（移动过？在新位置重新运行安装）"
        print(f"{name}：{root or '（没有 QA_PROJECT_ROOT）'} ｜ {agents}{flag}")
    print(f"共 {len(rows)} 个项目；升级代码：cd {CENTRAL} && git pull，然后对每个项目再运行一次安装命令")


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True)  # 和子进程的输出按顺序显示
    if sys.version_info < (3, 10):
        sys.exit(f"需要 Python 3.10 或更新（当前 {sys.version.split()[0]}）。macOS 自带的 python3 是 3.9："
                 "请安装新版 Python，再用 python3.12 之类的命令运行本脚本")
    ap = argparse.ArgumentParser(description="给项目开启 notion-project-sync（安装、升级、迁移、查看状态）")
    ap.add_argument("project", nargs="?", default=".")
    ap.add_argument("--layout", choices=["shared", "project"], default="")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--parent", default="")
    ap.add_argument("--env-from", default="")
    ap.add_argument("--agent", default="")
    ap.add_argument("--no-records", action="store_true")
    for opt in ("--dir-title", "--scope-text", "--modules", "--signals", "--excludes"):
        ap.add_argument(opt, default="")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.list:
        return list_profiles()

    proj = Path(a.project).expanduser().resolve()
    if not proj.is_dir():
        sys.exit(f"项目目录不存在：{proj}")
    if proj in (Path("/"), Path.home().resolve()):
        sys.exit(f"不要装在 {proj}：请指定具体的项目目录")
    if CENTRAL_OK and (proj == CENTRAL or CENTRAL in proj.parents):
        sys.exit(f"{proj} 在本 Skill 的仓库里：请指定要开启归档的项目目录")
    old_dir = proj / "tools" / "qa_export"
    if old_dir.is_symlink() or (proj / "tools").is_symlink() or (old_dir.exists() and old_dir.resolve() != proj / "tools" / "qa_export"):
        sys.exit(f"{old_dir} 是软链接（或在软链接目录里）：会装到别的项目里去。请先把它换成真实的目录，或删掉它再集中安装")
    if a.status:
        return status(proj)
    if a.parent and not page_id(a.parent):
        sys.exit("--parent 不是有效的 Notion 页面链接或 ID")
    bad = [x for x in re.split(r"[,，、\s]+", a.agent.strip().lower()) if x and x not in ("claude", "codex", "other")]
    if bad:  # 在动手（尤其是迁移）之前就检查
        sys.exit(f"--agent 只能是 claude / codex / other（可用逗号连写），不认识：{', '.join(bad)}")
    src_env = Path(a.env_from).expanduser().resolve() if a.env_from else None
    if src_env and not src_env.is_file():
        sys.exit(f"--env-from 文件不存在：{src_env}")
    missing = [f for f in KIT_FILES if not (KIT / f).is_file()]
    if missing:  # 例如上传到 claude.ai 时丢了文件：宁可停下，也不装半套
        sys.exit(f"工具包不完整，缺少：{', '.join(missing)}（{KIT}）。请重新上传或复制完整的 Skill 目录")

    layout = choose_layout(proj, a.layout)
    old = proj / "tools" / "qa_export"
    if layout == "shared":
        data = find_profile(proj) or new_profile(proj)
        code, venv = KIT, CENTRAL / ".venv"
        print(f"项目：{proj}\n安装方式：集中安装\n配置目录：{data}\n代码：{KIT}（升级：在 {CENTRAL} 里 git pull）")
        migrating = (old / "qa_to_notion.py").exists()
        plan = plan_migration(proj, old, data, venv_python(venv)) if migrating else None
        if plan:
            print_plan(proj, plan)
    else:
        data = code = old
        venv = old / ".venv"
        print(f"项目：{proj}\n安装方式：按项目安装\n工具目录：{old}\n工具包版本来源：{KIT}")
        changed = [f for f in KIT_FILES if not (old / f).exists() or not filecmp.cmp(KIT / f, old / f, shallow=False)]
        print(f"- 复制 / 更新 {len(changed)} 个文件：{', '.join(changed) or '无'}")
    if a.dry_run:
        print("（预览，未改动）")
        return

    if layout == "shared":
        py = ensure_venv(venv, KIT / "requirements.txt")
        if plan:
            if py != venv_python(venv):  # 用的不是默认的共用 Python：按实际的重新算一遍
                plan = plan_migration(proj, old, data, py)
            apply_migration(proj, plan)
        elif (data / "config.env").exists():
            update_moved_root(proj, data)
        data.mkdir(parents=True, exist_ok=True)
        retarget(proj, data, py)
    else:
        old.mkdir(parents=True, exist_ok=True)
        for f in changed:
            shutil.copy2(KIT / f, old / f)
        py = ensure_venv(venv, old / "requirements.txt")

    env = data / ".env"
    if not env.exists():
        shutil.copy(KIT / "env.example", env)
        os.chmod(env, 0o600)
    if src_env:
        if env_value(env, "NOTION_TOKEN"):
            print("- 本项目 .env 已有 NOTION_TOKEN，没有从 --env-from 复制（要替换，先清空 .env 里这一行再运行）")
        elif env_value(src_env, "NOTION_TOKEN"):
            set_env(env, "NOTION_TOKEN", env_value(src_env, "NOTION_TOKEN"))
            print(f"- 已从 {src_env} 复制 NOTION_TOKEN（未显示）")
        else:
            print(f"- {src_env} 里没有 NOTION_TOKEN，没有复制")
        if not a.parent:
            if env_value(env, "NOTION_PARENT_PAGE_ID"):
                print("- 本项目 .env 已有 NOTION_PARENT_PAGE_ID，保持不变（要换页面请用 --parent）")
            elif env_value(src_env, "NOTION_PARENT_PAGE_ID"):
                set_env(env, "NOTION_PARENT_PAGE_ID", env_value(src_env, "NOTION_PARENT_PAGE_ID"))
                print("- 已复制 NOTION_PARENT_PAGE_ID（与来源项目共用同一个「问答汇总」页面）")
    if a.parent:
        set_env(env, "NOTION_PARENT_PAGE_ID", page_id(a.parent))
        print(f"- NOTION_PARENT_PAGE_ID = {page_id(a.parent)}")

    home = ["--home", str(data)] if layout == "shared" else []
    child_env = dict(os.environ, QA_PROJECT_ROOT=str(proj)) if layout == "shared" else None
    inst = [str(py), str(code / "install.py")] + home
    if a.agent:
        inst += ["--agent", a.agent]
    if a.no_records:
        inst.append("--no-records")
    for opt in ("dir_title", "scope_text", "modules", "signals", "excludes"):
        if getattr(a, opt):
            inst += [f"--{opt.replace('_', '-')}", getattr(a, opt)]
    if run(inst, env=child_env) != 0:
        sys.exit("install.py 运行失败，见上面的输出" + (f"；{old} 先保留着，修好后重新运行本命令即可完成迁移" if layout == "shared" and plan else ""))
    if layout == "shared" and plan:
        finish_migration(proj, old)

    agents = [x for x in re.split(r"[,，、\s]+", env_value(data / "config.env", "QA_AGENTS").lower()) if x] or ["claude"]
    ready = env_value(env, "NOTION_TOKEN") and env_value(env, "NOTION_PARENT_PAGE_ID")
    qa_cmd = f"{q(py)} {q(code / 'qa_to_notion.py')}{' --home ' + q(data) if home else ''}"
    print("\n===== 检查 =====")
    if not ready:
        need = [k for k in ("NOTION_TOKEN", "NOTION_PARENT_PAGE_ID") if not env_value(env, k)]
        print(f"Notion 还没配置：请在 {env} 填写 {'、'.join(need)}，然后再运行一次本命令完成检查")
        return
    ok = run([str(py), str(code / "qa_to_notion.py")] + home + ["--check"], env=child_env) == 0
    if not a.no_records:
        ok = run([str(py), str(code / "record_to_notion.py")] + home + ["--check"], env=child_env) == 0 and ok
    if not ok:
        print("\n✗ 安装好了，但 Notion 检查没通过，见上面的输出。改好 .env 或页面授权后重新运行本命令。")
        sys.exit(1)
    print("\n✓ 安装完成，Notion 连接正常。")
    if "claude" in agents or "codex" in agents:
        print(f"补传历史会话：先 {qa_cmd} --dry-run 看数量（「待上传」是还没传过的轮次），确认后去掉 --dry-run")
    if "claude" in agents:
        print("Claude Code：重新加载窗口（VS Code：Developer: Reload Window），hook 和命令才生效。")
    if "codex" in agents:
        print("Codex：先信任这个项目（第一次打开时答应信任提示，或 codex exec --trust），再运行 /hooks 审核并信任"
              " SessionEnd hook（qa_to_notion.py --hook），之后会话结束才会自动归档。")
    if agents == ["other"]:
        print("其他工具：没有问答自动归档；记录和文档按 AGENTS.md 里的约定使用。")


if __name__ == "__main__":
    main()
