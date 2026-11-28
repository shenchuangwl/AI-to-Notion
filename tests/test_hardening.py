"""复核发现的问题：code_sync 不传密钥并打码、tags.json 编码、模块别名、记录目录页随目标页面迁移、
重建预览、待上传计数、--check 错误说明、.env 写法、config.env 升级补项、doc_to_notion 参数、build_zip 检查。"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "skills" / "notion-project-sync" / "kit"
tmp = Path(tempfile.mkdtemp())
os.environ.update(CLAUDE_CONFIG_DIR=str(tmp / "home"), NOTION_TOKEN="x", NOTION_PARENT_PAGE_ID="a" * 32)
for k in ("REQ_MODULES", "REQ_MODULE_ALIASES", "QA_TAGS_FILE", "NOTION_REQ_DIR_ID", "NOTION_REQ_PAGE_ID"):
    os.environ.pop(k, None)
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(ROOT / "tools"))
import qa_to_notion as qa  # noqa: E402
import record_to_notion as r  # noqa: E402
import code_sync as cs  # noqa: E402
import doc_to_notion as d  # noqa: E402
import build_zip  # noqa: E402

qa.ENV_FILE = tmp / ".env"
qa.CONFIG_FILE = tmp / "config.env"
qa.STATE_FILE = tmp / "state.json"
for m in (qa, r, cs, d):
    if hasattr(m, "time"):
        m.time.sleep = lambda x: None


def capture(fn, *a):
    out = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            fn(*a)
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
            out.write(str(e.code or ""))
    return code, out.getvalue()


# 1) code_sync：不收集密钥 / 本机文件 / 点目录 / 本地副本；显式指定 .env 也跳过
proj = tmp / "proj"
for rel, text in {"src/app.py": "API_KEY = 'abcdefghijklmnop1234'\nprint('🙂' * 1500)\n",
                  "tools/qa_export/.env": "NOTION_TOKEN=ntn_secret", "tools/qa_export/config.env": "X=1",
                  "tools/qa_export/env.example": "NOTION_TOKEN=", "prod.env": "A=1", ".env.local": "A=1",
                  ".github/ci.yml": "x", "docs/qa-logs/a.md": "q", "docs/guide.md": "ok", "tags.json": "{}",
                  "node_modules/x.js": "x"}.items():
    f = proj / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")
got = sorted(str(p.relative_to(proj)) for p in cs.collect([str(proj)], set(), cs.DEFAULT_EXCLUDE))
assert got == ["docs/guide.md", "src/app.py", "tools/qa_export/env.example"], got
code, out = capture(cs.collect, [str(proj / "tools/qa_export/.env")], set(), cs.DEFAULT_EXCLUDE)
assert "跳过（密钥或本机配置文件）" in out
assert cs.collect([str(proj / "tools/qa_export/.env")], set(), cs.DEFAULT_EXCLUDE) == []


class FakeCS:
    def __init__(s): s.pages = s; s.blocks = s; s.children = s; s.created = []; s.appended = []
    def create(s, parent, properties, children): s.created.append((parent, children)); return {"id": "p1", "url": "u"}
    def append(s, block_id, children): s.appended.append(children)
    def update(s, **k): pass


F = FakeCS()
qa.notion = lambda: F
os.environ["NOTION_PARENT_PAGE_ID"] = "https://www.notion.so/ws/QA-" + "b" * 32 + "?pvs=4"  # 文档允许填链接
cwd = os.getcwd()
os.chdir(proj)
sys.argv = ["code_sync.py", "src/app.py"]
code, out = capture(cs.main)
os.chdir(cwd)
assert code == 0, out
parent, children = F.created[0]
assert parent == {"type": "page_id", "page_id": "b" * 32}, parent
sent = "".join(x["text"]["content"] for blk in children + [b for g in F.appended for b in g] for x in blk["code"]["rich_text"])
assert "abcdefghijklmnop1234" not in sent and "API_KEY = '***'" in sent, sent[:80]
for blk in children:
    for x in blk["code"]["rich_text"]:
        assert len(x["text"]["content"].encode("utf-16-le")) // 2 <= 2000  # emoji 按 2 计
os.environ["NOTION_PARENT_PAGE_ID"] = "a" * 32
print("1 code_sync OK")

# 2) tags.json：带 BOM 的 UTF-8 能用；GBK 不会让归档中断；空关键词忽略
tf = tmp / "tags.json"
os.environ["QA_TAGS_FILE"] = str(tf)
tf.write_bytes("﻿".encode("utf-8") + json.dumps({"支付": ["退款", ""]}, ensure_ascii=False).encode("utf-8"))
assert qa.tags_for([{"q": "退款失败", "a": ""}]) == ["支付"]
assert qa.tags_for([{"q": "无关", "a": ""}]) == []  # 空关键词不再匹配一切
tf.write_bytes(json.dumps({"支付": ["退款"]}, ensure_ascii=False).encode("gbk"))
code, out = capture(qa.tags_for, [{"q": "退款", "a": "error"}])
assert code == 0 and "需为 UTF-8" in out
assert qa.tags_for([{"q": "error", "a": ""}]) == ["Bug修复"]
os.environ.pop("QA_TAGS_FILE")
print("2 tags.json OK")

# 3) 模块别名：顿号分隔；格式不对 / 目标模块不存在时提示
os.environ.update(REQ_MODULES="前端、后端、支付", REQ_MODULE_ALIASES="web=前端、pay=支付；坏的；x=不存在")
code, out = capture(r.configure)
assert r.CUSTOM_ALIAS == {"web": "前端", "pay": "支付"}, r.CUSTOM_ALIAS
assert "不是「别名=模块」格式" in out and "不在 REQ_MODULES 里" in out
assert r.parse_record("---\n类型: 需求\n标题: t\n模块: pay、web\n---\nx")["modules"] == ["支付", "前端"]
print("3 模块别名 OK")


# 4) 记录目录页：手动移动 / 改名都照常使用；配置的目标页面改了，才到新目标页面下找（允许带编号）或新建
class FakeR:
    def __init__(s): s.pages = s; s.blocks = s; s.children = s; s.parents = {"olddir": "m" * 32}; s.kids = {}; s.n = 0
    def retrieve(s, page_id): return {"id": page_id, "parent": {"type": "page_id", "page_id": s.parents.get(page_id, "z")}}
    def list(s, block_id, **k): return {"results": s.kids.get(block_id, []), "has_more": False}
    def create(s, parent, properties, children=()):
        s.n += 1
        pid = f"dir{s.n}"
        s.parents[pid] = parent["page_id"]
        s.kids.setdefault(parent["page_id"], []).append({"type": "child_page", "id": pid, "child_page": {"title": properties["title"][0]["text"]["content"]}})
        return {"id": pid, "url": f"u/{pid}"}


r.configure()
FR = FakeR()
qa.ENV_FILE.write_text("NOTION_REQ_DIR_ID=olddir\n", encoding="utf-8")
os.environ["NOTION_REQ_DIR_ID"] = "olddir"
os.environ.pop("NOTION_REQ_DIR_FOR", None)
os.environ["NOTION_PARENT_PAGE_ID"] = "c" * 32
# 4a 旧版本装的（没记目标页面）、目录页被用户移到别处：照常使用，并记下目标页面
assert r.ensure_dir(FR) == "olddir" and FR.n == 0 and os.environ["NOTION_REQ_DIR_FOR"] == "c" * 32
assert "NOTION_REQ_DIR_FOR=" + "c" * 32 in qa.ENV_FILE.read_text(encoding="utf-8")
# 4b 目标页面没改、目录页又被移动：照常使用
FR.parents["olddir"] = "n" * 32
assert r.ensure_dir(FR) == "olddir" and FR.n == 0
# 4c 目标页面改了，新目标页面下已有手动加了编号的同名目录页：直接用它
os.environ["NOTION_PARENT_PAGE_ID"] = "d" * 32
FR.kids["d" * 32] = [{"type": "child_page", "id": "numbered", "child_page": {"title": "0. " + r.DIR_TITLE}}]
FR.parents["numbered"] = "d" * 32
code, out = capture(r.ensure_dir, FR)
assert os.environ["NOTION_REQ_DIR_ID"] == "numbered" and FR.n == 0 and "目标页面已更改" in out, out
assert os.environ["NOTION_REQ_DIR_FOR"] == "d" * 32
# 4d 目标页面再改，新目标页面下没有目录页：新建
os.environ["NOTION_PARENT_PAGE_ID"] = "e" * 32
code, out = capture(r.ensure_dir, FR)
assert FR.n == 1 and os.environ["NOTION_REQ_DIR_ID"] == "dir1" and FR.parents["dir1"] == "e" * 32
# 4e 目录页已经在（新的）目标页面下：直接用
os.environ["NOTION_PARENT_PAGE_ID"] = "9" * 32
FR.parents["dir1"] = "9" * 32
assert r.ensure_dir(FR) == "dir1" and FR.n == 1 and os.environ["NOTION_REQ_DIR_FOR"] == "9" * 32
os.environ["NOTION_PARENT_PAGE_ID"] = "a" * 32
for k in ("NOTION_REQ_DIR_ID", "NOTION_REQ_DIR_FOR"):
    os.environ.pop(k, None)
print("4 记录目录页 OK")


# 4f 重建：被用户移到别处的页面在原处重建
class FakeU:
    def __init__(s): s.pages = s; s.blocks = s; s.children = s; s.made = []
    def retrieve(s, page_id): return {"properties": {"t": {"type": "title", "title": [{"plain_text": "6. 用户改过"}]}}, "parent": {"type": "page_id", "page_id": "f" * 32}}
    def update(s, **k): pass
    def list(s, block_id, **k): return {"results": [], "has_more": False}
    def create(s, parent, properties, children=()): s.made.append(parent["page_id"]); return {"id": "new", "url": "u"}
    def append(s, block_id, children): pass


FU = FakeU()
st = {"version": 2, "sessions": {"s1": "old"}, "key_page": {"k1": "old"},
      "pages": {"old": {"num": 16, "title": "16. 旧", "turns": 1, "parent": "a" * 32, "project": "/p"}}}
code, out = capture(qa.rebuild_stale, FU, [{"session_id": "s1", "turns": [{"key": "k1"}]}], st, {"s1"}, True, "/p")
assert st["reserved"]["k1"]["under"] == "f" * 32 and st["reserved"]["k1"]["num"] == 6, st["reserved"]
qa.page_alive = lambda c, p: True
qa.upload(FU, {"session_id": "s1", "turns": [{"key": "k1", "q": "问", "a": "答", "ts": "2026-11-29T01:00:00Z", "model": "m", "thinking": False, "files": []}]}, st, "", "/p")
assert FU.made == ["f" * 32] and st["pages"]["new"]["parent"] == "f" * 32 and st["pages"]["new"]["num"] == 6, (FU.made, st["pages"])
print("4f 原处重建 OK")


# 5) 重建预览：只看状态文件，列出要重建和要跳过的页面
st = {"version": 2, "sessions": {"s1": "p1", "s2": "p2", "s3": "p3"}, "key_page": {"k1": "p1", "k2": "p2", "k3": "p3"},
      "pages": {"p1": {"num": 1, "title": "1. 可重建", "parent": "a" * 32, "project": "/p"},
                "p2": {"num": 2, "title": "2. 手动内容", "parent": "a" * 32, "project": "/p", "manual": True},
                "p3": {"num": 3, "title": "3. 会话已清理", "parent": "a" * 32, "project": "/p"}}}
todo, manual, missing = qa.rebuild_plan([{"session_id": "s1", "turns": [{"key": "k1"}]}], st, {"s1"}, True, "/p", "a" * 32)
assert (todo, manual, missing) == (["p1"], ["p2"], ["p3"]), (todo, manual, missing)
code, out = capture(qa.print_plan, st, todo, manual, missing)
assert "2. 手动内容" in out and "3. 会话已清理" in out
print("5 重建预览 OK")

# 6) --dry-run：只把还没上传的轮次算作「待上传」；--retitle --dry-run 给出说明
L = lambda **e: json.dumps(e, ensure_ascii=False)
tr = tmp / "11111111-2222-3333-4444-555555555555.jsonl"
tr.write_text("\n".join([
    L(type="user", cwd=str(proj), sessionId="S", timestamp="2026-11-29T01:00:00Z", message={"role": "user", "content": "第一问"}),
    L(type="assistant", message={"id": "m1", "model": "claude-opus-5-5", "content": [{"type": "text", "text": "答一"}]}),
    L(type="user", cwd=str(proj), sessionId="S", timestamp="2026-11-29T01:05:00Z", message={"role": "user", "content": "第二问"}),
    L(type="assistant", message={"id": "m2", "model": "claude-opus-5-5", "content": [{"type": "text", "text": "答二"}]}),
]) + "\n", encoding="utf-8")
first = qa.parse_transcript(tr)["turns"][0]["key"]
qa.save_state({"version": 2, "pages": {}, "sessions": {}, "key_page": {first: "p"}})
os.environ["QA_LOCAL_DIR"] = str(tmp / "qa-logs")
sys.argv = ["qa_to_notion.py", "--transcript", str(tr), "--dry-run"]
code, out = capture(qa.main)
assert "2 轮（待上传 1）" in out and "其中待上传 1 轮" in out, out
sys.argv = ["qa_to_notion.py", "--transcript", str(tr), "--retitle", "--dry-run"]
code, out = capture(qa.main)
assert code != 0 and "不支持 --dry-run" in out
print("6 待上传计数 / 预览说明 OK")


# 7) --check 的常见错误给出一句话说明
class APIResponseError(Exception):
    def __init__(s, code): super().__init__(code); s.code = code


msg = qa.explain_api_error(APIResponseError("unauthorized"), "检查")
assert "密钥无效" in msg and "unauthorized" in msg
assert "Connections" in qa.explain_api_error(APIResponseError("object_not_found"), "检查")
print("7 错误说明 OK")

# 8) .env 写法「KEY = value」也能识别并改写；config.env 升级时补上新配置项
qa.ENV_FILE.write_text("NOTION_TOKEN = old\nOTHER=1\n", encoding="utf-8")
qa.set_env_value("NOTION_TOKEN", "new")
assert qa.ENV_FILE.read_text(encoding="utf-8") == "NOTION_TOKEN=new\nOTHER=1\n"
sys.path.insert(0, str(ROOT / "skills" / "notion-project-sync" / "scripts"))
import setup_project as sp  # noqa: E402
ef = tmp / "e.env"
ef.write_text("NOTION_PARENT_PAGE_ID = abc\n", encoding="utf-8")
assert sp.env_value(ef, "NOTION_PARENT_PAGE_ID") == "abc"
sp.set_env(ef, "NOTION_PARENT_PAGE_ID", "def")
assert ef.read_text(encoding="utf-8") == "NOTION_PARENT_PAGE_ID=def\n"
import install  # noqa: E402
conf = tmp / "old-config.env"
conf.write_text("REQ_DIR_TITLE=旧\nREQ_MODULES=前端\n", encoding="utf-8")
code, out = capture(install.add_missing_keys, conf)
text = conf.read_text(encoding="utf-8")
assert "REQ_MODULE_ALIASES=" in text and "REQ_DIR_TITLE=旧" in text and text.count("REQ_MODULES=") == 1, text
print("8 .env 写法 / config.env 补项 OK")

# 9) doc_to_notion：--page 不能配 --title；文件不存在给出提示；新页面标题打码
for argv, want in ((["--file", "x.md", "--page", "a" * 32, "--title", "T"], "--title 只能和 --parent"),
                   (["--file", str(tmp / "nope.md"), "--parent", "a" * 32, "--dry-run"], "文件不存在")):
    sys.argv = ["doc_to_notion.py", *argv]
    code, out = capture(d.main)
    assert code != 0 and want in out, out
doc = tmp / "doc.md"
doc.write_text("# 部署 token=abcdefghijk123456 记录\n正文\n", encoding="utf-8")
sys.argv = ["doc_to_notion.py", "--file", str(doc), "--parent", "a" * 32, "--dry-run"]
code, out = capture(d.main)
assert "abcdefghijk123456" not in out and "token=***" in out, out
print("9 doc_to_notion 参数 OK")

# 10) build_zip：拒绝多行写法的 description；能发现邮箱、Notion 页面链接、本机路径、*.env
bad = tmp / "skill" / "notion-project-sync"
shutil.copytree(ROOT / "skills" / "notion-project-sync", bad, ignore=shutil.ignore_patterns("__pycache__"))
md = bad / "SKILL.md"
text = md.read_text(encoding="utf-8")
md.write_text(text.replace("description: Use when", "description: >\n  Use when", 1), encoding="utf-8")
(bad / "kit" / "notes.txt").write_text("联系 someone@example.net；页面 https://www.notion.so/x-" + "e" * 32 + "；路径 /mnt/proj/x\n", encoding="utf-8")
(bad / "kit" / "prod.env").write_text("A=1", encoding="utf-8")
build_zip.SKILL_DIR = bad
errs = "\n".join(build_zip.check())
for want in ("多行写法", "邮箱", "Notion 页面链接", "本机绝对路径", "prod.env"):
    assert want in errs, (want, errs)
print("10 build_zip 检查 OK")

shutil.rmtree(tmp, ignore_errors=True)
print("全部通过")
