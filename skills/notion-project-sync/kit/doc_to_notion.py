#!/usr/bin/env python3
"""
doc_to_notion.py：把一篇 Markdown 文档写成 Notion 普通页面（不用数据库），或插入到已有页面。

用于「完整记录文档」（如 Hermes 两段式：实现过程 + 代码 / 命令 / Skill 范式）、方案说明、合并说明等
一次性文档。先用 --dry-run 预览，用户确认后再写入。

用法：
  doc_to_notion.py --file DOC.md --parent 页面链接 [--title 标题] [--dry-run]
      在父页面下新建子页面；不给 --title 时用文档第一行的 # 标题。父页面下已有同名页面时拒绝新建。
  doc_to_notion.py --file DOC.md --page 页面链接 [--top] [--dry-run]
      追加到已有页面末尾；--top 插到页首（第一个块之后，Notion API 不能插到第一个块之前）。
  --file - 表示从标准输入读取。

密钥只从 .env 读取；写入前统一打码；文字按 Notion 限制自动切分、分批（每次 ≤ 100 块）。
如果目标页面是问答归档建的页面，会把它标记为「含手动内容」，--rebuild-stale / --rebuild-all 不再重建它。
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import qa_to_notion as qa  # noqa: E402


def read_text(path: str) -> str:
    return sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")


def split_title(md: str) -> tuple[str, str]:
    """第一行是「# 标题」时取出来当页面标题，正文里去掉这一行。"""
    lines = md.lstrip("﻿").splitlines()
    i = next((k for k, ln in enumerate(lines) if ln.strip()), None)
    if i is not None and re.match(r"^#\s+\S", lines[i]):
        return lines[i][1:].strip(), "\n".join(lines[i + 1:])
    return "", md


def count_redactions(md: str) -> int:
    return sum(len(p.findall(md)) for p, _ in qa.SECRET_PATTERNS)


def page_title(client, pid: str) -> str:
    p = client.pages.retrieve(page_id=pid)
    if p.get("archived") or p.get("in_trash"):
        raise SystemExit(f"目标页面在回收站里：{p.get('url', pid)}")
    return "".join(t.get("plain_text", "") for v in p.get("properties", {}).values()
                   if v.get("type") == "title" for t in v.get("title", []))


def first_block(client, pid: str) -> str | None:
    r = client.blocks.children.list(block_id=pid, page_size=1)
    return r["results"][0]["id"] if r["results"] else None


def mark_manual(pid: str) -> bool:
    with qa.file_lock():
        state = qa.load_state()
        for key, info in state.get("pages", {}).items():
            if key.replace("-", "") == pid.replace("-", ""):
                info["manual"] = True
                qa.save_state(state)
                return True
    return False


def main() -> None:
    ap = argparse.ArgumentParser(description="Markdown 文档 → Notion 普通页面", allow_abbrev=False)
    ap.add_argument("--file", required=True, help="Markdown 文件，- 表示标准输入")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--parent", help="在这个页面下新建子页面（链接或 ID）")
    g.add_argument("--page", help="写入这个已有页面（链接或 ID）")
    ap.add_argument("--title", default="", help="新建页面的标题（默认取文档第一行 # 标题）")
    ap.add_argument("--top", action="store_true", help="与 --page 一起用：插到页首而不是末尾")
    ap.add_argument("--dry-run", action="store_true", help="只预览，不写入")
    ap.add_argument("--home", default="", help="数据目录（集中安装时每个项目一个，放 .env / config.env / 记录约定）")
    a = ap.parse_args()
    qa.check_home_arg(a.home)
    qa.load_env()
    if a.page and a.title:
        ap.error("--title 只能和 --parent 一起用（写入已有页面时不改标题）")
    if a.file != "-" and not Path(a.file).is_file():
        sys.exit(f"文件不存在：{a.file}")

    md = read_text(a.file)
    h1, body = split_title(md)
    title = qa.redact(a.title.strip() or h1)
    if a.parent and not title:
        sys.exit("新建页面需要标题：用 --title，或让文档第一行是「# 标题」")
    if a.page:
        body = md  # 写入已有页面时保留文档里的 # 标题
    hits = count_redactions(md)
    blocks = qa.md_to_blocks(qa.redact(body))
    groups = list(qa.batches(blocks))
    target = qa.page_id_from(a.parent or a.page)
    if not target:
        sys.exit("页面链接或 ID 无法识别")

    client = None if a.dry_run else qa.notion()
    where = ""
    if client:
        name = page_title(client, target)
        where = f"「{name}」" if name else target
    heads = [qa.one_line("".join(x.get("plain_text") or x["text"]["content"] for x in b[b["type"]]["rich_text"]), 40)
             for b in blocks if b["type"].startswith("heading_")]
    print("# 写入预览" if a.dry_run else "# 写入")
    print(f"- 动作：{'新建子页面《' + title + '》' if a.parent else ('插到页首（第一个块之后）' if a.top else '追加到页尾')}")
    print(f"- 目标：{where or target}")
    print(f"- 内容：{len(blocks)} 个块，分 {len(groups)} 次写入；打码 {hits} 处")
    if heads:
        print(f"- 小节：{' / '.join(heads[:12])}{' …' if len(heads) > 12 else ''}")
    if a.dry_run:
        print("（预览，未写入）")
        return

    if a.parent:
        if any(t.strip() == title for _, t in qa.child_pages(client, target)):
            sys.exit(f"父页面下已有同名页面《{title}》：要补充内容请用 --page 指定那一页，或换个标题")
        page = client.pages.create(parent={"type": "page_id", "page_id": target}, properties=qa.title_prop(title))
        pid, url = page["id"], page.get("url", "")
        after = None
    else:
        pid, url = target, f"https://www.notion.so/{target}"
        after = first_block(client, pid) if a.top else None
    for n, group in enumerate(groups, 1):
        kw = {"after": after} if after else {}
        try:
            r = client.blocks.children.append(block_id=pid, children=group, **kw)
        except Exception as e:
            sys.exit(f"第 {n}/{len(groups)} 批写入失败：{type(e).__name__}: {e}\n已写入的前 {n - 1} 批保留在页面里：{url}")
        if after:
            after = r["results"][-1]["id"]  # 下一批接在这一批后面，保持顺序
        time.sleep(0.35)
    if a.page and mark_manual(pid):
        print("- 这是问答归档建的页面：已标记「含手动内容」，重建命令会跳过它")
    print(f"完成：{url}")


if __name__ == "__main__":
    main()
