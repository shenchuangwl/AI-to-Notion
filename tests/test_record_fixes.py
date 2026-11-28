import io, os, sys, tempfile, contextlib
tmp = tempfile.mkdtemp()
os.environ.update(CLAUDE_CONFIG_DIR=tmp, REQ_LOCAL_DIR=os.path.join(tmp, "req"), NOTION_TOKEN="x",
                  NOTION_PARENT_PAGE_ID="https://www.notion.so/ws/Dead-beef-Page-1234567890abcdef1234567890abcdef?pvs=4",
                  CLAUDE_CODE_SESSION_ID="0f0e0d0c-1111-2222-3333-444455556666")
for k in ("NOTION_REQ_DIR_ID", "NOTION_REQ_PAGE_ID"): os.environ.pop(k, None)
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "skills" / "notion-project-sync" / "kit"))
ALIASES = ("sim_service=模拟服务,模拟=模拟服务,core_kernel=内核,kernel=内核,web_console=控制台,console=控制台,"
           "web 控制台=控制台,web控制台=控制台,app 控制台=控制台,web=控制台,前端=控制台,deploy=部署与托管,部署=部署与托管,运维=部署与托管,"
           "部署运维=部署与托管,systemd=部署与托管,app.service=部署与托管,watch=看护与告警,告警=看护与告警,"
           "tests=测试验收,测试=测试验收,验收=测试验收,docs=文档与证据,文档=文档与证据,other=其他,名单来源=名单同步")
os.environ["REQ_MODULES"]="模拟服务、内核、控制台、名单同步、部署与托管、看护与告警、测试验收、文档与证据、其他"; os.environ["REQ_DIR_TITLE"]="示例子系统 · 需求与问题记录"; os.environ["REQ_MODULE_ALIASES"]=ALIASES
import record_to_notion as r, qa_to_notion as qa; r.configure()
qa.ENV_FILE = qa.Path(tmp) / ".env"          # 不碰真实 .env
r.time.sleep = lambda x: None
PARENT = "1234567890abcdef1234567890abcdef"

def plain_rt(rt): return [dict(x, plain_text=x["text"]["content"]) for x in rt]
class Fake:
    def __init__(s):
        s.kids = {PARENT: [{"type": "child_page", "id": "other", "child_page": {"title": "10. 别的问答"}}]}
        s.titles, s.n = {}, 0
        s.pages = s; s.blocks = s; s.children = s; s.users = s
    def _norm(s, b):
        b = dict(b); b["id"] = f"b{s.n}"; s.n += 1
        v = dict(b[b["type"]]); v["rich_text"] = plain_rt(v.get("rich_text", [])); b[b["type"]] = v
        return b
    def list(s, block_id, page_size=100, start_cursor=None):
        return {"results": s.kids.get(block_id, [])[:page_size] if page_size < 100 else s.kids.get(block_id, []), "has_more": False}
    def create(s, parent, properties, children=()):
        pid = f"pg{len(s.titles)}"; t = properties["title"][0]["text"]["content"]
        s.titles[pid] = t; s.parents = getattr(s, "parents", {}); s.parents[pid] = parent["page_id"]
        s.kids.setdefault(parent["page_id"], []).append({"type": "child_page", "id": pid, "child_page": {"title": t}})
        assert sum(qa.weight(b) for b in children) <= 100
        s.kids[pid] = [s._norm(b) for b in children]
        return {"id": pid, "url": f"https://n/{pid}"}
    def retrieve(s, page_id): return {"id": page_id, "parent": {"type": "page_id", "page_id": getattr(s, "parents", {}).get(page_id, "root")}}
    def me(s): return {"name": "bot"}
    def update(s, page_id=None, block_id=None, properties=None, paragraph=None):
        if page_id:
            t = properties["title"][0]["text"]["content"]; s.titles[page_id] = t
            for kids in s.kids.values():
                for b in kids:
                    if b.get("id") == page_id: b["child_page"]["title"] = t
        else:
            for kids in s.kids.values():
                for b in kids:
                    if b.get("id") == block_id: b["paragraph"] = {"rich_text": plain_rt(paragraph["rich_text"])}
    def append(s, block_id, children):
        assert sum(qa.weight(b) for b in children) <= 100
        s.kids[block_id] += [s._norm(b) for b in children]
F = Fake()
qa.notion = lambda: F

def run(*argv, stdin=None):
    out = io.StringIO()
    sys.argv = ["record_to_notion.py", *argv]
    if stdin is not None: sys.stdin = io.StringIO(stdin)
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try: r.main()
        except SystemExit as e: code = e.code or 0
    return code, out.getvalue()
cps = lambda d: [b for b in F.kids[d] if b["type"] == "child_page"]
txt = lambda b: "".join(x["plain_text"] for x in b[b["type"]].get("rich_text", []))


# #17 标题里的「 #」不被当注释；#19 带空格的模块别名；#16 编号取标题末尾
rec = r.parse_record("---\n类型: 问题\n标题: 修复 #12 与 C# 示例\n模块: Web 控制台、app 控制台\n状态: 进行中 # 注释\n关联: v2-#19\n---\n正文")
assert rec["title"] == "修复 #12 与 C# 示例" and rec["modules"] == ["控制台"] and rec["status"] == "进行中" and rec["refs"] == ["v2-#19"], rec
code, msg = run("--file", "-", stdin="---\n类型: 问题\n标题: 与 BUG-20260101-09 同类的问题\n模块: 内核\n---\n## 现象与影响\n正文")
assert code == 0, msg
d = os.environ["NOTION_REQ_DIR_ID"]
rows = r.records(F, d)
rid = rows[-1]["rid"]
assert rid.startswith("BUG-") and rid != "BUG-20260101-09" and rows[-1]["title"].endswith(rid), rows
print("#16 #17 #19 OK：", rows[-1]["title"])

# #15 更新时代码块里的 # 注释不被降级改写
pg = rows[-1]["id"]
code, msg = run("--file", "-", stdin=f"---\n编号: {rid}\n---\n## 本次进展\n```bash\n# 注释\nls\n```\n")
assert code == 0, msg
codes = [b for b in F.kids[pg] if b["type"] == "code"]
assert codes and codes[-1]["code"]["rich_text"][0]["text"]["content"].startswith("# 注释"), codes
assert any(b["type"] == "heading_3" and txt(b) == "本次进展" for b in F.kids[pg])
print("#15 OK")

# #14 更新：追加失败（什么都没写）→ 暂存；追加成功但改状态行失败 → 不暂存、提示核对
real_append, real_update = F.append, F.update
F.append = lambda **k: (_ for _ in ()).throw(ConnectionError("down"))
code, msg = run("--file", "-", stdin=f"---\n编号: {rid}\n状态: 已解决\n---\n## 本次进展\nA")
assert "已暂存" in msg, msg
F.append = real_append
def bad_update(page_id=None, block_id=None, **k):
    if block_id: raise ConnectionError("down")
    return real_update(page_id=page_id, block_id=block_id, **k)
F.update = bad_update
code, msg = run("--file", "-", stdin=f"---\n编号: {rid}\n状态: 已解决\n---\n## 本次进展\nB")
assert code == 0 and "进展已追加" in msg and "不要再 --flush" in msg, msg
F.update = real_update
code, msg = run("--flush")
assert "已更新" in msg and "（状态：待处理 → 已解决）" in msg, msg
print("#14 OK")

# #18 --force-new 暂存后 --flush 仍然生效
real_create = F.create
F.create = lambda **k: (_ for _ in ()).throw(ConnectionError("down"))
dup = "---\n类型: 问题\n标题: 与 BUG-20260101-09 同类的问题\n模块: 内核\n---\n正文"
code, msg = run("--file", "-", "--force-new", stdin=dup)
assert "已暂存" in msg and os.listdir(os.path.join(tmp, "req", "_pending"))[0].endswith("-force.md"), msg
F.create = real_create
code, msg = run("--flush")
assert "已新建" in msg and not os.listdir(os.path.join(tmp, "req", "_pending")), msg
print("#18 OK\n全部通过")
