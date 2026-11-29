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
def find_profile(proj: Path) -> Path | None:
    """已经集中安装过的项目：<中央目录>/projects/*/config.env 里 QA_PROJECT_ROOT 等于这个项目。"""
    if not PROJECTS.is_dir():
        return None
    for conf in sorted(PROJECTS.glob("*/config.env")):
        root = env_value(conf, "QA_PROJECT_ROOT")
        if root and Path(root).expanduser().resolve() == proj:
            return conf.parent
    return None


def new_profile(proj: Path) -> Path:
    d = PROJECTS / proj.name
    if d.exists() and env_value(d / "config.env", "QA_PROJECT_ROOT") not in ("", str(proj)):
        d = PROJECTS / f"{proj.name}-{hashlib.sha1(str(proj).encode()).hexdigest()[:6]}"  # 同名的另一个项目
    return d


def choose_layout(proj: Path, want: str) -> str:
    if want:
        if want == "shared" and not CENTRAL_OK:
            sys.exit(f"集中安装需要本 Skill 位于仓库克隆的 skills/ 目录里（或软链接到那里）：现在在 {SKILL}")
        return want
    if CENTRAL_OK and find_profile(proj):
        return "shared"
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
    files = [proj / "CLAUDE.md", proj / "AGENTS.md", proj / ".claude" / "settings.local.json", proj / ".codex" / "hooks.json"]
    files += sorted((proj / ".claude" / "commands").glob("*.md"))
    return [f for f in files if f.is_file()]


def rewrite(text: str, old: Path, data: Path, py: Path, is_json: bool) -> str:
    """把指向旧工具目录的命令和路径改成集中安装的。JSON 文件只改命令和绝对路径（禁读规则由 install.py 处理）。"""
    for s in SCRIPTS:  # 「<任意 Python> <旧目录>/<脚本>」→「<共用 Python> <Skill>/kit/<脚本> --home <配置目录>」
        script = re.escape(str(old / s))
        text = re.sub(r'(?:"[^"]+"|[^\s"`]+)\s+"?' + script + r'"?', lambda m: f"{q(py)} {q(KIT / s)} --home {q(data)}", text)
    text = text.replace(f"{old}/", f"{data}/").replace(str(old), str(data))
    if not is_json:
        text = re.sub(r"(?m)^@tools/qa_export/", f"@{data.as_posix()}/", text)
        text = text.replace("`tools/qa_export`", f"notion-project-sync（`{show(data)}`）")
        text = text.replace("tools/qa_export/", f"{show(data)}/")
    return text


def migrate(proj: Path, old: Path, data: Path, py: Path, dry: bool) -> None:
    move = sorted(f for f in old.iterdir() if f.name not in NOT_DATA)
    clash = [f.name for f in move if (data / f.name).exists()]
    targets = [f for f in integration_files(proj)
               if "tools/qa_export" in f.read_text(encoding="utf-8", errors="replace") or str(old) in f.read_text(encoding="utf-8", errors="replace")]
    texts = [data / f.name for f in move if f.suffix in (".md", ".txt")]
    print(f"- 迁移：{old} → {data}")
    print(f"  搬过去的配置和数据：{', '.join(f.name for f in move) or '无'}（.env 只移动，不显示）")
    print(f"  改写路径的文件：{', '.join(str(f.relative_to(proj)) for f in targets) or '无'}"
          f"{'；以及搬过去的 ' + ', '.join(t.name for t in texts) if texts else ''}")
    print(f"  删除：{old}（代码、旧虚拟环境）")
    if clash:
        sys.exit(f"{data} 里已经有同名文件：{', '.join(clash)}。请先手动处理，再重新运行")
    if dry:
        return
    data.mkdir(parents=True, exist_ok=True)
    backup = data / "migration-backup" / time.strftime("%Y%m%d-%H%M%S")
    for f in targets:  # 先备份项目里要改的文件
        dst = backup / f.relative_to(proj)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dst)
    for f in move:
        shutil.move(str(f), str(data / f.name))
    for f in targets + [t for t in texts if t.exists()]:
        text = f.read_text(encoding="utf-8")
        new = rewrite(text, old, data, py, f.suffix == ".json")
        if new != text:
            f.write_text(new, encoding="utf-8")
    gi = proj / ".gitignore"
    if gi.exists():
        lines = gi.read_text(encoding="utf-8").splitlines()
        if "/tools/qa_export/" in lines:
            gi.write_text("\n".join(x for x in lines if x != "/tools/qa_export/") + "\n", encoding="utf-8")
    shutil.rmtree(old)
    tools = proj / "tools"
    if tools.is_dir() and not any(tools.iterdir()):
        tools.rmdir()
    print(f"✓ 已迁移；改动前的项目文件备份在 {backup}")


# ───────────────────────── 主流程 ─────────────────────────
def status(proj: Path) -> None:
    prof = find_profile(proj) if CENTRAL_OK else None
    old = proj / "tools" / "qa_export"
    if prof:
        py = venv_python(CENTRAL / ".venv")
        home = f" --home {q(prof)}"
        print(f"已集中安装：配置目录 {prof}\n使用的工具：{env_value(prof / 'config.env', 'QA_AGENTS') or 'claude'}")
        print(f"问答归档：{q(py)} {q(KIT / 'qa_to_notion.py')}{home}\n记录：    {q(py)} {q(KIT / 'record_to_notion.py')}{home}")
        print(f"文档：    {q(py)} {q(KIT / 'doc_to_notion.py')}{home}")
    elif (old / "qa_to_notion.py").exists():
        py = venv_python(old / ".venv")
        print(f"已按项目安装：{old}\n使用的工具：{env_value(old / 'config.env', 'QA_AGENTS') or 'claude'}")
        print(f"问答归档：{q(py)} {q(old / 'qa_to_notion.py')}\n记录：    {q(py)} {q(old / 'record_to_notion.py')}")
        print(f"文档：    {q(py)} {q(old / 'doc_to_notion.py')}")
        if CENTRAL_OK:
            print("（可以加 --layout shared 迁移到集中安装）")
    else:
        print(f"还没安装。安装后的方式：{choose_layout(proj, '')}"
              + (f"（配置目录 {new_profile(proj)}）" if choose_layout(proj, '') == "shared" else f"（{old}）"))


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True)  # 和子进程的输出按顺序显示
    if sys.version_info < (3, 10):
        sys.exit(f"需要 Python 3.10 或更新（当前 {sys.version.split()[0]}）。macOS 自带的 python3 是 3.9："
                 "请安装新版 Python，再用 python3.12 之类的命令运行本脚本")
    ap = argparse.ArgumentParser(description="给项目开启 notion-project-sync（安装、升级、迁移、查看状态）")
    ap.add_argument("project", nargs="?", default=".")
    ap.add_argument("--layout", choices=["shared", "project"], default="")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--parent", default="")
    ap.add_argument("--env-from", default="")
    ap.add_argument("--agent", default="")
    ap.add_argument("--no-records", action="store_true")
    for opt in ("--dir-title", "--scope-text", "--modules", "--signals", "--excludes"):
        ap.add_argument(opt, default="")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    proj = Path(a.project).expanduser().resolve()
    if not proj.is_dir():
        sys.exit(f"项目目录不存在：{proj}")
    if proj in (Path("/"), Path.home().resolve()):
        sys.exit(f"不要装在 {proj}：请指定具体的项目目录")
    if CENTRAL_OK and (proj == CENTRAL or CENTRAL in proj.parents):
        sys.exit(f"{proj} 在本 Skill 的仓库里：请指定要开启归档的项目目录")
    if a.status:
        return status(proj)
    if a.parent and not page_id(a.parent):
        sys.exit("--parent 不是有效的 Notion 页面链接或 ID")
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
        if migrating and a.dry_run:
            migrate(proj, old, data, venv_python(venv), dry=True)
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
        if migrating:
            migrate(proj, old, data, py, dry=False)
        data.mkdir(parents=True, exist_ok=True)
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
        sys.exit("install.py 运行失败，见上面的输出")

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
