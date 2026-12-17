#!/usr/bin/env python3
"""
qa_to_notion.py: 把 Claude Code / Codex 会话整理成「开发问答记录」，存到本地 Markdown 和 Notion「问答汇总」页面。

导出内容（白名单）：
  - 你输入的问题（真实的用户消息，不含命令、工具返回和系统注入）
  - AI 每轮最终给出的文字回答（最后一次工具调用之后的 text 块；思考过程和中间过程不导出）
  - 本轮通过 Edit / Write 改动过的文件清单（只写本地 Markdown）
其余所有块类型一律不导出。常见密钥格式会被自动打码。

Notion 排版（与「问答汇总」里 0～9 号页面一致，纯页面、不用数据库，方便同步到 Obsidian）：
  每个会话一个子页面「N. 主题」；页内每轮为
  分隔线 /《问题N》：/ 分隔线 → 问题 → 「#  Claude-Claude Opus 5.5 (Thinking)」或「#  Codex-GPT-5.5 (high)」→ 回答 → 分隔线

会话来源（config.env 的 QA_AGENTS，默认只有 claude）：
  claude  ~/.claude/projects/*/*.jsonl（CLAUDE_CONFIG_DIR 可改）
  codex   ~/.codex/sessions/**/rollout-*.jsonl 和 archived_sessions/（CODEX_HOME 可改；子代理、被当作 MCP 服务时的会话不归档）

用法：
  python qa_to_notion.py                    同步当前目录所属项目的全部会话（增量）
  python qa_to_notion.py --project DIR      同步指定项目的全部会话
  python qa_to_notion.py --transcript FILE  只同步一个会话文件
  python qa_to_notion.py --title 主题       同时给当前会话的页面起标题（保留编号）
      在 Codex 里加 --current codex：当前会话 = 本项目最近更新的 Codex 会话
  python qa_to_notion.py --hook             作为 SessionEnd hook（Claude Code / Codex）：读取 stdin，后台上传，立即返回
      --agents claude：只归档这些工具的会话，不看 config.env 的 QA_AGENTS（--scope user 的全局 hook 用）
  python qa_to_notion.py --check            检查 Notion 配置和「问答汇总」页面
  可选：--dry-run 只写本地 Markdown；--full 保留每轮 AI 的全部文字（默认只保留最终回答）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager, nullcontext
from datetime import datetime
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent  # 代码所在目录（Skill 的 kit/，或按项目安装时的 <项目>/tools/qa_export/）


def arg_home() -> str:
    """数据目录：命令行的 --home（集中安装时每个项目一个目录，放 .env / config.env / 记录约定 / tags.json）。
    在 import 时就要用到，所以直接从 sys.argv 里取（和 argparse 一样，多次出现时取最后一个）；
    不给时数据和代码在同一个目录（按项目安装）。"""
    argv, home = sys.argv[1:], ""
    for i, a in enumerate(argv):
        if a == "--home" and i + 1 < len(argv):
            home = argv[i + 1]
        elif a.startswith("--home="):
            home = a.split("=", 1)[1]
    return home


def _file_value(f: Path, key: str) -> str:
    try:
        for line in f.read_text(encoding="utf-8").splitlines():
            k, sep, v = line.strip().partition("=")
            if sep and not k.startswith("#") and k.strip() == key:
                return v.strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


HOME_ARG = arg_home()
HERE = Path(HOME_ARG).expanduser().resolve() if HOME_ARG else CODE_DIR  # 数据目录
SHARED = HERE != CODE_DIR  # 集中安装：代码在 Skill 里，数据在 <中央目录>/projects/<项目>/
# 项目根目录：集中安装时以 config.env 的 QA_PROJECT_ROOT 为准（环境变量只在第一次安装、config.env 还没写时用）；
# 按项目安装时就是 <项目>/tools/qa_export/ 往上两级
_ROOT = (_file_value(HERE / "config.env", "QA_PROJECT_ROOT") or os.environ.get("QA_PROJECT_ROOT", "")) if SHARED else ""
PROJECT_ROOT = Path(_ROOT).expanduser().resolve() if _ROOT else HERE.parent.parent
if SHARED and not _ROOT:
    sys.exit(f"{HERE / 'config.env'} 里没有 QA_PROJECT_ROOT：集中安装的配置目录要通过 setup_project.py 生成")
if SHARED and not PROJECT_ROOT.is_dir():
    sys.exit(f"项目目录 {PROJECT_ROOT} 不存在（项目移动或改名了？）：请在项目的新位置重新运行一次 setup_project.py")


def check_home_arg(value: str) -> None:
    """argparse 解析出的 --home 必须和 import 时用的一致（例如被写成了别的选项的值时）。"""
    if value and Path(value).expanduser().resolve() != HERE:
        sys.exit(f"--home 参数没被正确识别（{value}）：请把 --home <配置目录> 单独写在命令里")
    central = Path(os.environ.get("NOTION_SYNC_CENTRAL") or CODE_DIR.parent.parent.parent)
    if not value and not SHARED and (CODE_DIR.parent / "SKILL.md").exists() and (central / "projects").is_dir():
        sys.exit("这是在 Skill 自己的 kit/ 里运行、又没带 --home：集中安装的项目请用 "
                 "`setup_project.py <项目> --status` 给出的命令（带 --home <配置目录>）")
ENV_FILE = HERE / ".env"            # 密钥（AI 不读取）
CONFIG_FILE = HERE / "config.env"   # 不含密钥的项目配置（记录目录页标题、模块等，可以直接查看和修改）
CLAUDE_HOME = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
PROJECTS_DIR = CLAUDE_HOME / "projects"
STATE_FILE = Path(os.environ.get("QA_NOTION_STATE") or CLAUDE_HOME / "qa_notion_state.json")  # 本机所有项目共用
LOG_FILE = CLAUDE_HOME / "qa_notion.log"
LOCK_FILE = CLAUDE_HOME / "qa_notion.lock"
CODEX_HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
CODEX_DIRS = (CODEX_HOME / "sessions", CODEX_HOME / "archived_sessions")  # 在 Codex 里归档的会话会移到 archived_sessions
ARCHIVE_AGENTS = ("claude", "codex")  # 能自动归档问答的工具
NOTION_VERSION = "2022-06-28"  # 固定 API 版本

# 本地副本的自动标签：命中任一关键词即打上该标签。
# 想按项目定制：在工具目录放 tags.json（{"标签": ["关键词", ...]}），或用 QA_TAGS_FILE 指定文件
DEFAULT_TAG_RULES = {
    "Bug修复": ["报错", "traceback", "exception", "bug", "修复", "error"],
    "部署运维": ["docker", "compose", "systemd", "部署", "服务器", "nginx", "cron"],
    "测试": ["测试", "pytest", "unittest", "test case", "单元测试"],
    "数据库": ["sql", "数据库", "postgres", "mysql", "sqlite", "redis"],
    "前端": ["前端", "css", "html", "react", "vue", "页面"],
    "AI集成": ["llm", "prompt", "提示词", "openai", "anthropic", "claude api"],
    "Notion": ["notion"],
}
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}

STRIP_TAGS = re.compile(
    r"<(system-reminder|ide_opened_file|ide_selection|ide_diagnostics|user-prompt-submit-hook)>.*?</\1>",
    re.S,
)
TASK_NOTE = "<task-notification>"  # 后台任务完成通知：系统事件，不是提问
MIDTURN_HEAD = re.compile(r"\s*The user sent a new message while you were working:\s*")
MIDTURN_TAIL = re.compile(r"\s*This is how Claude Code surfaces messages the user sends mid-turn[^\n]*")
PASTE_OPEN = re.compile(r"<pasted_content\b[^>]*>\s*")
PASTE_CLOSE = re.compile(r"\s*</pasted_content\b[^>]*>")
COMMAND_MARKERS = ("<command-name>", "<local-command-stdout>", "<local-command-stderr>",
                   "<bash-input>", "<bash-stdout>", "<bash-stderr>")
SECRET_PATTERNS = [
    (re.compile(r"(?i)([A-Za-z0-9_]*(?:api[_-]?key|secret|password|passwd|token)[A-Za-z0-9_]*)"
                r"(\s*[:=]\s*)(['\"]?)(?![0-9]+\b)[^\s'\"]{6,}\3"), r"\1\2\3***\3"),
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----", re.S), "[私钥已打码]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), "***"),  # JWT
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AKIA***"),  # AWS Access Key
    (re.compile(r"\b([a-zA-Z][a-zA-Z0-9+.-]*://)([^/\s:@]+):([^/\s@]+)@"), r"\1\2:***@"),  # 链接里的账号密码
    (re.compile(r"\b(sk-|sk-ant-|secret_|ntn_|ghp_|gho_|github_pat_|xox[abprs]-)[A-Za-z0-9_\-]{16,}"), r"\1***"),
    (re.compile(r"\b[A-Za-z0-9]{64}\b"), "***"),  # 64 位密钥（如部分交易所的 API Key / Secret）
]

RT_LIMIT, RT_PER_BLOCK, BLOCKS_PER_CALL, BYTES_PER_CALL = 2000, 100, 100, 400_000
NOTION_LANGS = {
    "bash", "c", "c#", "c++", "css", "diff", "docker", "go", "graphql", "html", "java",
    "javascript", "json", "kotlin", "makefile", "markdown", "mermaid", "php", "plain text",
    "powershell", "python", "r", "ruby", "rust", "scala", "shell", "sql", "swift",
    "typescript", "xml", "yaml",
}
LANG_ALIAS = {"py": "python", "python3": "python", "js": "javascript", "ts": "typescript",
              "sh": "shell", "zsh": "shell", "console": "shell", "yml": "yaml",
              "dockerfile": "docker", "md": "markdown", "cpp": "c++", "ps1": "powershell",
              "text": "plain text", "txt": "plain text", "": "plain text"}


# ───────────────────────── 通用工具 ─────────────────────────
def load_env() -> None:
    """依次读取 .env（密钥）和 config.env（项目配置）；已有的环境变量优先，空值不覆盖。"""
    for f in (ENV_FILE, CONFIG_FILE):
        if not f.exists():
            continue
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                v = v.strip().strip('"').strip("'")
                if v and not os.environ.get(k.strip()):
                    os.environ[k.strip()] = v


def set_env_value(key: str, value: str) -> None:
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines() if ENV_FILE.exists() else []
    for i, line in enumerate(lines):
        k, sep, _ = line.strip().partition("=")
        if sep and k.strip() == key:  # 也认得「KEY = value」
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def u16_chunks(s: str, limit: int = RT_LIMIT) -> list[str]:
    """按 Notion 的计数方式（UTF-16 码元，emoji 等算 2）切分，保证每段 ≤ limit。"""
    out, cur, n = [], [], 0
    for ch in s:
        w = 2 if ord(ch) > 0xFFFF else 1
        if cur and n + w > limit:
            out.append("".join(cur))
            cur, n = [], 0
        cur.append(ch)
        n += w
    out.append("".join(cur))
    return out


def redact(text: str) -> str:
    for pat, rep in SECRET_PATTERNS:
        text = pat.sub(rep, text)
    return text


def one_line(text: str, n: int) -> str:
    s = re.sub(r"\s+", " ", re.sub(r"```.*?```", " [代码] ", text, flags=re.S)).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def local_time(ts: str) -> datetime | None:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone()
    except (ValueError, AttributeError):
        return None


def fmt_ts(ts: str) -> str:
    dt = local_time(ts)
    return dt.strftime("%Y-%m-%d %H:%M") if dt else ""


def day_of(ts: str) -> str:
    dt = local_time(ts)
    return dt.strftime("%Y-%m-%d") if dt else time.strftime("%Y-%m-%d")


def project_name(cwd: str) -> str:
    return (Path(cwd).name or "unknown").replace(",", " ")[:90]


@contextmanager
def file_lock():
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    fh = open(LOCK_FILE, "w")
    try:
        try:
            import fcntl
            fcntl.flock(fh, fcntl.LOCK_EX)
        except ImportError:  # Windows：不加锁
            pass
        yield
    finally:
        fh.close()


def load_state(readonly: bool = False) -> dict:
    """状态 v2（页面模式）：pages 页面信息 / sessions 会话→页面 / key_page 每一轮→所在页面。
    readonly（预览用）：不改动状态文件。"""
    st: dict = {}
    if STATE_FILE.exists():
        try:
            st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            backup = ".v1-database.json"  # 旧的数据库模式状态：留作备份，页面模式从头开始
        except json.JSONDecodeError:
            st, backup = {}, f".corrupt-{time.strftime('%Y%m%d-%H%M%S')}.json"  # 文件坏了：留作备份，不覆盖
        if not isinstance(st, dict) or st.get("version") != 2:
            if not readonly:
                STATE_FILE.replace(STATE_FILE.with_name(STATE_FILE.stem + backup))
            st = {}
    return st if st else {"version": 2, "pages": {}, "sessions": {}, "key_page": {}}


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(STATE_FILE)


# ───────────────────────── 会话解析 ─────────────────────────
def _text_blocks(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content
                         if isinstance(b, dict) and b.get("type") == "text")
    return ""


def _clean_q(text: str) -> str:
    q = MIDTURN_TAIL.sub("", MIDTURN_HEAD.sub("", STRIP_TAGS.sub("", text))).strip()
    return PASTE_CLOSE.sub("\n【粘贴结束】", PASTE_OPEN.sub("【粘贴内容】\n", q)).strip()


def _extra_texts(text: str) -> list[str]:
    """工作中途补发的消息（一段里可能有多条）：逐条清理返回；系统文字（中断提示、任务通知、命令输出）丢弃。"""
    out = []
    for part in MIDTURN_HEAD.split(text or ""):
        if not part.strip() or TASK_NOTE in part or any(m in part for m in COMMAND_MARKERS):
            continue
        s = _clean_q(part)
        if s and not s.startswith(("[Request interrupted", "Caveat:")):
            out.append(s)
    return out


def _rel(path: str, cwd: str) -> str:
    try:
        return str(Path(path).resolve().relative_to(Path(cwd).resolve()))
    except (ValueError, OSError):
        return path


AGENTS_OVERRIDE = ""  # --agents：hook 命令里写死的工具列表，优先于 config.env


def qa_agents() -> list[str]:
    """归档哪些工具的会话：config.env 的 QA_AGENTS（claude / codex / other）。没写时只归档 Claude Code，和旧版本一致。"""
    raw = (AGENTS_OVERRIDE or os.environ.get("QA_AGENTS", "")).strip().lower()
    if not raw:
        return ["claude"]
    names = re.split(r"[,，、\s]+", raw)
    return [a for a in ARCHIVE_AGENTS if a in names]


def _first_json(path: Path) -> dict:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for i, line in enumerate(fh):
                if i > 5:
                    break
                try:
                    e = json.loads(line, strict=False)
                except (json.JSONDecodeError, ValueError):
                    continue
                return e if isinstance(e, dict) else {}
    except OSError:
        pass
    return {}


def codex_meta(path: Path) -> dict | None:
    """Codex 会话文件的第一行是 session_meta；不是 Codex 会话时返回 None。"""
    e = _first_json(path)
    if e.get("type") != "session_meta":
        return None
    p = e.get("payload")
    return p if isinstance(p, dict) else {}


def codex_subagent(meta: dict) -> bool:
    """不归档的 Codex 会话：子代理（source 是 {"subagent": …} 或带 parent_thread_id），
    以及 Codex 被别的程序当作 MCP 服务调用时的会话（source = "mcp"，提问来自那个程序，不是用户）。"""
    src = meta.get("source")
    return (isinstance(src, dict) and "subagent" in src) or bool(meta.get("parent_thread_id")) or src == "mcp"


def codex_session_id(meta: dict, path: Path) -> str:
    return str(meta.get("id") or meta.get("session_id") or path.stem)


def _codex_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(x["text"] for x in content if isinstance(x, dict) and isinstance(x.get("text"), str)
                         and str(x.get("type", "")).lower() in ("text", "input_text", "output_text"))
    return ""


def _str(v) -> str:
    return v if isinstance(v, str) else ""


CODEX_ITEMS = ("UserMessage", "AgentMessage", "FileChange", "Reasoning")
# Codex 的 IDE 扩展可能把「当前文件、选中的代码、打开的标签页」拼在提问前面，真正的提问在分隔行之后
IDE_CONTEXT_HEAD = "# Context from my IDE setup:"
IDE_REQUEST = re.compile(r"^## My request(?: for Codex)?:[ \t]*$", re.M)


def strip_ide_context(text: str) -> str:
    if not text.lstrip().startswith(IDE_CONTEXT_HEAD):
        return text  # 普通提问（哪怕里面有「## My request:」这样的标题）原样保留
    marks = list(IDE_REQUEST.finditer(text))
    return text[marks[-1].end():].strip() if marks else ""  # 只有上下文、找不到提问：不导出
# 旧版本 Codex 会把 AGENTS.md 内容、环境信息也记成 user_message；新版本的 UserMessage 条目里一般没有，以防万一都跳过
CODEX_INJECTED = ("<environment_context>", "<user_instructions>", "# AGENTS.md instructions")


def parse_codex(path: Path, full: bool = False) -> dict:
    """Codex 会话（rollout-*.jsonl）。OpenAI 说明这个格式不是稳定接口，所以只取最可靠的几样：
    每轮的用户消息（UserMessage）、task_complete 里的最终回答、FileChange 里的文件、turn_context 里的模型；
    认不出、类型不对的行一律跳过。
    - 进行中的轮次（还没有 task_complete）：这次不导出，下次再同步。
    - 被中断（turn_aborted）：之后没等新提问就续跑的，用续跑的最终回答；没续跑的，用已经给出的最后一条
      非过程说明的回复，没有这样的回复就不导出。"""
    rows = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                e = json.loads(line, strict=False)
            except (json.JSONDecodeError, ValueError):
                continue
            if not (isinstance(e, dict) and isinstance(e.get("payload"), dict)):
                continue
            kind, pl = e.get("type"), e["payload"]
            if kind == "event_msg" and pl.get("type") == "item_completed":
                it = pl.get("item")
                if isinstance(it, dict) and it.get("type") not in CODEX_ITEMS:
                    continue  # 命令输出等用不到的大条目不留在内存里
            elif kind == "event_msg" and pl.get("type") == "token_count":
                continue
            elif kind not in ("session_meta", "turn_context", "event_msg"):
                continue  # response_item（含系统提示、工具输出）用不到
            if kind == "session_meta" and any(r.get("type") == "session_meta" for r in rows):
                continue  # fork 出的会话还带着来源会话的 session_meta：只要第一条
            rows.append(e)
    meta = next((e["payload"] for e in rows if e.get("type") == "session_meta"), {})  # 第一条是本会话（fork 出的会话还带着来源会话的）
    cwd = _str(meta.get("cwd"))
    out = {"session_id": codex_session_id(meta, path), "cwd": cwd, "turns": [], "path": str(path), "agent": "codex"}
    if codex_subagent(meta):
        return out

    def item(e) -> dict:
        it = e["payload"].get("item") if e["payload"].get("type") == "item_completed" else None
        return it if isinstance(it, dict) else {}

    # 新旧两种写法按「段」（两个 task_started 之间）分别判断：旧版本里开始、升级后续接的会话，前面的旧格式轮次也要保留
    seg, segs, has_tasks = 0, [], False
    seg_user, seg_agent, seg_asked = set(), set(), set()
    for e in rows:
        ptype = e["payload"].get("type")
        if ptype == "task_started":
            seg += 1
            has_tasks = True
        segs.append(seg)
        kind = item(e).get("type")
        if kind == "UserMessage":
            seg_user.add(seg)
        elif kind == "AgentMessage":
            seg_agent.add(seg)
        if kind == "UserMessage" or ptype in ("user_message", "entered_review_mode"):
            seg_asked.add(seg)  # 这一段由用户发起（哪怕只发了图片、或是 /review）：不是续跑
    turns: list[dict] = []
    cur: dict | None = None
    fresh, model, effort = True, "", ""
    for e, sg in zip(rows, segs):
        p, ts = e["payload"], _str(e.get("timestamp"))
        if e.get("type") == "turn_context":
            model = _str(p.get("model")) or model
            if "effort" in p:
                effort = _str(p.get("effort"))  # 每轮以自己的设置为准（null = 没有）
            if cur is not None and not cur["done"]:
                cur["model"], cur["effort"] = model, effort
            continue
        if e.get("type") != "event_msg":
            continue
        ptype, it = p.get("type"), item(e)
        if ptype == "task_started":
            fresh = True
            if cur is not None and cur["aborted"] and sg not in seg_asked:
                cur["done"] = False  # 被中断后没等新提问就接着做（续跑）：续跑给出的最终回答仍算这一轮的
            continue
        if ptype in ("task_complete", "turn_aborted"):
            if cur is not None and not cur["done"]:
                last = _str(p.get("last_agent_message")) if ptype == "task_complete" else ""
                cur["a"], cur["done"] = (last or cur["final"]).strip(), True
                cur["aborted"] = ptype == "turn_aborted"
            fresh = True
            continue
        open_turn = cur is not None and not cur["done"]
        kind = it.get("type")
        if open_turn and (kind == "AgentMessage" or (ptype == "agent_message" and sg not in seg_agent)):
            txt = (_codex_text(it.get("content")) if kind else _str(p.get("message"))).strip()
            if txt:
                cur["all"].append(txt)
                if kind != "AgentMessage" or it.get("phase") != "commentary":
                    cur["final"] = txt  # 没有 task_complete 时的备用：最后一条非过程说明的消息
            continue
        if open_turn and kind == "FileChange":
            ch = it.get("changes")
            for fp in (ch if isinstance(ch, dict) else {}):
                if isinstance(fp, str) and fp not in cur["files"]:
                    cur["files"].append(fp)
            continue
        if open_turn and kind == "Reasoning":
            cur["thinking"] = True
            continue
        if kind == "UserMessage":
            text = _codex_text(it.get("content")).strip()
        elif ptype == "user_message" and sg not in seg_user and p.get("kind") in (None, "plain"):  # 旧版本的格式
            text = _str(p.get("message")).strip()
        else:
            continue
        if not text or text.startswith(CODEX_INJECTED):
            continue
        raw, text = text, strip_ide_context(text)
        if not text:
            continue
        if open_turn and not fresh and has_tasks:
            cur["q"] += "\n\n【补充】\n" + text  # 同一轮中途补发的消息
            continue
        fresh = False
        # 去重键用原文（含 IDE 上下文时也一样稳定）
        cur = {"key": hashlib.sha1(f"{ts}|{raw[:300]}".encode()).hexdigest()[:16], "ts": ts, "q": text,
               "a": "", "all": [], "final": "", "files": [], "model": model, "effort": effort,
               "thinking": False, "done": False, "aborted": False}
        turns.append(cur)
    for t in turns:
        answer = ("\n\n".join(t["all"]) if full and t["all"] else t["a"]).strip() if t["done"] else ""
        if t["done"] and t["a"] and answer:
            out["turns"].append({"key": t["key"], "ts": t["ts"], "q": redact(t["q"]), "a": redact(answer),
                                 "files": [_rel(f, cwd) for f in t["files"]], "model": t["model"],
                                 "effort": t["effort"], "thinking": t["thinking"], "agent": "codex"})
    return out


def parse_transcript(path: Path, full: bool = False) -> dict:
    if codex_meta(path) is not None:
        return parse_codex(path, full)
    session_id, cwd = path.stem, ""
    turns: list[dict] = []
    cur: dict | None = None
    seen: set = set()

    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            etype = e.get("type")
            if e.get("isSidechain"):
                continue
            if etype == "attachment":  # 工作中途补发的消息（排队消息）：并入当前这一轮的问题
                att = e.get("attachment") or {}
                if cur is not None and att.get("type") == "queued_command":
                    for extra in _extra_texts(_text_blocks(att.get("prompt"))):
                        cur["q"] += "\n\n【补充】\n" + extra
                continue
            if etype not in ("user", "assistant"):
                continue
            cwd = cwd or e.get("cwd") or ""
            session_id = e.get("sessionId") or session_id
            msg = e.get("message") or {}
            content = msg.get("content")

            if etype == "user":
                if e.get("isMeta"):
                    continue
                if isinstance(content, list) and any(
                        isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
                    # 工具结果里夹带的文字 = 工作中途补发的消息：每条都并入当前这一轮的问题
                    if cur is not None:
                        for b in content:
                            if isinstance(b, dict) and b.get("type") == "text":
                                for extra in _extra_texts(b.get("text", "")):
                                    cur["q"] += "\n\n【补充】\n" + extra
                    continue
                if e.get("isCompactSummary"):
                    continue  # 自动压缩的摘要（可能发生在一轮中间）：跳过，不打断当前这一轮
                raw = _text_blocks(content)
                if any(m in raw for m in COMMAND_MARKERS):
                    cur = None  # 斜杠命令 / ! 命令：其后的回答也不归档
                    continue
                if TASK_NOTE in raw:
                    continue  # 后台任务通知不是提问；之后的文字算当前这一轮回答的延续
                base = STRIP_TAGS.sub("", raw).strip()
                if not base or base.startswith(("Caveat:", "[Request interrupted")):
                    continue
                q = _clean_q(raw)
                ts = e.get("timestamp", "")
                # 去重键沿用清理前的文字，保证已上传的轮次不会因显示格式调整而被重复上传
                cur = {"key": hashlib.sha1(f"{ts}|{base[:300]}".encode()).hexdigest()[:16],
                       "ts": ts, "q": q, "all": [], "tail": [], "files": [], "model": "", "thinking": False}
                turns.append(cur)
                continue

            # assistant
            if cur is None or msg.get("model") == "<synthetic>" or not isinstance(content, list):
                continue
            cur["model"] = msg.get("model") or cur["model"]
            for b in content:
                if not isinstance(b, dict):
                    continue
                btype = b.get("type")
                if btype in ("thinking", "redacted_thinking"):
                    cur["thinking"] = True  # 只记「有没有思考」用于标题，思考内容一律不导出
                elif btype == "text":
                    txt = (b.get("text") or "").strip()
                    sig = (msg.get("id"), txt)
                    if txt and sig not in seen:
                        seen.add(sig)
                        cur["all"].append(txt)
                        cur["tail"].append(txt)
                elif btype == "tool_use":
                    cur["tail"] = []  # 最终回答 = 最后一次工具调用之后的文字
                    if b.get("name") in EDIT_TOOLS:
                        inp = b.get("input") or {}
                        fp = inp.get("file_path") or inp.get("notebook_path")
                        if fp and fp not in cur["files"]:
                            cur["files"].append(fp)

    out = []
    for t in turns:
        if not t["tail"]:  # 最后一个动作是工具调用 = 这一轮还没给出最终回答（进行中 / 被中断），下次再同步
            continue
        answer = "\n\n".join(t["all"] if full else t["tail"]).strip()
        if answer:
            out.append({"key": t["key"], "ts": t["ts"], "q": redact(t["q"]),
                        "a": redact(answer), "files": [_rel(f, cwd) for f in t["files"]],
                        "model": t["model"], "thinking": t["thinking"]})
    return {"session_id": session_id, "cwd": cwd, "turns": out, "path": str(path)}


def transcript_agent(path: Path) -> str:
    return "codex" if codex_meta(path) is not None else "claude"


def resolve_transcript(path: str) -> str:
    """Codex 在归档（archive）会话时会把文件移到 archived_sessions：旧路径不在了就去那里找。"""
    if path and not Path(path).exists():
        moved = CODEX_HOME / "archived_sessions" / Path(path).name
        if moved.exists():
            return str(moved)
    return path


def _under(path: str, root: str) -> bool:
    c = str(Path(path).resolve())
    return c == root or c.startswith(root + os.sep)


def codex_sessions(project: str) -> list[Path]:
    """本项目的 Codex 会话（不含子代理），按修改时间排序。"""
    root = str(Path(project).resolve())
    found: dict[str, Path] = {}
    for d in CODEX_DIRS:
        for f in d.glob("**/rollout-*.jsonl"):
            try:
                meta = codex_meta(f)
                cwd = meta.get("cwd") if meta else None
                if isinstance(cwd, str) and cwd and not codex_subagent(meta) and _under(cwd, root):
                    sid = codex_session_id(meta, f)
                    if sid not in found or f.stat().st_mtime > found[sid].stat().st_mtime:
                        found[sid] = f  # 同一会话在 sessions 和 archived_sessions 都有时，用较新的那份
            except (OSError, ValueError, TypeError):
                continue  # 格式变了或文件刚被移走：跳过这一个
    return sorted(found.values(), key=lambda p: p.stat().st_mtime)


def find_transcripts(project: str, agents: list[str] | None = None) -> list[Path]:
    root = str(Path(project).resolve())
    agents = qa_agents() if agents is None else agents
    found = codex_sessions(project) if "codex" in agents else []
    for f in (PROJECTS_DIR.glob("*/*.jsonl") if "claude" in agents else []):
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                for i, line in enumerate(fh):
                    if i > 60:
                        break
                    try:
                        c = json.loads(line).get("cwd")
                    except json.JSONDecodeError:
                        continue
                    if c:
                        if _under(c, root):
                            found.append(f)
                        break
        except OSError:
            continue
    return sorted(found, key=lambda p: p.stat().st_mtime)


def tag_rules() -> dict:
    f = Path(os.environ.get("QA_TAGS_FILE") or HERE / "tags.json")
    if f.is_file():
        try:
            rules = json.loads(f.read_text(encoding="utf-8-sig"))  # 允许带 BOM 的 UTF-8
            if isinstance(rules, dict):
                return {str(k): [str(x).lower() for x in v if str(x).strip()] for k, v in rules.items() if isinstance(v, list)}
            print(f"标签文件格式不对（应为 {{\"标签\": [\"关键词\"]}}），改用默认标签：{f}", file=sys.stderr)
        except (OSError, ValueError):  # ValueError 包含编码错误和 JSON 格式错误
            print(f"标签文件无法读取（需为 UTF-8 编码的 JSON），改用默认标签：{f}", file=sys.stderr)
    return DEFAULT_TAG_RULES


def tags_for(turns: list[dict]) -> list[str]:
    blob = " ".join(t["q"] + " " + t["a"] for t in turns).lower()
    return [tag for tag, kws in tag_rules().items() if any(k in blob for k in kws)]


# ───────────────────────── 本地 Markdown ─────────────────────────
def short_id(sid: str) -> str:
    """文件名用的短 ID。Claude Code 是随机 UUID，取前 8 位；Codex 是 UUIDv7（前几位是时间），取后 8 位。"""
    return sid[-8:] if len(sid) == 36 and sid[14] == "7" else sid[:8]


def write_markdown(sess: dict) -> Path:
    turns = sess["turns"]
    cwd = Path(sess["cwd"] or ".").resolve()
    # 会话在项目子目录（如 web/）里开的，副本也放到项目根的 docs/qa-logs（已加入 .gitignore）
    proj = PROJECT_ROOT if cwd == PROJECT_ROOT or PROJECT_ROOT in cwd.parents else cwd
    outdir = Path(os.environ.get("QA_LOCAL_DIR") or proj / "docs" / "qa-logs")
    outdir.mkdir(parents=True, exist_ok=True)
    f = outdir / f"{day_of(turns[0]['ts'])}_{short_id(sess['session_id'])}.md"
    parts = [f"# {project_name(sess['cwd'])} · {day_of(turns[0]['ts'])} · {one_line(turns[0]['q'], 40)}",
             "", f"> 会话 `{sess['session_id']}` ｜ {len(turns)} 轮 ｜ 标签：{'、'.join(tags_for(turns)) or '无'}", ""]
    for n, t in enumerate(turns, 1):
        # 与 Notion 页面上的模型标识相同，例：Claude-Claude Opus 5.5 (Thinking)；模型名不是字符串（会话记录异常）时不写，不中断整次同步
        who = model_label(t)[3:] if isinstance(t.get("model"), str) and t["model"] else ""
        parts += [f"## Q{n} · {one_line(t['q'], 60)}", "", f"**🙋 问**（{fmt_ts(t['ts'])}）", "",
                  t["q"], "", "**🤖 答**" + (f" · {who}" if who else ""), "", t["a"], ""]
        if t["files"]:
            parts += ["**📁 涉及文件**：" + "、".join(f"`{x}`" for x in t["files"]), ""]
        parts += ["---", ""]
    f.write_text("\n".join(parts), encoding="utf-8")
    return f


# ───────────────────────── Markdown → Notion blocks ─────────────────────────
# 只用 Notion 的基础块（段落 / 标题 / 列表 / 待办 / 代码 / 表格 / 引用 / 分割线），
# 这样同步到 Obsidian 后仍是干净的 Markdown。
INLINE = re.compile(r"(\*\*\*[^*\n]+\*\*\*|\*\*[^*\n]+\*\*|`[^`\n]+`|\[[^\]\n]+\]\(https?://[^)\s]+\)"
                    r"|(?<![\w*])\*[^*\s](?:[^*\n]*?[^*\s])?\*(?![\w*]))")  # 斜体两端不能是空格（避免 *.log *.tmp）
LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
SEP = "—" * 50  # 与「问答汇总」既有页面相同的分隔线


def rich(text: str, base: dict | None = None) -> list[dict]:
    out = []
    for part in INLINE.split(text):
        if not part:
            continue
        content, ann, link = part, dict(base or {}), None
        if part.startswith("***") and part.endswith("***") and len(part) > 6:
            content = part[3:-3]
            ann.update(bold=True, italic=True)
        elif part.startswith("**") and part.endswith("**") and len(part) > 4:
            content = part[2:-2]
            ann["bold"] = True
        elif part.startswith("`") and part.endswith("`") and len(part) > 2:
            content = part[1:-1]
            ann["code"] = True
        elif (m := LINK.fullmatch(part)):
            content, link = m.group(1), m.group(2)
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            content = part[1:-1]
            ann["italic"] = True
        for piece in (u16_chunks(content) if content else []):
            seg = {"type": "text", "text": {"content": piece}}
            if link:
                seg["text"]["link"] = {"url": link}
            if ann:
                seg["annotations"] = ann
            out.append(seg)
    return out


def text_block(btype: str, text: str, base: dict | None = None, **extra) -> list[dict]:
    r = rich(text, base)
    if not r:
        return [{"object": "block", "type": btype, btype: {"rich_text": [], **extra}}]
    return [{"object": "block", "type": btype, btype: {"rich_text": r[i:i + RT_PER_BLOCK], **extra}}
            for i in range(0, len(r), RT_PER_BLOCK)]


def empty() -> dict:
    return {"object": "block", "type": "paragraph", "paragraph": {"rich_text": []}}


def code_block(text: str, lang: str) -> list[dict]:
    lang = LANG_ALIAS.get(lang, lang)
    lang = lang if lang in NOTION_LANGS else "plain text"
    pieces = u16_chunks(text)
    return [{"object": "block", "type": "code",
             "code": {"language": lang,
                      "rich_text": [{"type": "text", "text": {"content": p}}
                                    for p in pieces[i:i + RT_PER_BLOCK]]}}
            for i in range(0, len(pieces), RT_PER_BLOCK)]


DIVIDER = {"object": "block", "type": "divider", "divider": {}}
TABLE_SEP = re.compile(r":?-{2,}:?")


def table_blocks(lines: list[str]) -> list[dict]:
    """Markdown 表格 → Notion 表格（同步到 Obsidian 仍是表格）；列数异常时退回代码块。"""
    rows = [[c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", ln.strip().strip("|"))]
            for ln in lines]
    is_sep = lambda r: any(r) and all(TABLE_SEP.fullmatch(c.replace(" ", "")) for c in r if c)
    header = len(rows) > 1 and is_sep(rows[1])
    rows = [r for r in rows if not is_sep(r)]
    width = max((len(r) for r in rows), default=0)
    if not rows or width < 2 or width > 20:
        return code_block("\n".join(lines), "plain text")
    out = []
    for start in range(0, len(rows), 99):  # 一个表格的行数上限按 99 分段
        chunk = rows[start:start + 99]
        cells = lambda r: [rich(c)[:RT_PER_BLOCK] for c in r + [""] * (width - len(r))]
        out.append({"object": "block", "type": "table", "table": {
            "table_width": width, "has_column_header": header and start == 0, "has_row_header": False,
            "children": [{"object": "block", "type": "table_row", "table_row": {"cells": cells(r)}} for r in chunk]}})
    return out


def md_to_blocks(md: str) -> list[dict]:
    blocks: list[dict] = []
    para: list[str] = []
    parent: dict | None = None  # 最近的顶层列表项，缩进的子项挂在它下面

    def flush():
        nonlocal parent
        if para:
            blocks.extend(text_block("paragraph", "\n".join(para)))
            para.clear()
            parent = None

    def add_item(bs: list[dict], indent: int):
        nonlocal parent
        if indent >= 2 and parent is not None:
            kids = parent[parent["type"]].setdefault("children", [])
            if len(kids) + len(bs) <= 100:
                kids.extend(bs)
                return
        blocks.extend(bs)
        parent = bs[-1]

    lines = md.splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i].expandtabs(4)
        s = raw.strip()
        indent = len(raw) - len(raw.lstrip(" "))
        if (fm := re.match(r"(`{3,}|~{3,})(.*)", s)):
            flush()
            parent = None
            ch, n = fm.group(1)[0], len(fm.group(1))
            lang, buf = fm.group(2).strip().lower(), []
            close = re.compile(re.escape(ch) + "{%d,}" % n)  # 只有同类、不短于开头的围栏才算结束
            i += 1
            while i < len(lines) and not close.fullmatch(lines[i].strip()):
                buf.append(lines[i])
                i += 1
            i += 1
            blocks.extend(code_block("\n".join(buf), lang.split()[0] if lang else ""))
            continue
        if s.startswith("|") and s.count("|") >= 2:
            flush()
            parent = None
            buf = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                buf.append(lines[i].strip())
                i += 1
            blocks.extend(table_blocks(buf))
            continue
        i += 1
        if not s:
            flush()
        elif re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", s):
            flush()
            parent = None
            blocks.append(dict(DIVIDER))
        elif (m := re.match(r"(#{1,6})\s+(.*)", s)):
            flush()
            parent = None
            blocks.extend(text_block(f"heading_{min(len(m.group(1)), 3)}", m.group(2).strip().rstrip("#").strip()))
        elif (m := re.match(r"[-*+]\s+\[([ xX])\]\s+(.*)", s)):
            flush()
            add_item(text_block("to_do", m.group(2), checked=m.group(1) in "xX"), indent)
        elif (m := re.match(r"[-*+]\s+(.*)", s)):
            flush()
            add_item(text_block("bulleted_list_item", m.group(1)), indent)
        elif (m := re.match(r"\d+[.)]\s+(.*)", s)):
            flush()
            add_item(text_block("numbered_list_item", m.group(1)), indent)
        elif s.startswith(">"):
            flush()
            parent = None
            blocks.extend(text_block("quote", s.lstrip(">").strip()))
        else:
            para.append(raw.rstrip())
    flush()
    return blocks


def weight(b: dict) -> int:
    """一个块连同嵌套子块的数量（Notion 单次请求的块数上限按它计算）。"""
    return 1 + sum(weight(c) for c in (b.get(b["type"]) or {}).get("children", []))


# ───────────────────────── 「问答汇总」页面排版 ─────────────────────────
def cn_num(n: int) -> str:
    d = "零一二三四五六七八九"
    if n < 10:
        return d[n]
    if n < 20:
        return "十" + (d[n % 10] if n % 10 else "")
    if n < 100:
        return d[n // 10] + "十" + (d[n % 10] if n % 10 else "")
    if n < 1000:
        h, r = divmod(n, 100)
        tail = "" if r == 0 else ("零" + d[r] if r < 10 else ("一" + cn_num(r) if r < 20 else cn_num(r)))
        return d[h] + "百" + tail
    return str(n)


def model_label(t: dict) -> str:
    """与既有页面一致：「#  Claude-Claude Opus 4.5 (Thinking)」；Codex：「#  Codex-GPT-5.5 (high)」（括号里是推理强度）。"""
    mid = t.get("model") or ""
    if t.get("agent") == "codex":
        head = f"#  Codex-{re.sub(r'^gpt', 'GPT', mid)}" if mid else "#  Codex"
        return head + (f" ({t['effort']})" if t.get("effort") else "")
    m = re.fullmatch(r"claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?", mid)
    name = f"Claude {m.group(1).title()} {m.group(2)}{'.' + m.group(3) if m.group(3) else ''}" if m else (mid or "Claude")
    return f"#  Claude-{name}" + (" (Thinking)" if t.get("thinking") else "")


def turn_blocks(n: int, t: dict) -> list[dict]:
    para = lambda s: text_block("paragraph", s)
    b = [empty(), empty(), empty()] + para(SEP) + para(f"《问题{cn_num(n)}》：") + para(SEP) + [empty()]
    b += md_to_blocks(t["q"])
    b += [empty(), empty(), empty()]
    b += text_block("heading_2", model_label(t), {"bold": True, "italic": True})
    b += [empty(), empty()]
    b += md_to_blocks(t["a"])
    b += [empty(), empty(), empty()] + para(SEP)
    return b


# ───────────────────────── 统一版式（记录和文档都按问答页的样子排） ─────────────────────────
# 参照「问答汇总」问答页（上面的 turn_blocks）：空行 = 空段落；分隔线 = 一行 50 个「—」的段落；
# 模型标识 = 粗斜体二级标题「#  Claude-…」，前空 3 行、后空 2 行。
# 一个「单元」与一轮问答同构，只是没有「提问」：
#   空 3 行、分隔线、单元标题、分隔线、空 1 行、（空 2 行、模型标识、空 2 行）、正文、空 3 行、分隔线
# 单元标题：记录 = 页首状态段；更新 = 「更新 · 时间」；追加的条目 = 开头的标题（内容不以标题开头时没有单元标题）。
def spacer(n: int) -> list[dict]:
    return [empty() for _ in range(n)]


def sep_block() -> list[dict]:
    return text_block("paragraph", SEP)


def label_block(label: str) -> list[dict]:
    return text_block("heading_2", label, {"bold": True, "italic": True})


def _label_part(label: str) -> list[dict]:
    return (spacer(2) + label_block(label) + spacer(2)) if label else []


def _plain_of(b: dict) -> str:
    return "".join(x.get("plain_text") or x.get("text", {}).get("content", "")
                   for x in (b.get(b["type"]) or {}).get("rich_text", []) or [])


# 「#  Claude-…」「#  Codex-…」只看开头；Codex 没有模型名时 model_label 给出的「#  Codex」「#  Codex (high)」要整行只有这些
LABEL_RE = re.compile(r"#\s{1,2}(Claude|Codex)-\S|#\s{1,2}Codex(?: \([^\s()]+\))?\s*$")


def _is_label(b: dict) -> bool:
    return b["type"] == "heading_2" and bool(LABEL_RE.match(_plain_of(b)))


def _trim_rich(rt: list[dict], head: int, tail: int) -> list[dict] | None:
    """从 rich_text 的开头去掉 head 个字符、结尾去掉 tail 个字符（可跨分段）；涉及非文字分段时放弃（返回 None）。"""
    out = [dict(x) for x in rt]
    for side, n in (("tail", tail), ("head", head)):
        while n > 0 and out:
            i = -1 if side == "tail" else 0
            seg = out[i]
            if seg.get("type") != "text":
                return None
            c = seg["text"]["content"]
            if len(c) <= n:
                n -= len(c)
                out.pop(i)
                continue
            seg = dict(seg)
            seg["text"] = dict(seg["text"], content=c[:-n] if side == "tail" else c[n:])
            if "plain_text" in seg:  # 从 Notion 读回的块带 plain_text：一起改，否则下一轮按旧文字再去一次，把正文删掉
                seg["plain_text"] = seg["text"]["content"]
            out[i] = seg
            n = 0
    return out


def _strip_sep_lines(b: dict, lead: bool, trail: bool) -> dict:
    """段落外侧手写的分隔线行（版式会自己加）：lead 去掉开头的、trail 去掉结尾的；跨分段也能处理，反复去到没有为止。
    只处理朝外的一侧，段落中间或朝内一侧的分隔线是作者写的，保留。"""
    if b["type"] != "paragraph":
        return b
    while True:
        rt = b["paragraph"].get("rich_text") or []
        plain = "".join(x.get("plain_text") or x.get("text", {}).get("content", "") for x in rt)
        head = tail = 0
        if trail:
            body = plain.rstrip()
            if body.endswith("\n" + SEP):
                tail = len(plain) - len(body[:-len(SEP)].rstrip("\n"))
        if lead:
            left = plain[:len(plain) - tail]
            if left.lstrip().startswith(SEP + "\n"):
                head = len(left) - len(left.lstrip()[len(SEP):].lstrip("\n"))
        if not (head or tail):
            return b
        new = _trim_rich(rt, head, tail)
        if new is None:
            return b
        b = dict(b)
        b["paragraph"] = dict(b["paragraph"], rich_text=new)


def _strip_edges(blocks: list[dict]) -> list[dict]:
    """去掉首尾多余的版式块（空段落、分隔线段落、Notion 分割线），以及首段开头 / 末段结尾手写的分隔线行，避免与版式重复。"""
    out = list(blocks)
    fmt = lambda b: b["type"] == "divider" or (b["type"] == "paragraph" and _plain_of(b).strip() in ("", SEP))
    while True:
        n = len(out)
        while out and fmt(out[0]):
            out.pop(0)
        while out and fmt(out[-1]):
            out.pop()
        if out:
            out[0] = _strip_sep_lines(out[0], lead=True, trail=len(out) == 1)
            out[-1] = _strip_sep_lines(out[-1], lead=len(out) == 1, trail=True)
        if len(out) == n and not (out and (fmt(out[0]) or fmt(out[-1]))):
            return out


def _take_label(body: list[dict], label: str) -> tuple[list[dict], str]:
    """开头区域（第一个正文标题之前）已经带着模型标识（例如把导出的页面再写回来）：只拿掉第一个标识，以及它前面
    导出时留下的独立分隔线段落；它后面的内容原样保留（多轮导出里第二轮起的标识、轮与轮之间的分隔线都留在正文里）。
    内容里的标识优先于传入的标识——历史内容是谁写的就标谁：单元用第一个标识，后面各轮仍标着各自的模型。"""
    body = _strip_edges(body)
    first_head = next((i for i, b in enumerate(body) if b["type"].startswith("heading_") and not _is_label(b)), len(body))
    at = next((i for i in range(first_head) if _is_label(body[i])), None)
    if at is None:
        return body, label
    is_sep = lambda b: b["type"] == "paragraph" and _plain_of(b).strip() == SEP
    lead = [b for b in body[:at] if not is_sep(b)]
    return _strip_edges(lead + body[at + 1:]), _plain_of(body[at]).strip()


def unit_blocks(title: list[dict], body: list[dict], label: str = "") -> list[dict]:
    """一个单元（与一轮问答同构）。title 为空时只有一条起始分隔线；label 为空时不加模型标识；标题和正文都空时返回 []。"""
    title = _strip_edges(title)
    body, label = _take_label(body, label)
    if not title and not body:
        return []
    head = spacer(3) + sep_block() + ((title + sep_block()) if title else []) + [empty()]
    return head + _label_part(label) + body + spacer(3) + sep_block()


def split_sections(blocks: list[dict]) -> tuple[list[dict], list[list[dict]]]:
    """页首（第一个分节标题之前的块）+ 各节。分节级别 = 出现至少两次的最高一级标题（只有一个时取最高一级），
    这一级或更高级的标题开始新的一节：后面单独出现的「# 附录」、开头单独的「### 说明」都不会打乱分节。"""
    heads = [i for i, b in enumerate(blocks) if b["type"].startswith("heading_") and not _is_label(b)]
    if not heads:
        return blocks, []
    lv = lambda i: int(blocks[i]["type"][-1])
    counts = {L: sum(1 for i in heads if lv(i) == L) for L in {lv(i) for i in heads}}
    level = next((L for L in sorted(counts) if counts[L] >= 2), min(counts))
    starts = [i for i in heads if lv(i) <= level]
    secs = [blocks[s:e] for s, e in zip(starts, starts[1:] + [len(blocks)])]
    return blocks[:starts[0]], secs


def doc_blocks(blocks: list[dict], label: str = "") -> list[dict]:
    """整篇文档（新建页面）：空 3 行、分隔线、页首、分隔线、空 1 行、（模型标识）、各大节、空 3 行、分隔线。
    大节之间：空 3 行、分隔线、空 1 行（与问答页一轮结束后的节奏一致）；节内部保持原样，和问答页的回答一样。"""
    if not split_sections(blocks)[1]:
        return unit_blocks([], blocks, label)  # 没有分节：整篇就是一个单元，模型标识由 unit_blocks 拿（只拿一次）
    blocks, label = _take_label(blocks, label)
    header, secs = split_sections(blocks)
    # 页首里残留的独立分隔线段落（导出后再写回来时会有）也是版式块，去掉
    header = [b for b in _strip_edges(header) if not (b["type"] == "paragraph" and _plain_of(b).strip() == SEP)]
    out = spacer(3) + sep_block() + ((header + sep_block()) if header else []) + [empty()] + _label_part(label)
    for i, s in enumerate(secs):
        if i:
            out += spacer(3) + sep_block() + [empty()]
        out += _strip_edges(s)
    return out + spacer(3) + sep_block()


def appended_unit(blocks: list[dict], label: str = "") -> list[dict]:
    """追加到已有页面的一段（经验条目、补充说明等）：第一块是标题（不是模型标识）就把它当单元标题。"""
    blocks = _strip_edges(blocks)
    if blocks and blocks[0]["type"].startswith("heading_") and not _is_label(blocks[0]):
        return unit_blocks(blocks[:1], blocks[1:], label)
    return unit_blocks([], blocks, label)


NO_LABEL = {"none", "无", "不加", "-", "—", "n/a", "na", "未知", "unknown", "auto", "null"}


def label_from(value: str) -> str | None:
    """「模型」的写法统一成问答页的标识；不加返回 ""；认不出返回 None（调用方报错，不猜）。
    可写：claude-opus-5-5 / Claude Opus 5.5 (Thinking) / Claude-Claude Opus 5.5 / gpt-5.5、Codex-GPT-5.5 (high) /
    Codex、Codex (high)（Codex 没有模型名时）/ 「#  Claude-…」「#  Codex…」整行 / 无。"""
    v = (value or "").strip()
    if not v or v.lower() in NO_LABEL:
        return ""
    if v.startswith("#"):
        return v if LABEL_RE.match(v) else None
    if re.fullmatch(r"claude-[a-z]+-\d+(?:-\d{1,2})?(?:-\d{8})?", v):
        return model_label({"model": v})
    if re.fullmatch(r"(?i)(gpt-[\w.\-]+|o\d[\w.\-]*)", v):
        return model_label({"agent": "codex", "model": v.lower()})
    if LABEL_RE.match("#  " + v):  # Claude-… / Codex-…，以及 Codex、Codex (high)
        return "#  " + v
    if re.match(r"Claude\s+\w", v):
        return "#  Claude-" + v
    return None


def session_label(sid: str = "", tail_bytes: int = 8_000_000) -> str:
    """当前（或指定）Claude Code 会话里、最近一轮 AI 回复所用的模型，按问答页的格式返回「#  Claude-…」。
    解析会话记录（先读末尾一段，必要时整份），只取出两个元数据：模型名、这一轮有没有思考；读不到或出任何错都返回空串，不猜。
    先读文件末尾一段；这一轮从那段之前就开始了，再从头逐行读一遍（不整份读进内存）。
    注意：子代理、工作流里的代理与主会话共用会话号（从 Claude Code 里启动的其他程序，如 Codex，也一样），
    读到的是主会话的模型，这时请显式指定。"""
    try:
        sid = (sid or os.environ.get("CLAUDE_CODE_SESSION_ID", "")).strip()
        if not re.fullmatch(r"[0-9A-Za-z-]{8,64}", sid):
            return ""
        files = sorted(PROJECTS_DIR.glob(f"*/{sid}.jsonl"), key=lambda f: f.stat().st_mtime)
        if not files:
            return ""
        path = files[-1]
        size = path.stat().st_size

        def scan(offset: int):
            model, thinking, boundary = "", False, False
            with open(path, "rb") as fh:
                fh.seek(offset)
                if offset:
                    fh.readline()  # 第一行可能是半行
                for raw_line in fh:
                    try:
                        e = json.loads(raw_line.decode("utf-8", "replace"))
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(e, dict) or e.get("isSidechain"):
                        continue
                    msg = e.get("message")
                    msg = msg if isinstance(msg, dict) else {}
                    content = msg.get("content")
                    if e.get("type") == "user":
                        if e.get("isMeta") or e.get("isCompactSummary"):
                            continue
                        if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
                            continue
                        raw = _text_blocks(content)
                        if TASK_NOTE in raw or not STRIP_TAGS.sub("", raw).strip():
                            continue
                        model, thinking, boundary = "", False, True  # 新的一轮
                    elif e.get("type") == "assistant":
                        m = msg.get("model")
                        if not isinstance(m, str) or m in ("", "<synthetic>") or not isinstance(content, list):
                            continue
                        model = m
                        if any(isinstance(b, dict) and b.get("type") in ("thinking", "redacted_thinking") for b in content):
                            thinking = True
            return model, thinking, boundary

        model, thinking, boundary = scan(max(0, size - tail_bytes))
        if not boundary and size > tail_bytes:
            model, thinking, _ = scan(0)
        return model_label({"model": model, "thinking": thinking}) if model else ""
    except Exception:
        return ""


def turn_groups(new: list[tuple[int, dict]]):
    """把若干轮打包成上传批次，每批只含完整的轮次；单轮超限时单独拆成多批，最后一批才算这一轮完成。"""
    cur, size, cnt, keys = [], 0, 0, []
    for n, t in new:
        tb = turn_blocks(n, t)
        tsize = sum(len(json.dumps(b)) for b in tb)
        tcnt = sum(weight(b) for b in tb)
        if tcnt > BLOCKS_PER_CALL or tsize > BYTES_PER_CALL:
            if cur:
                yield cur, keys, None
                cur, size, cnt, keys = [], 0, 0, []
            parts = list(batches(tb))
            for i, g in enumerate(parts):  # 第三项 (轮次键, 第几批)：用于失败后续传时跳过已写入的批
                yield g, ([t["key"]] if i == len(parts) - 1 else []), (t["key"], i)
            continue
        if cur and (cnt + tcnt > BLOCKS_PER_CALL or size + tsize > BYTES_PER_CALL):
            yield cur, keys, None
            cur, size, cnt, keys = [], 0, 0, []
        cur += tb
        size += tsize
        cnt += tcnt
        keys.append(t["key"])
    if cur:
        yield cur, keys, None


def batches(blocks: list[dict]):
    cur, size, cnt = [], 0, 0
    for blk in blocks:
        n, w = len(json.dumps(blk)), weight(blk)  # ensure_ascii=True，按上限估算字节数
        if cur and (cnt + w > BLOCKS_PER_CALL or size + n > BYTES_PER_CALL):
            yield cur
            cur, size, cnt = [], 0, 0
        cur.append(blk)
        size += n
        cnt += w
    if cur:
        yield cur


# ───────────────────────── Notion（页面模式） ─────────────────────────
NUM_RE = re.compile(r"^\s*(\d+)\s*[.．、]")


def notion():
    try:
        from notion_client import Client
    except ImportError:
        sys.exit("缺少依赖：pip install notion-client")
    token = os.environ.get("NOTION_TOKEN")
    if not token:
        sys.exit(f"缺少 NOTION_TOKEN，请填写 {ENV_FILE}")
    return Client(auth=token, notion_version=NOTION_VERSION)


def page_id_from(value: str) -> str:
    """接受 Notion 页面链接、带横线的 UUID 或 32 位 ID。"""
    v = (value or "").strip().split("?")[0].split("#")[0]
    m = re.search(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", v)
    if m:
        return m.group(0).replace("-", "").lower()
    ids = re.findall(r"(?<![0-9a-fA-F])[0-9a-fA-F]{32}(?![0-9a-fA-F])", v)
    return ids[-1].lower() if ids else ""


def parent_page() -> str:
    pid = page_id_from(os.environ.get("NOTION_PARENT_PAGE_ID", ""))
    if not pid:
        sys.exit(f"缺少 NOTION_PARENT_PAGE_ID（「问答汇总」页面链接或 ID），请填写 {ENV_FILE}")
    return pid


def title_prop(name: str) -> dict:
    return {"title": [{"type": "text", "text": {"content": u16_chunks(name)[0]}}]}


def child_pages(client, pid: str) -> list[tuple[str, str]]:
    out, cur = [], None
    while True:
        r = client.blocks.children.list(block_id=pid, page_size=100, **({"start_cursor": cur} if cur else {}))
        out += [(b["id"], b["child_page"]["title"]) for b in r["results"] if b["type"] == "child_page"]
        if not r.get("has_more"):
            return out
        cur = r["next_cursor"]


def next_number(client, parent: str, state: dict) -> int:
    mine = lambda x: x.get("parent") in (None, parent)  # 本机多个项目可能各用各的「问答汇总」页面
    nums = [int(m.group(1)) for _, t in child_pages(client, parent) if (m := NUM_RE.match(t))]
    nums += [p["num"] for p in state["pages"].values() if isinstance(p.get("num"), int) and mine(p)]
    nums += [r["num"] for r in state.get("reserved", {}).values()
             if isinstance(r.get("num"), int) and mine(r)]  # 待重建的页面占着号
    return max(nums, default=-1) + 1


GENERIC_Q = {"try again", "retry", "continue", "go on", "go", "ok", "okay", "yes", "继续", "继续吧", "好的",
             "好", "可以", "是的", "重试", "再试一次", "开始", "嗯"}


def _title_lines(q: str) -> list[str]:
    """问题里自己写的行优先（粘贴结束之后），否则用粘贴内容；跳过标记行和 @文件 引用。"""
    mark = re.compile(r"^(#{1,6}\s+|>\s*|[-*+]\s+|\d+[.)]\s+)+")
    unmd = lambda s: re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s).replace("**", "").replace("`", "")
    keep = lambda text: [s for s in (unmd(mark.sub("", ln.strip())).strip() for ln in text.split("【补充】")[0].splitlines())
                         if s and not s.startswith(("@", "<")) and s not in ("【粘贴内容】", "【粘贴结束】")]
    own = keep(q.split("【粘贴结束】", 1)[1]) if "【粘贴结束】" in q else []
    return own or keep(q)


def auto_title(turns: list[dict]) -> str:
    """自动标题：前三轮里第一个像样的问题（不是「继续」「try again」这类）。用 /save-qa 可以换成更准确的主题。"""
    clean = lambda s: one_line(s, 30).rstrip("，。,.；;：:！!？?")
    first = ""
    for t in turns[:3]:
        lines = _title_lines(t["q"])
        s = clean(lines[0]) if lines else ""
        first = first or s
        if len(s.replace(" ", "")) >= 6 and s.lower() not in GENERIC_Q:
            return s
    return first or "未命名问答"


def live_title(client, pid: str) -> str:
    p = client.pages.retrieve(page_id=pid)
    return "".join(x.get("plain_text", "") for v in p.get("properties", {}).values()
                   if v.get("type") == "title" for x in v.get("title", []))


def page_alive(client, pid: str) -> bool:
    try:
        p = client.pages.retrieve(page_id=pid)
    except Exception as e:
        if getattr(e, "status", None) == 404 or "object_not_found" in str(e):
            return False
        raise
    return not (p.get("archived") or p.get("in_trash"))


def upload(client, sess: dict, state: dict, title: str = "", project: str = "") -> str:
    parent = parent_page()
    project = project or str(PROJECT_ROOT)
    sid = sess["session_id"]
    kp = state["key_page"]
    # 同一会话 → 同一页；续接的会话（resume）带着旧轮次 → 续写到旧轮次所在的那一页
    pid = state["sessions"].get(sid) or next((kp[t["key"]] for t in sess["turns"] if t["key"] in kp), None)
    if pid and not page_alive(client, pid):  # 页面在 Notion 里被删了：按原编号整段重建
        old = state["pages"].get(pid, {})
        if isinstance(old.get("num"), int):
            resv = {"num": old["num"], "title": old.get("title", ""), "auto": old.get("auto", True),
                    "parent": old.get("parent", parent)}
            for k, v in kp.items():
                if v == pid:
                    state.setdefault("reserved", {})[k] = resv
        state["key_page"] = kp = {k: v for k, v in kp.items() if v != pid}
        state["sessions"] = {s: p for s, p in state["sessions"].items() if p != pid}
        state["pages"].pop(pid, None)
        pid = None
    new = [t for t in sess["turns"] if t["key"] not in kp]
    if not new and not (title and pid):
        if pid:
            state["sessions"][sid] = pid
            save_state(state)
        return f"无新增：{short_id(sid)}"

    if pid is None:
        title = title or state.get("pending_titles", {}).pop(sid, "")  # 会话还没有完成的轮次时先记下的标题
        res = state.setdefault("reserved", {})
        r = next((res[t["key"]] for t in new if t["key"] in res), None)  # 重建的页面沿用原编号和手动标题
        if r:
            num = r["num"]
            title = title or ("" if r.get("auto", True) else NUM_RE.sub("", r["title"]).strip())
        else:
            num = next_number(client, parent, state)
        name = f"{num}. {title or auto_title(new)}"
        where = (r or {}).get("under") or parent  # 重建的页面放回它原来所在的位置
        page = client.pages.create(parent={"type": "page_id", "page_id": where}, properties=title_prop(name))
        pid = page["id"]
        if r:  # 页面建好了才释放预留的编号
            state["reserved"] = {k: v for k, v in res.items() if v != r}
        state["pages"][pid] = {"num": num, "title": name, "url": page.get("url", ""), "turns": 0, "auto": not title,
                               "parent": where, "project": project}
        state["sessions"][sid] = pid
        save_state(state)  # 先记下页面：中途失败时下次续传到这一页，而不是再建一页
    elif title:
        info = state["pages"].setdefault(pid, {"turns": 0})
        live = live_title(client, pid)
        m = NUM_RE.match(live)
        if m:  # 在 Notion 里手动改过编号：沿用页面上现在的编号
            info["num"] = int(m.group(1))
        name = f"{info['num']}. {title}" if isinstance(info.get("num"), int) else title
        client.pages.update(page_id=pid, properties=title_prop(name))
        info["title"], info["auto"] = name, False
    state["sessions"][sid] = pid
    info = state["pages"][pid]

    start = info.get("turns", 0)
    done = 0
    partial = state.setdefault("partial", {})  # 超长单轮拆成多批时，记录已写入的批数，失败重试时跳过
    for group, keys, part in turn_groups([(start + i + 1, t) for i, t in enumerate(new)]):
        if part and part[1] < partial.get(part[0], 0):
            continue
        client.blocks.children.append(block_id=pid, children=group)
        if part:
            partial[part[0]] = part[1] + 1
        for k in keys:
            kp[k] = pid
            partial.pop(k, None)
        done += len(keys)
        info["turns"] = start + done  # 成功一批记一批
        save_state(state)
        time.sleep(0.35)  # Notion 限速约 3 次/秒
    save_state(state)
    return (f"新增 {len(new)} 轮：{short_id(sid)} → 《{info.get('title', '')}》 {info.get('url', '')}"
            if new else f"已改标题：{info.get('title', '')} {info.get('url', '')}")


def rebuild_plan(sessions: list[dict], state: dict, parsed_ids: set[str], everything: bool,
                 project: str, parent: str) -> tuple[list[str], list[str], list[str]]:
    """返回（要重建的页面、因含手动内容跳过的页面、因会话文件已不在跳过的页面）。不访问 Notion。"""
    produced = {t["key"] for s in sessions for t in s["turns"]}
    owners: dict[str, set[str]] = {}
    for sid, pid in state["sessions"].items():
        owners.setdefault(pid, set()).add(sid)
    safe = {pid for pid, sids in owners.items() if sids <= parsed_ids}
    stale = set(state["pages"]) if everything else {pid for k, pid in state["key_page"].items() if k not in produced}
    pages = state["pages"]
    mine = lambda i: i.get("project") == project or (i.get("project") is None and i.get("parent") in (None, parent))
    stale = {p for p in stale if mine(pages.get(p, {}))}  # 只动本项目的页面（被移到别处的也算，重建在原处）
    manual = {p for p in stale if pages.get(p, {}).get("manual")}
    stale -= manual
    order = lambda ps: sorted(ps, key=lambda p: pages.get(p, {}).get("num", 0))
    return order(stale & safe), order(manual), order(stale - safe)


def print_plan(state: dict, todo: list[str], manual: list[str], missing: list[str]) -> None:
    title = lambda p: state["pages"].get(p, {}).get("title", p)
    if manual:
        print(f"跳过 {len(manual)} 个含手动添加内容的页面（重建会丢掉这些内容）：{'、'.join(map(title, manual))}")
    if missing:
        print(f"跳过 {len(missing)} 个页面（对应的会话文件已不在，无法重建）：{'、'.join(map(title, missing))}")


def rebuild_stale(client, sessions: list[dict], state: dict, parsed_ids: set[str],
                  everything: bool = False, project: str = "") -> list[str]:
    """解析规则改进后，页面里若有现在不再产生的轮次（例如被误当成提问的后台任务通知），
    把这些页面移入回收站并按原编号重建；everything=True 时重建全部页面（用于恢复编号顺序）。
    只处理「写进这一页的会话这次全都读到了」的页面：会话文件已被清理（Claude Code 默认约 30 天）的页面一律不动。"""
    produced = {t["key"] for s in sessions for t in s["turns"]}
    parent, project = parent_page(), project or str(PROJECT_ROOT)
    todo, manual, missing = rebuild_plan(sessions, state, parsed_ids, everything, project, parent)
    print_plan(state, todo, manual, missing)
    rebuilt = []
    for pid in todo:
        info = state["pages"].get(pid, {})
        keep = {k for k, p in state["key_page"].items() if p == pid and k in produced}
        resv = {"num": info.get("num"), "title": info.get("title", ""), "auto": info.get("auto", True),
                "parent": info.get("parent", parent)}
        try:
            p = client.pages.retrieve(page_id=pid)
            under = (p.get("parent") or {}).get("page_id")
            if under:  # 用户把页面移到了别的页面下：重建在原处，而不是搬回「问答汇总」
                resv["under"] = under.replace("-", "")
            live = "".join(x.get("plain_text", "") for v in p.get("properties", {}).values()
                           if v.get("type") == "title" for x in v.get("title", []))
            if live and live != info.get("title"):  # 在 Notion 里改过名：重建后沿用手动标题和编号
                m = NUM_RE.match(live)
                resv = dict(resv, num=int(m.group(1)) if m else info.get("num"), title=live, auto=False)
            if not (p.get("archived") or p.get("in_trash")):
                client.pages.update(page_id=pid, archived=True)  # 移入 Notion 回收站（30 天内可恢复）
        except Exception as e:
            if not (getattr(e, "status", None) == 404 or "object_not_found" in str(e)):
                raise
        for k in keep:
            state.setdefault("reserved", {})[k] = resv
        state["key_page"] = {k: p for k, p in state["key_page"].items() if p != pid}
        state["sessions"] = {s: p for s, p in state["sessions"].items() if p != pid}
        state["pages"].pop(pid, None)
        save_state(state)  # 每处理一页就保存，中途出错也不会丢失预留的编号
        rebuilt.append(resv["title"] or pid)
    return rebuilt


def retitle(client, sessions: list[dict], state: dict) -> None:
    """按当前的自动标题规则重算标题：只改仍是脚本自动标题、且在 Notion 里没被手动改过的页面。"""
    turns_by_page: dict[str, list[dict]] = {}
    for s in sessions:
        for t in s["turns"]:
            if state["key_page"].get(t["key"]):
                turns_by_page.setdefault(state["key_page"][t["key"]], []).append(t)
    changed = 0
    for pid, info in state["pages"].items():
        if not info.get("auto", False) or pid not in turns_by_page:
            continue
        p = client.pages.retrieve(page_id=pid)
        now = "".join(x.get("plain_text", "") for v in p.get("properties", {}).values()
                      if v.get("type") == "title" for x in v.get("title", []))
        if now != info["title"]:
            continue  # 在 Notion 里改过名：尊重手动标题
        new = f"{info['num']}. {auto_title(sorted(turns_by_page[pid], key=lambda t: t['ts']))}"
        if new != now:
            client.pages.update(page_id=pid, properties=title_prop(new))
            info["title"] = new
            changed += 1
            print(f"改标题：{now} → {new}")
    save_state(state)
    print(f"重算标题完成：改了 {changed} 个页面")


# ───────────────────────── 命令入口 ─────────────────────────
def safe_parse(f: Path, full: bool = False) -> dict:
    """一个会话文件解析出错（格式变了、文件被移走）只跳过这一个，不影响其他会话。"""
    try:
        if not f.exists():
            f = Path(resolve_transcript(str(f)))  # 等锁的时候 Codex 才把文件移到 archived_sessions
        return parse_transcript(f, full)
    except Exception as e:
        print(f"跳过无法解析的会话文件 {f.name}：{type(e).__name__}: {str(e)[:120]}")
        return {"session_id": f"unparsed:{f}", "cwd": "", "turns": [], "path": str(f)}


def run_hook() -> None:
    try:
        data = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return
    tp = resolve_transcript(data.get("transcript_path") or "")
    if not tp or not Path(tp).exists():
        return
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    log = open(LOG_FILE, "a", encoding="utf-8")
    log.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] {data.get('hook_event_name') or 'SessionEnd'} {data.get('reason', '')} {tp}\n")
    log.flush()
    agent = transcript_agent(Path(tp))
    if agent not in qa_agents():  # config.env 的 QA_AGENTS 里去掉了这个工具：hook 还在也不归档
        log.write(f"跳过：QA_AGENTS 里没有 {agent}\n")
        log.close()
        return
    kw = {"stdout": log, "stderr": log, "stdin": subprocess.DEVNULL}
    if os.name == "nt":
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    child = [sys.executable, str(Path(__file__).resolve())] + (["--home", str(HERE)] if SHARED else []) + ["--transcript", tp]
    subprocess.Popen(child, **kw)


def explain_api_error(e: Exception, what: str) -> str:
    code = getattr(e, "code", "") or ""
    tips = {"unauthorized": "密钥无效：在 Notion 集成管理页面重新复制密钥，填进 .env 的 NOTION_TOKEN",
            "object_not_found": "找不到页面：在该页面 ••• → Connections 里加上这个集成；集成只能访问创建它的那个工作区",
            "restricted_resource": "没有权限：集成对该页面没有读取 / 编辑权限",
            "validation_error": "页面链接或 ID 格式不对"}
    return f"{what}失败（{code or type(e).__name__}）：{tips.get(code, str(e)[:200])}"


def run_check() -> None:
    try:
        _run_check()
    except Exception as e:
        if type(e).__name__ not in ("APIResponseError", "RequestTimeoutError", "HTTPResponseError"):
            raise
        sys.exit(explain_api_error(e, "检查"))


def _run_check() -> None:
    c = notion()
    me = c.users.me()
    print(f"Token 正常：{me.get('name') or me.get('id')}")
    print(f"项目：{PROJECT_ROOT} ｜ 配置目录：{HERE}（{'集中安装' if SHARED else '按项目安装'}）")
    parent = parent_page()
    p = c.pages.retrieve(page_id=parent)
    name = "".join(t.get("plain_text", "") for v in p.get("properties", {}).values()
                   if v.get("type") == "title" for t in v.get("title", []))
    kids = child_pages(c, parent)
    print(f"「{name}」页面可访问：{p.get('url', '')}")
    print(f"现有子页面 {len(kids)} 个，下一个编号：{next_number(c, parent, load_state())}")
    names = {"claude": "Claude Code", "codex": "Codex"}
    print(f"归档的会话来源：{'、'.join(names[x] for x in qa_agents()) or '无（QA_AGENTS 里没有 claude 或 codex）'}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Claude Code / Codex 问答归档 → Markdown + Notion「问答汇总」页面", allow_abbrev=False)
    ap.add_argument("--project", default="", help="项目目录（默认是工具所在的项目根目录）")
    ap.add_argument("--transcript")
    ap.add_argument("--hook", action="store_true")
    ap.add_argument("--home", default="", help="数据目录（集中安装时每个项目一个，放 .env / config.env / 记录约定）")
    ap.add_argument("--agents", default="", help="只归档这些工具的会话（claude,codex），不看 config.env 的 QA_AGENTS")
    ap.add_argument("--init", action="store_true", help="同 --check（页面模式不需要建数据库）")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--title", default="", help="给当前会话的页面起标题（自动保留前面的编号）")
    ap.add_argument("--current", choices=["claude", "codex"], default="",
                    help="当前会话在哪个工具里（默认：有 CLAUDE_CODE_SESSION_ID 时是 Claude Code）；codex = 本项目最近更新的 Codex 会话")
    ap.add_argument("--retitle", action="store_true", help="按自动标题规则重算标题（不动手动改过的标题）")
    ap.add_argument("--rebuild-stale", action="store_true", help="解析规则改进后，按原编号重建含过时轮次的页面")
    ap.add_argument("--rebuild-all", action="store_true", help="按原编号和标题重建本工具建的全部页面（恢复侧边栏顺序）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--full", action="store_true")
    a = ap.parse_args()
    check_home_arg(a.home)
    load_env()
    global AGENTS_OVERRIDE
    AGENTS_OVERRIDE = a.agents

    if a.hook:
        return run_hook()
    if a.init or a.check:
        return run_check()

    if a.transcript and (a.rebuild_stale or a.rebuild_all):
        sys.exit("--rebuild-stale / --rebuild-all 需要读取全部会话，不能和 --transcript 一起用")
    project = str(Path(a.project).resolve()) if a.project else str(PROJECT_ROOT)
    if a.transcript:
        a.transcript = resolve_transcript(a.transcript)  # hook 启动后台上传之后，Codex 才把文件移走的情况
    files = [Path(a.transcript)] if a.transcript else find_transcripts(project)
    # --title 只作用于一个会话：--transcript 指定的那个，否则是当前会话；当前会话总要包含进来，--title 才不会落空
    title_sid = ""
    if a.title and a.transcript:
        title_sid = safe_parse(Path(a.transcript))["session_id"] if Path(a.transcript).exists() else ""
    elif a.title and a.current and a.current not in qa_agents():
        print(f"QA_AGENTS 里没有 {a.current}：这个工具的会话不归档，--title 没有用上")
    elif a.title and a.current != "codex" and os.environ.get("CLAUDE_CODE_SESSION_ID") and "claude" in qa_agents():
        title_sid = os.environ["CLAUDE_CODE_SESSION_ID"]
        if not any(f.stem == title_sid for f in files):
            files += list(PROJECTS_DIR.glob(f"*/{title_sid}.jsonl"))
    elif a.title and a.current == "codex":
        mine = codex_sessions(project)
        if mine:
            f = mine[-1]
            title_sid = codex_session_id(codex_meta(f) or {}, f)
            if f not in files:
                files.append(f)
    if not files:
        print("没有找到该项目的会话记录")
        return
    if not a.dry_run and not (os.environ.get("NOTION_TOKEN") and os.environ.get("NOTION_PARENT_PAGE_ID")):
        print(f"Notion 未配置完整（{ENV_FILE}），本次只写本地 Markdown")
        a.dry_run = True
    if a.title and not title_sid:
        print("找不到当前会话，--title 没有用上（Codex 里请加 --current codex）")
    client = None if a.dry_run else notion()
    with (nullcontext() if a.dry_run else file_lock()):  # 预览只读状态，不写 ~/.claude/
        state = load_state(readonly=a.dry_run)
        parsed = [safe_parse(f, a.full) for f in files]
        parsed_ids = {s["session_id"] for s in parsed}
        parsed = [s for s in parsed if s["turns"]]
        if a.title and title_sid and not any(s["session_id"] == title_sid for s in parsed):
            # 当前会话还没有完成的轮次（例如第一轮还在进行中）：先记下标题，这个会话第一次归档时使用
            if not a.dry_run:
                state.setdefault("pending_titles", {})[title_sid] = a.title
                save_state(state)
            print(f"当前会话还没有可归档的轮次：标题「{a.title}」{'已记下' if not a.dry_run else '（预览，没有记下）'}，"
                  "这个会话第一次归档时（会话结束，或下次同步）使用")
        if a.dry_run and a.retitle:
            sys.exit("--retitle 不支持 --dry-run：它只改脚本自动生成、且没在 Notion 里手动改过的标题，不动内容")
        if a.dry_run and (a.rebuild_stale or a.rebuild_all):
            todo, manual, missing = rebuild_plan(parsed, state, parsed_ids, a.rebuild_all, project, parent_page())
            print("# 重建预览（未改动）")
            print(f"将移入回收站并按原编号重建 {len(todo)} 个页面：{'、'.join(state['pages'][p].get('title', p) for p in todo) or '无'}")
            print_plan(state, todo, manual, missing)
            return
        if a.retitle and client:
            return retitle(client, parsed, state)
        if (a.rebuild_stale or a.rebuild_all) and client:
            for t in rebuild_stale(client, parsed, state, parsed_ids, everything=a.rebuild_all, project=project):
                print(f"已移入回收站，按原编号重建：{t}")
        # 上传顺序：要重建的页面按原编号先后，其余按会话开始时间（新页面的编号也就按时间递增）
        res = state.get("reserved", {})
        order = lambda s: (min((res[t["key"]]["num"] for t in s["turns"] if t["key"] in res), default=10 ** 9),
                           s["turns"][0]["ts"])
        parsed.sort(key=order)
        total = pending_total = 0
        for sess in parsed:
            md = write_markdown(sess)
            total += len(sess["turns"])
            if a.dry_run:
                pending = sum(t["key"] not in state["key_page"] for t in sess["turns"])
                pending_total += pending
                print(f"[本地] {len(sess['turns'])} 轮（待上传 {pending}）→ {md}")
                continue
            try:
                print(upload(client, sess, state, a.title if sess["session_id"] == title_sid else "", project))
            except Exception as e:
                print(f"上传失败 {short_id(sess['session_id'])}：{type(e).__name__}: {e}")
        print(f"完成：{len(files)} 个会话，共 {total} 轮问答" + (f"，其中待上传 {pending_total} 轮" if a.dry_run else "")
              + "；本地 Markdown 已更新")


if __name__ == "__main__":
    main()
