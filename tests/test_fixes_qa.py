"""v1.3.0 发布前复核（qa_to_notion.py）的回归测试：
Q1 从 Notion 读回的块（分段带 plain_text）去掉外侧的分隔线行时不丢正文，结果与不带 plain_text 时相同；
Q2 本地副本遇到不是字符串的模型名（会话记录异常）时不写模型、不中断整次同步（含 --dry-run）；
Q3 多轮导出再写回来：只拿第一个模型标识当单元标识，后面各轮的标识和轮与轮之间的分隔线留在正文里；
Q4 Codex 没有模型名时的标识「#  Codex」「#  Codex (high)」也认作模型标识。"""
import contextlib
import copy
import io
import json
import os
import sys
import tempfile
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ.update(CLAUDE_CONFIG_DIR=tmp, CODEX_HOME=os.path.join(tmp, "codex"), QA_LOCAL_DIR=os.path.join(tmp, "qa"),
                  QA_NOTION_STATE=os.path.join(tmp, "state.json"), NOTION_SYNC_CENTRAL=os.path.join(tmp, "central"),
                  CLAUDE_CODE_SESSION_ID="0f0e0d0c-aaaa-bbbb-cccc-444455556666")
for k in ("NOTION_TOKEN", "NOTION_PARENT_PAGE_ID", "QA_AGENTS", "QA_TAGS_FILE"):
    os.environ.pop(k, None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "notion-project-sync" / "kit"))
import qa_to_notion as qa  # noqa: E402

qa.ENV_FILE = Path(tmp) / ".env"  # 不碰真实 .env / config.env
qa.CONFIG_FILE = Path(tmp) / "config.env"
qa.time.sleep = lambda x: None
assert str(qa.STATE_FILE).startswith(tmp) and str(qa.PROJECTS_DIR).startswith(tmp)
SEP = qa.SEP
LAB = "#  Claude-Claude Opus 5.5 (Thinking)"


def txt(b):
    return "".join(x.get("plain_text") or x.get("text", {}).get("content", "") for x in (b.get(b["type"]) or {}).get("rich_text", []))


def P(s, read_back=False):
    """段落块；read_back=True 时和从 Notion 接口读回的块一样，每个分段都带 plain_text。"""
    bs = qa.text_block("paragraph", s)
    if read_back:
        for b in bs:
            b["paragraph"]["rich_text"] = [dict(x, plain_text=x["text"]["content"]) for x in b["paragraph"]["rich_text"]]
    return bs


def seg(s, read_back, **ann):
    x = {"type": "text", "text": {"content": s}}
    if ann:
        x["annotations"] = ann
    if read_back:
        x["plain_text"] = s
    return x


def no_pt(blocks):
    """去掉 plain_text 的副本：用来和同样内容、不带 plain_text 时的结果比较。"""
    out = copy.deepcopy(blocks)
    for b in out:
        v = b.get(b["type"]) or {}
        if "rich_text" in v:
            v["rich_text"] = [{k: x[k] for k in x if k != "plain_text"} for x in v["rich_text"]]
    return out


def both_ways(fn, make):
    """同样的块带 / 不带 plain_text 各处理一次：结果（去掉 plain_text 后）相同，且留下的 plain_text 都与 content 一致。"""
    got, want = fn(make(True)), fn(make(False))
    assert no_pt(got) == want, ([txt(b) for b in got], [txt(b) for b in want])
    for b in got:
        for x in (b.get(b["type"]) or {}).get("rich_text", []):
            assert x.get("plain_text", x["text"]["content"]) == x["text"]["content"], x
    return [txt(b) for b in got]


# Q1) 读回的块：去掉外侧分隔线行时 plain_text 一起改，不会按旧文字一再去、把正文删光
assert both_ways(qa._strip_edges, lambda rb: P("正文第一段", rb) + P("正文最后一段\n" + SEP, rb)) == ["正文第一段", "正文最后一段"]
assert both_ways(qa._strip_edges, lambda rb: P(SEP + "\n正文第一段", rb) + P("正文最后一段", rb)) == ["正文第一段", "正文最后一段"]
assert both_ways(qa._strip_edges, lambda rb: P(SEP + "\n" + SEP + "\n只有一段\n" + SEP, rb)) == ["只有一段"]
assert both_ways(qa.appended_unit, lambda rb: P("结论：保留这句话\n" + SEP, rb)) == ["", "", "", SEP, "", "结论：保留这句话", "", "", "", SEP]
multi = lambda rb: [{"type": "paragraph", "paragraph": {"rich_text": [
    seg("所属", rb, bold=True), seg("：x\n", rb), seg(SEP[:20], rb), seg(SEP[20:], rb)]}}]   # 分隔线被切成两段
assert both_ways(qa._strip_edges, multi) == ["所属：x"]

# Q2) 本地副本：模型名不是字符串时不写模型、不抛异常；正常的模型名照旧写
f = qa.write_markdown({"session_id": "cccccccc-0000-0000-0000-000000000003", "cwd": tmp, "turns": [
    {"ts": "2026-12-17T01:00:00Z", "q": "问一", "a": "答一", "files": [], "model": 123, "thinking": True},
    {"ts": "2026-12-17T01:10:00Z", "q": "问二", "a": "答二", "files": [], "model": ["claude-opus-5-5"], "thinking": False},
    {"ts": "2026-12-17T01:20:00Z", "q": "问三", "a": "答三", "files": [], "model": "claude-opus-5-5", "thinking": True}]})
md = f.read_text(encoding="utf-8")
assert "**🤖 答**\n\n答一\n" in md and "**🤖 答**\n\n答二\n" in md, md
assert "**🤖 答** · Claude-Claude Opus 5.5 (Thinking)\n\n答三\n" in md and md.count(" · Claude-") == 1, md
# 整次同步：坏模型名的会话照样写本地副本，其他会话照常处理（--dry-run 和上传都一样；上传时只有这一个会话失败，与 v1.2.0 相同）
work = Path(tmp) / "work"
proj = Path(tmp) / "projects" / "-work"
work.mkdir()
proj.mkdir(parents=True)
L = lambda **e: json.dumps(e, ensure_ascii=False)
for sid, model in (("aaaaaaaa-1111-0000-0000-000000000001", 123), ("bbbbbbbb-2222-0000-0000-000000000002", "claude-opus-5-5")):
    (proj / f"{sid}.jsonl").write_text("\n".join([
        L(type="user", cwd=str(work), sessionId=sid, timestamp="2026-12-17T03:00:00Z", message={"role": "user", "content": "问 " + sid[0]}),
        L(type="assistant", message={"id": "m" + sid[0], "model": model, "content": [{"type": "text", "text": "答 " + sid[0]}]}),
    ]) + "\n", encoding="utf-8")


def run_main(*args):
    sys.argv = ["qa_to_notion.py", "--project", str(work), *args]
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        qa.main()
    return out.getvalue()


out = run_main("--dry-run")
assert "完成：2 个会话，共 2 轮问答" in out, out
copies = {p.name.split("_")[-1]: p.read_text(encoding="utf-8") for p in Path(os.environ["QA_LOCAL_DIR"]).glob("*.md")}
assert "**🤖 答**\n\n答 a\n" in copies["aaaaaaaa.md"] and "**🤖 答** · Claude-Claude Opus 5.5\n\n答 b\n" in copies["bbbbbbbb.md"], copies


class FakeNotion:
    def __init__(s):
        s.pages = s; s.blocks = s; s.children = s; s.added = []

    def list(s, block_id, page_size=100, **k):
        return {"results": [], "has_more": False}

    def create(s, parent, properties):
        return {"id": "pg-" + properties["title"][0]["text"]["content"][-1], "url": ""}

    def append(s, block_id, children):
        s.added.append(block_id)


FN = FakeNotion()
qa.notion = lambda: FN
os.environ.update(NOTION_TOKEN="x", NOTION_PARENT_PAGE_ID="1234567890abcdef1234567890abcdef")
out = run_main()
assert "上传失败 aaaaaaaa：TypeError" in out and "新增 1 轮：bbbbbbbb" in out and "完成：2 个会话" in out, out
assert FN.added == ["pg-b"], FN.added
for k in ("NOTION_TOKEN", "NOTION_PARENT_PAGE_ID"):
    os.environ.pop(k)

# Q3) 多轮导出再写回来（各轮之间没有正文标题）：第一个标识当单元标识（内容里的标识仍优先于传入的），
#     第二轮起的标识仍是粗斜体二级标题、留在正文里，轮与轮之间的分隔线也保留；单轮导出的结果与改动前相同
L2 = "#  Codex-GPT-5.5 (high)"
one = qa.turn_blocks(1, {"q": "第一问", "a": "第一答", "model": "claude-opus-5-5", "thinking": True})
two = one + qa.turn_blocks(2, {"q": "第二问", "a": "第二答", "agent": "codex", "model": "gpt-5.5", "effort": "high"})


def tok(b):
    s = txt(b)
    if b["type"] == "paragraph":
        return "E" if s == "" else ("S" if s == SEP else s)
    assert b["type"] == "heading_2" and qa._is_label(b), b
    assert all(x.get("annotations") == {"bold": True, "italic": True} for x in b["heading_2"]["rich_text"]), b
    return s


E3 = ["E"] * 3
turn = lambda q, qt, lab, a: E3 + ["S", q, "S", "E", qt] + E3 + [lab, "E", "E", a] + E3 + ["S"]
assert [tok(b) for b in two] == turn("《问题一》：", "第一问", LAB, "第一答") + turn("《问题二》：", "第二问", L2, "第二答")
head = E3 + ["S", "E"] + ["E", "E", LAB, "E", "E"]   # 单元开头（没有单元标题）+ 第一轮的模型标识
want1 = head + ["《问题一》：", "E", "第一问"] + E3 + ["E", "E", "第一答"] + E3 + ["S"]
want2 = (head + ["《问题一》：", "E", "第一问"] + E3 + ["E", "E", "第一答"] + E3 + ["S"] + E3
         + ["S", "《问题二》：", "S", "E", "第二问"] + E3 + [L2, "E", "E", "第二答"] + E3 + ["S"])
for fn in (qa.doc_blocks, qa.appended_unit):
    for blocks, want in ((one, want1), (two, want2)):
        got = [tok(b) for b in fn(blocks, "#  Claude-Claude Haiku 5.5")]
        assert got == want, (fn.__name__, got)
# 只有一个标识时：标识之后作者写的独立分隔线是正文，保留
got = [tok(b) for b in qa.appended_unit(P("前言") + qa.label_block(LAB) + P("甲") + qa.sep_block() + P("乙"), "")]
assert got == head + ["前言", "甲", "S", "乙"] + E3 + ["S"], got

# Q4) Codex 没有模型名时的标识：只认「#  Codex」「#  Codex (强度)」这两种整行写法
for lab in ("#  Codex (high)", "#  Codex"):
    assert qa._is_label(qa.label_block(lab)[0]), lab
    assert qa.label_from(lab) == lab and qa.label_from(lab[3:]) == lab, (lab, qa.label_from(lab[3:]))
    assert qa.label_from(qa.label_from(lab).lstrip("# ").strip()) == lab   # 记录暂存时写的是去掉「#  」的写法，补传时仍认得
for bad in ("#  Codexy", "#  Codex foo", "#  Codex (high) 多余", "Codexy", "Codex foo"):
    assert not qa._is_label(qa.label_block(bad if bad.startswith("#") else "#  " + bad)[0]), bad
    assert qa.label_from(bad) is None, bad
for t in ({"agent": "codex"}, {"agent": "codex", "effort": "high"}):
    assert qa._is_label(qa.label_block(qa.model_label(t))[0]), t
blocks = qa.doc_blocks(qa.md_to_blocks("## ***#  Codex (high)***\n\n## 一\n甲\n\n## 二\n乙\n"), LAB)   # 导出再写回来
labs = [txt(b) for b in blocks if b["type"] == "heading_2" and qa._is_label(b)]
heads = [txt(b) for b in blocks if b["type"].startswith("heading_") and not qa._is_label(b)]
assert labs == ["#  Codex (high)"] and heads == ["一", "二"], (labs, heads)
# test_layout 第 4 节原有的写法结果不变
assert qa.label_from("claude-opus-5-5") == "#  Claude-Claude Opus 5.5"
assert qa.label_from("Claude Opus 5.5 (Thinking)") == LAB
assert qa.label_from(LAB) == LAB and qa.label_from("Codex-GPT-5.5 (high)") == "#  Codex-GPT-5.5 (high)"
assert qa.label_from("无") == "" and qa.label_from("none") == "" and qa.label_from("") == ""
print("test_fixes_qa OK")
