#!/usr/bin/env python3
"""
build_zip.py：检查 Skill 目录是否符合规范，并打包成可上传到 claude.ai 的 zip。

  python3 tools/build_zip.py            # 检查 + 打包到 dist/notion-project-sync.zip
  python3 tools/build_zip.py --check    # 只检查，不打包

检查项（任何一项不通过都会以非 0 退出）：
  - SKILL.md 有 YAML frontmatter，只含 claude.ai 允许的字段（name、description、license、compatibility、metadata、allowed-tools）
  - name 只含小写字母、数字、连字符，≤ 64 字符，并且和目录名一致
  - description 非空，≤ 200 字符（claude.ai 帮助中心的限制；Agent Skills 规范和 Claude Code 的上限是 1024）
  - compatibility（有的话）1～500 字符；SKILL.md 不超过 500 行（Agent Skills 规范 agentskills.io/specification）
  - 目录里没有以 . 开头的文件或目录（claude.ai 上传时会丢掉它们）
  - setup_project.py 的 KIT_FILES 全都存在
  - 没有密钥、本机绝对路径、本机配置文件之类不该发布的内容（__pycache__ 打包时自动跳过）
"""
from __future__ import annotations

import argparse
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = ROOT / "skills" / "notion-project-sync"
DIST = ROOT / "dist"
ALLOWED_KEYS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
FORBIDDEN = [
    (re.compile(r"\bntn_[A-Za-z0-9]{20,}"), "Notion 密钥"),
    (re.compile(r"\bsecret_[A-Za-z0-9]{20,}"), "Notion 旧版密钥"),
    (re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"), "Anthropic API Key"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}"), "GitHub Token"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "私钥"),
    (re.compile(r"/home/[a-z_][a-z0-9_-]*/|/Users/[A-Za-z0-9_-]+/|/root/|[A-Za-z]:\\Users\\"), "本机绝对路径"),
    (re.compile(r"/(?:data\d*|mnt|srv)/[A-Za-z0-9_.-]+/|/tmp/claude-\d+"), "本机绝对路径"),
    (re.compile(r"notion\.(?:so|site|com)/[^\s)\"']*[0-9a-f]{32}"), "Notion 页面链接"),
    (re.compile(r"[A-Za-z0-9._%+-]+@(?!users\.noreply\.github\.com|anthropic\.com|example\.(?:com|org))[A-Za-z0-9-]+\.[A-Za-z.]{2,}"), "邮箱地址"),
]


def is_cache(rel: Path) -> bool:
    return "__pycache__" in rel.parts or rel.suffix in (".pyc", ".pyo")


def frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---\n"):
        raise ValueError("SKILL.md 第一行必须是 ---（YAML frontmatter）")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise ValueError("SKILL.md 的 frontmatter 没有结束的 ---")
    out = {}
    for line in text[4:end].splitlines():
        if not line.strip() or line.startswith((" ", "\t", "#")):
            continue
        k, sep, v = line.partition(":")
        if not sep:
            raise ValueError(f"frontmatter 无法解析的行：{line}")
        v = v.strip()
        if k.strip() in ("name", "description") and re.fullmatch(r"[>|][-+]?", v):
            raise ValueError(f"frontmatter 的 {k.strip()} 请写成一行，不要用 YAML 多行写法（{v}）")
        out[k.strip()] = v.strip('"').strip("'")
    return out


def kit_files() -> list[str]:
    src = (SKILL_DIR / "scripts" / "setup_project.py").read_text(encoding="utf-8")
    m = re.search(r"KIT_FILES\s*=\s*\[(.*?)\]", src, re.S)
    if not m:
        raise ValueError("setup_project.py 里找不到 KIT_FILES")
    return re.findall(r'"([^"]+)"', m.group(1))


def check() -> list[str]:
    errs = []
    if not (SKILL_DIR / "SKILL.md").is_file():
        return [f"缺少 {SKILL_DIR / 'SKILL.md'}"]
    try:
        fm = frontmatter((SKILL_DIR / "SKILL.md").read_text(encoding="utf-8"))
    except ValueError as e:
        errs.append(str(e))  # 继续做其余检查，一次报出全部问题
        fm = None
    if fm is not None:
        extra = set(fm) - ALLOWED_KEYS
        if extra:
            errs.append(f"frontmatter 有 claude.ai 不接受的字段：{', '.join(sorted(extra))}")
        name, desc = fm.get("name", ""), fm.get("description", "")
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name) or len(name) > 64:
            errs.append(f"name「{name}」不合规：只能用小写字母、数字、连字符，≤ 64 字符")
        if name != SKILL_DIR.name:
            errs.append(f"name「{name}」和目录名「{SKILL_DIR.name}」不一致")
        if not desc:
            errs.append("description 为空")
        elif len(desc) > 200:
            errs.append(f"description {len(desc)} 字符，超过 claude.ai 的 200 字符限制")
        if "compatibility" in fm and not 1 <= len(fm["compatibility"]) <= 500:
            errs.append(f"compatibility {len(fm['compatibility'])} 字符，Agent Skills 规范要求 1～500")
        lines = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8").count("\n")
        if lines > 500:
            errs.append(f"SKILL.md 有 {lines} 行，Agent Skills 规范建议不超过 500 行")
    for p in SKILL_DIR.rglob("*"):
        rel = p.relative_to(SKILL_DIR)
        if is_cache(rel):
            continue  # 打包时会跳过
        if any(part.startswith(".") for part in rel.parts):
            errs.append(f"以 . 开头的文件会在 claude.ai 上传时丢失：{rel}")
        if p.name in ("config.env", "tags.json", "RECORD_PROMPT.md", ".notion_sync.json") or (
                p.name.endswith(".env") and not p.name.endswith(".example")):
            errs.append(f"不应发布的本机配置文件：{rel}")
    try:
        missing = [f for f in kit_files() if not (SKILL_DIR / "kit" / f).is_file()]
        if missing:
            errs.append(f"kit/ 缺少 KIT_FILES 里列出的文件：{', '.join(missing)}")
    except ValueError as e:
        errs.append(str(e))
    for p in sorted(SKILL_DIR.rglob("*")):
        if p.is_file() and not is_cache(p.relative_to(SKILL_DIR)):
            data = p.read_bytes()
            if b"\0" in data[:4096]:
                continue  # 二进制文件
            text = data.decode("utf-8", errors="replace")
            for pat, label in FORBIDDEN:
                if pat.search(text):
                    errs.append(f"{p.relative_to(SKILL_DIR.parent)} 里疑似有{label}：{pat.search(text).group(0)[:40]}")
    return errs


def build() -> Path:
    DIST.mkdir(exist_ok=True)
    out = DIST / f"{SKILL_DIR.name}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(SKILL_DIR.rglob("*")):
            if p.is_file() and not is_cache(p.relative_to(SKILL_DIR)):
                z.write(p, Path(SKILL_DIR.name) / p.relative_to(SKILL_DIR))  # zip 顶层就是 Skill 目录
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="检查并打包 Skill")
    ap.add_argument("--check", action="store_true", help="只检查，不打包")
    a = ap.parse_args()
    errs = check()
    if errs:
        print("✗ 检查没通过：")
        for e in errs:
            print(f"  - {e}")
        return 1
    print(f"✓ {SKILL_DIR.relative_to(ROOT)} 检查通过")
    if a.check:
        return 0
    out = build()
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
    print(f"✓ 已打包 {out.relative_to(ROOT)}（{len(names)} 个文件，{out.stat().st_size // 1024} KB），可在 claude.ai「Customize → Skills」上传")
    return 0


if __name__ == "__main__":
    sys.exit(main())
