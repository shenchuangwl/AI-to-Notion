"""新增：多项目 / 多父页面、重建保护、打码、记录配置、文档写入。"""
import io, os, sys, json, tempfile, contextlib
tmp = tempfile.mkdtemp()
os.environ.update(CLAUDE_CONFIG_DIR=tmp, NOTION_TOKEN="x", NOTION_PARENT_PAGE_ID="a" * 32)
for k in ("REQ_MODULES", "REQ_DIR_TITLE", "REQ_SCOPE", "QA_NOTION_STATE"): os.environ.pop(k, None)
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "skills" / "notion-project-sync" / "kit"))
import qa_to_notion as qa, record_to_notion as r, doc_to_notion as d
qa.ENV_FILE = qa.Path(tmp) / ".env"; qa.CONFIG_FILE = qa.Path(tmp) / "config.env"
qa.time.sleep = lambda x: None; d.time.sleep = lambda x: None
A, B = "a" * 32, "b" * 32

# 1) 编号按父页面分开
class Kids:
    def __init__(s, kids): s.kids = kids; s.blocks = s; s.children = s
    def list(s, block_id, **k): return {"results": s.kids.get(block_id, []), "has_more": False}
st = {"version": 2, "pages": {"p1": {"num": 15, "parent": A}, "p2": {"num": 3, "parent": B}, "old": {"num": 9}},
      "sessions": {}, "key_page": {}, "reserved": {"k": {"num": 20, "parent": A}}}
assert qa.next_number(Kids({}), B, st) == 10, qa.next_number(Kids({}), B, st)   # B 自己的 3 + 没写 parent 的旧页 9
st["pages"]["old"]["parent"] = A
assert qa.next_number(Kids({}), B, st) == 4
assert qa.next_number(Kids({}), A, st) == 21                                     # 预留号也只算本父页面
assert qa.next_number(Kids({B: [{"type": "child_page", "id": "x", "child_page": {"title": "7. 手建"}}]}), B, st) == 8

# 2) 重建只动本项目、没有手动内容的页面（本项目的页面换了父页面也算，在原处重建）
class FakeR:
    def __init__(s): s.pages = s; s.archived = []
    def retrieve(s, page_id): return {"properties": {}, "archived": False}
    def update(s, page_id, **k): s.archived.append(page_id)
st = {"version": 2, "sessions": {"s1": "p1", "s2": "p2", "s3": "p3", "s4": "p4"},
      "key_page": {"k1": "p1", "k2": "p2", "k3": "p3", "k4": "p4"},
      "pages": {"p1": {"num": 1, "title": "1. 本项目", "parent": A, "project": "/proj/a"},
                "p2": {"num": 2, "title": "2. 别的项目", "parent": A, "project": "/proj/b"},
                "p3": {"num": 3, "title": "3. 别的父页面", "parent": B, "project": "/proj/a"},
                "p4": {"num": 4, "title": "4. 手动内容", "parent": A, "project": "/proj/a", "manual": True}}}
F = FakeR(); out = io.StringIO()
with contextlib.redirect_stdout(out):
    got = qa.rebuild_stale(F, [{"session_id": "s1", "turns": [{"key": "k1"}]}], st, {"s1", "s2", "s3", "s4"}, everything=True, project="/proj/a")
assert got == ["1. 本项目", "3. 别的父页面"] and F.archived == ["p1", "p3"], (got, F.archived)  # 本项目的页面换了父页面也算
assert "含手动添加内容" in out.getvalue() and "4. 手动内容" in out.getvalue() and "别的项目" not in out.getvalue()
assert set(st["pages"]) == {"p2", "p4"} and st["reserved"]["k1"]["parent"] == A

# 3) 新增的打码规则
pem = "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\ndef\n-----END OPENSSH PRIVATE KEY-----"
jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
txt = f"{pem}\nkey AKIAABCDEFGHIJKLMNOP\npg postgres://admin:hunter2pass@db:5432/x\n{jwt}\ngithub_pat_11ABCDEFG0123456789abcdef"
red = qa.redact(txt)
for bad in ("abc\ndef", "AKIAABCDEFGHIJKLMNOP", "hunter2pass", jwt, "github_pat_11ABCDEFG0123456789abcdef"):
    assert bad not in red, (bad, red)
assert "[私钥已打码]" in red and "postgres://admin:***@db" in red and "https://example.com/a" == qa.redact("https://example.com/a")

# 4) 记录配置：默认通用模块；自定义别名只在目标模块存在时生效
r.configure()
assert r.DIR_TITLE == "需求与问题记录" and r.MODULES[-1] == "其他" and "前端" in r.MODULES
rec = r.parse_record("---\n类型: 需求\n标题: 加导出按钮\n模块: frontend、docs\n---\n## 背景\nx")
assert rec["modules"] == ["前端", "文档"], rec["modules"]
try:
    r.parse_record("---\n类型: 需求\n标题: t\n模块: core_kernel\n---\nx"); raise SystemExit("应当报错")
except r.RecordError as e:
    assert "前端" in str(e)
os.environ.update(REQ_MODULES="模拟服务、内核，控制台", REQ_DIR_TITLE="示例子系统 · 需求与问题记录", REQ_SCOPE="web/ 子目录", REQ_MODULE_ALIASES="core_kernel=内核, Web控制台=控制台；nope")
r.configure()
assert r.MODULES == ["模拟服务", "内核", "控制台", "其他"] and r.SCOPE == "web/ 子目录"
rec = r.parse_record("---\n类型: 问题\n标题: t\n模块: core_kernel、web控制台\n---\nx")
assert rec["modules"] == ["内核", "控制台"], rec["modules"]

# 5) config.env：空值不覆盖、.env 优先、已有环境变量优先
for k in ("REQ_SCOPE", "QA_LOCAL_DIR", "REQ_DIR_TITLE"): os.environ.pop(k, None)
qa.ENV_FILE.write_text("REQ_SCOPE=来自env\n"); qa.CONFIG_FILE.write_text("REQ_SCOPE=来自config\nQA_LOCAL_DIR=\nREQ_DIR_TITLE=标题\n")
os.environ["REQ_DIR_TITLE"] = "外部"
qa.load_env()
assert os.environ["REQ_SCOPE"] == "来自env" and "QA_LOCAL_DIR" not in os.environ and os.environ["REQ_DIR_TITLE"] == "外部"

# 6) doc_to_notion：标题拆分、按顺序插入、标记手动内容
assert d.split_title("\n# 合并说明\n正文\n") == ("合并说明", "正文")
assert d.split_title("正文\n# 不是标题") == ("", "正文\n# 不是标题")
class FakeD:
    def __init__(s): s.pages = s; s.blocks = s; s.children = s; s.calls = []; s.n = 0
    def retrieve(s, page_id): return {"properties": {"t": {"type": "title", "title": [{"plain_text": "15. 某页"}]}}}
    def list(s, block_id, **k): return {"results": [{"id": "first"}], "has_more": False}
    def append(s, block_id, children, **k):
        s.calls.append((k.get("after"), len(children))); ids = []
        for _ in children: s.n += 1; ids.append({"id": f"n{s.n}"})
        return {"results": ids}
FD = FakeD(); d.qa.notion = lambda: FD
d.top_in_order = lambda *a, **k: True  # 这个假客户端不记录块的位置，读回核对顺序在 test_layout 里用真实语义的假接口测
qa.STATE_FILE = qa.Path(tmp) / "state.json"
qa.save_state({"version": 2, "pages": {"cccccccc-cccc-cccc-cccc-cccccccccccc": {"num": 15}}, "sessions": {}, "key_page": {}})
md = "# 标题\n" + "\n\n".join(f"段落 {i}" for i in range(150))
sys.argv = ["x", "--file", "-", "--page", "c" * 32, "--top"]
sys.stdin = io.StringIO(md); out = io.StringIO()
with contextlib.redirect_stdout(out): d.main()
# 单元版式：空 3 行、分隔线、标题、分隔线、空 1 行、150 段、空 3 行、分隔线 = 161 块；第一批用 position=start 插到最前面
assert FD.calls[0] == (None, 100) and FD.calls[1] == ("n100", 61), FD.calls      # 第二批接在第一批最后一块后面
assert qa.load_state()["pages"]["cccccccc-cccc-cccc-cccc-cccccccccccc"]["manual"] is True
assert "已标记「含手动内容」" in out.getvalue()
sys.argv = ["x", "--file", "-", "--parent", "c" * 32, "--dry-run"]; sys.stdin = io.StringIO("# T\n## 一\nx\n## 二\ny")
out = io.StringIO()
with contextlib.redirect_stdout(out): d.main()
assert "新建子页面《T》" in out.getvalue() and "小节：一 / 二" in out.getvalue() and "未写入" in out.getvalue()
print("test_generic OK")

# 7) /save-qa 改标题：沿用 Notion 上手动改过的编号
class FakeT:
    def __init__(s): s.pages = s; s.blocks = s; s.children = s; s.upd = None
    def retrieve(s, page_id): return {"properties": {"t": {"type": "title", "title": [{"plain_text": "16. 用户改过"}]}}}
    def update(s, page_id, properties=None, **k): s.upd = properties["title"][0]["text"]["content"]
FT = FakeT()
st = {"version": 2, "pages": {"pX": {"num": 15, "title": "15. 旧", "turns": 1, "auto": False}},
      "sessions": {"sX": "pX"}, "key_page": {"k": "pX"}}
qa.page_alive = lambda c, p: True
print(qa.upload(FT, {"session_id": "sX", "turns": [{"key": "k"}]}, st, title="新标题"))
assert FT.upd == "16. 新标题" and st["pages"]["pX"]["num"] == 16, (FT.upd, st)
print("test_generic part 7 OK")
