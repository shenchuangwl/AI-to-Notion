# 贡献指南

感谢你愿意改进这个项目！提交前请先读完下面几条。

## 开发环境

```bash
git clone https://github.com/shenchuangwl/AI-to-Notion.git
cd AI-to-Notion
python3 -m venv .venv && .venv/bin/pip install -r skills/notion-project-sync/kit/requirements.txt
```

在本机试用改动：先 `mkdir -p ~/.claude/skills`，再把 `skills/notion-project-sync` 复制（或软链接）到 `~/.claude/skills/`（Codex 是 `~/.agents/skills/`），然后在一个测试项目里运行 `setup_project.py --agent <claude|codex|other>`（集中安装加 `--layout shared`，而且 `~/.claude/skills/` 里要放指向仓库克隆的软链接，复制的副本做不了集中安装）。`tests/run_all.py` 会把 `NOTION_SYNC_CENTRAL` 设成临时目录，测试不会碰到你本机真实的 `projects/`；单独运行某个测试文件时请自己设置它。

## 提交前必须通过

```bash
.venv/bin/python tests/run_all.py     # 离线测试，不访问网络和 Notion
python3 tools/build_zip.py --check    # Skill 规范检查（frontmatter、点文件、缺文件、密钥 / 本机路径）
```

CI 会在 Python 3.10–3.13 上跑同样的检查。


## 约定

- **只用 Notion 普通页面**：不引入数据库，这是本项目的设计前提。
- **不碰密钥和原始记录**：AI 不读取 `.env`，会话记录只由脚本解析。新功能不能绕过这两条。
- **不要用以 `.` 开头的文件名**：claude.ai 上传 Skill 时会丢掉这些文件。
- **新增工具包文件时**：同时加到 `scripts/setup_project.py` 的 `KIT_FILES`，否则不会被复制到项目里。
- **改了 Notion 写入逻辑**：请在测试里用假客户端覆盖（参考 `tests/test_archive_pages.py`），并注意 Notion 的限制：每次最多 100 个块，每段最多 2000 个 UTF-16 字符。
- **文档只写验证过的行为**：没验证的写明「未验证」。
- **提交信息**：用一句话说清改了什么，例如 `fix(record): 模块别名支持全角逗号`。

## 报告问题

用 Issue 模板，附上这些信息：
- 用的工具和版本（Claude Code / Codex / 其他）、操作系统、Python 版本；
- 出错的命令和输出。**先删掉密钥、页面链接和个人信息再贴。**

安全问题请看 [SECURITY.md](SECURITY.md)。
