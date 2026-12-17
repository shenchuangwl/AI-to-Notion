# 安全策略

## 报告漏洞

请**不要**在公开的 Issue 里报告安全问题。请用 GitHub 的 [Private vulnerability reporting](https://github.com/shenchuangwl/AI-to-Notion/security/advisories/new) 私下提交，写明影响范围和复现步骤。

## 设计上的安全边界

- Notion 密钥只保存在配置目录的 `.env`（权限 600）：按项目安装是 `<项目>/tools/qa_export/.env`，集中安装是 `<中央目录>/projects/<项目名>/.env`（`projects/` 在 .gitignore 里，不要把它提交到任何仓库）。Claude Code 的禁读规则：按项目安装是 `Read(**/tools/qa_export/.env)`；集中安装是 `Read(<中央目录>/projects/**/.env)`，挡住所有项目的 `.env`。约定要求 AI 不读取这个文件，Claude Code 安装时还会写入上面对应的拒绝规则，本 Skill 没有为 Codex 配置按文件禁读（Codex 的 permissions 里有 filesystem deny_read，由沙箱执行，未验证，在 danger-full-access 下不起作用），所以靠约定。拒绝规则挡得住 Read 工具和点名读取这个文件的命令，挡不住 `grep -r` 这类不点名的命令，也挡不住自己去打开文件的脚本；需要强制隔离时，请开启 Claude Code 的沙箱（sandbox）。
- 会话原始记录（Claude Code 的 `~/.claude/projects/**/*.jsonl`、Codex 的 `~/.codex/sessions/**/*.jsonl`）只由脚本解析，AI 不打开；Claude Code 安装时会写入对应的 Read 拒绝规则（同时选了 `codex` 时也包括 Codex 的两个目录），Codex 本身靠 AGENTS.md 约定。读会话记录的脚本有两类：
  - 问答归档（`qa_to_notion.py`）解析整份会话记录，只取白名单内容（提问、最终回答等）。
  - 记录和文档脚本（`record_to_notion.py`、`doc_to_notion.py`）为了加模型标识，读当前 Claude Code 会话（`CLAUDE_CODE_SESSION_ID` 指定的；记录写了「会话」字段时是那个会话）的会话记录，只取最近一轮回复的模型名和有没有思考；写进 Notion 和本地文件的只有由它生成的模型标识。不想让它们读：记录写「模型: 无」或写明模型，文档加 `--label none`、写明模型或用 `--plain`。
- 写入 Notion 和本地副本前会自动打码（规则见 `kit/qa_to_notion.py` 的 `SECRET_PATTERNS`）。打码只是兜底，不能代替「不要把密钥贴进对话」。
- 本地副本 `docs/qa-logs/`、`docs/req-logs/` 和工具目录会被加入 `.gitignore`。提交前请确认没有把它们加进仓库。

## 如果密钥泄露了

在 Notion 集成管理页面重新生成密钥（或删掉这个集成），然后更新每个项目配置目录里的 `.env`。
