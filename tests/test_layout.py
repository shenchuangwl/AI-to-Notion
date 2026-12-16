"""统一版式：所有写进 Notion 的资料都按「问答汇总」问答页的样子排（空行、50 个「—」的分隔线、粗斜体模型标识）。
覆盖：单元 / 文档 / 追加条目的块序列、页首里手写的分隔线、模型标识的几种写法、从会话记录读模型（只读元数据）、
本地问答副本写模型、doc_to_notion 新建与 --top 多批顺序（按真实接口的返回方式）、记录新建与更新带模型标识。"""
import contextlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path

tmp = tempfile.mkdtemp()
SID = "0f0e0d0c-aaaa-bbbb-cccc-444455556666"
os.environ.update(CLAUDE_CONFIG_DIR=tmp, REQ_LOCAL_DIR=os.path.join(tmp, "req"), NOTION_TOKEN="x",
                  NOTION_PARENT_PAGE_ID="1234567890abcdef1234567890abcdef", CLAUDE_CODE_SESSION_ID=SID,
                  QA_LOCAL_DIR=os.path.join(tmp, "qa"))
for k in ("NOTION_REQ_DIR_ID", "NOTION_REQ_PAGE_ID", "NOTION_REQ_DIR_FOR"):
    os.environ.pop(k, None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "notion-project-sync" / "kit"))
import qa_to_notion as qa  # noqa: E402
import record_to_notion as r  # noqa: E402
import doc_to_notion as d  # noqa: E402

qa.ENV_FILE = Path(tmp) / ".env"  # 不碰真实 .env
r.configure()
r.time.sleep = lambda x: None
d.time.sleep = lambda x: None


def txt(b):
    return "".join(x.get("plain_text") or x.get("text", {}).get("content", "") for x in (b.get(b["type"]) or {}).get("rich_text", []))


def txt_rt(b):
    return "".join(x["text"]["content"] for x in b["paragraph"]["rich_text"])


def tok(b):
    s = txt(b)
    if b["type"] == "paragraph" and s == "":
        return "E"
    if b["type"] == "paragraph" and s == qa.SEP:
        return "S"
    if b["type"] == "heading_2" and s.startswith("#  "):
        a = b["heading_2"]["rich_text"][0].get("annotations", {})
        assert a == {"bold": True, "italic": True}, a
        return "L"
    return b["type"][0:1].upper() + b["type"][-1:] if b["type"].startswith("heading_") else "x"


P = lambda s: qa.text_block("paragraph", s)
H2 = lambda s: qa.text_block("heading_2", s)
LAB = "#  Claude-Claude Opus 5.5 (Thinking)"

# 1) 单元：与一轮问答同构（参照 turn_blocks：E E E S 标题 S E …… E E E L E E 回答 E E E S）
u = qa.unit_blocks(P("类型：问题"), P("正文一") + P("正文二"), LAB)
assert [tok(b) for b in u] == list("EEES") + ["x"] + list("SEEELEE") + ["x", "x"] + list("EEES"), [tok(b) for b in u]
u = qa.unit_blocks([], P("正文"), "")
assert [tok(b) for b in u] == list("EEESE") + ["x"] + list("EEES"), [tok(b) for b in u]
ref = qa.turn_blocks(1, {"q": "问", "a": "答", "model": "claude-opus-5-5", "thinking": True})
assert [tok(b) for b in ref] == list("EEES") + ["x"] + list("SE") + ["x"] + list("EEELEE") + ["x"] + list("EEES")
print("1 单元版式 OK")

# 2) 文档：页首（含手写的分隔线行）→ 分隔线 → 模型标识 → 大节之间空 3 行 + 分隔线 + 空 1 行；末尾 Notion 分割线去掉
md = ("**所属**：x ｜ **状态**：已完成\n**整理说明**：y\n" + qa.SEP + "\n\n## 一、背景\n内容 1\n### 小节\n内容 2\n\n---\n\n"
      "## 二、结论\n内容 3\n")
blocks = qa.doc_blocks(qa.md_to_blocks(md), LAB)
toks = [tok(b) for b in blocks]
assert toks == list("EEES") + ["x"] + list("SEEELEE") + ["H2", "x", "H3", "x"] + list("EEESE") + ["H2", "x"] + list("EEES"), toks
head = txt(blocks[4])
assert head.endswith("**整理说明**：y".replace("**", "")) and qa.SEP not in head, head
assert "divider" not in [b["type"] for b in blocks]
assert [tok(b) for b in qa.doc_blocks(qa.md_to_blocks("只有一段"), "")] == list("EEESE") + ["x"] + list("EEES")
print("2 文档版式 OK")

# 3) 追加条目：第一块是标题就当单元标题
a = qa.appended_unit(qa.md_to_blocks("## 2026-12-17 · 条目\n内容"), LAB)
assert [tok(b) for b in a] == list("EEES") + ["H2"] + list("SEEELEE") + ["x"] + list("EEES"), [tok(b) for b in a]
print("3 追加条目 OK")

# 4) 模型标识的几种写法
assert qa.label_from("claude-opus-5-5") == "#  Claude-Claude Opus 5.5"
assert qa.label_from("Claude Opus 5.5 (Thinking)") == LAB
assert qa.label_from(LAB) == LAB and qa.label_from("Codex-GPT-5.5 (high)") == "#  Codex-GPT-5.5 (high)"
assert qa.label_from("无") == "" and qa.label_from("none") == "" and qa.label_from("") == ""
print("4 模型写法 OK")

# 5) 从会话记录读模型：只看最近一轮；后台通知、工具结果、子代理、<synthetic> 都不算新的一轮或模型
proj = Path(tmp) / "projects" / "-x"
proj.mkdir(parents=True)
lines = [
    {"type": "user", "message": {"content": "第一问"}},
    {"type": "assistant", "message": {"model": "claude-fable-5-2", "content": [{"type": "thinking", "thinking": "…"}, {"type": "text", "text": "答一"}]}},
    {"type": "user", "message": {"content": "第二问"}},
    {"type": "assistant", "message": {"model": "claude-opus-5-5", "content": [{"type": "text", "text": "先查一下"}, {"type": "tool_use", "name": "Bash", "input": {}}]}},
    {"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}},
    {"type": "user", "message": {"content": "<task-notification>done</task-notification>"}},
    {"type": "assistant", "isSidechain": True, "message": {"model": "claude-haiku-5-5", "content": [{"type": "text", "text": "子代理"}]}},
    {"type": "assistant", "message": {"model": "<synthetic>", "content": [{"type": "text", "text": "x"}]}},
]
(proj / f"{SID}.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n", encoding="utf-8")
assert qa.session_label() == "#  Claude-Claude Opus 5.5", qa.session_label()          # 第二轮没有思考
with open(proj / f"{SID}.jsonl", "a", encoding="utf-8") as fh:
    fh.write(json.dumps({"type": "assistant", "message": {"model": "claude-opus-5-5", "content": [{"type": "redacted_thinking"}, {"type": "text", "text": "答二"}]}}) + "\n")
assert qa.session_label() == LAB, qa.session_label()
assert qa.session_label("ffffffff-0000-0000-0000-000000000000") == "" and qa.session_label("../etc") == ""
print("5 读会话模型 OK")

# 6) 本地问答副本写模型
f = qa.write_markdown({"session_id": SID, "cwd": str(qa.PROJECT_ROOT), "turns": [
    {"ts": "2026-12-17T01:00:00Z", "q": "问", "a": "答", "files": [], "model": "claude-opus-5-5", "thinking": True},
    {"ts": "2026-12-17T02:00:00Z", "q": "问2", "a": "答2", "files": [], "model": "", "thinking": False}]})
body = f.read_text(encoding="utf-8")
assert "**🤖 答** · Claude-Claude Opus 5.5 (Thinking)" in body and "\n**🤖 答**\n" in body, body
print("6 本地副本模型 OK")


# 7) doc_to_notion：按真实接口的返回方式（带 after / position 时返回新块 + 其后所有块）检查 --top 多批顺序
class FakeAPI:
    def __init__(s, kids):
        s.pages = s; s.blocks = s; s.children = s; s.n = 0
        s.k = {"a" * 32: list(kids), "b" * 32: []}

    def retrieve(s, page_id):
        return {"properties": {"t": {"type": "title", "title": [{"plain_text": "某页"}]}}}

    def list(s, block_id, page_size=100, start_cursor=None, **k):
        i = int(start_cursor or 0)
        L = s.k[block_id]
        return {"results": L[i:i + page_size], "has_more": i + page_size < len(L), "next_cursor": str(i + page_size)}

    def append(s, block_id, children, after=None, position=None):
        new = []
        for b in children:
            s.n += 1
            new.append(dict(b, id=f"n{s.n}"))
        L = s.k[block_id]
        i = 0 if (position or {}).get("type") == "start" else (next(j for j, x in enumerate(L) if x["id"] == after) + 1 if after else len(L))
        s.k[block_id] = L[:i] + new + L[i:]
        return {"results": (new + L[i:]) if (after or position) else new}

    def create(s, parent, properties, **k):
        s.k["C"] = []
        return {"id": "C", "url": "https://n/C"}


old = [dict(P("旧一")[0], id="o1"), dict(P("旧二")[0], id="o2")]
FA = FakeAPI(old)
d.qa.notion = lambda: FA
md = "## 新条目\n" + "\n\n".join(f"段 {i}" for i in range(230))
sys.argv = ["x", "--file", "-", "--page", "a" * 32, "--top", "--label", "Claude Opus 5.5 (Thinking)"]
sys.stdin = io.StringIO(md)
with contextlib.redirect_stdout(io.StringIO()):
    d.main()
got = [txt(b) for b in FA.k["a" * 32]]
want_body = [f"段 {i}" for i in range(230)]
assert got[-2:] == ["旧一", "旧二"], got[-3:]                       # 插在最前面，原内容保持在后
assert [x for x in got if x.startswith("段 ")] == want_body             # 三批之间顺序连续
assert got[:4] == ["", "", "", qa.SEP] and got[4] == "新条目" and LAB in got, got[:12]
FA2 = FakeAPI([])
d.qa.notion = lambda: FA2
sys.argv = ["x", "--file", "-", "--parent", "b" * 32, "--title", "T", "--label", "none"]
sys.stdin = io.StringIO("页首一行\n\n## 一\n甲\n\n## 二\n乙\n")
with contextlib.redirect_stdout(io.StringIO()):
    d.main()
assert [txt(b) for b in FA2.k["C"]] == ["", "", "", qa.SEP, "页首一行", qa.SEP, "", "一", "甲", "", "", "", qa.SEP, "", "二", "乙", "", "", "", qa.SEP]
sys.argv = ["x", "--file", "-", "--page", "a" * 32, "--layout", "plain", "--dry-run"]
sys.stdin = io.StringIO("## t\nx\n")
out = io.StringIO()
with contextlib.redirect_stdout(out):
    d.main()
assert "原样转换" in out.getvalue() and "内容：2 个块" in out.getvalue(), out.getvalue()
print("7 doc_to_notion 版式与 --top 顺序 OK")


# 8) 记录：新建与更新都是单元；模型标识来自会话记录；字段「模型」可覆盖或写「无」；页首状态段在前 10 块内
class FakeRec:
    def __init__(s):
        s.kids = {qa.page_id_from(os.environ["NOTION_PARENT_PAGE_ID"]): []}
        s.n = 0; s.pages = s; s.blocks = s; s.children = s

    def _norm(s, b):
        s.n += 1
        b = dict(b, id=f"b{s.n}")
        v = dict(b[b["type"]])
        v["rich_text"] = [dict(x, plain_text=x["text"]["content"]) for x in v.get("rich_text", [])]
        b[b["type"]] = v
        return b

    def list(s, block_id, page_size=100, **k):
        return {"results": s.kids.get(block_id, [])[:page_size], "has_more": False}

    def create(s, parent, properties, children=()):
        pid = f"pg{len(s.kids)}"
        s.kids.setdefault(parent["page_id"], []).append({"type": "child_page", "id": pid, "child_page": {"title": properties["title"][0]["text"]["content"]}})
        s.kids[pid] = [s._norm(b) for b in children]
        return {"id": pid, "url": f"https://n/{pid}"}

    def retrieve(s, page_id):
        par = next((k for k, v in s.kids.items() if any(x.get("id") == page_id for x in v)), "root")
        return {"id": page_id, "parent": {"type": "page_id", "page_id": par}}

    def update(s, page_id=None, block_id=None, properties=None, paragraph=None):
        for v in s.kids.values():
            for b in v:
                if b.get("id") == block_id and paragraph:
                    b["paragraph"] = {"rich_text": [dict(x, plain_text=x["text"]["content"]) for x in paragraph["rich_text"]]}

    def append(s, block_id, children):
        s.kids[block_id] += [s._norm(b) for b in children]


FR = FakeRec()
qa.notion = lambda: FR


def run(stdin):
    sys.argv = ["record_to_notion.py", "--file", "-"]
    sys.stdin = io.StringIO(stdin)
    out = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            r.main()
        except SystemExit as e:
            code = e.code or 0
    return code, out.getvalue()


code, msg = run("---\n类型: 问题\n标题: 版式测试\n模块: 其他\n---\n## 现象与影响\n甲\n")
assert code == 0 and "已新建" in msg, msg
dirid = os.environ["NOTION_REQ_DIR_ID"]
assert [txt(b) for b in FR.kids[dirid] if b["type"] != "child_page"][:4] == ["", "", "", qa.SEP]
pg = [b for b in FR.kids[dirid] if b["type"] == "child_page"][0]["id"]
toks = [tok(b) for b in FR.kids[pg]]
assert toks == list("EEES") + ["x"] + list("SEEELEE") + ["H2", "x"] + list("EEES"), toks
assert txt(FR.kids[pg][4]).startswith("类型：问题") and txt(FR.kids[pg][9]) == LAB
rid = r.RID_RE.search(msg).group(0)
n0 = len(FR.kids[pg])
code, msg = run(f"---\n编号: {rid}\n状态: 已解决\n模型: Claude Fable 5.2 (Thinking)\n---\n## 本次进展\n乙\n")
assert code == 0 and "已解决" in txt(FR.kids[pg][4]), msg
t2 = [tok(b) for b in FR.kids[pg][n0:]]
assert t2 == list("EEES") + ["H2"] + list("SEEELEE") + ["H3", "x"] + list("EEES"), t2
assert txt(FR.kids[pg][n0 + 9]) == "#  Claude-Claude Fable 5.2 (Thinking)"
code, msg = run(f"---\n编号: {rid}\n模型: 无\n---\n补一句\n")
assert code == 0 and [tok(b) for b in FR.kids[pg][-8:]] == ["H2", "S", "E", "x", "E", "E", "E", "S"], [tok(b) for b in FR.kids[pg][-8:]]
local = (Path(os.environ["REQ_LOCAL_DIR"]) / f"{rid}.md").read_text(encoding="utf-8")
assert "模型：Claude-Claude Opus 5.5 (Thinking)" in local and "模型：Claude-Claude Fable 5.2 (Thinking)" in local, local
assert "## 新建 · " in local and "（模型：Claude-Claude Opus 5.5 (Thinking)）" in local, local   # 新建的小标题也写模型，与补写的旧副本一致
print("8 记录版式与模型标识 OK")

# 9) 复核意见的回归测试
# 9a) 认不出的模型写法不猜：返回 None，记录字段报错；gpt 系列按 Codex 写法；注释和 auto
assert qa.label_from("gpt-5.5") == "#  Codex-GPT-5.5" and qa.label_from("Codex-GPT-5.5 (high)") == "#  Codex-GPT-5.5 (high)"
for bad in ("未知模型名", "sonnet", "#  随便"):
    assert qa.label_from(bad) is None, bad
assert qa.label_from("auto") == "" and qa.label_from("未知") == ""
code, msg = run("---\n类型: 问题\n标题: 认不出的模型\n模块: 其他\n模型: 某个模型\n---\n正文\n")
assert code == 2 and "模型「某个模型」认不出" in msg, msg
assert r.parse_record("---\n类型: 问题\n标题: t\n模块: 其他\n模型: claude-opus-5-5 # 当前\n---\nx")["model"] == "claude-opus-5-5"
# 9b) 暂存时就定下模型；补传（--flush）不再读当时的会话
real_create = FR.create
FR.create = lambda **k: (_ for _ in ()).throw(ConnectionError("down"))
code, msg = run("---\n类型: 问题\n标题: 暂存的记录\n模块: 其他\n---\n正文\n")
FR.create = real_create
pend = list((Path(os.environ["REQ_LOCAL_DIR"]) / "_pending").glob("*.md"))
assert code == 0 and "已暂存" in msg and len(pend) == 1, msg
stashed = pend[0].read_text(encoding="utf-8")
assert "模型: Claude-Claude Opus 5.5 (Thinking)" in stashed, stashed
(proj / f"{SID}.jsonl").write_text(json.dumps({"type": "user", "message": {"content": "换模型"}}) + "\n" + json.dumps(
    {"type": "assistant", "message": {"model": "claude-haiku-5-5", "content": [{"type": "text", "text": "x"}]}}) + "\n", encoding="utf-8")
sys.argv = ["record_to_notion.py", "--flush"]
with contextlib.redirect_stdout(io.StringIO()):
    r.main()
newest = [b for b in FR.kids[dirid] if b["type"] == "child_page"][-1]["id"]
assert txt(FR.kids[newest][9]) == LAB, [txt(b) for b in FR.kids[newest][:12]]   # 仍是写入当时的模型，不是补传时的 Haiku
old_stash = Path(os.environ["REQ_LOCAL_DIR"]) / "_pending" / "x-old.md"
old_stash.write_text("---\n类型: 问题\n标题: 旧版暂存\n模块: 其他\n会话: " + SID + "\n---\n正文\n", encoding="utf-8")
sys.argv = ["record_to_notion.py", "--flush"]
with contextlib.redirect_stdout(io.StringIO()):
    r.main()
newest = [b for b in FR.kids[dirid] if b["type"] == "child_page"][-1]["id"]
assert not any(tok(b) == "L" for b in FR.kids[newest]), "旧版暂存文件没有「模型」：补传时不读会话，不加标识"
# 9c) 第一个标题的级别决定分节；后面出现更高级的标题也算新的一节
blocks = qa.doc_blocks(qa.md_to_blocks("页首\n\n## 一\n甲\n\n## 二\n乙\n\n# 附录\n丙\n"), LAB)
toks = [tok(b) for b in blocks]
assert toks == list("EEES") + ["x"] + list("SEEELEE") + ["H2", "x"] + list("EEESE") + ["H2", "x"] + list("EEESE") + ["H1", "x"] + list("EEES"), toks
# 9d) 正文开头已有模型标识（把导出的页面再写回来）：不重复
again = qa.appended_unit(qa.md_to_blocks("## 条目\n## ***#  Claude-Claude Opus 5.5 (Thinking)***\n内容"), LAB)
assert [tok(b) for b in again].count("L") == 1
assert qa.unit_blocks([], qa.md_to_blocks("\n\n"), LAB) == [] and qa.doc_blocks([], LAB) == []
# 9e) 分隔线写在加粗文字之后（独立分段）、写在第一行、被切成两段：都能去掉，且不留空分段
seg = lambda s, **a: {"type": "text", "text": {"content": s}, **({"annotations": a} if a else {})}
para = {"type": "paragraph", "paragraph": {"rich_text": [seg("所属", bold=True), seg("：x\n"), seg(qa.SEP[:20]), seg(qa.SEP[20:])]}}
out = qa._strip_edges([para])[0]["paragraph"]["rich_text"]
assert "".join(x["text"]["content"] for x in out) == "所属：x" and all(x["text"]["content"] for x in out), out
para = {"type": "paragraph", "paragraph": {"rich_text": [seg(qa.SEP + "\n正文")]}}
assert qa._strip_edges([para])[0]["paragraph"]["rich_text"][0]["text"]["content"] == "正文"
# 9f) 读会话：坏数据不抛异常；这一轮从窗口之前开始时整份读，「有没有思考」不丢
(proj / f"{SID}.jsonl").write_text("\n".join([
    json.dumps({"type": "user", "message": {"content": "问"}}),
    json.dumps({"type": "assistant", "message": {"model": "claude-opus-5-5", "content": [{"type": "thinking", "thinking": "长" * 5000}]}}),
    json.dumps({"type": "assistant", "message": "不是字典"}),
    json.dumps({"type": "assistant", "message": {"model": 123, "content": []}}),
    json.dumps({"type": "assistant", "message": {"model": "claude-opus-5-5", "content": [{"type": "text", "text": "答" * 3000}]}}),
]) + "\n", encoding="utf-8")
assert qa.session_label(tail_bytes=2000) == LAB, qa.session_label(tail_bytes=2000)
# 9g) --top 的后备只在接口明确拒绝 position 时使用；超时等错误照常报错，不重复写
class Boom(Exception):
    pass
class Reject(Exception):
    code, status = "validation_error", 400
class FakeTop(FakeAPI):
    def __init__(s, exc):
        super().__init__(old); s.exc = exc
    def append(s, block_id, children, after=None, position=None):
        if position:
            raise s.exc
        return FakeAPI.append(s, block_id, children, after=after)
FT = FakeTop(Boom("timeout")); d.qa.notion = lambda: FT
sys.argv = ["x", "--file", "-", "--page", "a" * 32, "--top", "--label", "none"]; sys.stdin = io.StringIO("## t\nx\n")
try:
    with contextlib.redirect_stdout(io.StringIO()):
        d.main()
    raise AssertionError("timeout must not fall back")
except SystemExit as e:
    assert "写入失败" in str(e) and len(FT.k["a" * 32]) == 2, (str(e), len(FT.k["a" * 32]))
FT = FakeTop(Reject("bad position")); d.qa.notion = lambda: FT
sys.argv = ["x", "--file", "-", "--page", "a" * 32, "--top", "--label", "none"]; sys.stdin = io.StringIO("## t\nx\n")
with contextlib.redirect_stdout(io.StringIO()):
    d.main()
assert [txt(b) for b in FT.k["a" * 32]][0] == "旧一" and "t" in [txt(b) for b in FT.k["a" * 32]]
sys.argv = ["x", "--file", "-", "--page", "a" * 32, "--label", "某个模型"]; sys.stdin = io.StringIO("x")
try:
    d.main(); raise AssertionError("bad label accepted")
except SystemExit as e:
    assert "认不出" in str(e)
print("9 复核意见回归 OK")

# 10) 第二轮复核
# 10a) 只去掉朝外一侧的分隔线：作者写在首段末尾 / 末段开头的分隔线保留；「分隔线\n分隔线」反复去干净
f1 = {"type": "paragraph", "paragraph": {"rich_text": [seg("摘要一句\n" + qa.SEP)]}}
f2 = {"type": "paragraph", "paragraph": {"rich_text": [seg("中间")]}}
f3 = {"type": "paragraph", "paragraph": {"rich_text": [seg(qa.SEP + "\n备注：脚注")]}}
o = qa._strip_edges([f1, f2, f3])
assert txt_rt(o[0]) == "摘要一句\n" + qa.SEP and txt_rt(o[-1]) == qa.SEP + "\n备注：脚注", [txt_rt(x) for x in o]
o = qa._strip_edges([{"type": "paragraph", "paragraph": {"rich_text": [seg(qa.SEP + "\n" + qa.SEP + "\n正文\n" + qa.SEP + "\n" + qa.SEP)]}}])
assert txt_rt(o[0]) == "正文", txt_rt(o[0])
# 10b) 内容里已有的模型标识优先（历史内容是谁写的就标谁）；导出再写回来不重复、页首不留分隔线
exported = ("所属：x\n\n" + qa.SEP + "\n\n## ***#  Claude-Claude Fable 5.2 (Thinking)***\n\n## 一\n甲\n\n" + qa.SEP + "\n\n## 二\n乙\n")
blocks = qa.doc_blocks(qa.md_to_blocks(exported), LAB)
labs = [txt(b) for b in blocks if tok(b) == "L"]
assert labs == ["#  Claude-Claude Fable 5.2 (Thinking)"], labs
toks = [tok(b) for b in blocks]
assert toks == list("EEES") + ["x"] + list("SEEELEE") + ["H2", "x"] + list("EEESE") + ["H2", "x"] + list("EEES"), toks
u = qa.appended_unit(qa.md_to_blocks("类型：问题\n\n" + qa.SEP + "\n\n## ***#  Claude-Claude Fable 5.2 (Thinking)***\n\n正文"), LAB)
assert [txt(b) for b in u if tok(b) == "L"] == ["#  Claude-Claude Fable 5.2 (Thinking)"] and [tok(b) for b in u].count("S") == 2, [tok(b) for b in u]
# 10c) 开头单独的较低级标题不会把每个小节都切开
blocks = qa.doc_blocks(qa.md_to_blocks("### 说明\n引言\n## A\n### a1\nx\n## B\ny\n"), "")
assert [tok(b) for b in blocks].count("S") == 4, [tok(b) for b in blocks]   # 起始、页首后、A/B 之间、末尾
# 10d) 暂存：字段区里「模型: auto」换成写入当时的模型；正文里以 model: 开头的行不影响
(proj / f"{SID}.jsonl").write_text(json.dumps({"type": "user", "message": {"content": "q"}}) + "\n" + json.dumps(
    {"type": "assistant", "message": {"model": "claude-opus-5-5", "content": [{"type": "thinking"}, {"type": "text", "text": "a"}]}}) + "\n", encoding="utf-8")
for f in (Path(os.environ["REQ_LOCAL_DIR"]) / "_pending").glob("*.md"):
    f.unlink()
FR.create = lambda **k: (_ for _ in ()).throw(ConnectionError("down"))
st = []
for rec_text in ("---\n类型: 问题\n标题: auto 暂存\n模块: 其他\n模型: auto\n---\n正文\n",
                 "---\n类型: 问题\n标题: 正文里有 model 行\n模块: 其他\n---\nmodel: 这是正文里的一行\n"):
    run(rec_text)   # 暂存文件名按「秒 + 进程号」，同一秒同一进程会重名：每次读完就删
    for f in (Path(os.environ["REQ_LOCAL_DIR"]) / "_pending").glob("*.md"):
        st.append(f.read_text(encoding="utf-8")); f.unlink()
FR.create = real_create
assert len(st) == 2 and all("模型: Claude-Claude Opus 5.5 (Thinking)" in s.split("\n---")[0] for s in st), st
assert "模型: auto" not in st[0] and "model: 这是正文里的一行" in st[1], st
# 10e) 第二批失败时，第一批写进去后就已标记「含手动内容」
class FailSecond(FakeAPI):
    def __init__(s):
        super().__init__(old); s.calls = 0
    def append(s, block_id, children, after=None, position=None):
        s.calls += 1
        if s.calls == 2:
            raise ConnectionError("down")
        return FakeAPI.append(s, block_id, children, after=after, position=position)
PID = "d" * 32
qa.STATE_FILE = Path(tmp) / "state2.json"
qa.save_state({"version": 2, "pages": {"dddddddd-dddd-dddd-dddd-dddddddddddd": {"num": 9}}, "sessions": {}, "key_page": {}})
FS = FailSecond(); FS.k[PID] = list(old); d.qa.notion = lambda: FS
sys.argv = ["x", "--file", "-", "--page", PID, "--label", "none"]; sys.stdin = io.StringIO("\n\n".join(f"p{i}" for i in range(150)))
try:
    with contextlib.redirect_stdout(io.StringIO()):
        d.main()
    raise AssertionError("second batch should fail")
except SystemExit as e:
    assert "可能已部分或全部写入" in str(e), str(e)
assert qa.load_state()["pages"]["dddddddd-dddd-dddd-dddd-dddddddddddd"].get("manual") is True
# 10f) --parent 只有标题：照样建页（不写内容）
FA3 = FakeAPI([]); d.qa.notion = lambda: FA3
sys.argv = ["x", "--file", "-", "--parent", "b" * 32, "--title", "只有标题"]; sys.stdin = io.StringIO("\n")
out = io.StringIO()
with contextlib.redirect_stdout(out):
    d.main()
assert "完成" in out.getvalue() and FA3.k.get("C") == [], (out.getvalue(), FA3.k.get("C"))
print("10 第二轮复核回归 OK")
print("test_layout OK")
