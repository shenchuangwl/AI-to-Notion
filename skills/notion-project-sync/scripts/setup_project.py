#!/usr/bin/env python3
"""
setup_project.py：把 notion-project-sync 的工具包装进一个项目（或升级已装的版本）。

  python3 ~/.claude/skills/notion-project-sync/scripts/setup_project.py [项目目录] [选项]

  项目目录               默认当前目录
  --parent 页面链接       「问答汇总」页面（写入 .env 的 NOTION_PARENT_PAGE_ID）
  --env-from 路径         从另一个项目已配好的 tools/qa_export/.env 复制 NOTION_TOKEN
                          （没给 --parent 时也复制 NOTION_PARENT_PAGE_ID）；只在本项目还没填时复制，不显示内容
  --agent 工具            claude（Claude Code，默认）/ codex / other（其他支持 Agent Skills 的工具），可用逗号连写，
                          如 claude,codex（整体替换上次的选择）；不给时沿用这个项目上次安装时的选择
  --no-records            不装需求 / 问题 / 决策记录
  --dir-title / --scope-text / --modules / --signals / --excludes
                          首次安装时的记录配置，传给 install.py
  --dry-run               只显示会做什么

会做的事：复制工具到 <项目>/tools/qa_export/（.env、config.env、记录约定等本机文件不覆盖）→
建虚拟环境 .venv 并装依赖 → 填 .env → 运行 install.py（按 --agent 装 hook、命令、CLAUDE.md / AGENTS.md、.gitignore）→ 检查 Notion 连接。
密钥只在文件之间复制，不会打印出来。
"""
from __future__ import annotations

import argparse
import filecmp
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
KIT = SKILL / "kit"
KIT_FILES = ["qa_to_notion.py", "record_to_notion.py", "doc_to_notion.py", "install.py", "code_sync.py",
             "README.md", "requirements.txt", "env.example", "config.env.example", "RECORD_PROMPT.template.md",
             "claude_md_snippet.md", "claude_md_records.md", "save-qa.md", "save-req.md"]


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


def run(cmd: list[str], cwd: Path | None = None) -> int:
    print("$ " + " ".join(cmd))
    return subprocess.call(cmd, cwd=str(cwd) if cwd else None)


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True)  # 和子进程的输出按顺序显示
    if sys.version_info < (3, 10):
        sys.exit(f"需要 Python 3.10 或更新（当前 {sys.version.split()[0]}）。macOS 自带的 python3 是 3.9："
                 "请安装新版 Python，再用 python3.12 之类的命令运行本脚本")
    ap = argparse.ArgumentParser(description="把 notion-project-sync 工具包装进项目")
    ap.add_argument("project", nargs="?", default=".")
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
    if a.parent and not page_id(a.parent):
        sys.exit("--parent 不是有效的 Notion 页面链接或 ID")
    src_env = Path(a.env_from).expanduser().resolve() if a.env_from else None
    if src_env and not src_env.is_file():
        sys.exit(f"--env-from 文件不存在：{src_env}")
    dest = proj / "tools" / "qa_export"
    print(f"项目：{proj}\n工具目录：{dest}\n工具包版本来源：{KIT}")

    missing = [f for f in KIT_FILES if not (KIT / f).is_file()]
    if missing:  # 例如上传到 claude.ai 时丢了文件：宁可停下，也不装半套
        sys.exit(f"工具包不完整，缺少：{', '.join(missing)}（{KIT}）。请重新上传或复制完整的 Skill 目录")
    changed = [f for f in KIT_FILES if not (dest / f).exists() or not filecmp.cmp(KIT / f, dest / f, shallow=False)]
    print(f"- 复制 / 更新 {len(changed)} 个文件：{', '.join(changed) or '无'}")
    if a.dry_run:
        print("（预览，未改动）")
        return
    dest.mkdir(parents=True, exist_ok=True)
    for f in changed:
        shutil.copy2(KIT / f, dest / f)

    venv = dest / ".venv"
    py = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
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
        if run([str(py), "-m", "pip", "install", "-q", "-r", str(dest / "requirements.txt")]) != 0:
            sys.exit("安装 notion-client 失败，请检查网络（能否访问 PyPI）后重新运行本命令")

    env = dest / ".env"
    if not env.exists():
        shutil.copy(dest / "env.example", env)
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

    inst = [str(py), str(dest / "install.py")]
    if a.agent:
        inst += ["--agent", a.agent]
    if a.no_records:
        inst.append("--no-records")
    for opt in ("dir_title", "scope_text", "modules", "signals", "excludes"):
        if getattr(a, opt):
            inst += [f"--{opt.replace('_', '-')}", getattr(a, opt)]
    if run(inst) != 0:
        sys.exit("install.py 运行失败，见上面的输出")

    agents = [x for x in re.split(r"[,，、\s]+", env_value(dest / "config.env", "QA_AGENTS").lower()) if x] or ["claude"]
    ready = env_value(env, "NOTION_TOKEN") and env_value(env, "NOTION_PARENT_PAGE_ID")
    print("\n===== 检查 =====")
    if not ready:
        need = [k for k in ("NOTION_TOKEN", "NOTION_PARENT_PAGE_ID") if not env_value(env, k)]
        print(f"Notion 还没配置：请在 {env} 填写 {'、'.join(need)}，然后再运行一次本命令完成检查")
        return
    ok = run([str(py), str(dest / "qa_to_notion.py"), "--check"]) == 0
    if not a.no_records:
        ok = run([str(py), str(dest / "record_to_notion.py"), "--check"]) == 0 and ok
    if not ok:
        print("\n✗ 安装好了，但 Notion 检查没通过，见上面的输出。改好 .env 或页面授权后重新运行本命令。")
        sys.exit(1)
    print("\n✓ 安装完成，Notion 连接正常。")
    if "claude" in agents or "codex" in agents:
        print(f"补传历史会话：先 {py} {dest / 'qa_to_notion.py'} --dry-run 看数量（「待上传」是还没传过的轮次），确认后去掉 --dry-run")
    if "claude" in agents:
        print("Claude Code：重新加载窗口（VS Code：Developer: Reload Window），hook 和命令才生效。")
    if "codex" in agents:
        print("Codex：先信任这个项目（第一次打开时答应信任提示，或 codex exec --trust），再运行 /hooks 审核并信任"
              " SessionEnd hook（qa_to_notion.py --hook），之后会话结束才会自动归档。")
    if agents == ["other"]:
        print("其他工具：没有问答自动归档；记录和文档按 AGENTS.md 里的约定使用。")


if __name__ == "__main__":
    main()
