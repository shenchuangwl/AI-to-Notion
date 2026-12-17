"""doc_to_notion 复核修正：--plain（取代 --layout plain）、--label auto 不分大小写和首尾空白、预览显示实际写入的模型标识
（内容开头自带的优先）、--top 后备方式读回核对（新块数是 100 的倍数时）、「含手动内容」只标记一次且出错不中断写入、
插到最前面被拒绝时的提示、--label 的值先打码。全部在临时目录里用假的 Notion 客户端，不访问网络。"""
import contextlib
import io
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

tmp = tempfile.mkdtemp()
SID = "0f0e0d0c-aaaa-bbbb-cccc-777788889999"
os.environ.update(CLAUDE_CONFIG_DIR=tmp, REQ_LOCAL_DIR=os.path.join(tmp, "req"), NOTION_TOKEN="x",
                  NOTION_PARENT_PAGE_ID="1234567890abcdef1234567890abcdef", CLAUDE_CODE_SESSION_ID=SID,
                  QA_LOCAL_DIR=os.path.join(tmp, "qa"), NOTION_SYNC_CENTRAL=tempfile.mkdtemp())
os.environ.pop("QA_NOTION_STATE", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "notion-project-sync" / "kit"))
import qa_to_notion as qa  # noqa: E402
import doc_to_notion as d  # noqa: E402

qa.ENV_FILE = Path(tmp) / ".env"  # 不碰真实 .env
qa.CONFIG_FILE = Path(tmp) / "config.env"
qa.STATE_FILE = Path(tmp) / "state.json"
d.time.sleep = lambda x: None
PAGE, PARENT = "a" * 32, "b" * 32
LAB = "#  Claude-Claude Opus 5.5 (Thinking)"
FABLE = "#  Claude-Claude Fable 5.2 (Thinking)"


def txt(b):
    return "".join(x.get("plain_text") or x.get("text", {}).get("content", "") for x in (b.get(b["type"]) or {}).get("rich_text", []))


def labels(blocks):
    return [txt(b) for b in blocks if qa._is_label(b)]


def paras(n):
    return "\n\n".join(f"p{i}" for i in range(n))


def run(*argv, stdin=""):
    """运行一次 doc_to_notion，返回（退出码，屏幕输出）。"""
    sys.argv = ["doc_to_notion.py", *argv]
    sys.stdin = io.StringIO(stdin)
    out, code = io.StringIO(), 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            d.main()
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
            out.write(e.code if isinstance(e.code, str) else "")
    return code, out.getvalue()


class Reject(Exception):  # 和 notion-client 的 APIResponseError 一样带 code / status
    code, status = "validation_error", 400


class FakeAPI:
    """按真实接口的语义（同 test_layout 第 7 节）：带 after / position 插入时返回新块 + 其后所有块；
    reject=True 时拒绝 position=start（400 validation_error）。calls 记下每次写入用的方式。"""

    def __init__(s, kids=(), reject=False):
        s.pages = s; s.blocks = s; s.children = s; s.n = 0; s.reject = reject; s.calls = []
        s.k = {PAGE: list(kids), PARENT: []}

    def retrieve(s, page_id):
        return {"properties": {"t": {"type": "title", "title": [{"plain_text": "某页"}]}}}

    def list(s, block_id, page_size=100, start_cursor=None, **k):
        i = int(start_cursor or 0)
        L = s.k[block_id]
        return {"results": L[i:i + page_size], "has_more": i + page_size < len(L), "next_cursor": str(i + page_size)}

    def append(s, block_id, children, after=None, position=None):
        s.calls.append("start" if position else ("after" if after else "end"))
        if position and s.reject:
            raise Reject("body failed validation: body.position should be not present, instead was `{\"type\":\"start\"}`.")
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


def use(api):
    d.qa.notion = lambda: api
    return api


OLD = [dict(qa.text_block("paragraph", "旧一")[0], id="o1"), dict(qa.text_block("paragraph", "旧二")[0], id="o2")]

# 1) --plain 取代 --layout plain（没发布过，不留别名）
code, out = run("--file", "-", "--page", PAGE, "--plain", "--dry-run", stdin="## t\nx\n")
assert code == 0 and "- 版式：原样转换\n" in out and "内容：2 个块" in out and "模型标识" not in out, out
code, out = run("--file", "-", "--page", PAGE, "--layout", "plain", "--dry-run", stdin="## t\nx\n")
assert code == 2 and "--layout" in out, out
FA = use(FakeAPI(OLD))
code, out = run("--file", "-", "--page", PAGE, "--plain", "--label", "Claude Opus 5.5", stdin="## t\nx\n")
assert code == 0 and [txt(b) for b in FA.k[PAGE]] == ["旧一", "旧二", "t", "x"], [txt(b) for b in FA.k[PAGE]]

# 2) --label auto 不分大小写、忽略首尾空白，都从当前会话读模型（以前只有小写 auto 读会话，别的写法悄悄变成「不加」）
proj = Path(tmp) / "projects" / "-x"
proj.mkdir(parents=True)
(proj / f"{SID}.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in [
    {"type": "user", "message": {"content": "问"}},
    {"type": "assistant", "message": {"model": "claude-opus-5-5", "content": [{"type": "thinking", "thinking": "…"}, {"type": "text", "text": "答"}]}},
]) + "\n", encoding="utf-8")
assert qa.session_label() == LAB, qa.session_label()
for spelling in ("auto", "AUTO", " Auto ", "aUtO\t"):
    code, out = run("--file", "-", "--page", PAGE, "--label", spelling, "--dry-run", stdin="## t\nx\n")
    assert code == 0 and "；模型标识：Claude-Claude Opus 5.5 (Thinking)\n" in out, (spelling, out)
FA = use(FakeAPI(OLD))
code, out = run("--file", "-", "--page", PAGE, "--label", " AUTO ", stdin="## t\nx\n")
assert code == 0 and labels(FA.k[PAGE]) == [LAB], labels(FA.k[PAGE])
code, out = run("--file", "-", "--page", PAGE, "--label", "autox", "--dry-run", stdin="x")
assert code == 1 and "认不出" in out, out

# 3) 预览里的模型标识 = 实际写入的标识：内容开头自带的标识优先于 --label / 会话模型（--label none 也去不掉），并注明来源
NOTE = "（取自内容开头自带的标识）"
cases = [  # (参数, 内容, 写入的标识, 是否取自内容)
    (("--page", PAGE, "--label", "none"), f"## ***{FABLE}***\n\n正文\n", FABLE, True),
    (("--page", PAGE, "--label", "Claude Opus 5.5"), f"## 条目\n## ***{FABLE}***\n内容\n", FABLE, True),  # 第一行标题当单元标题
    (("--parent", PARENT, "--title", "T", "--label", "none"), f"## ***{FABLE}***\n\n页首\n\n## 一\n甲\n\n## 二\n乙\n", FABLE, True),
    (("--parent", PARENT, "--title", "T", "--label", "none"), f"## ***{FABLE}***\n\n只有一段\n", FABLE, True),  # 没有分节
    # 新建页面：第一个正文标题之后的标识算正文，不是开头区域，用 --label 的
    (("--parent", PARENT, "--title", "T", "--label", "Claude Opus 5.5 (Thinking)"), f"## 一\n## ***{FABLE}***\n甲\n\n## 二\n乙\n", LAB, False),
    (("--page", PAGE, "--label", "Claude Opus 5.5 (Thinking)"), "## 条目\n内容\n", LAB, False),
    (("--parent", PARENT, "--title", "T", "--label", "Claude Opus 5.5 (Thinking)"), "页首\n\n## 一\n甲\n", LAB, False),
    (("--page", PAGE, "--label", "none"), "## 条目\n内容\n", "", False),
]
for args, content, want, own in cases:
    code, out = run("--file", "-", *args, "--dry-run", stdin=content)
    line = next(ln for ln in out.splitlines() if ln.startswith("- 版式："))
    shown = (want.lstrip("# ") + (NOTE if own else "")) if want else "无（读不到会话模型或指定不加）"
    assert code == 0 and line.endswith("；模型标识：" + shown), (args, content, line)
    FA = use(FakeAPI(OLD))
    code, out = run("--file", "-", *args, stdin=content)
    got = labels(FA.k["C" if "--parent" in args else PAGE])
    assert code == 0 and got[:1] == ([want] if want else []), (args, content, got, out)
code, out = run("--file", "-", "--page", PAGE, "--plain", "--label", "none", "--dry-run", stdin=f"## ***{FABLE}***\n\n正文\n")
assert "- 版式：原样转换\n" in out and "模型标识" not in out and NOTE not in out, out
for content in ("\n", f"## ***{FABLE}***\n"):  # 新建页面没有正文：不写标识
    code, out = run("--file", "-", "--parent", PARENT, "--title", "T", "--label", "Claude Opus 5.5", "--dry-run", stdin=content)
    assert code == 0 and "；模型标识：无（没有正文）\n" in out and "内容：0 个块" in out, out

# 4) --top：position=start 被拒绝时插在第一个块之后，新块从第 2 块开始；新块数是 100 的倍数时读回核对也要多读一块
for n in (99, 100, 101, 200):
    FA = use(FakeAPI(OLD, reject=True))
    code, out = run("--file", "-", "--page", PAGE, "--top", "--plain", stdin=paras(n))
    assert code == 0 and "完成" in out and "顺序和预期不一致" not in out, (n, out)
    assert [txt(b) for b in FA.k[PAGE]] == ["旧一"] + [f"p{i}" for i in range(n)] + ["旧二"], n
    assert FA.calls == ["start"] + ["after"] * len(range(0, n, 100)), (n, FA.calls)
for n in (100, 200):  # position=start 被接受
    FA = use(FakeAPI(OLD))
    code, out = run("--file", "-", "--page", PAGE, "--top", "--plain", stdin=paras(n))
    assert code == 0 and "完成" in out and "请求被拒绝" not in out, (n, out)
    assert [txt(b) for b in FA.k[PAGE]] == [f"p{i}" for i in range(n)] + ["旧一", "旧二"], n
FA = use(FakeAPI([], reject=True))  # 空页面：后备方式直接追加
code, out = run("--file", "-", "--page", PAGE, "--top", "--plain", stdin=paras(100))
assert code == 0 and "完成" in out and [txt(b) for b in FA.k[PAGE]] == [f"p{i}" for i in range(100)], out
ids = [f"n{i}" for i in range(1, 101)]
FA = FakeAPI([OLD[0]] + [{"id": x} for x in ids] + [OLD[1]])
assert d.top_in_order(FA, PAGE, ids) and not d.top_in_order(FA, PAGE, ids[::-1])  # 核对仍然认得出顺序不对
assert not d.top_in_order(FakeAPI(OLD + [{"id": x} for x in ids]), PAGE, ids)     # 新块跑到页尾
assert d.top_in_order(FakeAPI([{"id": x} for x in ids]), PAGE, ids)                # 页面只有新块

# 5) 「含手动内容」只在第一批写入后标记一次（不是问答归档建的页面也不再每批都拿全局锁）；
#    标记出错（锁、状态文件）不在写到一半时中断：提示一行，接着把剩下的批写完
real_lock = qa.file_lock
entered = []


@contextmanager
def counting_lock():
    entered.append(1)
    with real_lock():
        yield


@contextmanager
def broken_lock():
    raise PermissionError("lock denied")
    yield


d.qa.file_lock = counting_lock
FA = use(FakeAPI(OLD))
code, out = run("--file", "-", "--page", PAGE, "--plain", stdin=paras(250))
assert code == 0 and len(FA.calls) == 3 and len(entered) == 1, (FA.calls, entered, out)
assert "含手动内容" not in out and [txt(b) for b in FA.k[PAGE]][2:] == [f"p{i}" for i in range(250)], out
ARCH = "c" * 32  # 问答归档建的页面：同样只拿一次锁，标记成功并提示一次
qa.save_state({"version": 2, "pages": {"cccccccc-cccc-cccc-cccc-cccccccccccc": {"num": 3}}, "sessions": {}, "key_page": {}})
FA = use(FakeAPI())
FA.k[ARCH] = list(OLD)
entered.clear()
code, out = run("--file", "-", "--page", ARCH, "--plain", stdin=paras(250))
assert code == 0 and len(FA.calls) == 3 and len(entered) == 1 and out.count("已标记「含手动内容」") == 1, (entered, out)
assert qa.load_state()["pages"]["cccccccc-cccc-cccc-cccc-cccccccccccc"]["manual"] is True
d.qa.file_lock = broken_lock
FA = use(FakeAPI(OLD))
code, out = run("--file", "-", "--page", PAGE, "--plain", stdin=paras(250))
assert code == 0 and "完成" in out and len(FA.calls) == 3 and [txt(b) for b in FA.k[PAGE]][2:] == [f"p{i}" for i in range(250)], out
assert out.count("- 提示：没能标记「含手动内容」（PermissionError: lock denied），继续写入；如果这是问答归档建的页面，重建命令可能会重建它\n") == 1, out
d.qa.file_lock = real_lock
qa.STATE_FILE = Path(tmp) / "state-dir"  # 状态文件读不了
qa.STATE_FILE.mkdir()
FA = use(FakeAPI(OLD))
code, out = run("--file", "-", "--page", PAGE, "--top", "--plain", stdin=paras(150))
assert code == 0 and "完成" in out and out.count("没能标记「含手动内容」") == 1, out
assert [txt(b) for b in FA.k[PAGE]] == [f"p{i}" for i in range(150)] + ["旧一", "旧二"]
qa.STATE_FILE = Path(tmp) / "state.json"

# 6) 插到最前面的请求被拒绝（400 validation_error，也可能是内容本身的问题）：提示中性，带上简短的错误内容
FA = use(FakeAPI(OLD, reject=True))
code, out = run("--file", "-", "--page", PAGE, "--top", "--plain", stdin="x\n")
assert code == 0 and "提示：插到最前面的请求被拒绝（Reject: body failed validation: body.position should be not present" in out, out
assert "改为插在第一个块之后重试\n" in out and "接口不接受" not in out, out


class Always(FakeAPI):  # 内容本身有问题：重试也被拒绝，照常报错退出
    def append(s, block_id, children, after=None, position=None):
        s.calls.append("start" if position else "after")
        raise Reject("内容有误\n" + "很长的说明 " * 200)


FA = use(Always(OLD))
code, out = run("--file", "-", "--page", PAGE, "--top", "--plain", stdin="x\n")
hint = next(ln for ln in out.splitlines() if ln.startswith("提示：插到最前面的请求被拒绝"))
assert len(hint) < 160 and "（Reject: 内容有误 很长的说明" in hint and hint.endswith("改为插在第一个块之后重试"), hint
assert code == 1 and "第 1/1 批写入失败" in out and FA.calls == ["start", "after"] and len(FA.k[PAGE]) == 2, out
# 7) 预览取标识的步骤必须和版式实际写入的一致：长度 1～4 的块序列（空行、分隔线、正文、大节 / 小节标题、
#    两种模型标识、Notion 分割线）× 新建 / 追加 × 有无 --label，逐一核对 written_label 和版式交给 _label_part 的标识。
#    （多个标识、没有分节的新建页面：版式只取第一个标识，预览以前误取第二个）
import itertools  # noqa: E402

KINDS = {"E": lambda: [qa.empty()], "S": qa.sep_block, "P": lambda: qa.text_block("paragraph", "正文"),
         "H": lambda: qa.text_block("heading_2", "一节"), "h": lambda: qa.text_block("heading_3", "小节"),
         "A": lambda: qa.label_block(FABLE), "B": lambda: qa.label_block(LAB),
         "D": lambda: [{"object": "block", "type": "divider", "divider": {}}]}
seen = []
orig_part = qa._label_part
qa._label_part = lambda lab: (seen.append(lab), orig_part(lab))[1]
checked = 0
try:
    for n in range(1, 5):
        for combo in itertools.product(KINDS, repeat=n):
            blocks = [b for k in combo for b in KINDS[k]()]
            for new_page in (True, False):
                for passed in ("", "#  Claude-Claude Haiku 5.5"):
                    seen.clear()
                    out = (qa.doc_blocks if new_page else qa.appended_unit)(blocks, passed)
                    assert len(seen) <= 1, (combo, seen)
                    if not seen:  # 版式什么也不写（只有空行、分隔线）：预览另有提示，这里不比
                        assert out == [], (combo, new_page)
                        continue
                    got, _ = d.written_label(blocks, passed, new_page)
                    assert got == seen[0], (combo, new_page, passed, got, seen[0])
                    checked += 1
finally:
    qa._label_part = orig_part
assert checked > 10000, checked
# 两轮导出（没有分节标题）新建页面：预览和写入都用第一个标识
two = (qa.text_block("paragraph", "问一") + qa.label_block(FABLE) + qa.text_block("paragraph", "答一") + qa.sep_block()
       + qa.text_block("paragraph", "问二") + qa.label_block(LAB) + qa.text_block("paragraph", "答二"))
assert d.written_label(two, "", True) == (FABLE, True) and labels(qa.doc_blocks(two, ""))[0] == FABLE

# 8) --label 的值与正文、标题一样先打码（假的 64 位字母数字密钥，命中 SECRET_PATTERNS 的 64 位规则）：
#    预览、写入的标识、认不出时的报错都只有打码后的写法，不出现原值
KEY = "A1b2C3d4" * 8
assert qa.redact(f"Claude Opus 5.5 {KEY}") == "Claude Opus 5.5 ***"
for args in (("--page", PAGE), ("--parent", PARENT, "--title", "T")):
    code, out = run("--file", "-", *args, "--label", f"Claude Opus 5.5 {KEY}", "--dry-run", stdin="## 条目\n内容\n")
    assert code == 0 and "；模型标识：Claude-Claude Opus 5.5 ***\n" in out and KEY not in out, (args, out)
    FA = use(FakeAPI(OLD))
    code, out = run("--file", "-", *args, "--label", f"Claude Opus 5.5 {KEY}", stdin="## 条目\n内容\n")
    page = FA.k["C" if "--parent" in args else PAGE]
    assert code == 0 and labels(page) == ["#  Claude-Claude Opus 5.5 ***"], (args, labels(page), out)
    assert KEY not in out and KEY not in json.dumps(page, ensure_ascii=False), (args, out)
for bad in (f"xx {KEY}", KEY):  # 打码后仍认不出：报错里只有打码后的写法
    code, out = run("--file", "-", "--page", PAGE, "--label", bad, "--dry-run", stdin="x")
    assert code == 1 and f"--label「{qa.redact(bad)}」认不出" in out and KEY not in out, (bad, out)

print("test_fixes_doc OK")
