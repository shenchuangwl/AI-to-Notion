"""记录（record_to_notion.py）发布前复核的修正：
R2 暂存：字段区里留空的「模型:」与 auto 一样换成写入当时的模型（只改这一行，不跨行），补传（--flush）不读会话也带标识；
R3 字段「模型」与其他自由文本一样打码：直接写入和暂存后补传得到同一个打码后的标识，本地副本也一样；
R5 更新：正文开头的模型标识不随小节降级，追加的单元里只有一个标识（正文里的，与新建一致），小节照常降一级；
R9 正文只有分隔线时与空正文一样拒绝（版式会去掉首尾的分隔线，写进去就是空正文）；
R10 读入后先统一换行（标准输入不转换 CRLF）：混有 CRLF 的「模型: auto」暂存时也换成写入当时的模型，整份 CRLF 的记录照常接受；
R11 本地副本写实际写进 Notion 的模型标识（正文开头自带的优先，与页面一致），暂存文件仍记字段 / 会话定下的模型；
R12 正文只有模型标识时也拒绝（版式拿走标识后正文为空）。"""
import contextlib
import io
import json
import os
import re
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

qa.ENV_FILE = Path(tmp) / ".env"  # 不碰真实 .env
r.configure()
r.time.sleep = lambda x: None
LAB = "#  Claude-Claude Opus 5.5 (Thinking)"
FABLE = "#  Claude-Claude Fable 5.2 (Thinking)"
LOCAL = Path(os.environ["REQ_LOCAL_DIR"])
PEND = LOCAL / "_pending"

# 临时的会话记录（只放模型元数据）：写记录时读到的是 Opus 5.5 (Thinking)
proj = Path(tmp) / "projects" / "-x"
proj.mkdir(parents=True)


def session(model, thinking):
    content = ([{"type": "thinking", "thinking": "…"}] if thinking else []) + [{"type": "text", "text": "答"}]
    (proj / f"{SID}.jsonl").write_text(json.dumps({"type": "user", "message": {"content": "问"}}) + "\n" + json.dumps(
        {"type": "assistant", "message": {"model": model, "content": content}}) + "\n", encoding="utf-8")


session("claude-opus-5-5", True)
assert qa.session_label() == LAB, qa.session_label()


def txt(b):
    return "".join(x.get("plain_text") or x.get("text", {}).get("content", "") for x in (b.get(b["type"]) or {}).get("rich_text", []))


def labels(blocks):
    """所有像模型标识的标题（任何级别）：[(块类型, 文字)]"""
    return [(b["type"], txt(b)) for b in blocks if b["type"].startswith("heading_") and qa.LABEL_RE.match(txt(b))]


def tok(b):
    s = txt(b)
    if b["type"] == "paragraph" and s == "":
        return "E"
    if b["type"] == "paragraph" and s == qa.SEP:
        return "S"
    if b["type"] == "heading_2" and qa.LABEL_RE.match(s):
        return "L"
    return b["type"][0:1].upper() + b["type"][-1:] if b["type"].startswith("heading_") else "x"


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


def run(*argv, stdin=None):
    sys.argv = ["record_to_notion.py", *argv]
    if stdin is not None:
        sys.stdin = io.StringIO(stdin)
    out = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            r.main()
        except SystemExit as e:
            code = e.code or 0
    return code, out.getvalue()


def stash_offline(rec_text):
    """NOTION_TOKEN 未配置时写一条记录 → 暂存；返回暂存文件（暂存文件名按「秒 + 进程号」，同一秒会重名：读完就删）"""
    os.environ.pop("NOTION_TOKEN")
    try:
        code, msg = run("--file", "-", stdin=rec_text)
    finally:
        os.environ["NOTION_TOKEN"] = "x"
    files = sorted(PEND.glob("*.md"))
    assert code == 0 and "已暂存" in msg and len(files) == 1, (code, msg, files)
    return files[0]


def newest():
    return [b for b in FR.kids[os.environ["NOTION_REQ_DIR_ID"]] if b["type"] == "child_page"][-1]["id"]


# R2) 暂存：留空的「模型:」与 auto 一样，换成写入当时的模型；只改这一行（下一行的注释保留）；补传时不读会话
f = stash_offline("---\n类型: 问题\n标题: 留空的模型\n模块: 其他\n模型:\n# 备注：这一行要保留\n---\n正文\n")
head = f.read_text(encoding="utf-8").split("\n---")[0]
assert "\n模型: Claude-Claude Opus 5.5 (Thinking)\n# 备注：这一行要保留" in head and not re.search(r"(?m)^模型:[ \t]*$", head), head
session("claude-haiku-5-5", False)   # 补传时会话已换成别的模型：补传不能读它
code, msg = run("--flush")
assert code == 0 and "已新建" in msg and not list(PEND.glob("*.md")), msg
pg = newest()
assert labels(FR.kids[pg]) == [("heading_2", LAB)] and txt(FR.kids[pg][9]) == LAB, labels(FR.kids[pg])
session("claude-opus-5-5", True)
# 其他写法：空格、全角冒号、英文字段名；auto 后面紧跟的注释行也不被吞掉；解析暂存文件得到的就是写入当时的模型
for i, line in enumerate(("模型:   ", "模型：", "Model:", "model: AUTO  # 注释", "模型: auto\n# 注释行")):
    s = stash_offline(f"---\n类型: 问题\n标题: 写法 {i}\n模块: 其他\n{line}\n---\n正文\n")
    text = s.read_text(encoding="utf-8")
    s.unlink()
    assert r.parse_record(text)["model"] == "Claude-Claude Opus 5.5 (Thinking)", (line, text)
    assert re.search(r"(?mi)^(模型|model): Claude-Claude Opus 5\.5 \(Thinking\)$", text) and ("# 注释行" in text) == ("# 注释行" in line), (line, text)
# 读不到会话模型时，留空的「模型:」写成「无」（补传时也不加标识）
with contextlib.redirect_stdout(io.StringIO()):
    r.stash("---\n类型: 问题\n标题: t\n模块: 其他\n模型:\n---\n正文\n", "测试", label="")
s = sorted(PEND.glob("*.md"))[0]
assert "\n模型: 无\n" in s.read_text(encoding="utf-8"), s.read_text(encoding="utf-8")
s.unlink()
print("R2 留空的「模型:」暂存与补传 OK")

# R3) 字段「模型」也打码（假的 token，命中 SECRET_PATTERNS 的「token=」规则）：直接写入与暂存后补传结果一致
FAKE = "FAKE-TOKEN-0000"
value = f"Claude-Claude Opus 5.5 token={FAKE}"
want = "#  Claude-Claude Opus 5.5 token=***"
assert qa.redact(value) == want[3:], qa.redact(value)
code, msg = run("--file", "-", stdin=f"---\n类型: 问题\n标题: 模型打码 直接写入\n模块: 其他\n模型: {value}\n---\n正文\n")
assert code == 0 and "已新建" in msg, msg
rid = r.RID_RE.search(msg).group(0)
direct = labels(FR.kids[newest()])
assert direct == [("heading_2", want)] and FAKE not in json.dumps(FR.kids[newest()], ensure_ascii=False), direct
local = (LOCAL / f"{rid}.md").read_text(encoding="utf-8")
assert f"模型：{want[3:]}" in local and FAKE not in local, local
real_create = FR.create
FR.create = lambda **k: (_ for _ in ()).throw(ConnectionError("down"))
code, msg = run("--file", "-", stdin=f"---\n类型: 问题\n标题: 模型打码 暂存补传\n模块: 其他\n模型: {value}\n---\n正文\n")
FR.create = real_create
stashed = [x.read_text(encoding="utf-8") for x in PEND.glob("*.md")]
assert code == 0 and "已暂存" in msg and len(stashed) == 1 and FAKE not in stashed[0], (msg, stashed)
code, msg = run("--flush")
assert code == 0 and "已新建" in msg, msg
rid2 = r.RID_RE.search(msg).group(0)
assert labels(FR.kids[newest()]) == direct, (labels(FR.kids[newest()]), direct)
local2 = (LOCAL / f"{rid2}.md").read_text(encoding="utf-8")
assert f"模型：{want[3:]}" in local2 and FAKE not in local2, local2
# 打码后认不出的写法：报错，错误信息里也只有打码后的写法
code, msg = run("--file", "-", stdin="---\n类型: 问题\n标题: t\n模块: 其他\n模型: " + "a1" * 32 + "\n---\n正文\n")
assert code == 2 and "认不出" in msg and "a1" * 32 not in msg, msg
print("R3 「模型」打码 OK")

# R5) 更新：正文开头的模型标识（导出再写回来的「## ***#  Claude-…***」）不降级 → 单元里只有一个标识，是正文里的；小节照常降一级
code, msg = run("--file", "-", stdin="---\n类型: 问题\n标题: 更新带标识\n模块: 其他\n---\n## 现象与影响\n甲\n")
assert code == 0 and "已新建" in msg, msg
rid = r.RID_RE.search(msg).group(0)
pg = newest()
n0 = len(FR.kids[pg])
code, msg = run("--file", "-", stdin=f"---\n编号: {rid}\n状态: 已解决\n---\n## ***{FABLE}***\n\n## 本次进展\n乙\n")
assert code == 0 and "已更新" in msg, msg
unit = FR.kids[pg][n0:]
assert labels(unit) == [("heading_2", FABLE)], labels(unit)          # 没有会话里的 Opus，也没有降成三级标题的标识
lab = next(b for b in unit if tok(b) == "L")
assert all(x.get("annotations") == {"bold": True, "italic": True} for x in lab["heading_2"]["rich_text"]), lab
assert [tok(b) for b in unit] == list("EEES") + ["H2"] + list("SEEELEE") + ["H3", "x"] + list("EEES"), [tok(b) for b in unit]
assert txt(unit[4]).startswith("更新 · ") and txt(unit[12]) == "本次进展", (txt(unit[4]), txt(unit[12]))
# 与新建一致：新建记录正文开头的标识同样是唯一的标识
code, msg = run("--file", "-", stdin=f"---\n类型: 问题\n标题: 新建带标识\n模块: 其他\n---\n## ***{FABLE}***\n\n## 现象与影响\n甲\n")
assert code == 0 and labels(FR.kids[newest()]) == [("heading_2", FABLE)], labels(FR.kids[newest()])
print("R5 更新正文里的模型标识 OK")

# R9) 正文只有分隔线（---、***、___、50 个「—」，或几种混在一起）：与空正文一样拒绝；分隔线后面有内容照常接受
HEAD = "---\n类型: 问题\n标题: 只有分隔线\n模块: 其他\n---\n"
for body in ("---", "***", qa.SEP, "---\n\n" + qa.SEP + "\n\n___"):
    try:
        r.parse_record(HEAD + body + "\n")
    except r.RecordError as e:
        assert "正文为空：只有分隔线" in str(e), str(e)
    else:
        raise AssertionError(f"只有分隔线的正文不该接受：{body!r}")
assert r.parse_record(HEAD + "正文\n\n---\n")["body"] == "正文\n\n---"
assert r.parse_record(HEAD + qa.SEP + "\n正文\n")["body"] == qa.SEP + "\n正文"
dirid = os.environ["NOTION_REQ_DIR_ID"]
n = len(FR.kids[dirid])
code, msg = run("--file", "-", stdin=HEAD + "---\n")
assert code == 2 and "正文为空：只有分隔线" in msg and len(FR.kids[dirid]) == n, msg      # 不建页
m0 = len(FR.kids[pg])
code, msg = run("--file", "-", stdin=f"---\n编号: {rid}\n---\n{qa.SEP}\n")
assert code == 2 and "只有分隔线" in msg and len(FR.kids[pg]) == m0, msg                 # 更新也一样，不追加
# 旧版本留下的只有分隔线的暂存文件：补传时跳过并保留，等手动修改
old = PEND / "x-old.md"
old.write_text(HEAD + "---\n", encoding="utf-8")
code, msg = run("--flush")
assert "x-old.md 内容不合格，已跳过" in msg and old.exists() and len(FR.kids[dirid]) == n, msg
old.unlink()
print("R9 只有分隔线的正文 OK")

# R10) 标准输入不转换换行（文件经 read_text 会统一）：读入后先把 CRLF、单独的 CR 统一成 \n，解析、暂存、补传看到同一份文字。
#      以前字段区混有 CRLF 时「模型: auto\r」这一行暂存时没换成写入当时的模型，补传后没有标识；整份 CRLF 的记录被拒绝
f = stash_offline("---\n类型: 问题\n标题: 混合换行\r\n模块: 其他\n模型: auto\r\n---\n正文\r\n")
raw = f.read_bytes().decode("utf-8")
assert "\r" not in raw and "\n模型: Claude-Claude Opus 5.5 (Thinking)\n" in raw, raw
session("claude-haiku-5-5", False)   # 补传不读会话
code, msg = run("--flush")
session("claude-opus-5-5", True)
assert code == 0 and "已新建" in msg and not list(PEND.glob("*.md")), msg
assert labels(FR.kids[newest()]) == [("heading_2", LAB)], labels(FR.kids[newest()])
CRLF = "---\n类型: 问题\n标题: 整份 CRLF\n模块: 其他\n模型: Claude Opus 5.5\n---\n## 现象与影响\n甲\n\n## 处理\n乙\n"
want = run("--file", "-", "--dry-run", stdin=CRLF)
assert want[0] == 0 and want[1].startswith("[校验通过] 新建 ｜ 类型：问题 ｜") and "标题：整份 CRLF ｜" in want[1], want
for nl in ("\r\n", "\r"):
    assert run("--file", "-", "--dry-run", stdin=CRLF.replace("\n", nl)) == want, nl   # 与 \n 的结果完全相同
code, msg = run("--file", "-", stdin=CRLF.replace("\n", "\r\n"))
assert code == 0 and "已新建" in msg, msg
rid, pg = r.RID_RE.search(msg).group(0), newest()
assert [tok(b) for b in FR.kids[pg]] == list("EEES") + ["x"] + list("SEEELEE") + ["H2", "x", "H2", "x"] + list("EEES"), [tok(b) for b in FR.kids[pg]]
assert [txt(b) for b in FR.kids[pg][9:16]] == ["#  Claude-Claude Opus 5.5", "", "", "现象与影响", "甲", "处理", "乙"], [txt(b) for b in FR.kids[pg]]
title = next(b for b in FR.kids[os.environ["NOTION_REQ_DIR_ID"]] if b.get("id") == pg)["child_page"]["title"]
assert title.endswith(f"【问题】整份 CRLF · {rid}") and "\r" not in title + json.dumps(FR.kids[pg]), title
assert "\r" not in (LOCAL / f"{rid}.md").read_bytes().decode("utf-8")
print("R10 标准输入的 CRLF OK")

# R11) 本地副本写实际写进 Notion 的模型标识：正文开头自带标识时是正文里的（与页面一致），不是字段「模型」或会话的；
#      新建、更新、暂存后补传都一样，暂存文件里仍是字段 / 会话定下的模型。正文没有自带标识时本地副本与以前完全一样
TS = r"\d{4}-\d{2}-\d{2} \d{2}:\d{2} [+-]\d{2}"
models = lambda s: re.findall(r"模型：(.+?)(?: ｜ |）)", s)   # 本地副本里所有写模型的地方
code, msg = run("--file", "-", stdin="---\n类型: 问题\n标题: 本地副本无标识\n模块: 其他\n模型: Claude Opus 5.5\n---\n## 现象与影响\n甲\n")
assert code == 0 and "已新建" in msg, msg
rid, pg = r.RID_RE.search(msg).group(0), newest()
code, msg = run("--file", "-", stdin=f"---\n编号: {rid}\n状态: 已解决\n---\n## 本次进展\n乙\n")
assert code == 0 and "已更新" in msg, msg
assert labels(FR.kids[pg]) == [("heading_2", "#  Claude-Claude Opus 5.5"), ("heading_2", LAB)], labels(FR.kids[pg])
local = (LOCAL / f"{rid}.md").read_text(encoding="utf-8")
assert re.sub(TS, "T", local) == (
    f"# {rid} · 本地副本无标识\n\n> 类型：问题 ｜ 状态：待处理 ｜ 模块：其他 ｜ 模型：Claude-Claude Opus 5.5 ｜ Notion：https://n/{pg}\n\n"
    "## 新建 · T（模型：Claude-Claude Opus 5.5）\n\n## 现象与影响\n甲\n"
    f"\n---\n\n## 更新 · T（类型：问题 ｜ 状态：已解决 ｜ 模块：其他 ｜ 模型：Claude-Claude Opus 5.5 (Thinking) ｜ Notion：{r.page_url(pg)}）\n\n"
    "## 本次进展\n乙\n"), local
FB = FABLE[3:]   # 「Claude-Claude Fable 5.2 (Thinking)」
BODY = f"## ***{FABLE}***\n\n## 现象与影响\n甲\n"
code, msg = run("--file", "-", stdin="---\n类型: 问题\n标题: 本地副本的模型\n模块: 其他\n模型: Claude Opus 5.5\n---\n" + BODY)
assert code == 0 and "已新建" in msg, msg
rid_l, pg_l = r.RID_RE.search(msg).group(0), newest()
loc = LOCAL / f"{rid_l}.md"
assert labels(FR.kids[pg_l]) == [("heading_2", FABLE)], labels(FR.kids[pg_l])
local = loc.read_text(encoding="utf-8")
assert models(local) == [FB] * 2 and "Opus" not in local, local   # 元信息行、「## 新建 · …（模型：…）」
code, msg = run("--file", "-", stdin=f"---\n编号: {rid_l}\n模型: Claude Opus 5.5\n---\n## ***{FABLE}***\n\n## 本次进展\n乙\n")
assert code == 0 and "已更新" in msg and labels(FR.kids[pg_l]) == [("heading_2", FABLE)] * 2, (msg, labels(FR.kids[pg_l]))
local = loc.read_text(encoding="utf-8")
assert models(local) == [FB] * 3 and "Opus" not in local, local   # 再加「## 更新 · …（… ｜ 模型：… ｜ …）」
loc.unlink()   # 本地还没有副本时，更新另起一份：元信息行同样写正文里的
code, msg = run("--file", "-", stdin=f"---\n编号: {rid_l}\n模型: Claude Opus 5.5\n---\n## ***{FABLE}***\n\n丙\n")
local = loc.read_text(encoding="utf-8")
assert code == 0 and "已更新" in msg and models(local) == [FB] and "Opus" not in local, (msg, local)
real_create = FR.create   # 暂存后补传：暂存文件记的是会话定下的模型（不改成正文里的），补传后页面和本地副本都是正文里的
FR.create = lambda **k: (_ for _ in ()).throw(ConnectionError("down"))
code, msg = run("--file", "-", stdin="---\n类型: 问题\n标题: 补传的本地副本\n模块: 其他\n---\n" + BODY)
FR.create = real_create
stashed = [x.read_text(encoding="utf-8") for x in PEND.glob("*.md")]
assert code == 0 and "已暂存" in msg and len(stashed) == 1 and "\n模型: Claude-Claude Opus 5.5 (Thinking)\n" in stashed[0], (msg, stashed)
code, msg = run("--flush")
assert code == 0 and "已新建" in msg and not list(PEND.glob("*.md")), msg
local = (LOCAL / f"{r.RID_RE.search(msg).group(0)}.md").read_text(encoding="utf-8")
assert labels(FR.kids[newest()]) == [("heading_2", FABLE)] and models(local) == [FB] * 2, (labels(FR.kids[newest()]), local)
print("R11 本地副本的模型与页面一致 OK")

# R12) 正文只有模型标识（或标识加分隔线）：版式拿走标识后正文为空，与只有分隔线一样拒绝（新建、更新都一样）；标识后面有内容照常接受
NEWH = "---\n类型: 问题\n标题: 只有模型标识\n模块: 其他\n---\n"
for body in (f"## ***{FABLE}***", f"## ***{FABLE}***\n\n---", f"{qa.SEP}\n\n## ***{FABLE}***\n\n***\n\n{qa.SEP}"):
    for head in (NEWH, "---\n编号: BUG-20261217-01\n---\n"):
        try:
            r.parse_record(head + body + "\n")
        except r.RecordError as e:
            assert "正文为空：只有模型标识，没有内容" in str(e) and "只有分隔线" not in str(e), str(e)
        else:
            raise AssertionError(f"只有模型标识的正文不该接受：{head + body!r}")
assert r.parse_record(NEWH + f"## ***{FABLE}***\n正文\n")["body"] == f"## ***{FABLE}***\n正文"
n, m0 = len(FR.kids[dirid]), len(FR.kids[pg_l])
code, msg = run("--file", "-", stdin=NEWH + f"## ***{FABLE}***\n")
assert code == 2 and "正文为空：只有模型标识，没有内容" in msg and len(FR.kids[dirid]) == n, msg   # 不建页
code, msg = run("--file", "-", stdin=f"---\n编号: {rid_l}\n---\n## ***{FABLE}***\n\n{qa.SEP}\n")
assert code == 2 and "只有模型标识" in msg and len(FR.kids[pg_l]) == m0, msg                     # 更新也一样，不追加
code, msg = run("--file", "-", stdin=NEWH + f"## ***{FABLE}***\n正文\n")
assert code == 0 and "已新建" in msg and labels(FR.kids[newest()]) == [("heading_2", FABLE)], msg
assert [tok(b) for b in FR.kids[newest()]][9:] == ["L", "E", "E", "x"] + list("EEES") and txt(FR.kids[newest()][12]) == "正文"
# 更新的小节先降一级再判断：「# ***#  Claude-…***」降一级后就是模型标识，只有它时同样拒绝、不追加；
# 新建不降级，一级标题形式的照常是正文
try:
    r.parse_record("---\n编号: BUG-20261217-01\n---\n" + f"# ***{FABLE}***\n")
except r.RecordError as e:
    assert "正文为空：只有模型标识，没有内容" in str(e), str(e)
else:
    raise AssertionError("更新正文只有一级标题形式的模型标识，不该接受")
assert r.parse_record(NEWH + f"# ***{FABLE}***\n")["body"] == f"# ***{FABLE}***"
m0 = len(FR.kids[pg_l])
code, msg = run("--file", "-", stdin=f"---\n编号: {rid_l}\n---\n# ***{FABLE}***\n")
assert code == 2 and "只有模型标识" in msg and len(FR.kids[pg_l]) == m0, msg
code, msg = run("--file", "-", stdin=f"---\n编号: {rid_l}\n---\n# ***{FABLE}***\n\n# 本次进展\n乙\n")  # 有内容照常更新
assert code == 0 and "已更新" in msg, msg
new = FR.kids[pg_l][m0:]
assert labels(new) == [("heading_2", FABLE)] and [b["type"] for b in new if txt(b) == "本次进展"] == ["heading_2"], labels(new)
print("R12 只有模型标识的正文 OK")
print("test_fixes_rec OK")
