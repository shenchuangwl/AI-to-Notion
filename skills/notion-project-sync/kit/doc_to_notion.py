#!/usr/bin/env python3
"""
doc_to_notion.py：把一篇 Markdown 文档写成 Notion 普通页面（不用数据库），或插入到已有页面。

用于「完整记录文档」（如 Hermes 两段式：实现过程 + 代码 / 命令 / Skill 范式）、方案说明、合并说明等
一次性文档。先用 --dry-run 预览，用户确认后再写入。

用法：
  doc_to_notion.py --file DOC.md --parent 页面链接 [--title 标题] [--dry-run]
      在父页面下新建子页面；不给 --title 时用文档第一行的 # 标题。父页面下已有同名页面时拒绝新建。
  doc_to_notion.py --file DOC.md --page 页面链接 [--top] [--dry-run]
      追加到已有页面末尾；内容为空时不写入，报错退出。
      --top 插到页首：第一批用 position=start 插到最前面，请求被拒绝（400 validation_error）时改为插在第一个块之后重试；
      后面各批接在上一批后面；写完读回页首核对顺序，不一致时报错退出（内容已写入，请到 Notion 核对）。
  --file - 表示从标准输入读取。

版式（默认）与「问答汇总」问答页一致：空行、50 个「—」的分隔线、粗斜体的模型标识「#  Claude-…」。
  新建页面 = 文档版式：页首 → 分隔线 →（模型标识）→ 各大节，大节之间空 3 行 + 分隔线；
  写入已有页面 = 单元版式：与一轮问答同构，第一块是标题就当单元标题。
  --label auto（默认，不分大小写）从当前 Claude Code 会话读取模型，读不到就不加；--label none 不加；
      也可直接给「Claude Opus 5.5」。内容开头（第一个正文标题之前）自带的模型标识优先于 --label 和会话模型，
      --label none 也去不掉它；预览里显示的就是这一次运行会写入的标识（确认后另起一轮再写时，用 --label 写明预览里的标识）。
  --plain 按原样转换（不加空行、分隔线和模型标识）。

密钥只从 .env 读取；写入前统一打码；文字按 Notion 限制自动切分、分批（每次 ≤ 100 块）。
如果目标页面是问答归档建的页面，写进第一批后就把它标记为「含手动内容」，--rebuild-stale / --rebuild-all 不再重建它。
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


def short_error(e: Exception, n: int = 100) -> str:
    msg = qa.one_line(str(e), n)
    return f"{type(e).__name__}: {msg}" if msg else type(e).__name__


def insert_at_top(client, pid: str, group: list[dict]):
    """插到页面最前面（接口参数 position=start，2022-06-28 版已实测可用）。
    只有请求被明确拒绝（400 validation_error）时才退回「第一个块之后」重试：可能是接口不接受这个参数，
    也可能是内容本身的问题（那样重试也会失败，照常报错）；超时、5xx 等错误照常报错，
    因为写入可能已经生效，重发会重复（notion-client 自己也不重试 PATCH）。"""
    try:
        return client.blocks.children.append(block_id=pid, children=group, position={"type": "start"}), None
    except Exception as e:
        if getattr(e, "code", None) != "validation_error" and getattr(e, "status", None) != 400:
            raise
        print(f"提示：插到最前面的请求被拒绝（{short_error(e)}），改为插在第一个块之后重试")
    first = first_block(client, pid)
    return client.blocks.children.append(block_id=pid, children=group, **({"after": first} if first else {})), None


def top_in_order(client, pid: str, ids: list[str]) -> bool:
    """--top 写完后读回页首，确认新块按顺序排在最前面（不依赖接口返回顺序的假设）。
    插在第一个块之后（后备方式）时新块从第 2 块开始，所以页面有这么多块时至少读 len(ids) + 1 块。"""
    got, cur = [], None
    while len(got) <= len(ids):
        r = client.blocks.children.list(block_id=pid, page_size=100, **({"start_cursor": cur} if cur else {}))
        got += [b["id"] for b in r["results"]]
        if not r.get("has_more"):
            break
        cur = r["next_cursor"]
    norm = lambda x: x.replace("-", "")
    return [norm(x) for x in got[:len(ids)]] == [norm(x) for x in ids] or [norm(x) for x in got[1:len(ids) + 1]] == [norm(x) for x in ids]


def mark_manual(pid: str) -> bool:
    with qa.file_lock():
        state = qa.load_state()
        for key, info in state.get("pages", {}).items():
            if key.replace("-", "") == pid.replace("-", ""):
                info["manual"] = True
                qa.save_state(state)
                return True
    return False


def written_label(blocks: list[dict], label: str, new_page: bool) -> tuple[str, bool]:
    """版式实际会写入的模型标识，以及它是不是取自内容自带的标识（预览用）。按 qa.doc_blocks（新建页面：有没有分节，
    标识都只取一次）、qa.appended_unit（写入已有页面：第一块是标题就当单元标题，从它后面算开头区域）的步骤调用
    qa._take_label：开头区域自带的标识优先于传入的 --label / 会话模型。改这两个函数时这里要跟着改
    （tests/test_fixes_doc.py 会逐一核对预览和实际写入的标识）。"""
    body = qa._strip_edges(blocks)
    if not new_page and body and body[0]["type"].startswith("heading_") and not qa._is_label(body[0]):
        body = body[1:]
    got = qa._take_label(body, label)[1]
    return got, bool(qa._take_label(body, "")[1])


def main() -> None:
    ap = argparse.ArgumentParser(description="Markdown 文档 → Notion 普通页面", allow_abbrev=False)
    ap.add_argument("--file", required=True, help="Markdown 文件，- 表示标准输入")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--parent", help="在这个页面下新建子页面（链接或 ID）")
    g.add_argument("--page", help="写入这个已有页面（链接或 ID）")
    ap.add_argument("--title", default="", help="新建页面的标题（默认取文档第一行 # 标题）")
    ap.add_argument("--top", action="store_true", help="与 --page 一起用：插到页首而不是末尾")
    ap.add_argument("--plain", action="store_true",
                    help="按原样转换：不加空行、分隔线和模型标识（默认按「问答汇总」问答页的版式排）")
    ap.add_argument("--label", default="auto",
                    help="模型标识：auto（默认，从当前 Claude Code 会话读取，读不到就不加）、none、或直接写如「Claude Opus 5.5」；"
                         "内容开头自带的标识优先")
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
    label_arg = qa.redact(a.label)  # 与记录字段「模型」一样先打码：写入、预览、报错都只用打码后的写法
    auto = label_arg.strip().lower() == "auto"
    label = "" if a.plain else (qa.session_label() if auto else qa.label_from(label_arg))
    if label is None:
        sys.exit(f"--label「{label_arg}」认不出：写成 Claude Opus 5.5、claude-opus-5-5、gpt-5.5、none 或 auto")
    if not a.plain:
        shown, from_content = written_label(blocks, label, bool(a.parent))
        blocks = qa.doc_blocks(blocks, label) if a.parent else qa.appended_unit(blocks, label)
    if not blocks and not a.parent:
        sys.exit("内容为空，没有写入")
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
             for b in blocks if b["type"].startswith("heading_") and not qa._is_label(b)]
    print("# 写入预览" if a.dry_run else "# 写入")
    print(f"- 动作：{'新建子页面《' + title + '》' if a.parent else ('插到页首' if a.top else '追加到页尾')}")
    print(f"- 目标：{where or target}")
    print(f"- 内容：{len(blocks)} 个块，分 {len(groups)} 次写入；打码 {hits} 处")
    if a.plain:
        print("- 版式：原样转换")
    else:
        name = shown.lstrip("# ").strip()
        if not blocks:
            name = "无（没有正文）"
        elif not name:
            name = "无（读不到会话模型或指定不加）"
        elif from_content:
            name += "（取自内容开头自带的标识）"
        print(f"- 版式：{'文档版式' if a.parent else '单元版式'}；模型标识：{name}")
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
        after = None
    top_start = bool(a.page and a.top)  # 第一批放到页面最前面（position=start），之后各批接在上一批后面
    written: list[str] = []
    for n, group in enumerate(groups, 1):
        try:
            if top_start and n == 1:
                r, after = insert_at_top(client, pid, group)
            else:
                r = client.blocks.children.append(block_id=pid, children=group, **({"after": after} if after else {}))
        except Exception as e:
            sys.exit(f"第 {n}/{len(groups)} 批写入失败：{type(e).__name__}: {e}\n"
                     f"前 {n - 1} 批已写入；这一批可能已部分或全部写入，请在 Notion 核对后再决定是否重跑：{url}")
        if a.page and n == 1:  # 写进第一批就标记「含手动内容」（只标记一次），后面出错也不会被重建命令整页重建掉
            try:
                if mark_manual(pid):
                    print("- 这是问答归档建的页面：已标记「含手动内容」，重建命令会跳过它")
            except Exception as e:  # 锁或状态文件出错：不在写到一半时中断，提示后接着写
                print(f"- 提示：没能标记「含手动内容」（{short_error(e)}），继续写入；"
                      "如果这是问答归档建的页面，重建命令可能会重建它")
        if after or top_start:
            # 带 after / position 插入时，接口返回的是新块加上它后面的所有块：取本批最后一块作为下一批的锚点
            written += [x["id"] for x in r["results"][:len(group)]]
            after = r["results"][len(group) - 1]["id"]
        time.sleep(0.35)
    if top_start and not top_in_order(client, pid, written):
        sys.exit(f"已写入，但页首顺序和预期不一致，请在 Notion 里核对：{url}")
    print(f"完成：{url}")


if __name__ == "__main__":
    main()
