import json, os, sys, tempfile
tmp = tempfile.mkdtemp()
os.environ.update(CLAUDE_CONFIG_DIR=tmp, NOTION_TOKEN="x", NOTION_PARENT_PAGE_ID="https://app.notion.com/p/aaaabbbbccccddddeeeeffff00001111")
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "skills" / "notion-project-sync" / "kit"))
import qa_to_notion as qa
qa.time.sleep = lambda x: None

class E404(Exception):
    status = 404
class Fake:
    def __init__(s, existing):
        s.kids = {"aaaabbbbccccddddeeeeffff00001111": [{"type": "child_page", "id": f"old{i}", "child_page": {"title": t}} for i, t in enumerate(existing)]}
        s.titles, s.trash, s.calls = {}, set(), []
        s.pages = s; s.blocks = s; s.children = s; s.users = s
    def list(s, block_id, page_size=100, start_cursor=None):
        return {"results": s.kids.get(block_id, []), "has_more": False}
    def create(s, parent, properties):
        pid = f"new{len(s.titles)}"
        s.titles[pid] = properties["title"][0]["text"]["content"]
        s.kids[parent["page_id"]].append({"type": "child_page", "id": pid, "child_page": {"title": s.titles[pid]}})
        s.kids[pid] = []
        return {"id": pid, "url": f"https://n/{pid}"}
    def retrieve(s, page_id):
        if page_id in s.trash: raise E404("object_not_found")
        return {"id": page_id}
    def update(s, page_id, properties):
        s.titles[page_id] = properties["title"][0]["text"]["content"]
    def append(s, block_id, children):
        assert sum(qa.weight(b) for b in children) <= 100, "超过 100 块"
        s.calls.append(len(children)); s.kids[block_id] += children

def txt(b):
    v = b[b["type"]]
    return "".join(x["text"]["content"] for x in v.get("rich_text", []))
def turn(k, q, a, ts):
    return {"key": k, "ts": ts, "q": q, "a": a, "files": [], "model": "claude-opus-5-5", "thinking": True}

F = Fake([f"{i}. 旧页面" for i in range(10)])
st = qa.load_state()
A = "# 问题分析\n## 错误原因\n根因是 **-4120**，见 *注意* 与 `create_order`。\n\n| 项 | 结果 |\n|---|:---:|\n| a | ✅ |\n| b | 1 \\| 2 |\n\n- 一级\n  - 二级 A\n  - 二级 B\n- [ ] 待办\n- [x] 已办\n\n```python\nprint(1)\n```\n---\n> 引用"
s1 = {"session_id": "S1", "cwd": "/x", "turns": [turn("k1", "【粘贴内容】\n别人写的\n【粘贴结束】\n@/web/a.py\n控制台断线后怎么重连？", A, "2026-11-20T01:00:00Z"),
                                                 turn("k2", "第二问", "第二答", "2026-11-20T01:05:00Z")]}
print(qa.upload(F, s1, st))
pid = st["sessions"]["S1"]
assert F.titles[pid] == "10. 控制台断线后怎么重连", F.titles[pid]   # 接着 0～9 编号；标题取自己写的话
B = F.kids[pid]
seq = [(b["type"], txt(b)) for b in B]
# 与参考页第 6 页一致的骨架
assert seq[:7] == [("paragraph", "")] * 3 + [("paragraph", qa.SEP), ("paragraph", "《问题一》："), ("paragraph", qa.SEP), ("paragraph", "")], seq[:7]
h = [b for b in B if b["type"] == "heading_2" and "Claude" in txt(b)]
assert txt(h[0]) == "#  Claude-Claude Opus 5.5 (Thinking)" and h[0]["heading_2"]["rich_text"][0]["annotations"] == {"bold": True, "italic": True}
i = B.index(h[0])
assert [txt(b) for b in B[i-3:i]] == ["", "", ""] and [txt(b) for b in B[i+1:i+3]] == ["", ""]
types = [b["type"] for b in B]
assert {"heading_1", "table", "to_do", "code", "divider", "quote"} <= set(types), set(types)
tb = next(b for b in B if b["type"] == "table")["table"]
assert tb["table_width"] == 2 and tb["has_column_header"] and len(tb["children"]) == 3
assert tb["children"][2]["table_row"]["cells"][1][0]["text"]["content"] == "1 | 2"
lst = next(b for b in B if b["type"] == "bulleted_list_item" and txt(b) == "一级")
assert [txt(c) for c in lst["bulleted_list_item"]["children"]] == ["二级 A", "二级 B"]
assert [b["to_do"]["checked"] for b in B if b["type"] == "to_do"] == [False, True]
para = next(b for b in B if b["type"] == "paragraph" and "-4120" in txt(b))["paragraph"]["rich_text"]
assert any(x.get("annotations", {}).get("italic") and x["text"]["content"] == "注意" for x in para)
q2 = [j for j, (t, x) in enumerate(seq) if x == "《问题二》："][0]
assert seq[q2-5:q2] == [("paragraph", qa.SEP), ("paragraph", ""), ("paragraph", ""), ("paragraph", ""), ("paragraph", qa.SEP)], seq[q2-5:q2]
assert seq[-4:] == [("paragraph", "")] * 3 + [("paragraph", qa.SEP)]
print("1 版式与参考页一致 OK")

# 2) 续接会话：旧轮次在 S1 页 → 新轮次续写到同一页，编号接着走
s2 = {"session_id": "S2", "cwd": "/x", "turns": s1["turns"] + [turn("k3", "第三问", "第三答", "2026-11-21T01:00:00Z")]}
print(qa.upload(F, s2, st))
assert st["sessions"]["S2"] == pid and len(F.titles) == 1
assert "《问题三》：" in [txt(b) for b in F.kids[pid]]
print("2 续接会话续写原页 OK")

# 3) 重复运行不重复；新会话编号 11；--title 改名保留编号
assert qa.upload(F, s2, st).startswith("无新增")
s3 = {"session_id": "S3", "cwd": "/x", "turns": [turn("k9", "另一件事", "答", "2026-11-22T01:00:00Z")]}
qa.upload(F, s3, st)
p3 = st["sessions"]["S3"]
assert F.titles[p3].startswith("11. ")
print(qa.upload(F, s3, st, title="模拟服务故障开关"))
assert F.titles[p3] == "11. 模拟服务故障开关"
print("3 去重 / 编号 / 改标题 OK")

# 4) 页面被删 → 下次整段重建，编号取新号
F.trash.add(pid)
print(qa.upload(F, s2, st))
np = st["sessions"]["S2"]
assert np != pid and F.titles[np].startswith("10. ") and "《问题三》：" in [txt(b) for b in F.kids[np]]
assert st["sessions"].get("S1") is None
print("4 删页后重建 OK")

# 5) 超长单轮分批 ≤100 块；中文数字
big = turn("kb", "大", "\n\n".join(f"段落{i}" for i in range(450)), "2026-11-23T01:00:00Z")
qa.upload(F, {"session_id": "S4", "cwd": "/x", "turns": [big]}, st)
assert len(F.calls) > 0 and max(F.calls) <= 100
assert [qa.cn_num(n) for n in (1, 10, 11, 20, 27, 99, 100, 101, 110, 115, 250)] == ["一", "十", "十一", "二十", "二十七", "九十九", "一百", "一百零一", "一百一十", "一百一十五", "二百五十"]
assert qa.model_label({"model": "claude-sonnet-4-5-20250929"}) == "#  Claude-Claude Sonnet 4.5"
print("5 分批 / 中文数字 / 模型名 OK")

# 6) 状态迁移：旧数据库状态备份后从头开始
qa.STATE_FILE.write_text(json.dumps({"sessions": {}, "uploaded": ["a"]}))
s = qa.load_state()
assert s["version"] == 2 and (qa.STATE_FILE.parent / "qa_notion_state.v1-database.json").exists()
print("6 状态迁移 OK\n全部通过")

# 7) 中途失败后续传（页面模式）：不重建页面、每轮只出现一次
F2 = Fake([])
class Boom(Exception): pass
n = {"i": 0}
real = F2.append
def flaky(block_id, children):
    n["i"] += 1
    if n["i"] == 2: raise Boom("network")
    real(block_id, children)
F2.append = flaky
qa.BLOCKS_PER_CALL = 40
st2 = {"version": 2, "pages": {}, "sessions": {}, "key_page": {}}
many = {"session_id": "M", "cwd": "/x", "turns": [turn(f"m{i}", f"问{i}", "\n".join(f"- 点{j}" for j in range(5)), f"2026-11-24T01:0{i}:00Z") for i in range(6)]}
try:
    qa.upload(F2, many, st2); raise SystemExit("应当失败")
except Boom:
    pass
first = sum(1 for v in st2["key_page"].values())
F2.append = real
print(qa.upload(F2, many, st2))
pg = st2["sessions"]["M"]
qs = [txt(b) for b in F2.kids[pg] if txt(b).startswith("《问题")]
assert len(F2.titles) == 1 and qs == ["《问题一》：", "《问题二》：", "《问题三》：", "《问题四》：", "《问题五》：", "《问题六》："], qs
print("7 中途失败续传 OK：第一次传了", first, "轮，续传后 6 轮各一份")
