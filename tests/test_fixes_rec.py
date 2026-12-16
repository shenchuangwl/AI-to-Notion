"""记录（record_to_notion.py）发布前复核的修正：
R2 暂存：字段区里留空的「模型:」与 auto 一样换成写入当时的模型（只改这一行，不跨行），补传（--flush）不读会话也带标识；
R3 字段「模型」与其他自由文本一样打码：直接写入和暂存后补传得到同一个打码后的标识，本地副本也一样；
R5 更新：正文开头的模型标识不随小节降级，追加的单元里只有一个标识（正文里的，与新建一致），小节照常降一级；
R9 正文只有分隔线时与空正文一样拒绝（版式会去掉首尾的分隔线，写进去就是空正文）。"""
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
print("test_fixes_rec OK")
