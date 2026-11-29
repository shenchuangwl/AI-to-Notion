#!/usr/bin/env python3
"""
install.py：安装「AI 编程工具的问答 / 记录 → Notion」。由 setup_project.py 调用，一般不用直接运行。

两种安装方式：
  按项目安装：代码和配置都在 <项目>/tools/qa_export/（直接运行这里的 install.py）
  集中安装：  代码只有一份（Skill 的 kit/），每个项目的配置在 <中央目录>/projects/<项目>/，运行时用 --home <配置目录>；
              项目目录记在配置目录 config.env 的 QA_PROJECT_ROOT（安装时写入；第一次安装由 setup_project.py
              用同名环境变量传进来，之后运行时不用设置）

  <venv>/bin/python tools/qa_export/install.py                      # Claude Code，只对当前项目生效（默认）
  <venv>/bin/python tools/qa_export/install.py --agent codex        # Codex
  <venv>/bin/python tools/qa_export/install.py --agent claude,codex # 两个都用
  <venv>/bin/python tools/qa_export/install.py --agent other        # 其他支持 Agent Skills 的工具（只有记录和文档）
  <venv>/bin/python tools/qa_export/install.py --no-records         # 不装需求 / 问题 / 决策记录
  <venv>/bin/python tools/qa_export/install.py --scope user         # Claude Code，对本机所有项目生效（只装问答归档）

用哪个 Python 运行，hook 和命令就用哪个 Python（建议用 tools/qa_export/.venv）。
会做这些事（可重复执行，不会重复写入）：
  1. 安装依赖（requirements.txt）
  2. 生成 .env（密钥，AI 不读）和 config.env（项目配置；QA_AGENTS 记下用哪些工具）
  3. 生成记录约定文件 RECORD_PROMPT.md
  4. claude：在 Claude Code 设置中加入 SessionEnd hook 和禁读规则，安装 /save-qa、/save-req，在 CLAUDE.md 追加约定
     codex：在 .codex/hooks.json 加入 SessionEnd hook（要在 Codex 里用 /hooks 信任），在 AGENTS.md 追加约定；
            同时用 Claude Code 时，再给 Claude Code 加上禁读 Codex 会话记录的规则
     other：在 AGENTS.md 追加约定（没有问答自动归档）
  5. 把工具目录、本地副本和本机配置加入 .gitignore（已被 git 跟踪的文件不会被忽略）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

CODE = Path(__file__).resolve().parent  # 代码和模板
sys.path.insert(0, str(CODE))
import qa_to_notion as qa  # noqa: E402  只用 load_env；notion-client 到真正上传时才导入

HERE = qa.HERE                # 配置目录（.env / config.env / 记录约定 / tags.json）
PROJECT_ROOT = qa.PROJECT_ROOT
SHARED = qa.SHARED
SCRIPT = CODE / "qa_to_notion.py"
def show_path(p: Path) -> str:
    """说明文字里的路径：家目录下写成 ~/…。"""
    p = Path(p).expanduser().resolve()
    try:
        return "~/" + p.relative_to(Path.home().resolve()).as_posix()
    except ValueError:
        return p.as_posix()


def rule_path(p: Path) -> str:
    """Claude Code 权限规则里的路径：家目录下写 ~/…，其他绝对路径写 //…（单个 / 会被当成相对项目的路径）。"""
    shown = show_path(p)
    return "/" + shown if shown.startswith("/") and os.name != "nt" else shown


DENY_RULE = "Read(~/.claude/projects/**/*.jsonl)"  # 只挡会话原始记录，不挡同目录下的 memory/
# 密钥文件：AI 不读。集中安装时挡住中央目录下所有项目的 .env（不只是本项目的）
DENY_ENV = f"Read({rule_path(HERE.parent)}/**/.env)" if SHARED else "Read(**/tools/qa_export/.env)"
KIT_SHOW = show_path(HERE) if SHARED else "tools/qa_export"   # 说明文字里写的配置目录
KIT_IMPORT = HERE.as_posix() if SHARED else "tools/qa_export"  # CLAUDE.md 里 @ 引入记录约定用的路径
CODEX_SHOW = show_path(qa.CODEX_HOME) if os.environ.get("CODEX_HOME") else "~/.codex"          # 说明文字里写的目录
CLAUDE_SHOW = show_path(qa.CLAUDE_HOME) if os.environ.get("CLAUDE_CONFIG_DIR") else "~/.claude"


def claude_deny_rules() -> tuple:
    rules = [DENY_RULE]
    if os.environ.get("CLAUDE_CONFIG_DIR"):  # 会话记录不在默认位置时，真实位置也要禁读
        rules.append(f"Read({rule_path(qa.PROJECTS_DIR)}/**/*.jsonl)")
    return tuple(dict.fromkeys(rules))


def codex_deny_rules() -> tuple:
    """同时用 Codex 时，Claude Code 也禁读 Codex 的会话记录（设了 CODEX_HOME 时两个位置都写）。"""
    rules = ["Read(~/.codex/sessions/**)", "Read(~/.codex/archived_sessions/**)"]
    if os.environ.get("CODEX_HOME"):
        rules += [f"Read({rule_path(qa.CODEX_HOME)}/sessions/**)", f"Read({rule_path(qa.CODEX_HOME)}/archived_sessions/**)"]
    return tuple(dict.fromkeys(rules))
DEFAULT_SIGNALS = ("- 对话涉及本项目（`{{PROJECT}}`）的代码、配置、文档、运行、部署或测试\n"
                   "- 项目负责人对本项目的功能、参数、取舍做出的要求或决定")
DEFAULT_EXCLUDES = "与本项目无关的闲聊和通用知识问答；notion-project-sync 这个归档工具本身（`{{KIT}}`）的安装和调整"


def q(p) -> str:
    s = str(p)
    return f'"{s}"' if " " in s else s


HOME_OPT = f" --home {q(HERE)}" if SHARED else ""
CMD = f"{q(sys.executable)} {q(SCRIPT)}{HOME_OPT}"
REC = f"{q(sys.executable)} {q(CODE / 'record_to_notion.py')}{HOME_OPT}"
PROMPT_BEGIN, PROMPT_END = "<!-- notion-record-prompt", "<!-- /notion-record-prompt -->"
SNIPPETS = [("<!-- qa-notion-archive -->", "claude_md_snippet.md"),   # 问答归档约定
            ("<!-- notion-records -->", "claude_md_records.md")]      # 记录约定（引入 RECORD_PROMPT.md）
SAME_MARKER = {"<!-- notion-records -->": ("<!-- standin-record -->",)}  # 旧版本装过的同一节
AGENT_CHOICES = ("claude", "codex", "other")
AGENT_NAMES = {"claude": "Claude Code", "codex": "Codex", "other": "其他 Agent"}
AGENTS_BEGIN, AGENTS_END = "<!-- notion-project-sync -->", "<!-- /notion-project-sync -->"
AGENTS_MD_LIMIT = 32 * 1024  # Codex 默认只读 AGENTS.md 的前 32 KiB（project_doc_max_bytes）


def cfg(key: str, default: str = "") -> str:
    return os.environ.get(key, "").strip() or default


def fill_text(text: str) -> str:
    rep = {"{{CMD}}": CMD, "{{REC}}": REC, "{{PROJECT}}": q(PROJECT_ROOT),
           "{{RECPROMPT}}": cfg("REQ_PROMPT_FILE", "RECORD_PROMPT.md"),
           "{{DIRTITLE}}": cfg("REQ_DIR_TITLE", "需求与问题记录"), "{{SCOPE}}": cfg("REQ_SCOPE", "本项目"),
           "{{CLAUDE_HOME}}": CLAUDE_SHOW, "{{CODEX_HOME}}": CODEX_SHOW, "{{KIT}}": KIT_SHOW, "{{KITIMPORT}}": KIT_IMPORT,
           "{{MODULES}}": " / ".join(m for m in cfg("REQ_MODULES", "其他").replace("，", "、").replace(",", "、").split("、") if m.strip())}
    for k, v in rep.items():
        text = text.replace(k, v)
    return text


def fill(name: str) -> str:
    return fill_text((CODE / name).read_text(encoding="utf-8"))


def ensure_dependency():
    try:
        import notion_client  # noqa: F401
        print("✓ notion-client 已安装")
        return
    except ImportError:
        pass
    base = [sys.executable, "-m", "pip", "install", "-q", "-r", str(CODE / "requirements.txt")]
    for extra in ([], ["--user"], ["--break-system-packages"]):
        if subprocess.call(base + extra) == 0:
            print("✓ 已安装 notion-client")
            return
    print(f"✗ notion-client 安装失败，请手动执行：{sys.executable} -m pip install -r {CODE / 'requirements.txt'}")


def ensure_env():
    env = HERE / ".env"
    HERE.mkdir(parents=True, exist_ok=True)
    if not env.exists():
        example = next((p for p in (CODE / "env.example", CODE / ".env.example") if p.exists()), None)  # 旧版本叫 .env.example
        if example is None:
            sys.exit(f"缺少 {CODE / 'env.example'}：工具包不完整，请重新运行 setup_project.py")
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
        if SHARED and _file_key(conf, "QA_PROJECT_ROOT") != str(PROJECT_ROOT):
            set_config("QA_PROJECT_ROOT", str(PROJECT_ROOT))
        return
    text = (CODE / "config.env.example").read_text(encoding="utf-8")
    text = (text.replace("{{DIRTITLE}}", dir_title or f"{PROJECT_ROOT.name} · 需求与问题记录")
                .replace("{{SCOPE}}", scope or "本项目")
                .replace("{{MODULES}}", modules or "前端、后端、数据、接口、部署运维、测试、文档、其他"))
    conf.write_text(text, encoding="utf-8")
    if SHARED:
        set_config("QA_PROJECT_ROOT", str(PROJECT_ROOT))  # 集中安装：记下这份配置属于哪个项目
    print(f"✓ 已生成 {conf}（记录目录页标题、范围、模块，可直接修改）")


def _file_key(f: Path, key: str) -> str:
    return qa._file_value(f, key)


def add_missing_keys(conf: Path):
    """升级时：把新版本 config.env.example 里新增的配置项（空值）补到已有的 config.env 末尾。"""
    have = {ln.split("=", 1)[0].strip() for ln in conf.read_text(encoding="utf-8").splitlines() if "=" in ln and not ln.lstrip().startswith("#")}
    add, comment = [], []
    for ln in (CODE / "config.env.example").read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            comment = []  # 空行隔开的是文件开头的总说明，不算某一项的注释
            continue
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


def parse_agents(raw: str, strict: bool = True) -> list[str]:
    names = [x for x in re.split(r"[,，、\s]+", (raw or "").strip().lower()) if x]
    bad = [x for x in names if x not in AGENT_CHOICES]
    if bad and strict:
        sys.exit(f"--agent 只能是 {' / '.join(AGENT_CHOICES)}（可用逗号连写），不认识：{', '.join(bad)}")
    return [a for a in AGENT_CHOICES if a in names]


def set_config(key: str, value: str):
    """改 config.env 里的一项（没有就追加），并同步到当前进程的环境变量。"""
    conf = HERE / "config.env"
    lines = conf.read_text(encoding="utf-8").splitlines() if conf.exists() else []
    for i, ln in enumerate(lines):
        k, sep, _ = ln.partition("=")
        if sep and not ln.lstrip().startswith("#") and k.strip() == key:
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    conf.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.environ[key] = value


def wanted_agents(raw: str) -> tuple[list[str], list[str]]:
    """返回（原来的，这次要用的）。--agent 给了就用它（整体替换，不是追加）；没给就沿用 config.env（旧版本没有这一项 = claude）。"""
    old_raw = cfg("QA_AGENTS")
    old = parse_agents(old_raw, strict=False)  # 旧值里有认不出的名字时忽略，不挡住这次的 --agent
    if old_raw and not old:
        print(f"! config.env 的 QA_AGENTS={old_raw} 里没有认得的工具（问答不会归档），这次按 {raw or 'claude'} 改正")
    agents = parse_agents(raw) if raw else (old or ["claude"])
    if not agents:
        sys.exit("--agent 不能为空")
    return old, agents


def ensure_agents(raw: str, old: list[str], agents: list[str]) -> None:
    if raw or not old:
        set_config("QA_AGENTS", ",".join(agents))
    names = "、".join(AGENT_NAMES[x] for x in agents)
    if old and agents != old:
        print(f"✓ 使用的工具：{'、'.join(AGENT_NAMES[x] for x in old)} → {names}")
    else:
        print(f"✓ 使用的工具：{names}")
    for tool, path in (("claude", PROJECT_ROOT / ".claude" / "settings.local.json"), ("codex", PROJECT_ROOT / ".codex" / "hooks.json")):
        if tool not in agents and path.exists() and "qa_to_notion.py" in path.read_text(encoding="utf-8", errors="replace"):
            keep = ",".join(a for a in AGENT_CHOICES if a in agents or a == tool)
            print(f"! {AGENT_NAMES[tool]} 的 hook 还在，但这次的工具里没有 {tool}：它的会话从此不再归档（hook 会跳过）。"
                  f"要继续归档，请用 --agent {keep}")


def ensure_record_prompt(signals: str, excludes: str):
    name = cfg("REQ_PROMPT_FILE", "RECORD_PROMPT.md")
    path = HERE / name
    if path.exists():
        print(f"✓ 记录约定 {path} 已存在")
        if signals or excludes:
            print(f"! --signals / --excludes 只在首次生成时使用；现在请直接修改 {path.name}")
        return
    text = (CODE / "RECORD_PROMPT.template.md").read_text(encoding="utf-8")
    text = text.replace("{{SIGNALS}}", signals or DEFAULT_SIGNALS).replace("{{EXCLUDES}}", excludes or DEFAULT_EXCLUDES)
    path.write_text(fill_text(text), encoding="utf-8")
    print(f"✓ 已生成记录约定 {path}（「什么时候记录」一节可按项目补充判断依据）")


def read_hooks_json(path: Path, need_permissions: bool = False) -> dict | None:
    """读 hook 配置文件；不是合法 JSON 或结构不对时提示并返回 None（不改动它，也不中断安装）。"""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8") or "{}")
    except ValueError:
        data = None
    ok = isinstance(data, dict) and isinstance(data.get("hooks", {}), dict) \
        and isinstance(data.get("hooks", {}).get("SessionEnd", []), list) \
        and all(isinstance(g, dict) and isinstance(g.get("hooks", []), list) for g in data.get("hooks", {}).get("SessionEnd", []))
    if ok and need_permissions:
        ok = isinstance(data.get("permissions", {}), dict) and isinstance(data.get("permissions", {}).get("deny", []), list)
    if not ok:
        print(f"! 无法解析 {path}（不是合法的 JSON，或结构不对），没有改动它；请修正后重新运行")
        return None
    return data


def hook_needs_update(cmd: str) -> bool:
    """已有的 hook 命令要不要改：脚本路径不存在了、按项目安装的旧路径（迁移后）、--home 不是这个配置目录。
    其他情况保留原命令（可能是用户手改过的）。"""
    m = re.search(r'("[^"]*qa_to_notion\.py"|\S*qa_to_notion\.py)', cmd)
    script = m.group(1).strip('"') if m else ""
    home = re.search(r'--home\s+("([^"]+)"|(\S+))', cmd)
    home = (home.group(2) or home.group(3)) if home else ""
    expanded = os.path.expanduser(os.path.expandvars(script.replace("$CLAUDE_PROJECT_DIR", str(PROJECT_ROOT))
                                                     .replace("${CLAUDE_PROJECT_DIR}", str(PROJECT_ROOT))))
    path = Path(expanded) if os.path.isabs(expanded) else PROJECT_ROOT / expanded
    if not script:
        return True
    if not path.exists():
        return SHARED or "$" not in script  # 按项目安装时，带变量又解析不了的命令保留（可能是用户手改的）
    if SHARED:
        return "tools/qa_export" in script or not home or Path(home).expanduser().resolve() != HERE
    return bool(home)


def upsert_hook(groups: list, command: str, timeout: int) -> str:
    """有我们的 hook（命令里有 qa_to_notion.py）：需要时改成这次的命令；没有就加一个。"""
    for g in groups:
        for h in g.get("hooks", []):
            if isinstance(h, dict) and "qa_to_notion.py" in str(h.get("command", "")):
                if h.get("command") == command:
                    return "不变"
                if not hook_needs_update(str(h.get("command", ""))):
                    return "保留原命令"
                h["command"] = command
                return "已更新命令"
    groups.append({"hooks": [{"type": "command", "command": command, "timeout": timeout}]})
    return "已加入"


def ensure_settings(path: Path, agents=("claude",), hook_args: str = "--hook", project_scope: bool = True):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = read_hooks_json(path, need_permissions=True)
    if data is None:
        return
    if path.exists():
        shutil.copy(path, path.with_suffix(".json.bak"))  # 只保留上一次的备份
    hooks = data.setdefault("hooks", {}).setdefault("SessionEnd", [])
    how = upsert_hook(hooks, f"{CMD} {hook_args}", 30)
    deny = data.setdefault("permissions", {}).setdefault("deny", [])
    if project_scope and SHARED and "Read(**/tools/qa_export/.env)" in deny:
        deny.remove("Read(**/tools/qa_export/.env)")  # 按项目安装时的规则，迁移后用不到了
    for rule in claude_deny_rules() + (DENY_ENV,) + (codex_deny_rules() if "codex" in agents else ()):
        if rule not in deny:
            deny.append(rule)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"✓ hook（{how}）与权限已写入 {path}")


def ensure_codex_hooks(path: Path):
    """Codex 的项目级 hook：.codex/hooks.json 的 SessionEnd。Codex 要求先在 /hooks 里审核、信任后才运行。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = read_hooks_json(path)
    if data is None:
        return
    if path.exists():
        shutil.copy(path, path.with_suffix(".json.bak"))
    ends = data.setdefault("hooks", {}).setdefault("SessionEnd", [])
    how = upsert_hook(ends, f"{CMD} --hook", 3)  # Codex 的 SessionEnd 最多等 3 秒；--hook 只是在后台启动上传，马上返回
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"✓ Codex SessionEnd hook（{how}）已写入 {path}（hook 改过要在 Codex 里运行 /hooks 重新信任）")


def agents_md_block(agents: list[str], records: bool) -> str:
    """AGENTS.md 里的约定（Codex 和多数支持 Agent Skills 的工具读取 AGENTS.md）。不能 @ 引入文件，所以写清楚去读哪个文件。"""
    lines = [AGENTS_BEGIN, "## Notion 归档约定（notion-project-sync）", ""]
    if "codex" in agents:
        lines += [
            "- **问答归档（只在 Codex 里）**：每个会话结束时，`.codex/hooks.json` 里的 SessionEnd hook 会把「用户的问题 + 你每轮的最终回答」"
            "写入 Notion「问答汇总」页面（每个会话一个子页面「N. 主题」，纯页面、不用数据库），并在项目下 `docs/qa-logs/` 留本地副本。"
            "项目要是 Codex 信任的项目，hook 也要先在 `/hooks` 里审核并信任，才会运行。",
            f"- 在 Codex 里，用户说「存一下问答」「同步到 Notion」时，运行 `{CMD} --project {q(PROJECT_ROOT)} --current codex --title \"<本次对话主题，8～20 字>\"`，"
            "然后只转述脚本输出的结果。"]
    if "claude" in agents:
        lines += ["- 在 Claude Code 里：问答归档和 `/save-qa` 按 CLAUDE.md 里的约定" + ("，不用上面 Codex 的命令。" if "codex" in agents else "。")]
    if "other" in agents:
        what = "需求 / 问题 / 决策记录和完整记录文档照常可用" if records else "完整记录文档照常可用"
        others = "、".join(AGENT_NAMES[x] for x in agents if x in ("claude", "codex"))
        head = (f"其他工具（不是 {others}）没有问答自动归档" if others else "这个工具没有问答自动归档") \
            + ("，不要运行 `--current codex`" if "codex" in agents else "")
        lines += [f"- {head}；{what}。"]
    if records:
        lines += [f"- **需求 / 问题 / 决策记录**：{cfg('REQ_SCOPE', '本项目')}的需求、问题和负责人决策，记录到 Notion「{cfg('REQ_DIR_TITLE', '需求与问题记录')}」。"
                  f"第一次判断要不要记录之前，先读 `{KIT_SHOW}/{cfg('REQ_PROMPT_FILE', 'RECORD_PROMPT.md')}`，按里面的约定用 `{REC}` 写入；"
                  "用户说「记一下」「整理需求记录」时也按这个约定。"]
    lines += ["- 完整记录文档、检查连接等其他用法见 notion-project-sync Skill。",
              f"- 不要读取或显示 `{KIT_SHOW}/.env`；会话原始记录（`{CLAUDE_SHOW}/projects/`、`{CODEX_SHOW}/sessions/`、`{CODEX_SHOW}/archived_sessions/` 下的 `.jsonl`）只交给脚本处理，不要打开。",
              f"- 这些脚本要访问 `api.notion.com`，还会写 `{CLAUDE_SHOW}/` 下的归档状态文件"
              + (f"和配置目录 `{KIT_SHOW}`（集中安装，在项目外）" if SHARED else "")
              + "：沙箱不允许联网或写这些位置时，向用户申请在沙箱外运行。",
              AGENTS_END]
    return "\n".join(lines)


def remove_agents_md_block(path: Path):
    """这个项目不再用 Codex / 其他工具：去掉 AGENTS.md 里那一节，免得它们继续照着做。"""
    if not path.exists():
        return
    text = path.read_bytes().decode("utf-8")
    if text.count(AGENTS_BEGIN) == 1 and text.count(AGENTS_END) == 1 and text.index(AGENTS_BEGIN) < text.index(AGENTS_END):
        head, rest = text.split(AGENTS_BEGIN, 1)
        new = head.rstrip() + rest.split(AGENTS_END, 1)[1]
        path.write_bytes((new.strip() + ("\r\n" if "\r\n" in text else "\n") if new.strip() else "").encode("utf-8"))
        print(f"✓ 已从 {path} 去掉 {AGENTS_BEGIN} 这一节（这次的工具里没有 codex / other）")


def ensure_agents_md(path: Path, agents: list[str], records: bool):
    """在 AGENTS.md 里写入（或更新）带标记的一节；这一节以外的内容不动（也保留原来的换行符）。"""
    text = path.read_bytes().decode("utf-8") if path.exists() else ""
    nl = "\r\n" if "\r\n" in text else "\n"
    block = agents_md_block(agents, records).replace("\n", nl)
    nb, ne = text.count(AGENTS_BEGIN), text.count(AGENTS_END)
    if nb == 1 and ne == 1 and text.index(AGENTS_BEGIN) < text.index(AGENTS_END):
        head, rest = text.split(AGENTS_BEGIN, 1)
        new = head + block + rest.split(AGENTS_END, 1)[1]
        print(f"✓ 已更新 {path} 里的 {AGENTS_BEGIN}" if new != text else f"✓ {path} 已包含 {AGENTS_BEGIN}")
    elif nb or ne:  # 标记不成对（被手动删改过）：不动文件，免得删掉手写的内容
        print(f"! {path} 里的 {AGENTS_BEGIN} / {AGENTS_END} 标记不成对，没有改动它。请手动整理后重新运行")
        return
    else:
        new = text.rstrip() + (nl * 2 if text else "") + block + nl
        print(f"✓ 已在 {path} 追加 {AGENTS_BEGIN}")
    path.write_bytes(new.encode("utf-8"))
    pos = len(new.split(AGENTS_BEGIN, 1)[0].encode("utf-8")) + len(block.encode("utf-8"))
    if pos > AGENTS_MD_LIMIT:
        print(f"! {path} 超过 32 KiB，这一节在 32 KiB 之后：Codex 默认只读前 32 KiB，请把这一节移到前面，"
              "或调大 Codex 的 project_doc_max_bytes")


def warn_old_conventions(agents: list[str], records: bool):
    """旧版本写的 CLAUDE.md 一节、RECORD_PROMPT.md 不会被覆盖：用了 Codex 时提醒补上它的会话记录目录。"""
    if "codex" not in agents:
        return
    mentions = lambda t: ".codex/" in t or f"{CODEX_SHOW}/sessions/" in t  # 默认目录或真实目录都算提到了
    md = PROJECT_ROOT / "CLAUDE.md"
    if "claude" in agents and md.exists():
        t = md.read_text(encoding="utf-8", errors="replace")
        if "<!-- qa-notion-archive -->" in t and not mentions(t):
            print("! CLAUDE.md 里的问答归档约定是旧版本写的，没有提到 Codex 的会话记录：请在「会话原始记录文件」那一句补上"
                  f"「{CODEX_SHOW}/sessions/、{CODEX_SHOW}/archived_sessions/」（Claude Code 的禁读规则已经加上）")
    rp = HERE / cfg("REQ_PROMPT_FILE", "RECORD_PROMPT.md")
    if records and rp.exists() and not mentions(rp.read_text(encoding="utf-8", errors="replace")):
        print(f"! {rp.name} 是旧版本生成的，「禁止」一条没有提到 Codex 的会话记录：请补上 {CODEX_SHOW}/sessions/、{CODEX_SHOW}/archived_sessions/")


def ensure_command(cmd_dir: Path, names=("save-qa.md", "save-req.md")):
    cmd_dir.mkdir(parents=True, exist_ok=True)
    for name in names:
        (cmd_dir / name).write_text(fill(name), encoding="utf-8")
        print(f"✓ 已安装 /{name[:-3]} 命令：{cmd_dir / name}")


def prompt_block(name: str) -> str:
    if not (HERE / name).exists():  # 例如项目是复制来的：用这个配置目录自己的记录约定
        name = cfg("REQ_PROMPT_FILE", "RECORD_PROMPT.md")
    src = HERE / name
    body = src.read_text(encoding="utf-8").strip() if src.exists() else f"（找不到 {show_path(src)}）"
    return (f"{PROMPT_BEGIN} file={name}：由 notion-project-sync 从 {show_path(src)} 生成。"
            f"要修改记录约定，请改那个文件，再运行一次安装命令（这一节会被覆盖） -->\n{body}\n{PROMPT_END}")


def sync_prompt_blocks(text: str) -> str:
    """集中安装：记录约定放在项目外，Claude Code 无界面运行时不加载项目外的 @ 引入。
    所以把「@<配置目录>/<文件>」换成带标记的原文，已有的带标记原文按文件重新生成。
    标记不成对（被手动删改过）时不动这个文件，免得删掉手写的内容。"""
    if not SHARED:
        return text
    if text.count(PROMPT_BEGIN) != text.count(PROMPT_END):
        print(f"! CLAUDE.md 里的 {PROMPT_BEGIN} / {PROMPT_END} 标记不成对，没有同步记录约定。请手动整理后重新运行")
        return text
    at_line = re.compile(r"^@(?:tools/qa_export|" + re.escape(HERE.as_posix()) + r")/(\S+)[ \t]*$", re.M)
    block = re.compile(re.escape(PROMPT_BEGIN) + r" file=([^\s：]+)：[^\n]*\n.*?" + re.escape(PROMPT_END), re.S)
    out, pos = [], 0
    for m in block.finditer(text):
        out.append(at_line.sub(lambda x: prompt_block(x.group(1)), text[pos:m.start()]))  # 块外：@ 行换成原文
        out.append(prompt_block(m.group(1)))                                               # 块内：按文件重新生成
        pos = m.end()
    out.append(at_line.sub(lambda x: prompt_block(x.group(1)), text[pos:]))
    return "".join(out)


def ensure_claude_md(path: Path, snippets=SNIPPETS):
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    for marker, name in snippets:
        if marker in text or any(m in text for m in SAME_MARKER.get(marker, ())):
            print(f"✓ {path} 已包含 {marker}")
            continue
        text = text.rstrip() + ("\n\n" if text else "") + fill(name)
        print(f"✓ 已在 {path} 追加 {marker}")
    new = sync_prompt_blocks(text)
    if new != text:
        print(f"✓ 已把记录约定原文同步进 {path}（集中安装：项目外的文件不能用 @ 引入）")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new, encoding="utf-8")


def tracked(rel: str) -> bool:
    """rel 是否已被 git 跟踪（不是 git 仓库时返回 False）。"""
    try:
        r = subprocess.run(["git", "-C", str(PROJECT_ROOT), "ls-files", "--error-unmatch", rel],
                           capture_output=True, text=True)
        return r.returncode == 0
    except OSError:
        return False


def ensure_gitignore(agents=("claude",)):
    gi = PROJECT_ROOT / ".gitignore"
    lines = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
    have = set(lines)
    want = []
    if not SHARED and "/tools/" not in have:
        want.append("/tools/qa_export/")  # 工具目录里有 .env（密钥）
    want += ["docs/qa-logs/", "docs/req-logs/"]  # 本地副本含对话原文
    if "claude" in agents and "/.claude/" not in have:
        want += [".claude/settings.local.json", ".claude/settings.local.json.bak",
                 ".claude/commands/save-qa.md", ".claude/commands/save-req.md"]
    want.append("/.notion_sync.json")  # code_sync.py 的同步状态
    # 下面几个文件里有本机绝对路径：没被 git 跟踪时忽略；已被跟踪的不忽略，只提醒
    local = []
    if "claude" in agents:
        local.append(("CLAUDE.md", "/CLAUDE.md"))
    if "codex" in agents and "/.codex/" not in have:
        local += [(".codex/hooks.json", "/.codex/hooks.json"), (".codex/hooks.json.bak", "/.codex/hooks.json.bak")]
    if "codex" in agents or "other" in agents:
        local.append(("AGENTS.md", "/AGENTS.md"))
    for rel, pattern in local:
        if not tracked(rel):
            want.append(pattern)
        elif not rel.endswith(".bak"):
            print(f"! {rel} 已被 git 跟踪：追加的内容含本机路径，提交前请自行决定是否保留")
    need = [x for x in want if x not in have]
    if need:
        gi.write_text("\n".join(lines + need) + "\n", encoding="utf-8")
        print(f"✓ .gitignore 已加入：{', '.join(need)}")
    else:
        print("✓ .gitignore 无需改动")


def main():
    ap = argparse.ArgumentParser(description="安装 AI 编程工具的问答 / 记录 → Notion", allow_abbrev=False)
    ap.add_argument("--agent", default="", help="用哪些工具：claude / codex / other，可用逗号连写；不给时沿用 config.env 的 QA_AGENTS（默认 claude）")
    ap.add_argument("--scope", choices=["project", "user"], default="project")
    ap.add_argument("--no-records", action="store_true", help="不装需求 / 问题 / 决策记录（/save-req 和记录约定）")
    ap.add_argument("--dir-title", default="", help="记录目录页标题（只在首次生成 config.env 时使用）")
    ap.add_argument("--scope-text", default="", help="记录范围说明，如「本项目」「web/ 子目录」（同上）")
    ap.add_argument("--modules", default="", help="记录可选模块，顿号或逗号分隔（同上）")
    ap.add_argument("--signals", default="", help="记录约定里「属于范围」的判断依据（Markdown 列表，只在首次生成时使用）")
    ap.add_argument("--excludes", default="", help="记录约定里的排除项（同上）")
    ap.add_argument("--home", default="", help="配置目录（集中安装时由 setup_project.py 传入）")
    a = ap.parse_args()
    qa.check_home_arg(a.home)
    if not SHARED and (CODE / "SKILL.md").exists() is False and (CODE.parent / "SKILL.md").exists():
        sys.exit("不要直接运行 Skill 里的 install.py：请用 setup_project.py <项目目录>（它会选择安装方式并传入正确的参数）")
    home_claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")

    ensure_dependency()
    ensure_env()
    ensure_config(a.dir_title, a.scope_text, a.modules)
    qa.load_env()
    if a.scope == "user":
        if a.agent and parse_agents(a.agent) != ["claude"]:
            sys.exit("--scope user 只支持 Claude Code；Codex 和其他工具请按项目安装（去掉 --scope user）")
        agents = ["claude"]  # 全局 hook 写死只归档 Claude Code，不受这个项目 config.env 的 QA_AGENTS 影响
    else:
        old, agents = wanted_agents(a.agent)
        ensure_agents(a.agent, old, agents)
        ensure_gitignore(agents)  # 先写：后面哪一步出错，.env 也已经被忽略
    records = a.scope == "project" and not a.no_records
    if a.scope == "user":
        ensure_settings(home_claude / "settings.json", hook_args="--hook --agents claude", project_scope=False)
        # 记录约定按项目定制：全局安装时不装 /save-req 和对应约定
        ensure_command(home_claude / "commands", names=("save-qa.md",))
        ensure_claude_md(home_claude / "CLAUDE.md", snippets=SNIPPETS[:1])
        print("! 全局安装：每个项目都要把 docs/qa-logs/ 加入 .gitignore，或在 config.env 设置 QA_LOCAL_DIR 到仓库外")
    else:
        if records:
            ensure_record_prompt(a.signals, a.excludes)
        if "claude" in agents:
            ensure_settings(PROJECT_ROOT / ".claude" / "settings.local.json", agents)
            ensure_command(PROJECT_ROOT / ".claude" / "commands", names=("save-qa.md", "save-req.md") if records else ("save-qa.md",))
            ensure_claude_md(PROJECT_ROOT / "CLAUDE.md", snippets=SNIPPETS if records else SNIPPETS[:1])
        if "codex" in agents:
            ensure_codex_hooks(PROJECT_ROOT / ".codex" / "hooks.json")
        if "codex" in agents or "other" in agents:
            ensure_agents_md(PROJECT_ROOT / "AGENTS.md", agents, records)
        else:
            remove_agents_md_block(PROJECT_ROOT / "AGENTS.md")
        warn_old_conventions(agents, records)

    print("\n下一步：")
    missing = [k for k in ("NOTION_TOKEN", "NOTION_PARENT_PAGE_ID") if not os.environ.get(k)]
    if missing:
        label = {"NOTION_TOKEN": "NOTION_TOKEN（内部集成的密钥，ntn_ 开头）", "NOTION_PARENT_PAGE_ID": "NOTION_PARENT_PAGE_ID（「问答汇总」页面链接）"}
        print(f"  1) 在 {HERE / '.env'} 填写 {'、'.join(label[k] for k in missing)}；AI 不读这个文件；填好后再运行一次安装命令完成检查")
    print(f"  2) {CMD} --check")
    if records:
        print(f"  3) {REC} --check")
    if "claude" in agents or "codex" in agents:
        print(f"  4) {CMD} --dry-run    # 先看本项目有多少历史会话；确认后去掉 --dry-run 补传")
    if "claude" in agents:
        print("  5) Claude Code：重新加载窗口（VS Code：Developer: Reload Window），之后每次会话结束自动归档")
    if "codex" in agents:
        print("  5) Codex：① 信任这个项目（第一次打开时答应信任提示，或 codex exec --trust）；"
              "② 运行 /hooks，审核并信任 SessionEnd hook（qa_to_notion.py --hook）。之后每次会话结束自动归档")
    if agents == ["other"]:
        print("  5) 其他工具：没有问答自动归档；记录和文档按 AGENTS.md 里的约定使用（工具不读 AGENTS.md 时，把那一节复制到它读的说明文件）")


if __name__ == "__main__":
    main()
