import json, os, sys, tempfile
tmp = tempfile.mkdtemp()
os.environ.update(CLAUDE_CONFIG_DIR=tmp, NOTION_TOKEN="x", NOTION_PARENT_PAGE_ID="aaaabbbbccccddddeeeeffff00001111")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "skills" / "notion-project-sync" / "kit"))
import qa_to_notion as qa
qa.time.sleep = lambda x: None
L = lambda **e: json.dumps(e, ensure_ascii=False)
U = lambda ts, content, **k: L(type="user", cwd="/x", sessionId="S", timestamp=ts, message={"role": "user", "content": content}, **k)
A = lambda mid, blocks: L(type="assistant", message={"id": mid, "model": "claude-opus-5-5", "content": blocks})
T = lambda s: {"type": "text", "text": s}
TU = {"type": "tool_use", "name": "Bash", "input": {}}
TR = {"type": "tool_result", "tool_use_id": "x", "content": "工具输出：不应出现"}
lines = [
    U("T1", "## 第一问：模拟服务故障开关怎么用？"),
    A("m1", [{"type": "thinking", "thinking": "思考内容不应导出"}, T("先看一下"), TU]),
    U("T1b", [TR, T("The user sent a new message while you were working:\n<pasted_content id=\"ab\">\n补充一句：要中文\n</pasted_content id=\"ab\">\n\nThis is how Claude Code surfaces messages the user sends mid-turn — within the running turn. Address the message above as you continue this turn.")]),
    A("m2", [T("中间过程"), TU]),
    L(type="attachment", attachment={"type": "queued_command", "prompt": "再补充：附上命令"}),
    U("T1c", [TR, T("[Request interrupted by user for tool use]")]),
    A("m3", [T("第一问的回答（工具调用之前的最终文字）")]),
    U("T2", "[SYSTEM NOTIFICATION - NOT USER INPUT]\n<task-notification>\n<task-id>x</task-id>\n</task-notification>"),
    A("m4", [T("后台任务完成后的补充结论")]),
    U("T3", "<command-name>/model</command-name>"),
    A("m5", [T("斜杠命令的回答不归档")]),
    U("T4", "try again"),
    A("m6", [T("第二问的回答")]),
]
p = os.path.join(tmp, "s.jsonl")
open(p, "w").write("\n".join(lines) + "\n")
s = qa.parse_transcript(qa.Path(p))
qs = [t["q"] for t in s["turns"]]
assert len(s["turns"]) == 2, qs
t1 = s["turns"][0]
assert t1["q"].startswith("## 第一问") and "【补充】\n【粘贴内容】\n补充一句：要中文\n【粘贴结束】" in t1["q"] and "【补充】\n再补充：附上命令" in t1["q"], t1["q"]
assert "This is how Claude Code" not in t1["q"] and "sent a new message" not in t1["q"] and "Request interrupted" not in t1["q"] and "工具输出" not in t1["q"]
assert t1["a"] == "第一问的回答（工具调用之前的最终文字）\n\n后台任务完成后的补充结论", t1["a"]
assert "思考内容" not in json.dumps(s, ensure_ascii=False) and t1["thinking"] and t1["model"] == "claude-opus-5-5"
assert "task-notification" not in json.dumps(s["turns"], ensure_ascii=False)
assert qa.auto_title(s["turns"]) == "第一问：模拟服务故障开关怎么用", qa.auto_title(s["turns"])
assert qa.auto_title([s["turns"][1], s["turns"][0]]) == "第一问：模拟服务故障开关怎么用"   # 跳过 try again
print("1 解析规则 OK：任务通知并入回答、中途消息并入问题（两种格式）、中断提示/工具输出/思考不导出、标题去掉 # 并跳过 try again")

# 2) rebuild_stale：旧版把任务通知当成一轮 → 页面移入回收站，按原编号 + 手动标题重建
class Fake:
    def __init__(s):
        s.kids = {"aaaabbbbccccddddeeeeffff00001111": []}; s.titles = {}; s.archived = set()
        s.pages = s; s.blocks = s; s.children = s
    def list(s, block_id, page_size=100, start_cursor=None):
        return {"results": [b for b in s.kids.get(block_id, []) if b["id"] not in s.archived], "has_more": False}
    def create(s, parent, properties):
        pid = f"p{len(s.titles)}"; s.titles[pid] = properties["title"][0]["text"]["content"]
        s.kids[parent["page_id"]].append({"type": "child_page", "id": pid, "child_page": {"title": s.titles[pid]}}); s.kids[pid] = []
        return {"id": pid, "url": "u"}
    def retrieve(s, page_id): return {"id": page_id, "archived": page_id in s.archived}
    def update(s, page_id, properties=None, archived=None):
        if archived: s.archived.add(page_id)
        if properties: s.titles[page_id] = properties["title"][0]["text"]["content"]
    def append(s, block_id, children): s.kids[block_id] += children
F = Fake()
st = qa.load_state()
old_turns = s["turns"] + [{"key": "stale-notification", "ts": "T2", "q": "<task-notification>", "a": "x", "files": [], "model": "", "thinking": False}]
qa.upload(F, {"session_id": "S", "cwd": "/x", "turns": old_turns}, st, title="手动起的标题")
first = st["sessions"]["S"]
num = st["pages"][first]["num"]
assert qa.rebuild_stale(F, [s], st, {"S"}) == [f"{num}. 手动起的标题"]
assert first in F.archived
print(qa.upload(F, s, st))
np = st["sessions"]["S"]
assert np != first and F.titles[np] == f"{num}. 手动起的标题" and not st["reserved"], (F.titles, st.get("reserved"))
qtexts = [b["paragraph"]["rich_text"][0]["text"]["content"] for b in F.kids[np] if b["type"] == "paragraph" and b["paragraph"]["rich_text"] and b["paragraph"]["rich_text"][0]["text"]["content"].startswith("《问题")]
assert qtexts == ["《问题一》：", "《问题二》："], qtexts
print("2 按原编号和手动标题重建 OK")
