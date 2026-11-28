import json, os, sys, tempfile
tmp = tempfile.mkdtemp()
os.environ.update(CLAUDE_CONFIG_DIR=tmp, NOTION_TOKEN="x", NOTION_PARENT_PAGE_ID="aaaabbbbccccddddeeeeffff00001111",
                  REQ_LOCAL_DIR=os.path.join(tmp, "req"))
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "skills" / "notion-project-sync" / "kit"))
import qa_to_notion as qa
qa.time.sleep = lambda x: None
P = "aaaabbbbccccddddeeeeffff00001111"
L = lambda **e: json.dumps(e, ensure_ascii=False)
U = lambda ts, c, **k: L(type="user", cwd="/x", sessionId="S", timestamp=ts, message={"role": "user", "content": c}, **k)
A = lambda mid, blocks: L(type="assistant", message={"id": mid, "model": "claude-opus-5-5", "content": blocks})
T = lambda s: {"type": "text", "text": s}
TU = {"type": "tool_use", "name": "Bash", "input": {}}
TR = {"type": "tool_result", "tool_use_id": "x", "content": "out"}
def parse(lines):
    p = os.path.join(tmp, f"t{len(lines)}.jsonl"); open(p, "w").write("\n".join(lines) + "\n")
    return qa.parse_transcript(qa.Path(p))["turns"]

# #2 自动压缩发生在一轮中间：这一轮不丢
t = parse([U("T1", "第一问"), A("a", [T("先做"), TU]), U("C", "摘要……", isCompactSummary=True), A("b", [T("第一答")])])
assert [(x["q"], x["a"]) for x in t] == [("第一问", "第一答")], t
# #11 一个工具结果里两条中途消息都保留
W = "The user sent a new message while you were working:\n{}\n\nThis is how Claude Code surfaces messages the user sends mid-turn — within the running turn.\n"
t = parse([U("T1", "问"), A("a", [TU]), U("T1b", [TR, T(W.format("补充一") + W.format("补充二"))]), A("b", [T("答")])])
assert t[0]["q"] == "问\n\n【补充】\n补充一\n\n【补充】\n补充二", t[0]["q"]
print("#2 #11 解析 OK")

# #4 四个反引号的围栏；#12 *.log *.tmp 不变斜体；#10 代码块后的缩进子项不挂到前面的列表
b = qa.md_to_blocks("````md\n```bash\nrm *.log *.tmp\n```\n````\n后文")
assert [x["type"] for x in b] == ["code", "paragraph"] and "rm *.log *.tmp" in b[0]["code"]["rich_text"][0]["text"]["content"], b
r = qa.rich("删除 *.log *.tmp 和 *重点* 两处")
assert any(x.get("annotations", {}).get("italic") and x["text"]["content"] == "重点" for x in r)
assert "*.log *.tmp" in "".join(x["text"]["content"] for x in r)
b = qa.md_to_blocks("- 一级\n```\ncode\n```\n  - 子项")
assert [x["type"] for x in b] == ["bulleted_list_item", "code", "bulleted_list_item"] and "children" not in b[0]["bulleted_list_item"], b
print("#4 #10 #12 Markdown OK")

class Fake:
    def __init__(s):
        s.kids = {P: []}; s.titles = {}; s.archived = set(); s.fail_create = 0; s.fail_append_at = None; s.n_append = 0
        s.pages = s; s.blocks = s; s.children = s
    def list(s, block_id, page_size=100, start_cursor=None):
        return {"results": [b for b in s.kids.get(block_id, []) if b.get("id") not in s.archived], "has_more": False}
    def create(s, parent, properties):
        if s.fail_create: s.fail_create -= 1; raise ConnectionError("down")
        pid = f"p{len(s.titles)}"; s.titles[pid] = properties["title"][0]["text"]["content"]
        s.kids[parent["page_id"]].append({"type": "child_page", "id": pid, "child_page": {"title": s.titles[pid]}}); s.kids[pid] = []
        return {"id": pid, "url": "u"}
    def retrieve(s, page_id):
        return {"id": page_id, "archived": page_id in s.archived, "properties": {"title": {"type": "title", "title": [{"plain_text": s.titles.get(page_id, "")}]}}}
    def update(s, page_id, properties=None, archived=None):
        if archived: s.archived.add(page_id)
        if properties:
            s.titles[page_id] = properties["title"][0]["text"]["content"]
            for b in s.kids[P]:
                if b["id"] == page_id: b["child_page"]["title"] = s.titles[page_id]
    def append(s, block_id, children):
        s.n_append += 1
        if s.fail_append_at == s.n_append: raise ConnectionError("boom")
        s.kids[block_id] += children
turn = lambda k, ts, a="答": {"key": k, "ts": ts, "q": f"问题 {k} 的内容很长", "a": a, "files": [], "model": "", "thinking": False}
sess = lambda sid, *ts: {"session_id": sid, "cwd": "/x", "turns": [turn(f"{sid}{i}", t) for i, t in enumerate(ts)]}
live = lambda F: sorted(b["child_page"]["title"] for b in F.kids[P] if b["id"] not in F.archived)

# #1 会话文件已被清理的页面：重建时不动
F = Fake(); st = qa.load_state()
old, new = sess("OLD", "2026-10-01"), sess("NEW", "2026-11-01")
qa.upload(F, old, st); qa.upload(F, new, st)
assert qa.rebuild_stale(F, [new], st, {"NEW"}, everything=True) == ["1. 问题 NEW0 的内容很长"]
assert "p0" not in F.archived and "p1" in F.archived
qa.upload(F, new, st)
assert live(F) == ["0. 问题 OLD0 的内容很长", "1. 问题 NEW0 的内容很长"], live(F)
print("#1 重建只动读到的会话 OK")

# #5 新页面不抢预留编号；#6 建页失败不丢预留；#7 按原编号顺序重建；#8 保留 Notion 里改过的标题
F = Fake(); st = qa.load_state() | {"version": 2, "pages": {}, "sessions": {}, "key_page": {}}
st = {"version": 2, "pages": {}, "sessions": {}, "key_page": {}}
a, b2 = sess("A", "2026-11-01"), sess("B", "2026-11-02")
qa.upload(F, a, st); qa.upload(F, b2, st)          # 0 = A, 1 = B
pa = st["sessions"]["A"]; F.update(page_id=pa, properties=qa.title_prop("0. 我手动改的标题"))
assert qa.rebuild_stale(F, [a, b2], st, {"A", "B"}, everything=True) == ["0. 我手动改的标题", "1. 问题 B0 的内容很长"]
early = sess("E", "2026-10-01")                      # 从没上传过、时间更早的会话
assert qa.next_number(F, P, st) == 2                  # 预留的 0、1 不会被抢
F.fail_create = 1
try: qa.upload(F, a, st); raise SystemExit("应失败")
except ConnectionError: pass
assert st["reserved"], "建页失败后预留仍在"
res = st["reserved"]
ordered = sorted([early, b2, a], key=lambda s: (min((res[t["key"]]["num"] for t in s["turns"] if t["key"] in res), default=10**9), s["turns"][0]["ts"]))
assert [s["session_id"] for s in ordered] == ["A", "B", "E"]
for s in ordered: qa.upload(F, s, st)
order = [b["child_page"]["title"] for b in F.kids[P] if b["id"] not in F.archived]
assert order == ["0. 我手动改的标题", "1. 问题 B0 的内容很长", "2. 问题 E0 的内容很长"], order
print("#5 #6 #7 #8 预留编号 / 顺序 / 手动标题 OK")

# #9 超长单轮中途失败：重试不重复已写入的批
F = Fake(); st = {"version": 2, "pages": {}, "sessions": {}, "key_page": {}}
big = {"session_id": "G", "cwd": "/x", "turns": [turn("g0", "2026-11-03", "\n\n".join(f"段落{i}" for i in range(250)))]}
F.fail_append_at = 2
try: qa.upload(F, big, st); raise SystemExit("应失败")
except ConnectionError: pass
F.fail_append_at = None
qa.upload(F, big, st)
txts = [x["paragraph"]["rich_text"][0]["text"]["content"] for x in F.kids[st["sessions"]["G"]] if x["type"] == "paragraph" and x["paragraph"]["rich_text"]]
assert txts.count("段落0") == 1 and txts.count("段落249") == 1 and not st["partial"], (txts.count("段落0"), st["partial"])
print("#9 超长单轮续传不重复 OK")

# #3 子目录会话的本地副本写到项目根
os.environ.pop("QA_LOCAL_DIR", None)
qa.PROJECT_ROOT = qa.Path(tempfile.mkdtemp()) / "proj"
md = qa.write_markdown({"session_id": "zzzzzzzz-test", "cwd": str(qa.PROJECT_ROOT / "web"), "turns": [turn("w", "2026-11-04")]})
assert md.parent == qa.PROJECT_ROOT / "docs" / "qa-logs", md
md.unlink()
print("#3 本地副本位置 OK")
print("全部通过")
