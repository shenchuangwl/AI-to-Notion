#!/usr/bin/env python3
"""
install.py：安装「Claude Code 问答 → Notion」归档（工具放在 <项目>/tools/qa_export/）。

  <venv>/bin/python tools/qa_export/install.py                # 只对当前项目生效（默认）
  <venv>/bin/python tools/qa_export/install.py --no-records   # 不装需求 / 问题 / 决策记录
  <venv>/bin/python tools/qa_export/install.py --scope user   # 对本机所有项目生效（只装问答归档）

用哪个 Python 运行，hook 和命令就用哪个 Python（建议用 tools/qa_export/.venv）。
会做这些事（可重复执行，不会重复写入）：
  1. 安装依赖（requirements.txt）
  2. 生成 .env（密钥，AI 不读）和 config.env（项目配置）
  3. 在 Claude Code 设置中加入 SessionEnd hook，并禁止 AI 直接读取 ~/.claude/projects 下的会话记录
  4. 安装 /save-qa、/save-req 斜杠命令
  5. 在 CLAUDE.md 中追加问答归档约定和记录约定；生成记录约定文件 RECORD_PROMPT.md
  6. 把工具目录、本地副本和本机配置加入 .gitignore（已被 git 跟踪的文件不会被忽略）
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import qa_to_notion as qa  # noqa: E402  只用 load_env；notion-client 到真正上传时才导入

SCRIPT = HERE / "qa_to_notion.py"
PROJECT_ROOT = HERE.parent.parent
DENY_RULE = "Read(~/.claude/projects/**/*.jsonl)"  # 只挡会话原始记录，不挡同目录下的 memory/
DENY_ENV = "Read(**/tools/qa_export/.env)"         # 密钥文件：AI 不读
DEFAULT_SIGNALS = ("- 对话涉及本项目（`{{PROJECT}}`）的代码、配置、文档、运行、部署或测试\n"
                   "- 项目负责人对本项目的功能、参数、取舍做出的要求或决定")
DEFAULT_EXCLUDES = "与本项目无关的闲聊和通用知识问答；`tools/qa_export` 这个归档工具本身的安装和调整"


def q(p) -> str:
    s = str(p)
    return f'"{s}"' if " " in s else s


CMD = f"{q(sys.executable)} {q(SCRIPT)}"
REC = f"{q(sys.executable)} {q(HERE / 'record_to_notion.py')}"
SNIPPETS = [("<!-- qa-notion-archive -->", "claude_md_snippet.md"),   # 问答归档约定
            ("<!-- notion-records -->", "claude_md_records.md")]      # 记录约定（引入 RECORD_PROMPT.md）
SAME_MARKER = {"<!-- notion-records -->": ("<!-- standin-record -->",)}  # 旧版本装过的同一节


def cfg(key: str, default: str = "") -> str:
    return os.environ.get(key, "").strip() or default


def fill_text(text: str) -> str:
    rep = {"{{CMD}}": CMD, "{{REC}}": REC, "{{PROJECT}}": q(PROJECT_ROOT),
           "{{RECPROMPT}}": cfg("REQ_PROMPT_FILE", "RECORD_PROMPT.md"),
           "{{DIRTITLE}}": cfg("REQ_DIR_TITLE", "需求与问题记录"), "{{SCOPE}}": cfg("REQ_SCOPE", "本项目"),
           "{{MODULES}}": " / ".join(m for m in cfg("REQ_MODULES", "其他").replace("，", "、").replace(",", "、").split("、") if m.strip())}
    for k, v in rep.items():
        text = text.replace(k, v)
    return text


def fill(name: str) -> str:
    return fill_text((HERE / name).read_text(encoding="utf-8"))


def ensure_dependency():
    try:
        import notion_client  # noqa: F401
        print("✓ notion-client 已安装")
        return
    except ImportError:
        pass
    base = [sys.executable, "-m", "pip", "install", "-q", "-r", str(HERE / "requirements.txt")]
    for extra in ([], ["--user"], ["--break-system-packages"]):
        if subprocess.call(base + extra) == 0:
            print("✓ 已安装 notion-client")
            return
    print(f"✗ notion-client 安装失败，请手动执行：{sys.executable} -m pip install -r {HERE / 'requirements.txt'}")


def ensure_env():
    env = HERE / ".env"
    if not env.exists():
        example = next((p for p in (HERE / "env.example", HERE / ".env.example") if p.exists()), None)  # 旧版本叫 .env.example
        if example is None:
            sys.exit(f"缺少 {HERE / 'env.example'}：工具包不完整，请重新运行 setup_project.py")
        shutil.copy(example, env)
        print(f"✓ 已生成 {env}（需要填写 NOTION_TOKEN 和 NOTION_PARENT_PAGE_ID）")
    else:
        print(f"✓ {env} 已存在")
    try:
        os.chmod(env, 0o600)
    except OSError:
        pass


def ensure_config(dir_title: str, scope: str, modules: str):
    conf = HERE / "config.env"
    if conf.exists():
        print(f"✓ {conf} 已存在")
        if dir_title or scope or modules:
            print("! --dir-title / --scope-text / --modules 只在首次生成 config.env 时使用；现在请直接修改 config.env")
        add_missing_keys(conf)
        return
    text = (HERE / "config.env.example").read_text(encoding="utf-8")
    text = (text.replace("{{DIRTITLE}}", dir_title or f"{PROJECT_ROOT.name} · 需求与问题记录")
                .replace("{{SCOPE}}", scope or "本项目")
                .replace("{{MODULES}}", modules or "前端、后端、数据、接口、部署运维、测试、文档、其他"))
    conf.write_text(text, encoding="utf-8")
    print(f"✓ 已生成 {conf}（记录目录页标题、范围、模块，可直接修改）")


def add_missing_keys(conf: Path):
    """升级时：把新版本 config.env.example 里新增的配置项（空值）补到已有的 config.env 末尾。"""
    have = {ln.split("=", 1)[0].strip() for ln in conf.read_text(encoding="utf-8").splitlines() if "=" in ln and not ln.lstrip().startswith("#")}
    add, comment = [], []
    for ln in (HERE / "config.env.example").read_text(encoding="utf-8").splitlines():
        if ln.lstrip().startswith("#"):
            comment.append(ln)
            continue
        key = ln.split("=", 1)[0].strip() if "=" in ln else ""
        if key and key not in have:
            add += comment + [f"{key}="]
        comment = []
    if add:
        with conf.open("a", encoding="utf-8") as f:
            f.write("\n# ===== 升级时补充的新配置项 =====\n" + "\n".join(add) + "\n")
        print(f"✓ config.env 补充了新配置项：{', '.join(x[:-1] for x in add if not x.startswith('#'))}")


def ensure_record_prompt(signals: str, excludes: str):
    name = cfg("REQ_PROMPT_FILE", "RECORD_PROMPT.md")
    path = HERE / name
    if path.exists():
        print(f"✓ 记录约定 {path} 已存在")
        if signals or excludes:
            print(f"! --signals / --excludes 只在首次生成时使用；现在请直接修改 {path.name}")
        return
    text = (HERE / "RECORD_PROMPT.template.md").read_text(encoding="utf-8")
    text = text.replace("{{SIGNALS}}", signals or DEFAULT_SIGNALS).replace("{{EXCLUDES}}", excludes or DEFAULT_EXCLUDES)
    path.write_text(fill_text(text), encoding="utf-8")
    print(f"✓ 已生成记录约定 {path}（「什么时候记录」一节可按项目补充判断依据）")


def ensure_settings(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {}
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8") or "{}")
        shutil.copy(path, path.with_suffix(".json.bak"))  # 只保留上一次的备份
    hooks = data.setdefault("hooks", {}).setdefault("SessionEnd", [])
    exists = any("qa_to_notion.py" in h.get("command", "")
                 for group in hooks for h in group.get("hooks", []))
    if not exists:
        hooks.append({"hooks": [{"type": "command", "command": f"{CMD} --hook", "timeout": 30}]})
    deny = data.setdefault("permissions", {}).setdefault("deny", [])
    for rule in (DENY_RULE, DENY_ENV):
        if rule not in deny:
            deny.append(rule)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"✓ hook 与权限已写入 {path}")


def ensure_command(cmd_dir: Path, names=("save-qa.md", "save-req.md")):
    cmd_dir.mkdir(parents=True, exist_ok=True)
    for name in names:
        (cmd_dir / name).write_text(fill(name), encoding="utf-8")
        print(f"✓ 已安装 /{name[:-3]} 命令：{cmd_dir / name}")


def ensure_claude_md(path: Path, snippets=SNIPPETS):
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    for marker, name in snippets:
        if marker in text or any(m in text for m in SAME_MARKER.get(marker, ())):
            print(f"✓ {path} 已包含 {marker}")
            continue
        text = text.rstrip() + ("\n\n" if text else "") + fill(name)
        print(f"✓ 已在 {path} 追加 {marker}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def tracked(rel: str) -> bool:
    """rel 是否已被 git 跟踪（不是 git 仓库时返回 False）。"""
    try:
        r = subprocess.run(["git", "-C", str(PROJECT_ROOT), "ls-files", "--error-unmatch", rel],
                           capture_output=True, text=True)
        return r.returncode == 0
    except OSError:
        return False


def ensure_gitignore():
    gi = PROJECT_ROOT / ".gitignore"
    lines = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
    have = set(lines)
    want = []
    if "/tools/" not in have:
        want.append("/tools/qa_export/")  # 工具目录里有 .env（密钥）
    want += ["docs/qa-logs/", "docs/req-logs/"]  # 本地副本含对话原文
    if "/.claude/" not in have:
        want += [".claude/settings.local.json", ".claude/settings.local.json.bak",
                 ".claude/commands/save-qa.md", ".claude/commands/save-req.md"]
    want.append("/.notion_sync.json")  # code_sync.py 的同步状态
    if not tracked("CLAUDE.md"):
        want.append("/CLAUDE.md")  # 约定里有本机绝对路径；已被 git 跟踪的 CLAUDE.md 不忽略
    else:
        print("! CLAUDE.md 已被 git 跟踪：追加的两节含本机路径，提交前请自行决定是否保留")
    need = [x for x in want if x not in have]
    if need:
        gi.write_text("\n".join(lines + need) + "\n", encoding="utf-8")
        print(f"✓ .gitignore 已加入：{', '.join(need)}")
    else:
        print("✓ .gitignore 无需改动")


def main():
    ap = argparse.ArgumentParser(description="安装 Claude Code 问答 → Notion 归档")
    ap.add_argument("--scope", choices=["project", "user"], default="project")
    ap.add_argument("--no-records", action="store_true", help="不装需求 / 问题 / 决策记录（/save-req 和记录约定）")
    ap.add_argument("--dir-title", default="", help="记录目录页标题（只在首次生成 config.env 时使用）")
    ap.add_argument("--scope-text", default="", help="记录范围说明，如「本项目」「web/ 子目录」（同上）")
    ap.add_argument("--modules", default="", help="记录可选模块，顿号或逗号分隔（同上）")
    ap.add_argument("--signals", default="", help="记录约定里「属于范围」的判断依据（Markdown 列表，只在首次生成时使用）")
    ap.add_argument("--excludes", default="", help="记录约定里的排除项（同上）")
    a = ap.parse_args()
    home_claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")

    ensure_dependency()
    ensure_env()
    ensure_config(a.dir_title, a.scope_text, a.modules)
    qa.load_env()
    records = a.scope == "project" and not a.no_records
    if a.scope == "user":
        ensure_settings(home_claude / "settings.json")
        # 记录约定按项目定制：全局安装时不装 /save-req 和对应约定
        ensure_command(home_claude / "commands", names=("save-qa.md",))
        ensure_claude_md(home_claude / "CLAUDE.md", snippets=SNIPPETS[:1])
        print("! 全局安装：每个项目都要把 docs/qa-logs/ 加入 .gitignore，或在 config.env 设置 QA_LOCAL_DIR 到仓库外")
    else:
        if records:
            ensure_record_prompt(a.signals, a.excludes)
        ensure_settings(PROJECT_ROOT / ".claude" / "settings.local.json")
        ensure_command(PROJECT_ROOT / ".claude" / "commands", names=("save-qa.md", "save-req.md") if records else ("save-qa.md",))
        ensure_claude_md(PROJECT_ROOT / "CLAUDE.md", snippets=SNIPPETS if records else SNIPPETS[:1])
        ensure_gitignore()

    print("\n下一步：")
    missing = [k for k in ("NOTION_TOKEN", "NOTION_PARENT_PAGE_ID") if not os.environ.get(k)]
    if missing:
        print(f"  1) 在 {HERE / '.env'} 填写 {'、'.join(missing)}（「问答汇总」页面链接）；AI 不读这个文件")
    print(f"  2) {CMD} --check")
    if records:
        print(f"  3) {REC} --check")
    print(f"  4) {CMD} --dry-run    # 先看本项目有多少历史会话；确认后去掉 --dry-run 补传")
    print("  5) 重新加载 Claude Code（VS Code：Developer: Reload Window），之后每次会话结束自动归档")


if __name__ == "__main__":
    main()
