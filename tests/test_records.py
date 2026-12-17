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

# 1) 校验
code, msg = run("--file", "-", stdin="---\n类型: 杂项\n状态: 随便\n颜色: 红\n---\n正文")
assert code == 2 and "类型「杂项」无效" in msg and "状态「随便」无效" in msg and "未知字段「颜色」" in msg and "缺少「标题」" in msg, msg
print("1 校验 OK")

REC = """---
类型：问题
标题：控制台断线后 15 秒内未自动重连
模块：web_console、内核
状态: 排查中
级别: minor
文件: web/web_console/app.py, web/web_console/live.py
关联: V3-59、v2-#19
---
## 现象与影响
断网 10 秒恢复后停在 Connection lost。api_key=abcdefghijklmnop1234 不应出现。
## 根因
待查。
"""
# 2) 新建：自动建目录页（放在「问答汇总」下）、一条一页、标题与页首状态行
code, msg = run("--file", "-", stdin=REC)
assert code == 0 and "已在目标页面下创建目录页「示例子系统 · 需求与问题记录」" in msg and "已新建 BUG-" in msg, msg
d = os.environ["NOTION_REQ_DIR_ID"]
assert [k["child_page"]["title"] for k in F.kids[PARENT]][-1] == r.DIR_TITLE
title = cps(d)[0]["child_page"]["title"]
rid = r.RID_RE.search(title).group(0)
assert title == f"1. 【问题】控制台断线后 15 秒内未自动重连 · {rid}" and rid.endswith("-01"), title
pg = cps(d)[0]["id"]
# 版式与问答页一轮同构：空 3 行、分隔线、页首状态段、分隔线、空 1 行、正文……、空 3 行、分隔线（测试会话没有会话记录 → 不加模型标识）
assert [txt(b) for b in F.kids[pg][:4]] == ["", "", "", qa.SEP] and txt(F.kids[pg][-1]) == qa.SEP and [txt(b) for b in F.kids[pg][-4:-1]] == ["", "", ""]
head = txt(F.kids[pg][4])
assert head.startswith("类型：问题 ｜ 状态：进行中 ｜ 级别：中 ｜ 模块：控制台、内核\n编号：" + rid), head
assert "会话：0f0e0d0c" in head and "涉及文件：web/web_console/app.py、web/web_console/live.py" in head and "关联编号：V3-59、v2-#19" in head
assert txt(F.kids[pg][5]) == qa.SEP and txt(F.kids[pg][6]) == "" and F.kids[pg][7]["type"] == "heading_2"
body = str(F.kids[pg])
assert "abcdefghijklmnop1234" not in body and "api_key=***" in body
assert "+07" in head or "+" in head
print("2 新建 OK：", msg.strip().splitlines()[-1])

# 3) 同名拦截；--force-new 放行：序号 2、编号 02
code, msg = run("--file", "-", stdin=REC)
assert code == 2 and "已有同名记录" in msg and rid in msg, msg
code, msg = run("--file", "-", "--force-new", stdin=REC)
assert code == 0 and rid[:-2] + "02" in msg and cps(d)[1]["child_page"]["title"].startswith("2. "), msg
print("3 查重 / 编号递增 OK")

# 4) 按编号更新：状态行原地改写（状态、模块合并、文件合并），进展追加，标题不变
UPD = f"---\n编号: {rid.lower()}\n状态: 已修复\n模块: 部署\n文件: web/web_console/live.py, web/deploy/lib.sh\n---\n## 本次进展\n改为 30 秒。\n## 验证\n断网 20 秒后自动恢复。没有验证真实重启。\n"
n0 = len(F.kids[pg])
code, msg = run("--file", "-", stdin=UPD)
assert code == 0 and f"已更新 {rid}" in msg and "（状态：进行中 → 已解决）" in msg, msg
head = txt(F.kids[pg][4])
assert "状态：已解决" in head and "模块：控制台、内核、部署与托管" in head, head
assert "涉及文件：web/web_console/app.py、web/web_console/live.py、web/deploy/lib.sh" in head and "会话：0f0e0d0c" in head and "关联编号：V3-59、v2-#19" in head, head
tail = [txt(b) for b in F.kids[pg][n0:]]
assert tail[:4] == ["", "", "", qa.SEP] and tail[4].startswith("更新 · ") and tail[5] == qa.SEP and tail[6] == "", tail[:8]
assert F.kids[pg][n0 + 4]["type"] == "heading_2" and F.kids[pg][n0 + 7]["type"] == "heading_3" and "→ 已解决" in tail[4] and "本次进展" in tail, tail[:8]
assert tail[-4:] == ["", "", "", qa.SEP], tail[-4:]
assert cps(d)[0]["child_page"]["title"] == title
code, msg = run("--file", "-", stdin=f"---\n编号: {rid}\n类型: 需求\n---\n正文")
assert code == 2 and "不一致" in msg
code, msg = run("--file", "-", stdin="---\n编号: BUG-20990101-07\n---\n正文")
assert code == 2 and "不存在" in msg
print("4 更新 OK")

# 5) 查找与列表
code, msg = run("--find", "断线")
assert code == 0 and msg.count("→") == 2, msg
code, msg = run("--find", rid.lower())
assert rid in msg and msg.count("→") == 1, msg
code, msg = run("--list")
assert msg.splitlines()[0].startswith("2. ")
print("5 查找 OK")

# 6) Notion 出错 → 暂存；--flush 补传
real = F.create
F.create = lambda **k: (_ for _ in ()).throw(ConnectionError("network down"))
code, msg = run("--file", "-", stdin=REC.replace("15 秒内未自动重连", "暂存测试"))
assert code == 0 and "已暂存" in msg, msg
F.create = real
code, msg = run("--flush")
pend = os.listdir(os.path.join(tmp, "req", "_pending"))
assert code == 0 and "已新建" in msg and not pend, msg
assert "会话：0f0e0d0c" in txt(F.kids[cps(d)[-1]["id"]][4])  # 页首状态段在第 5 块
print("6 暂存与补传 OK")

# 7) 长正文分批 + 决策默认状态 + check
long = "---\n类型: 决策\n标题: 长文\n模块: 文档\n---\n" + "\n\n".join(f"- 要点{i} 😀" + "字" * 50 for i in range(260))
code, msg = run("--file", "-", stdin=long)
assert code == 0 and "已新建 DEC-" in msg, msg
last = cps(d)[-1]["id"]
assert len(F.kids[last]) > 100 and "状态：已决定" in txt(F.kids[last][4])
code, msg = run("--check")
assert code == 0 and "已有 4 条记录" in msg, msg
print("7 长正文 / 默认状态 / check OK\n全部通过")
