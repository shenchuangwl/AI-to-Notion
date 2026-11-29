#!/usr/bin/env python3
"""依次运行 tests/ 下的全部测试脚本（每个脚本单独一个进程，互不影响）。

  python3 tests/run_all.py          # 全部
  python3 tests/run_all.py records  # 只跑文件名包含 records 的
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

# 测试一律用临时的「中央目录」，不碰本机真实的 <中央目录>/projects/（集中安装的配置和密钥）
os.environ.setdefault("NOTION_SYNC_CENTRAL", tempfile.mkdtemp(prefix="nps-central-"))

HERE = Path(__file__).resolve().parent


def main() -> int:
    pick = sys.argv[1] if len(sys.argv) > 1 else ""
    files = sorted(p for p in HERE.glob("test_*.py") if pick in p.name)
    failed = []
    for f in files:
        r = subprocess.run([sys.executable, "-I", "-B", str(f)], capture_output=True, text=True)  # -B：不在仓库里留 __pycache__
        ok = r.returncode == 0
        print(f"{'PASS' if ok else 'FAIL'}  {f.name}")
        if not ok:
            failed.append(f.name)
            print((r.stdout + r.stderr)[-3000:])
    print(f"\n{len(files) - len(failed)}/{len(files)} 通过")
    return 1 if failed or not files else 0


if __name__ == "__main__":
    sys.exit(main())
