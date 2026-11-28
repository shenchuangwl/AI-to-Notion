#!/usr/bin/env python3
"""
qa_to_notion.py: 把 Claude Code 会话整理成「开发问答记录」，存到本地 Markdown 和 Notion「问答汇总」页面。

导出内容（白名单）：
  - 你输入的问题（真实的用户消息，不含命令、工具返回和系统注入）
  - AI 每轮最终给出的文字回答（最后一次工具调用之后的 text 块；思考过程和中间过程不导出）
  - 本轮通过 Edit / Write 改动过的文件清单（只写本地 Markdown）
其余所有块类型一律不导出。常见密钥格式会被自动打码。

Notion 排版（与「问答汇总」里 0～9 号页面一致，纯页面、不用数据库，方便同步到 Obsidian）：
  每个会话一个子页面「N. 主题」；页内每轮为
  分隔线 /《问题N》：/ 分隔线 → 问题 → 「#  Claude-Claude Opus 5.5 (Thinking)」→ 回答 → 分隔线

用法：
  python qa_to_notion.py                    同步当前目录所属项目的全部会话（增量）
  python qa_to_notion.py --project DIR      同步指定项目的全部会话
  python qa_to_notion.py --transcript FILE  只同步一个会话文件
  python qa_to_notion.py --title 主题       同时给当前会话的页面起标题（保留编号）
  python qa_to_notion.py --hook             作为 SessionEnd hook：读取 stdin，后台上传，立即返回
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
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent.parent  # 工具放在 <项目>/tools/qa_export/
ENV_FILE = HERE / ".env"            # 密钥（AI 不读取）
CONFIG_FILE = HERE / "config.env"   # 不含密钥的项目配置（记录目录页标题、模块等，可以直接查看和修改）
CLAUDE_HOME = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
PROJECTS_DIR = CLAUDE_HOME / "projects"
STATE_FILE = Path(os.environ.get("QA_NOTION_STATE") or CLAUDE_HOME / "qa_notion_state.json")  # 本机所有项目共用
LOG_FILE = CLAUDE_HOME / "qa_notion.log"
LOCK_FILE = CLAUDE_HOME / "qa_notion.lock"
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


def load_state() -> dict:
    """状态 v2（页面模式）：pages 页面信息 / sessions 会话→页面 / key_page 每一轮→所在页面。"""
    st: dict = {}
    if STATE_FILE.exists():
        try:
            st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            st = {}
        if st.get("version") != 2:  # 旧的数据库模式状态：留作备份，页面模式从头开始
            STATE_FILE.replace(STATE_FILE.with_name(STATE_FILE.stem + ".v1-database.json"))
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


def parse_transcript(path: Path, full: bool = False) -> dict:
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


def find_transcripts(project: str) -> list[Path]:
    root = str(Path(project).resolve())
    found = []
    for f in PROJECTS_DIR.glob("*/*.jsonl"):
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
                        c = str(Path(c).resolve())
                        if c == root or c.startswith(root + os.sep):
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
def write_markdown(sess: dict) -> Path:
    turns = sess["turns"]
    cwd = Path(sess["cwd"] or ".").resolve()
    # 会话在项目子目录（如 web/）里开的，副本也放到项目根的 docs/qa-logs（已加入 .gitignore）
    proj = PROJECT_ROOT if cwd == PROJECT_ROOT or PROJECT_ROOT in cwd.parents else cwd
    outdir = Path(os.environ.get("QA_LOCAL_DIR") or proj / "docs" / "qa-logs")
    outdir.mkdir(parents=True, exist_ok=True)
    f = outdir / f"{day_of(turns[0]['ts'])}_{sess['session_id'][:8]}.md"
    parts = [f"# {project_name(sess['cwd'])} · {day_of(turns[0]['ts'])} · {one_line(turns[0]['q'], 40)}",
             "", f"> 会话 `{sess['session_id']}` ｜ {len(turns)} 轮 ｜ 标签：{'、'.join(tags_for(turns)) or '无'}", ""]
    for n, t in enumerate(turns, 1):
        parts += [f"## Q{n} · {one_line(t['q'], 60)}", "", f"**🙋 问**（{fmt_ts(t['ts'])}）", "",
                  t["q"], "", "**🤖 答**", "", t["a"], ""]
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
    """与既有页面一致：「#  Claude-Claude Opus 4.5 (Thinking)」。"""
    mid = t.get("model") or ""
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
        return f"无新增：{sid[:8]}"

    if pid is None:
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
    return (f"新增 {len(new)} 轮：{sid[:8]} → 《{info.get('title', '')}》 {info.get('url', '')}"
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
def run_hook() -> None:
    try:
        data = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return
    tp = data.get("transcript_path")
    if not tp or not Path(tp).exists():
        return
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    log = open(LOG_FILE, "a", encoding="utf-8")
    log.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] SessionEnd {data.get('reason', '')} {tp}\n")
    log.flush()
    kw = {"stdout": log, "stderr": log, "stdin": subprocess.DEVNULL}
    if os.name == "nt":
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--transcript", tp], **kw)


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
    parent = parent_page()
    p = c.pages.retrieve(page_id=parent)
    name = "".join(t.get("plain_text", "") for v in p.get("properties", {}).values()
                   if v.get("type") == "title" for t in v.get("title", []))
    kids = child_pages(c, parent)
    print(f"「{name}」页面可访问：{p.get('url', '')}")
    print(f"现有子页面 {len(kids)} 个，下一个编号：{next_number(c, parent, load_state())}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Claude Code 问答归档 → Markdown + Notion「问答汇总」页面")
    ap.add_argument("--project", default="", help="项目目录（默认是工具所在的项目根目录）")
    ap.add_argument("--transcript")
    ap.add_argument("--hook", action="store_true")
    ap.add_argument("--init", action="store_true", help="同 --check（页面模式不需要建数据库）")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--title", default="", help="给当前会话的页面起标题（自动保留前面的编号）")
    ap.add_argument("--retitle", action="store_true", help="按自动标题规则重算标题（不动手动改过的标题）")
    ap.add_argument("--rebuild-stale", action="store_true", help="解析规则改进后，按原编号重建含过时轮次的页面")
    ap.add_argument("--rebuild-all", action="store_true", help="按原编号和标题重建本工具建的全部页面（恢复侧边栏顺序）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--full", action="store_true")
    a = ap.parse_args()
    load_env()

    if a.hook:
        return run_hook()
    if a.init or a.check:
        return run_check()

    if a.transcript and (a.rebuild_stale or a.rebuild_all):
        sys.exit("--rebuild-stale / --rebuild-all 需要读取全部会话，不能和 --transcript 一起用")
    project = str(Path(a.project).resolve()) if a.project else str(PROJECT_ROOT)
    files = [Path(a.transcript)] if a.transcript else find_transcripts(project)
    sid_now = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if a.title and sid_now and not a.transcript and not any(f.stem == sid_now for f in files):
        files += list(PROJECTS_DIR.glob(f"*/{sid_now}.jsonl"))  # 当前会话总要包含进来，--title 才不会落空
    if not files:
        print("没有找到该项目的会话记录")
        return
    if not a.dry_run and not (os.environ.get("NOTION_TOKEN") and os.environ.get("NOTION_PARENT_PAGE_ID")):
        print(f"Notion 未配置完整（{ENV_FILE}），本次只写本地 Markdown")
        a.dry_run = True
    # --title 只作用于一个会话：--transcript 指定的那个，否则是当前会话
    title_sid = (Path(a.transcript).stem if a.transcript else os.environ.get("CLAUDE_CODE_SESSION_ID", "")) if a.title else ""
    client = None if a.dry_run else notion()
    with file_lock():
        state = load_state()
        parsed = [parse_transcript(f, a.full) for f in files]
        parsed_ids = {s["session_id"] for s in parsed}
        parsed = [s for s in parsed if s["turns"]]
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
                print(f"上传失败 {sess['session_id'][:8]}：{type(e).__name__}: {e}")
        print(f"完成：{len(files)} 个会话，共 {total} 轮问答" + (f"，其中待上传 {pending_total} 轮" if a.dry_run else "")
              + "；本地 Markdown 已更新")


if __name__ == "__main__":
    main()
