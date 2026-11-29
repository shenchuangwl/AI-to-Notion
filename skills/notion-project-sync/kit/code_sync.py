#!/usr/bin/env python3
"""
code_sync.py：把本地代码文件同步成 Notion 页面（可选功能，不经过 AI）。

每个文件在父页面下生成一个子页面（标题 = 相对路径 + 时间），内容是代码块。
当前目录的 .notion_sync.json 记录「文件 → page_id + sha256」：内容没变就跳过；
内容变了，就把旧页面移入回收站，再建新页面，避免重复。

安全：
  - 不同步密钥和本机文件：.env、*.env（*.example 除外）、config.env、tags.json、.notion_sync.json，
    以及以 . 开头的文件和目录、docs/qa-logs、docs/req-logs
  - 上传前和问答归档一样打码（qa_to_notion.redact）

配置（与 qa_to_notion.py 共用同目录的 .env / config.env）：
  NOTION_TOKEN                 内部集成密钥
  NOTION_CODE_PARENT_PAGE_ID   代码页放在哪个页面下（可选，链接或 ID；默认 NOTION_PARENT_PAGE_ID）

用法：
  python code_sync.py src/ scripts/build.py --ext .py .yaml .md
  python code_sync.py src/ --exclude logs --dry-run
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import qa_to_notion as qa  # noqa: E402  复用 .env / config.env 读取、打码、切分和分批、Notion 客户端

STATE_FILE = ".notion_sync.json"
LANG_MAP = {
    ".py": "python", ".sh": "shell", ".bash": "bash", ".js": "javascript",
    ".ts": "typescript", ".json": "json", ".yaml": "yaml", ".yml": "yaml",
    ".toml": "toml", ".md": "markdown", ".sql": "sql", ".html": "html",
    ".css": "css", ".go": "go", ".rs": "rust", ".ini": "plain text",
    "Dockerfile": "docker",
}
DEFAULT_EXCLUDE = {"__pycache__", "node_modules", "venv", "logs"}  # 以 . 开头的目录一律跳过
SECRET_NAMES = {".env", "config.env", "tags.json", STATE_FILE}
LOCAL_DIRS = (("docs", "qa-logs"), ("docs", "req-logs"))


def lang_of(p: Path) -> str:
    return LANG_MAP.get(p.name) or LANG_MAP.get(p.suffix.lower(), "plain text")


def is_secret(name: str) -> bool:
    if name.endswith(".example"):
        return False
    return name in SECRET_NAMES or fnmatch.fnmatch(name, "*.env") or fnmatch.fnmatch(name, ".env.*")


def skipped(f: Path, base: Path, excludes: set[str]) -> str:
    """返回跳过的原因；不跳过时返回空字符串。"""
    try:
        parts = f.resolve().relative_to(base.resolve()).parts
    except ValueError:
        parts = f.parts
    if is_secret(f.name):
        return "密钥或本机配置文件"
    if any(p.startswith(".") for p in parts[:-1]) or (f.name.startswith(".") and not f.name.endswith(".example")):
        return "以 . 开头的文件或目录"
    if any(p in excludes for p in parts):
        return "排除的目录"
    if any(tuple(parts[i:i + 2]) == d for d in LOCAL_DIRS for i in range(len(parts) - 1)):
        return "问答 / 记录的本地副本"
    return ""


def collect(paths, exts, excludes) -> list[Path]:
    out = []
    for raw in paths:
        p = Path(raw)
        if p.is_file():
            why = "密钥或本机配置文件" if is_secret(p.name) else ""
            if why:
                print(f"跳过（{why}）：{p}")
                continue
            if not exts or p.suffix.lower() in exts or p.name in exts:
                out.append(p)
            continue
        for f in p.rglob("*"):
            if not f.is_file() or skipped(f, p, excludes):
                continue
            if exts and f.suffix.lower() not in exts and f.name not in exts:
                continue
            out.append(f)
    return sorted(set(out))


def code_blocks(text: str, lang: str) -> list[dict]:
    pieces = qa.u16_chunks(text) or [""]  # 按 Notion 的 UTF-16 计数切分，每段 ≤ 2000
    return [{"object": "block", "type": "code",
             "code": {"language": lang, "rich_text": [{"type": "text", "text": {"content": s}}
                                                      for s in pieces[i:i + qa.RT_PER_BLOCK]]}}
            for i in range(0, len(pieces), qa.RT_PER_BLOCK)]


def main() -> None:
    ap = argparse.ArgumentParser(description="把代码文件同步成 Notion 页面", allow_abbrev=False)
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--ext", nargs="*", default=[], help="只同步这些后缀，如 .py .yaml")
    ap.add_argument("--exclude", nargs="*", default=[], help="额外排除的目录名")
    ap.add_argument("--root", default=".", help="计算页面标题用的相对根目录")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--home", default="", help="数据目录（集中安装时每个项目一个，放 .env / config.env / 记录约定）")
    a = ap.parse_args()
    qa.check_home_arg(a.home)
    qa.load_env()

    parent = qa.page_id_from(os.environ.get("NOTION_CODE_PARENT_PAGE_ID") or os.environ.get("NOTION_PARENT_PAGE_ID", ""))
    if not a.dry_run and not (os.environ.get("NOTION_TOKEN") and parent):
        sys.exit(f"请先在 {qa.ENV_FILE} 填写 NOTION_TOKEN 和 NOTION_PARENT_PAGE_ID（或 NOTION_CODE_PARENT_PAGE_ID）")
    notion = None if a.dry_run else qa.notion()
    state_path = Path(STATE_FILE)
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    root = Path(a.root).resolve()
    exts = {e.lower() for e in a.ext}
    files = collect(a.paths, exts, DEFAULT_EXCLUDE | set(a.exclude))

    for f in files:
        try:
            raw = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            print(f"跳过（非文本）：{f}")
            continue
        try:
            key = str(f.resolve().relative_to(root))
        except ValueError:
            key = str(f)
        digest = hashlib.sha256(raw.encode()).hexdigest()
        if state.get(key, {}).get("sha256") == digest:
            print(f"未变化：{key}")
            continue
        text = qa.redact(raw)
        hits = sum(len(p.findall(raw)) for p, _ in qa.SECRET_PATTERNS)
        if a.dry_run:
            print(f"[预览] 将同步：{key}（{len(raw)} 字符，打码 {hits} 处）")
            continue

        old = state.get(key, {}).get("page_id")
        if old:
            try:
                notion.pages.update(page_id=old, archived=True)
            except Exception as e:  # 旧页面已被手动删除等情况
                print(f"  旧页面移入回收站失败（忽略）：{e}")

        groups = list(qa.batches(code_blocks(text, lang_of(f))))
        title = f"{key}  ·  {time.strftime('%Y-%m-%d %H:%M')}"
        page = notion.pages.create(parent={"type": "page_id", "page_id": parent},
                                   properties=qa.title_prop(title), children=groups[0])
        for g in groups[1:]:
            notion.blocks.children.append(block_id=page["id"], children=g)
            time.sleep(0.35)  # Notion 限速约 3 次/秒

        state[key] = {"page_id": page["id"], "sha256": digest}
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已同步：{key}（打码 {hits} 处）→ {page.get('url', page['id'])}")


if __name__ == "__main__":
    main()
