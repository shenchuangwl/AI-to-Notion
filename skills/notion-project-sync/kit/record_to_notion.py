#!/usr/bin/env python3
"""
record_to_notion.py：把项目里的需求 / 问题 / 决策记录写入 Notion（纯页面，不用数据库）。

记录由 AI 按记录约定（config.env 的 REQ_PROMPT_FILE，默认 RECORD_PROMPT.md）写成 Markdown，本脚本负责：
校验字段 → 打码 → 在 Notion 记录目录页（标题见 config.env 的 REQ_DIR_TITLE）下新建或更新一页 → 写本地副本。
纯页面、不用数据库（与「问答汇总」一致，同步到 Obsidian 后是干净的 Markdown）。
Notion 密钥只从工具配置目录的 .env 读取（按项目安装是 tools/qa_export/，集中安装是 <中央目录>/projects/<项目>/），AI 不接触密钥，也不直接调 Notion API。

每条记录一页，标题「N. 【问题】标题 · BUG-20261129-01」；正文按模板分节。版式与「问答汇总」问答页的一轮同构（一个「单元」）：
空 3 行、分隔线、页首状态段、分隔线、空 1 行、（空 2 行、模型标识、空 2 行）、正文、空 3 行、分隔线，页首状态段是第 5 块。
用编号更新时：页首状态段原地改写，进展以同样的单元追加在页尾，单元标题是「更新 · 时间」（正文里的小节降一级）。

字段「模型」（可选）决定单元里的模型标识（粗斜体「#  Claude-…」，与问答页相同）：
  不写、留空或写 auto：读当前 Claude Code 会话里最近一轮回复所用的模型（只取模型名和有没有思考），读不到就不加；
  写「无」：不加；也可直接写 Claude Opus 5.5 (Thinking)、claude-opus-5-5、gpt-5.5 等，认不出的写法报错，不猜。
  子代理、工作流里的代理与主会话共用会话号（从 Claude Code 里启动的其他程序，如 Codex，也一样），读到的是主会话的模型：
  它们写记录时要显式写「模型」，或写「无」。
  暂存时把写入当时定下的模型写进暂存文件；--flush 补传只用暂存文件里记下的「模型」，不读会话。

用法：
  record_to_notion.py --file REC.md          新建一条记录；字段区带「编号」时改为更新那条记录
  record_to_notion.py --file - <<'REC_EOF'   同上，从标准输入读取记录
  record_to_notion.py --file REC.md --dry-run   只校验并显示将写入的字段，不上传
  record_to_notion.py --find 关键词           按标题 / 编号查找已有记录（新建前先查，避免重复）
  record_to_notion.py --list                 最近的 10 条记录
  record_to_notion.py --init                 创建目录页（首次写入时也会自动创建）
  record_to_notion.py --check                检查密钥、目标页面和目录页
  record_to_notion.py --flush                重传因 Notion 不可用而暂存的记录（模型标识用写入时记下的，不读会话）

.env 配置（密钥文件）：
  NOTION_REQ_PAGE_ID   目录页放在哪个页面下（链接或 ID，可选，默认 NOTION_PARENT_PAGE_ID 即「问答汇总」）
  NOTION_REQ_DIR_ID    目录页 ID，首次创建后自动写入
  NOTION_REQ_DIR_FOR   建目录页时用的目标页面，自动写入；目标页面改了才会换目录页（手动移动目录页不影响）
config.env 配置（不含密钥）：
  REQ_DIR_TITLE        目录页标题（默认「需求与问题记录」；只在新建目录页时使用，之后可在 Notion 里直接改名）
  REQ_SCOPE            记录范围的说明，写在目录页开头（默认「本项目」）
  REQ_MODULES          可选模块，逗号或顿号分隔（默认：前端、后端、数据、接口、部署运维、测试、文档、其他）
  REQ_MODULE_ALIASES   模块别名，「别名=模块」逗号分隔，如 kernel=内核,console=控制台
  REQ_LOCAL_DIR        本地副本目录（可选，默认 <项目>/docs/req-logs）

调用的 Notion API（版本 2022-06-28，由 qa_to_notion.notion() 固定）：
  GET   /v1/blocks/{id}/children   列出目录页下的记录 / 读取页首状态行
  POST  /v1/pages                  新建目录页、记录页（children 每次 ≤ 100 块）
  PATCH /v1/pages/{id}             改标题
  PATCH /v1/blocks/{id}            原地改写页首状态行
  PATCH /v1/blocks/{id}/children   追加正文（每次 ≤ 100 块，单段文字 ≤ 2000 个 UTF-16 字符）
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import qa_to_notion as qa  # noqa: E402  复用 .env 读写、打码、Markdown→blocks、分批、Notion 客户端、文件锁

PROJECT_ROOT = qa.PROJECT_ROOT  # 集中安装时来自 config.env 的 QA_PROJECT_ROOT
MAX_TITLE, WARN_BODY, MAX_BODY = 80, 6000, 20000

TYPES = {"需求": "REQ", "问题": "BUG", "决策": "DEC"}
TYPE_ALIAS = {"requirement": "需求", "feature": "需求", "req": "需求", "功能": "需求",
              "bug": "问题", "issue": "问题", "problem": "问题", "故障": "问题", "异常": "问题",
              "decision": "决策", "dec": "决策", "决定": "决策"}
# 状态 / 级别的别名：把常见写法映射到固定选项
STATUSES = ["待处理", "进行中", "待负责人决定", "已解决", "已决定", "已搁置"]
STATUS_ALIAS = {"open": "待处理", "todo": "待处理", "待办": "待处理", "未解决": "待处理",
                "仍有效": "待处理", "未关闭": "待处理", "未开始": "待处理",
                "doing": "进行中", "处理中": "进行中", "排查中": "进行中",
                "部分解决": "进行中", "部分缓解": "进行中", "已规避": "进行中",
                "需决定": "待负责人决定", "待决": "待负责人决定", "未决": "待负责人决定", "仍未决": "待负责人决定",
                "需要项目负责人决定": "待负责人决定", "待项目负责人决定": "待负责人决定",
                "done": "已解决", "resolved": "已解决", "fixed": "已解决", "已完成": "已解决",
                "完成": "已解决", "已修复": "已解决", "已修": "已解决",
                "decided": "已决定", "已确定": "已决定", "已决": "已决定", "已决并已执行": "已决定",
                "设计如此": "已决定",
                "搁置": "已搁置", "暂缓": "已搁置", "取消": "已搁置", "本轮不做": "已搁置", "wontfix": "已搁置"}
DEFAULT_STATUS = {"需求": "待处理", "问题": "待处理", "决策": "已决定"}
PRIORITIES = ["高", "中", "低"]
PRIORITY_ALIAS = {"p0": "高", "p1": "高", "high": "高", "major": "高", "高危": "高",
                  "p2": "中", "medium": "中", "minor": "中", "中危": "中",
                  "p3": "低", "low": "低", "info": "低", "低危": "低"}
# 模块由 config.env 的 REQ_MODULES 决定（configure() 读取）；别名只在目标模块存在时生效
DEFAULT_MODULES = ["前端", "后端", "数据", "接口", "部署运维", "测试", "文档", "其他"]
MODULES = list(DEFAULT_MODULES)
CUSTOM_ALIAS: dict = {}
GENERIC_MODULE_ALIAS = {
    "frontend": "前端", "ui": "前端", "页面": "前端", "界面": "前端", "backend": "后端", "server": "后端",
    "服务端": "后端", "database": "数据", "db": "数据", "数据库": "数据", "api": "接口",
    "deploy": "部署运维", "部署": "部署运维", "运维": "部署运维", "ops": "部署运维",
    "test": "测试", "tests": "测试", "测试验收": "测试", "docs": "文档", "doc": "文档", "other": "其他"}
KEY_ALIAS = {"类型": "type", "type": "type", "标题": "title", "title": "title",
             "模块": "modules", "module": "modules", "modules": "modules",
             "状态": "status", "status": "status", "优先级": "priority", "级别": "priority",
             "priority": "priority", "编号": "id", "id": "id",
             "文件": "files", "涉及文件": "files", "files": "files",
             "关联": "refs", "关联编号": "refs", "refs": "refs",
             "会话": "session", "session": "session", "模型": "model", "model": "model"}
COLORS = {"需求": "blue", "问题": "red", "决策": "purple",
          "待处理": "gray", "进行中": "yellow", "待负责人决定": "orange", "已解决": "green",
          "已决定": "purple", "已搁置": "brown",
          "高": "red", "中": "yellow", "低": "gray"}


class RecordError(Exception):
    """记录内容不合格：提示 AI 改正后重试。"""


def die(msg: str, code: int = 2) -> None:
    print(msg, file=sys.stderr)
    sys.exit(code)


# ───────────────────────── 记录解析与校验 ─────────────────────────
def _split(v: str) -> list[str]:
    return [x.strip().strip("`") for x in re.split(r"[,，、;；\s]+", v) if x.strip().strip("`")]


def _norm(value: str, allowed: list[str], alias: dict, label: str, errs: list[str]) -> str:
    v = value.strip()
    if v in allowed:
        return v
    squash = lambda s: re.sub(r"\s+", "", s.lower())  # 「Web 控制台」「web控制台」都能对上
    hit = alias.get(v.lower()) or {squash(k): a for k, a in alias.items()}.get(squash(v))
    if hit:
        return hit
    if squash(v) in {squash(a) for a in allowed}:
        return next(a for a in allowed if squash(a) == squash(v))
    errs.append(f"{label}「{v}」无效，可选：{' / '.join(allowed)}")
    return ""


def demote_sections(blocks: list[dict]) -> list[dict]:
    """更新里的小节降一级，挂在「更新 · 时间」下面（按块处理，不碰代码块里的 #）。
    模型标识不降级：留给版式识别，和新建一样只有一个。原地修改并返回 blocks。"""
    for b in blocks:
        if b["type"] in ("heading_1", "heading_2") and not qa._is_label(b):
            nt = f"heading_{int(b['type'][-1]) + 1}"
            b[nt] = b.pop(b["type"])
            b["type"] = nt
    return blocks


def parse_record(text: str) -> dict:
    text = text.lstrip("﻿")
    m = re.match(r"\s*---[ \t]*\n(.*?)\n---[ \t]*(?:\n|$)(.*)", text, re.S)
    if not m:
        raise RecordError("记录必须以两行 --- 包住的字段区开头（类型 / 标题 / 模块 / 状态 …），正文写在后面")
    head, body = m.group(1), m.group(2).strip()
    raw: dict[str, str] = {}
    errs: list[str] = []
    for ln in head.splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        km = re.match(r"([^:：]+?)\s*[:：]\s*(.*)$", ln)
        if not km:
            errs.append(f"无法识别的字段行：{ln}")
            continue
        key = KEY_ALIAS.get(km.group(1).strip().lower())
        if not key:
            errs.append(f"未知字段「{km.group(1).strip()}」，可用：类型、标题、模块、状态、优先级、编号、文件、关联、模型")
            continue
        val = km.group(2).strip()
        if key in ("type", "status", "priority", "modules", "model"):  # 只有取值固定的字段允许「 # 注释」，标题、关联编号原样保留
            val = re.sub(r"\s+#\s.*$", "", val).strip()
        raw[key] = val

    rec = {"id": raw.get("id", "").upper(), "title": raw.get("title", ""), "body": body,
           "session": raw.get("session", ""), "model": raw.get("model", ""), "type": "", "status": "", "priority": "",
           "modules": [], "files": _split(raw.get("files", "")),
           "refs": _split(raw.get("refs", ""))}  # 原样保留：文档里既有 V3-59 也有 v2-#19
    if rec["id"] and not re.fullmatch(r"(REQ|BUG|DEC)-\d{8}-\d{2,}", rec["id"]):
        errs.append(f"编号「{rec['id']}」格式不对，应形如 BUG-20261129-01；新建记录请删掉编号行")
    if rec["model"].lower() == "auto":
        rec["model"] = ""  # 与不写相同：从写这条记录的会话读取
    # 与其他自由文本一样打码，且在校验之前：暂存文件整份打码，补传时读到的也是打码后的写法，两条路结果一致
    rec["model"] = qa.redact(rec["model"])
    if rec["model"] and qa.label_from(rec["model"]) is None:
        errs.append(f"模型「{rec['model']}」认不出：写成 Claude Opus 5.5、claude-opus-5-5、gpt-5.5，或写「无」不加")
    if raw.get("type"):
        rec["type"] = _norm(raw["type"], list(TYPES), TYPE_ALIAS, "类型", errs)
    if raw.get("status"):
        rec["status"] = _norm(raw["status"], STATUSES, STATUS_ALIAS, "状态", errs)
    if raw.get("priority"):
        rec["priority"] = _norm(raw["priority"], PRIORITIES, PRIORITY_ALIAS, "优先级", errs)
    for mod in [x.strip().strip("`") for x in re.split(r"[,，、;；/]+", raw.get("modules", "")) if x.strip()]:
        n = _norm(mod, MODULES, module_alias(), "模块", errs)
        if n and n not in rec["modules"]:
            rec["modules"].append(n)

    if not rec["id"]:  # 新建：这些字段必填
        for k, label in (("type", "类型"), ("title", "标题")):
            if not raw.get(k):
                errs.append(f"新建记录缺少「{label}」")
        if not raw.get("modules"):
            errs.append(f"新建记录缺少「模块」，可选：{' / '.join(MODULES)}")
        if rec["type"] and not rec["status"]:
            rec["status"] = DEFAULT_STATUS[rec["type"]]
    if len(rec["title"]) > MAX_TITLE:
        errs.append(f"标题过长（{len(rec['title'])} 字），请控制在 {MAX_TITLE} 字以内")
    if not body:
        errs.append("正文为空：字段区后面要写记录内容")
    elif len(body) > MAX_BODY:
        errs.append(f"正文过长（{len(body)} 字），上限 {MAX_BODY}：只写结论和要点，不要粘贴日志或代码全文")
    elif not qa._strip_edges(qa.md_to_blocks(body)):  # 版式会去掉首尾的分隔线和空段落，写进去就是空正文
        errs.append("正文为空：只有分隔线，没有内容")
    elif not qa._take_label(demote_sections(qa.md_to_blocks(body)) if rec["id"] else qa.md_to_blocks(body), "")[0]:
        # 只有模型标识（可带分隔线）：版式拿走它后正文为空。更新按降级后的块判断（「# ***#  Claude-…***」降一级后就是标识）
        errs.append("正文为空：只有模型标识，没有内容")
    if errs:
        raise RecordError("记录未保存，请修改后重试：\n- " + "\n- ".join(errs))

    rec["title"] = qa.redact(rec["title"])
    rec["body"] = qa.redact(body)
    rec["files"] = [qa.redact(f) for f in rec["files"]]
    rec["refs"] = [qa.redact(r) for r in rec["refs"]]
    rec["session"] = rec["session"] or os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    return rec


# ───────────────────────── Notion 辅助（页面模式） ─────────────────────────
DIR_TITLE = "需求与问题记录"
SCOPE = "本项目"
RID_RE = re.compile(r"\b(REQ|BUG|DEC)-(\d{8})-(\d{2,})\b")
CORE_RE = re.compile(r"^\s*\d+\s*[.．、]\s*|\s*·\s*(REQ|BUG|DEC)-\d{8}-\d{2,}\s*$")


def configure() -> None:
    """读取 config.env 里的项目配置（在 qa.load_env() 之后调用）。"""
    global DIR_TITLE, SCOPE, MODULES, CUSTOM_ALIAS
    DIR_TITLE = os.environ.get("REQ_DIR_TITLE", "").strip() or "需求与问题记录"
    SCOPE = os.environ.get("REQ_SCOPE", "").strip() or "本项目"
    mods = [x.strip() for x in re.split(r"[,，、;；]+", os.environ.get("REQ_MODULES", "")) if x.strip()]
    mods = mods or list(DEFAULT_MODULES)
    MODULES = mods + ([] if "其他" in mods else ["其他"])
    CUSTOM_ALIAS = {}  # REQ_MODULE_ALIASES=别名=模块,别名=模块
    for pair in re.split(r"[,，、;；]+", os.environ.get("REQ_MODULE_ALIASES", "")):
        if not pair.strip():
            continue
        k, sep, v = pair.partition("=")
        if not (sep and k.strip() and v.strip()):
            print(f"提示：REQ_MODULE_ALIASES 里「{pair.strip()}」不是「别名=模块」格式，已忽略", file=sys.stderr)
        elif v.strip() not in MODULES:
            print(f"提示：别名「{k.strip()}」指向的模块「{v.strip()}」不在 REQ_MODULES 里，已忽略", file=sys.stderr)
        else:
            CUSTOM_ALIAS[k.strip().lower()] = v.strip()


def module_alias() -> dict:
    out = {}
    for table in (CUSTOM_ALIAS, GENERIC_MODULE_ALIAS):
        for k, v in table.items():
            if v in MODULES:
                out.setdefault(k, v)
    return out


def target_page() -> str:
    return qa.page_id_from(os.environ.get("NOTION_REQ_PAGE_ID") or os.environ.get("NOTION_PARENT_PAGE_ID", ""))


def page_url(pid: str) -> str:
    return f"https://www.notion.so/{pid.replace('-', '')}"


def plain(block: dict) -> str:
    v = block.get(block.get("type"), {}) or {}
    return "".join(x.get("plain_text") or x.get("text", {}).get("content", "") for x in v.get("rich_text") or [])


def core_title(title: str) -> str:
    """「3. 【问题】xxx · BUG-20261129-01」→「【问题】xxx」，用于查重。"""
    return CORE_RE.sub("", title).strip()


def dir_parent(client, d: str) -> str:
    """缓存的目录页还在时返回它的父页面 ID，否则返回空字符串。"""
    try:
        p = client.pages.retrieve(page_id=d)
    except Exception as e:
        if getattr(e, "status", None) == 404 or "object_not_found" in str(e):
            return ""
        raise
    if p.get("archived") or p.get("in_trash"):
        return ""
    pid = (p.get("parent") or {}).get("page_id")
    return pid.replace("-", "") if pid else "?"  # 不在某个页面下（例如被移到工作区根目录）：当作位置已变


def remember_dir(d: str, target: str) -> None:
    for k, v in (("NOTION_REQ_DIR_ID", d), ("NOTION_REQ_DIR_FOR", target)):
        if os.environ.get(k) != v:
            qa.set_env_value(k, v)
            os.environ[k] = v


def ensure_dir(client) -> str:
    """找到记录目录页。用户在 Notion 里手动移动、改名目录页都没关系，照常使用；
    只有配置的目标页面（NOTION_REQ_PAGE_ID / NOTION_PARENT_PAGE_ID）改了，才去新目标页面下找或建目录页。"""
    d = os.environ.get("NOTION_REQ_DIR_ID")
    target = target_page()
    if d:
        where = dir_parent(client, d)
        recorded = os.environ.get("NOTION_REQ_DIR_FOR", "").replace("-", "")
        if where and (not target or where == target or not recorded or recorded == target):
            remember_dir(d, target or recorded)  # 旧版本没记目标页面：以现在的为准，不迁移
            return d
        if where:  # 配置的目标页面改了：在新目标页面下找或建目录页（旧目录页和记录不动）
            print(f"提示：记录目标页面已更改，改用新目标页面下的目录页「{DIR_TITLE}」（原目录页保留不动）")
    parent = target
    if not parent:
        die(f"没有目标页面：请在 {qa.ENV_FILE} 填写 NOTION_REQ_PAGE_ID（页面链接即可）或 NOTION_PARENT_PAGE_ID")
    found = next((pid for pid, t in qa.child_pages(client, parent)
                  if qa.NUM_RE.sub("", t).strip() == DIR_TITLE or t.strip() == DIR_TITLE), None)  # 允许手动加了编号
    if not found:
        page = client.pages.create(
            parent={"type": "page_id", "page_id": parent}, properties=qa.title_prop(DIR_TITLE),
            children=qa.spacer(3) + qa.sep_block()
            + qa.text_block("paragraph", f"{SCOPE}的需求、问题与负责人决策，由 AI 在对话中按约定自动记录。"
                                         "每条一页，标题带编号；后续进展在原页追加，原文不改。") + qa.sep_block())
        found = page["id"]
        print(f"已在目标页面下创建目录页「{DIR_TITLE}」：{page.get('url') or page_url(found)}")
    remember_dir(found, parent)
    return found


TAIL_RID = re.compile(r"·\s*((?:REQ|BUG|DEC)-\d{8}-\d{2,})\s*$")


def records(client, d: str) -> list[dict]:
    out = []
    for pid, t in qa.child_pages(client, d):
        m, n = TAIL_RID.search(t), qa.NUM_RE.match(t)  # 编号取标题末尾「 · 编号」，标题正文里提到别的编号不受影响
        rid = m.group(1) if m else (list(RID_RE.finditer(t))[-1].group(0) if RID_RE.search(t) else "")
        out.append({"id": pid, "title": t, "rid": rid, "num": int(n.group(1)) if n else None})
    return out


def header_text(rid: str, typ: str, status: str, priority: str, modules: list[str], files: list[str],
                refs: list[str], created: str, sid: str) -> str:
    l1 = (f"**类型**：{typ} ｜ **状态**：{status}" + (f" ｜ **级别**：{priority}" if priority else "")
          + f" ｜ **模块**：{'、'.join(modules) or '—'}")
    l2 = f"**编号**：{rid} ｜ **建立**：{created}" + (f" ｜ **会话**：`{sid[:8]}`" if sid else "")
    lines = [l1, l2]
    if files:
        lines.append("**涉及文件**：" + "、".join(f"`{f}`" for f in files))
    if refs:
        lines.append("**关联编号**：" + "、".join(refs))
    return "\n".join(lines)


def parse_header(text: str) -> dict:
    f = {}
    for line in text.splitlines():
        for part in line.split(" ｜ "):
            if "：" in part:
                k, v = part.split("：", 1)
                f[k.strip()] = v.strip()
    return f


def _items(v: str) -> list[str]:
    return [x for x in (y.strip().strip("`") for y in re.split(r"[、,，]", v or "")) if x and x != "—"]


def _merge(old: list[str], new: list[str]) -> list[str]:
    return old + [x for x in new if x not in old]


def _now() -> datetime:
    return datetime.now().astimezone()


def _stamp(now: datetime) -> str:
    return now.strftime("%Y-%m-%d %H:%M ") + now.strftime("%z")[:3]  # 例：2026-11-29 15:20 +07


# ───────────────────────── 本地副本与暂存 ─────────────────────────
def local_dir() -> Path:
    return Path(os.environ.get("REQ_LOCAL_DIR") or PROJECT_ROOT / "docs" / "req-logs")


def local_numbers(prefix: str) -> list[int]:
    d = local_dir()
    if not d.exists():
        return []
    return [int(m.group(1)) for f in d.glob(f"{prefix}-*.md")
            if (m := re.fullmatch(re.escape(prefix) + r"-(\d+)\.md", f.name))]


def write_local(rid: str, rec: dict, url: str, created: bool, ts: str) -> Path:
    d = local_dir()
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{rid}.md"
    who = (rec.get("shown_label", rec.get("label")) or "").lstrip("# ").strip()  # 与页面上的标识一致（upsert 定下）
    meta = (f"> 类型：{rec['type'] or '—'} ｜ 状态：{rec['status'] or '—'} ｜ "
            f"模块：{'、'.join(rec['modules']) or '—'} ｜ " + (f"模型：{who} ｜ " if who else "") + f"Notion：{url}")
    if created or not f.exists():
        parts = [f"# {rid} · {rec['title'] or '（标题见 Notion）'}", "", meta]
        if rec["files"]:
            parts += ["", "涉及文件：" + "、".join(f"`{x}`" for x in rec["files"])]
        if rec["refs"]:
            parts += ["", "关联编号：" + "、".join(rec["refs"])]
        parts += ["", f"## {'新建' if created else '更新'} · {ts}" + (f"（模型：{who}）" if who and created else ""), "", rec["body"], ""]
        f.write_text("\n".join(parts), encoding="utf-8")
    else:
        with open(f, "a", encoding="utf-8") as fh:
            fh.write(f"\n---\n\n## 更新 · {ts}（{meta.lstrip('> ')}）\n\n{rec['body']}\n")
    return f


def stash(text: str, reason: str, force_new: bool = False, label: str | None = None) -> None:
    d = local_dir() / "_pending"
    d.mkdir(parents=True, exist_ok=True)
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if sid and not re.search(r"(?m)^\s*(会话|session)\s*[:：]", text):
        text = re.sub(r"^(\s*---[ \t]*\n)", rf"\g<1>会话: {sid}\n", text.lstrip("﻿"), count=1)
    if label is not None:
        # 模型在写入时就定下来：补传（--flush）可能在别的会话、别的模型下进行，那时不能再读会话。
        # 只看字段区（两行 --- 之间）；字段区里写的是 auto、留空（都可带「 # 注释」）或没写，就换成 / 补上写入当时定下的模型。
        # 只用 [ \t]，不用 \s：不会跨行吞掉下一行
        value = label.lstrip("# ").strip() or "无"
        m = re.match(r"(\s*---[ \t]*\n)(.*?)(\n---[ \t]*(?:\n|$))", text.lstrip("﻿"), re.S)
        if m:
            head = m.group(2)
            auto = r"(?mi)^([ \t]*(?:模型|model)[ \t]*)[:：][ \t]*(?:auto)?[ \t]*(?:#.*)?$"
            if re.search(auto, head):
                head = re.sub(auto, lambda x: f"{x.group(1)}: {value}", head)
            elif not re.search(r"(?mi)^[ \t]*(模型|model)[ \t]*[:：]", head):
                head = f"模型: {value}\n" + head
            text = m.group(1) + head + m.group(3) + text.lstrip("﻿")[m.end():]
    # 文件名带 -force：--flush 时沿用 --force-new
    f = d / f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}{'-force' if force_new else ''}.md"
    f.write_text(qa.redact(text), encoding="utf-8")
    print(f"Notion 暂不可用（{reason}），记录已暂存到 {f}；恢复后运行 --flush 补传")


# ───────────────────────── 新建 / 更新 ─────────────────────────
def resolve_label(rec: dict, from_session: bool = True) -> str:
    """记录的模型标识：字段「模型」优先（parse_record 里已打码）；否则（仅在写入当时）从写这条记录的会话读取；都没有就不加，不猜。
    注意：子代理、工作流里的代理与主会话共用会话号（从 Claude Code 里启动的其他程序，如 Codex，也一样），
    从会话读到的是主会话的模型，所以它们要显式写「模型」或写「无」。"""
    if rec.get("model"):
        return qa.label_from(rec["model"]) or ""
    return qa.session_label(rec.get("session", "")) if from_session else ""


def upsert(client, rec: dict, force_new: bool = False) -> str:
    d = ensure_dir(client)
    now = _now()
    ts = _stamp(now)
    sid = rec["session"]
    existing = records(client, d)
    para = lambda s: qa.text_block("paragraph", s)
    if "label" not in rec:  # 正常写入时由 cmd_file 先定好；--flush 时只用暂存文件里记下的「模型」
        rec["label"] = resolve_label(rec, from_session=False)

    if rec["id"]:  # ── 更新已有记录：页首状态行原地更新，进展追加在页尾
        r = next((x for x in existing if x["rid"] == rec["id"]), None)
        if not r:
            raise RecordError(f"编号 {rec['id']} 不存在。先用 --find 查到正确编号；要新建记录请删掉编号行")
        kids = client.blocks.children.list(block_id=r["id"], page_size=10)["results"]
        hb = next((b for b in kids if b["type"] == "paragraph" and plain(b).startswith("类型：")), None)
        cur = parse_header(plain(hb)) if hb else {}
        m = re.search(r"【(需求|问题|决策)】", r["title"])
        old_type = cur.get("类型") or (m.group(1) if m else "")
        if rec["type"] and old_type and rec["type"] != old_type:
            raise RecordError(f"编号 {rec['id']} 是「{old_type}」，与记录里的类型「{rec['type']}」不一致")
        typ = rec["type"] or old_type
        old_status = cur.get("状态", "")
        status = rec["status"] or old_status
        modules = _merge(_items(cur.get("模块", "")), rec["modules"])
        files = _merge(_items(cur.get("涉及文件", "")), rec["files"])
        refs = _merge(_items(cur.get("关联编号", "")), rec["refs"])
        priority = rec["priority"] or cur.get("级别", "")
        change = f"（状态：{old_status or '—'} → {status}）" if rec["status"] and rec["status"] != old_status else ""
        title = r["title"]
        if rec["title"]:
            title = (f"{r['num']}. " if r["num"] is not None else "") + f"【{typ}】{rec['title']} · {rec['id']}"
        body_blocks = demote_sections(qa.md_to_blocks(rec["body"]))
        rec["shown_label"] = qa._take_label(body_blocks, rec["label"])[1]  # 实际写入的标识（正文开头自带的优先），本地副本写它
        # 与问答页一轮同构的「单元」：空 3 行、分隔线、更新标题、分隔线、（模型标识）、正文、空 3 行、分隔线
        blocks = qa.unit_blocks(qa.text_block("heading_2", f"更新 · {ts}{change}"), body_blocks, rec["label"])
        url = page_url(r["id"])
        written = False  # 顺序：先追加进展，再改页首状态行和标题；一步都没写成时才交给调用方暂存重试
        try:
            for group in qa.batches(blocks):
                client.blocks.children.append(block_id=r["id"], children=group)
                written = True
                time.sleep(0.35)
            if hb:
                text = header_text(rec["id"], typ, status, priority, modules, files, refs,
                                   cur.get("建立", ""), cur.get("会话", "").strip("`"))
                client.blocks.update(block_id=hb["id"], paragraph={"rich_text": qa.rich(text)[:qa.RT_PER_BLOCK]})
            if rec["title"]:
                client.pages.update(page_id=r["id"], properties=qa.title_prop(title))
        except Exception as e:
            if not written:
                raise
            rec.update(type=typ, status=status, modules=modules, files=files, refs=refs)
            write_local(rec["id"], rec, url, created=False, ts=ts)
            return (f"已更新 {rec['id']}（进展已追加），但页首状态行或标题没改成功（{type(e).__name__}）："
                    f"请在 Notion 里核对 → {url}；不要再 --flush 这条，以免重复追加")
        rec.update(type=typ, status=status, modules=modules, files=files, refs=refs)
        write_local(rec["id"], rec, url, created=False, ts=ts)
        return f"已更新 {rec['id']}「{core_title(title)}」{change} → {url}"

    # ── 新建记录：一条一页「N. 【类型】标题 · 编号」
    core = f"【{rec['type']}】{rec['title']}"
    if not force_new:
        dup = next((x for x in existing if core_title(x["title"]) == core), None)
        if dup:
            raise RecordError(f"已有同名记录 {dup['rid'] or dup['title']}（{page_url(dup['id'])}）。"
                              f"要追加进展请在字段区加「编号: {dup['rid']}」；确实是另一件事请改标题，或加 --force-new")
    prefix = f"{TYPES[rec['type']]}-{now.strftime('%Y%m%d')}"
    nums = [int(x["rid"].rsplit("-", 1)[1]) for x in existing if x["rid"].startswith(prefix + "-")]
    rid = f"{prefix}-{max(nums + local_numbers(prefix), default=0) + 1:02d}"
    seq = max([x["num"] for x in existing if x["num"] is not None], default=0) + 1
    title = f"{seq}. {core} · {rid}"
    head = header_text(rid, rec["type"], rec["status"], rec["priority"], rec["modules"],
                       rec["files"], rec["refs"], ts, sid)
    # 页首状态段放在第 5 块（前面是空 3 行和分隔线），更新时按前 10 块查找它
    body_blocks = qa.md_to_blocks(rec["body"])
    rec["shown_label"] = qa._take_label(body_blocks, rec["label"])[1]  # 实际写入的标识（正文开头自带的优先），本地副本写它
    groups = list(qa.batches(qa.unit_blocks(para(head), body_blocks, rec["label"])))
    page = client.pages.create(parent={"type": "page_id", "page_id": d}, properties=qa.title_prop(title),
                               children=groups[0])
    url = page.get("url") or page_url(page["id"])
    try:
        for group in groups[1:]:
            time.sleep(0.35)
            client.blocks.children.append(block_id=page["id"], children=group)
    except Exception as e:  # 页已建好：不暂存（否则补传会重复建页），提示用编号补齐
        write_local(rid, rec, url, created=True, ts=ts)
        return (f"已新建 {rid}「{core}」→ {url}；但正文后半段写入失败（{type(e).__name__}），"
                f"请用「编号: {rid}」把缺的部分再追加一次")
    write_local(rid, rec, url, created=True, ts=ts)
    return f"已新建 {rid}「{core}」→ {url}"


# ───────────────────────── 命令入口 ─────────────────────────
def notion_ready() -> bool:
    return bool(os.environ.get("NOTION_TOKEN"))


def cmd_file(path: str, dry: bool, force_new: bool) -> None:
    if path != "-" and not Path(path).is_file():
        die(f"文件不存在：{path}")
    text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    # 统一换行：标准输入不转换 CRLF / CR（文件经 read_text 已转换），解析、暂存、补传看到的是同一份文字
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    try:
        rec = parse_record(text)
    except RecordError as e:
        die(str(e))
    body_len = len(rec["body"])
    if dry:
        print(f"[校验通过] {'更新 ' + rec['id'] if rec['id'] else '新建'} ｜ 类型：{rec['type'] or '—'} ｜ "
              f"状态：{rec['status'] or '（不变）'} ｜ 模块：{'、'.join(rec['modules']) or '（不变）'} ｜ "
              f"标题：{rec['title'] or '（不变）'} ｜ 正文 {body_len} 字")
        return
    if body_len > WARN_BODY:
        print(f"提示：正文 {body_len} 字，偏长；以后尽量只写结论和要点")
    rec["label"] = resolve_label(rec)  # 写入当时就定下模型标识（暂存后补传也沿用它）
    if not notion_ready():
        return stash(text, "NOTION_TOKEN 未配置", force_new, rec["label"])
    client = qa.notion()
    with qa.file_lock():
        try:
            print(upsert(client, rec, force_new))
        except RecordError as e:
            die(str(e))
        except Exception as e:  # 网络 / 权限 / Notion 故障：先暂存，不丢记录
            stash(text, f"{type(e).__name__}: {str(e)[:200]}", force_new, rec["label"])


def cmd_flush(force_new: bool = False) -> None:
    d = local_dir() / "_pending"
    files = sorted(d.glob("*.md")) if d.exists() else []
    if not files:
        print("没有暂存的记录")
        return
    client = qa.notion()
    with qa.file_lock():
        for f in files:
            try:
                print(upsert(client, parse_record(f.read_text(encoding="utf-8")),
                             force_new or f.stem.endswith("-force")))
                f.unlink()
            except RecordError as e:
                print(f"{f.name} 内容不合格，已跳过（请手动修改后再 --flush）：{e}")
            except Exception as e:
                print(f"{f.name} 仍上传失败，已停止：{type(e).__name__}: {str(e)[:200]}")
                return
    print("暂存记录处理完毕")


def cmd_find(kw: str, recent: bool) -> None:
    client = qa.notion()
    d = os.environ.get("NOTION_REQ_DIR_ID")
    if not d:
        print("还没有记录（首次写入记录时会自动创建目录页）")
        return
    rows = records(client, d)
    rows = rows[-10:][::-1] if recent else [r for r in rows if kw.lower() in r["title"].lower()][:10]
    if not rows:
        print("没有找到记录")
        return
    for r in rows:
        print(f"{r['title']} → {page_url(r['id'])}")


def cmd_init() -> None:
    client = qa.notion()
    d = ensure_dir(client)
    print(f"记录目录页可访问：{DIR_TITLE} → {page_url(d)}")


def cmd_check() -> None:
    try:
        _cmd_check()
    except Exception as e:
        if type(e).__name__ not in ("APIResponseError", "RequestTimeoutError", "HTTPResponseError"):
            raise
        die(qa.explain_api_error(e, "检查"), 1)


def _cmd_check() -> None:
    client = qa.notion()
    me = client.users.me()
    print(f"Token 正常：{me.get('name') or me.get('id')}")
    pid = target_page()
    if not pid:
        print("没有目标页面：请填写 NOTION_REQ_PAGE_ID 或 NOTION_PARENT_PAGE_ID")
        return
    pg = client.pages.retrieve(page_id=pid)
    title = "".join(t.get("plain_text", "") for v in pg.get("properties", {}).values()
                    if v.get("type") == "title" for t in v.get("title", []))
    src = "NOTION_REQ_PAGE_ID" if os.environ.get("NOTION_REQ_PAGE_ID") else "NOTION_PARENT_PAGE_ID"
    print(f"目标页面可访问（来自 {src}）：{title or pid} → {pg.get('url', '')}")
    d = os.environ.get("NOTION_REQ_DIR_ID")
    where = dir_parent(client, d) if d else ""
    recorded = os.environ.get("NOTION_REQ_DIR_FOR", "").replace("-", "")
    if where and recorded and recorded != pid and where != pid:
        print(f"记录目标页面已更改：下次写记录时会在「{title or pid}」下找到或新建「{DIR_TITLE}」（原目录页保留不动）")
    elif where:
        print(f"记录目录页「{DIR_TITLE}」可访问，已有 {len(records(client, d))} 条记录 → {page_url(d)}")
    else:
        print(f"记录目录页尚未创建：运行 --init，或首次写入记录时自动创建在目标页面下")


def main() -> None:
    ap = argparse.ArgumentParser(description="项目 需求 / 问题 / 决策记录 → Notion（纯页面）", allow_abbrev=False)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--file", help="记录文件路径，- 表示从标准输入读取")
    g.add_argument("--find", metavar="关键词")
    g.add_argument("--list", action="store_true")
    g.add_argument("--init", action="store_true")
    g.add_argument("--check", action="store_true")
    g.add_argument("--flush", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force-new", action="store_true", help="允许新建与已有记录同名的记录")
    ap.add_argument("--home", default="", help="数据目录（集中安装时每个项目一个，放 .env / config.env / 记录约定）")
    a = ap.parse_args()
    qa.check_home_arg(a.home)
    qa.load_env()
    configure()
    if a.file:
        return cmd_file(a.file, a.dry_run, a.force_new)
    if a.find or a.list:
        return cmd_find(a.find or "", a.list)
    if a.init:
        return cmd_init()
    if a.check:
        return cmd_check()
    if a.flush:
        return cmd_flush(a.force_new)


if __name__ == "__main__":
    main()
