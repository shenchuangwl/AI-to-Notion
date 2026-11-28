import hashlib, json, os, sys, tempfile
tmp = tempfile.mkdtemp()
os.environ["CLAUDE_CONFIG_DIR"] = tmp
os.environ["NOTION_DATABASE_ID"] = "db"
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "skills" / "notion-project-sync" / "kit"))
import qa_to_notion as qa
assert str(qa.STATE_FILE).startswith(tmp)

u16 = lambda s: len(s.encode("utf-16-le")) // 2
# 1) UTF-16 切分
s = ("😀a" * 1500) + "中" * 900
ch = qa.u16_chunks(s)
assert "".join(ch) == s and all(u16(c) <= 2000 for c in ch), [u16(c) for c in ch]
assert qa.u16_chunks("") == [""]
# 2) rich / code_block / page_props 都不超限
for seg in qa.rich("🤖" * 2500 + "**粗体" + "😀" * 1200 + "**"):
    assert u16(seg["text"]["content"]) <= 2000
for b in qa.code_block("🙋" * 3000, "py"):
    assert all(u16(r["text"]["content"]) <= 2000 for r in b["code"]["rich_text"])
print("1-2 UTF-16 切分 OK")

# 4) 粘贴标签清理不改变去重键
line = lambda **e: json.dumps(e, ensure_ascii=False)
p = os.path.join(tmp, "t.jsonl")
raw = '<pasted_content id="ab12">\n粘贴的话\n</pasted_content id="ab12">\n我的问题'
with open(p, "w") as fh:
    fh.write(line(type="user", cwd="/x", sessionId="s2", timestamp="T1", message={"role": "user", "content": raw}) + "\n")
    fh.write(line(type="assistant", message={"id": "m1", "model": "x", "content": [{"type": "text", "text": "回答"}]}) + "\n")
t = qa.parse_transcript(qa.Path(p))["turns"][0]
assert t["key"] == hashlib.sha1(f"T1|{raw[:300]}".encode()).hexdigest()[:16]
assert "pasted_content" not in t["q"] and t["q"].startswith("【粘贴内容】"), t["q"]
print("4 粘贴标签清理 OK，去重键不变：", t["q"].replace("\n", " / "))
