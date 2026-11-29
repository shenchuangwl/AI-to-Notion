# 工作原理与安全设计

## 组成

| 部分 | 位置 | 作用 |
|---|---|---|
| Skill | `~/.claude/skills/`、`~/.agents/skills/` 等工具的 Skill 目录 | 告诉 AI 何时、如何使用，并负责把工具包装进项目 |
| 工具包 | 集中安装：代码就是 Skill 的 `kit/`，共用 `<中央目录>/.venv`，每个项目的配置在 `<中央目录>/projects/<项目名>/`；按项目安装：`<项目>/tools/qa_export/`，代码、`.venv` 和配置都在里面 | 配置目录里有 `.env`、`config.env`（`QA_AGENTS` 记下用哪些工具，集中安装时 `QA_PROJECT_ROOT` 记下属于哪个项目）、记录约定、`tags.json`；集中安装时所有命令都带 `--home <配置目录>` |
| hook | Claude Code：`<项目>/.claude/settings.local.json`；Codex：`<项目>/.codex/hooks.json` | SessionEnd 时运行 `qa_to_notion.py --hook` |
| 约定 | Claude Code：`<项目>/CLAUDE.md`（按项目安装时 `@` 引入记录约定；集中安装时把约定原文写进 CLAUDE.md，因为无界面运行时不加载项目外的 `@` 引入）；Codex 等：`<项目>/AGENTS.md`（写明去读记录约定）；记录约定本身是 `tools/qa_export/RECORD_PROMPT.md` | 告诉 AI 什么时候写记录、怎么写 |
| 状态 | `~/.claude/qa_notion_state.json` | 本机所有项目共用：每个页面属于哪个父页面和项目、已上传哪些轮次 |
| 日志 | `~/.claude/qa_notion.log` | hook 后台上传的输出 |

## 问答归档的流程

1. 会话结束时，Claude Code 或 Codex 把会话记录路径（`transcript_path`）传给 hook。hook 在后台启动上传，然后马上返回，不会拖慢退出（Codex 的 SessionEnd 最多等 3 秒）。
2. 解析会话记录。脚本按文件第一行自动识别是哪个工具的记录：
   - **Claude Code**（`~/.claude/projects/<项目>/<会话>.jsonl`）：只取用户输入的问题，以及每轮最后一次工具调用之后的回答文字；跳过斜杠命令、系统注入内容、后台任务通知、上下文压缩摘要和子代理对话。
   - **Codex**（`~/.codex/sessions/**/rollout-*.jsonl`，归档后在 `archived_sessions/`）：每轮从 `task_started` 开始，问题取 `UserMessage`，回答取 `task_complete` 的 `last_agent_message`（最终回答）；同一轮中途补发的消息标为【补充】；被中断后没等新提问就接着做完的，回答仍算这一轮；被中断、之后也没续跑的一轮，如果已经给出过非过程说明的回复，用最后一条作为回答，否则不导出。过程说明（commentary）、命令和输出、思考、注入的环境信息不导出；子代理的会话（`source` 是 subagent，或带 `parent_thread_id`）和 Codex 被别的程序当作 MCP 服务调用时的会话（`source` 是 mcp，提问来自那个程序）整个跳过。OpenAI 说明这个格式不是稳定接口，认不出的行一律跳过。
   - 还没有最终回答的那一轮留到下次。
3. 每一轮按「时间 + 原文前 300 字」算出一个稳定的键，用来去重。已上传的轮次不会再传。
4. 写本地副本，再追加到 Notion：
   - 每次最多 100 个块，每段文字最多 2000 个 UTF-16 字符，约 3 次请求/秒；
   - 单轮内容太长时分批写入，失败后从断点续传，不会重复。
5. 页面在 Notion 里被删掉时，下次同步按原编号和原标题重建。

## 重建命令的保护

`--rebuild-stale` / `--rebuild-all` 会把页面移入 Notion 回收站（30 天内可恢复），再重新生成。下面这些页面会被跳过：

- 对应的会话文件已经不在了（例如 Claude Code 默认约 30 天后清理旧会话）；
- 属于别的项目（本项目的页面被移到别的父页面下的照样重建，重建在它现在所在的位置）；
- 用 `doc_to_notion.py` 往里写过手动内容。

## 安全设计

- **密钥**：只放在配置目录的 `.env`（权限 600），只有脚本读取。
  - Skill 和约定（CLAUDE.md / AGENTS.md）都要求 AI 不读、不显示这个文件。Claude Code 还会在项目设置里加拒绝规则（按项目安装：`Read(**/tools/qa_export/.env)`；集中安装：`Read(<中央目录>/projects/**/.env)`）；本 Skill 没有为 Codex 配置按文件禁读：Codex 的 permissions 配置里有 filesystem deny_read，由沙箱执行（未验证；在 danger-full-access 下不起作用），所以实际靠 AGENTS.md 约定。
  - 拒绝规则挡得住 Read 工具和点名读取这个文件的命令，挡不住 `grep -r` 这类不点名的命令，也挡不住自己去打开文件的脚本。需要强制隔离时，请开启 Claude Code 的沙箱（sandbox）。
  - `setup_project.py --env-from` 在文件之间复制密钥，不会打印出来。
- **会话记录**：只由脚本解析。Claude Code 安装时加 `Read(~/.claude/projects/**/*.jsonl)` 拒绝规则；同时选了 `codex` 时，Claude Code 还会禁读 `~/.codex/sessions/**` 和 `~/.codex/archived_sessions/**`。Codex 这边靠 AGENTS.md 约定（原因同上）。
- **打码**：写入 Notion 和本地副本之前，统一替换以下内容：
  - 形如 `api_key / secret / token / password = 值` 的赋值；
  - `sk-`、`ntn_`、`secret_`、`ghp_`、`github_pat_`、`xox?-` 开头的令牌；
  - 私钥块、JWT、AWS Access Key、链接里的账号密码、64 位密钥。
- **不进 git**：`.gitignore` 会加入工具目录、`docs/qa-logs/`、`docs/req-logs/`、本机命令文件、`settings.local.json(.bak)` 和 `code_sync.py` 的状态文件 `.notion_sync.json`。
- **代码同步**（可选的 `code_sync.py`）：不同步 `.env`、`*.env`、`config.env`、`tags.json`、点文件和本地副本，上传前同样打码。

打码是兜底手段，不能替代「不要把密钥贴进对话」。
