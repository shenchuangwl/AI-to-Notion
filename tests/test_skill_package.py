"""Skill 打包与安装：规范检查、zip 结构、setup_project.py 预览与缺文件保护、install.py 离线安装。"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "notion-project-sync"
sys.path.insert(0, str(ROOT / "tools"))
import build_zip  # noqa: E402

tmp = Path(tempfile.mkdtemp())

# 1) 仓库里的 Skill 通过规范检查，打出来的 zip 顶层是 Skill 目录、没有点文件
assert build_zip.check() == [], build_zip.check()
build_zip.DIST = tmp / "dist"
out = build_zip.build()
names = zipfile.ZipFile(out).namelist()
assert not [n for n in names if "__pycache__" in n or n.endswith(".pyc")], names
assert all(n.startswith("notion-project-sync/") for n in names), names
assert "notion-project-sync/SKILL.md" in names and "notion-project-sync/kit/env.example" in names
assert not [n for n in names if any(p.startswith(".") for p in n.split("/"))]
print(f"1 zip OK（{len(names)} 个文件）")

# 2) 检查能发现问题：点文件、frontmatter 多余字段、名字不一致、缺文件
bad = tmp / "bad" / "notion-project-sync"
shutil.copytree(SKILL, bad, ignore=shutil.ignore_patterns("__pycache__"))
(bad / "kit" / ".hidden").write_text("x")
(bad / "kit" / "save-qa.md").unlink()
skill_md = bad / "SKILL.md"
skill_md.write_text(skill_md.read_text(encoding="utf-8").replace("license: Apache-2.0", "license: Apache-2.0\nversion: 1"), encoding="utf-8")
build_zip.SKILL_DIR = bad
errs = "\n".join(build_zip.check())
assert "以 . 开头" in errs and "version" in errs and "save-qa.md" in errs, errs
build_zip.SKILL_DIR = SKILL
print("2 规范检查能发现问题 OK")

# 3) setup_project.py：预览不改动；工具包缺文件时拒绝安装
proj = tmp / "proj"
proj.mkdir()
subprocess.run(["git", "init", "-q", str(proj)], check=True)
r = subprocess.run([sys.executable, str(SKILL / "scripts" / "setup_project.py"), str(proj), "--dry-run", "--layout", "project"],
                   capture_output=True, text=True)
assert r.returncode == 0 and "复制 / 更新 14 个文件" in r.stdout and "未改动" in r.stdout, r.stdout + r.stderr
assert not (proj / "tools").exists()
r = subprocess.run([sys.executable, str(bad / "scripts" / "setup_project.py"), str(proj)], capture_output=True, text=True)
assert r.returncode != 0 and "工具包不完整" in (r.stdout + r.stderr), r.stdout + r.stderr
r = subprocess.run([sys.executable, str(SKILL / "scripts" / "setup_project.py"), str(Path.home())], capture_output=True, text=True)
assert r.returncode != 0 and "不要装在" in (r.stdout + r.stderr)
print("3 setup_project.py 预览 / 保护 OK")

# 4) install.py 离线安装到临时项目（需要已安装 notion-client，否则跳过）
try:
    import notion_client  # noqa: F401
except ImportError:
    print("4 SKIP：没有安装 notion-client（pip install -r skills/notion-project-sync/kit/requirements.txt 后再跑）")
else:
    kit = proj / "tools" / "qa_export"
    shutil.copytree(SKILL / "kit", kit, ignore=shutil.ignore_patterns("__pycache__"))
    (proj / "CLAUDE.md").write_text("# 已有内容\n", encoding="utf-8")
    env = dict(os.environ, CLAUDE_CONFIG_DIR=str(tmp / "claude-home"))
    r = subprocess.run([sys.executable, str(kit / "install.py"), "--modules", "前端、后端、其他"], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    settings = json.loads((proj / ".claude" / "settings.local.json").read_text(encoding="utf-8"))
    cmd = settings["hooks"]["SessionEnd"][0]["hooks"][0]["command"]
    assert cmd.endswith("qa_to_notion.py --hook") and sys.executable in cmd
    deny = settings["permissions"]["deny"]
    assert {"Read(~/.claude/projects/**/*.jsonl)", "Read(**/tools/qa_export/.env)"} <= set(deny), deny
    sys.path.insert(0, str(kit))
    import install as inst  # noqa: E402  用 kit 自己的写法算预期（家目录下是 ~/…，家目录外是 //…）
    assert f"Read({inst.rule_path(tmp / 'claude-home' / 'projects')}/**/*.jsonl)" in deny, deny  # CLAUDE_CONFIG_DIR：真实位置也禁读
    for name in ("save-qa.md", "save-req.md"):
        text = (proj / ".claude" / "commands" / name).read_text(encoding="utf-8")
        assert "{{" not in text and str(kit) in text, name
    md = (proj / "CLAUDE.md").read_text(encoding="utf-8")
    assert md.startswith("# 已有内容") and "<!-- qa-notion-archive -->" in md and "<!-- notion-records -->" in md
    assert "{{" not in md and "@tools/qa_export/RECORD_PROMPT.md" in md
    conf = (kit / "config.env").read_text(encoding="utf-8")
    assert "REQ_MODULES=前端、后端、其他" in conf and "REQ_DIR_TITLE=proj · 需求与问题记录" in conf
    prompt = (kit / "RECORD_PROMPT.md").read_text(encoding="utf-8")
    assert "{{" not in prompt and "前端 / 后端 / 其他" in prompt and "record_to_notion.py --find" in prompt
    assert stat.S_IMODE((kit / ".env").stat().st_mode) == 0o600
    gi = (proj / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "/tools/qa_export/" in gi and "docs/qa-logs/" in gi and "/CLAUDE.md" in gi  # CLAUDE.md 未被 git 跟踪
    # 再装一次：不重复写入
    r = subprocess.run([sys.executable, str(kit / "install.py")], capture_output=True, text=True, env=env)
    assert r.returncode == 0
    assert (proj / "CLAUDE.md").read_text(encoding="utf-8").count("<!-- qa-notion-archive -->") == 1
    settings = json.loads((proj / ".claude" / "settings.local.json").read_text(encoding="utf-8"))
    assert len(settings["hooks"]["SessionEnd"]) == 1
    assert (proj / ".gitignore").read_text(encoding="utf-8").splitlines().count("docs/qa-logs/") == 1
    # 没填密钥时 --check 给出提示而不是崩溃
    r = subprocess.run([sys.executable, str(kit / "qa_to_notion.py"), "--check"], capture_output=True, text=True, env=env)
    assert r.returncode != 0 and "NOTION_TOKEN" in (r.stdout + r.stderr), r.stdout + r.stderr
    print("4 install.py 离线安装 / 重复安装 OK")

shutil.rmtree(tmp, ignore_errors=True)
print("全部通过")
