<!-- qa-notion-archive -->
## 开发问答归档约定

- 本机已配置自动归档：每个会话结束时，hook 会把「我的问题 + 你的最终回答」写入 Notion「问答汇总」页面（每个会话一个子页面「N. 主题」，纯页面、不用数据库，会同步到 Obsidian），并在项目下 `docs/qa-logs/` 留本地副本。
- 我说「存一下问答」「同步到 Notion」时，执行 `/save-qa`：运行 `{{CMD}} --project {{PROJECT}} --title "<本次对话主题，8～20 字>"`，然后只转述脚本输出的结果。
- 会话原始记录文件（`{{CLAUDE_HOME}}/projects/` 下的 `.jsonl`，以及 Codex 的 `{{CODEX_HOME}}/sessions/`、`{{CODEX_HOME}}/archived_sessions/`）只由脚本处理，不要用任何工具打开、复制或粘贴它们的内容。除了上述问答脚本，记录和文档脚本（`record_to_notion.py`、`doc_to_notion.py`）也会从当前会话的记录里取模型名和有没有思考，只用来加模型标识；不想让它们读，记录写「模型: 无」，文档加 `--label none`。
- 需要参考过往经验时，可以先搜索 `docs/qa-logs/`，例如：`grep -ril "关键词" docs/qa-logs`。
