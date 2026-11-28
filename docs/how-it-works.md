# 工作原理与安全设计

## 组成

| 部分 | 位置 | 作用 |
|---|---|---|
| Skill | `~/.claude/skills/notion-project-sync/` | 告诉 Claude 何时、如何使用，并负责把工具包装进项目 |
| 工具包 | `<项目>/tools/qa_export/` | 每个项目一份，有自己的 `.venv`、`.env` 和 `config.env` |
| hook | `<项目>/.claude/settings.local.json` | SessionEnd 时运行 `qa_to_notion.py --hook` |
| 约定 | `<项目>/CLAUDE.md` + `tools/qa_export/RECORD_PROMPT.md` | 告诉 AI 什么时候写记录、怎么写 |
| 状态 | `~/.claude/qa_notion_state.json` | 本机所有项目共用：每个页面属于哪个父页面和项目、已上传哪些轮次 |
| 日志 | `~/.claude/qa_notion.log` | hook 后台上传的输出 |

## 问答归档的流程

1. 会话结束时，Claude Code 把会话记录路径传给 hook。hook 在后台启动上传，然后马上返回，不会拖慢退出。
2. 解析会话记录（`~/.claude/projects/<项目>/<会话>.jsonl`）：
   - 只取用户输入的问题，以及每轮最后一次工具调用之后的回答文字；
   - 跳过斜杠命令、系统注入内容、后台任务通知、上下文压缩摘要和子代理对话；
   - 还没有最终回答的那一轮留到下次。
3. 每一轮按「时间 + 原文前 300 字」算出一个稳定的键，用来去重。已上传的轮次不会再传。
4. 写本地副本，再追加到 Notion：
   - 每次最多 100 个块，每段文字最多 2000 个 UTF-16 字符，约 3 次请求/秒；
   - 单轮内容太长时分批写入，失败后从断点续传，不会重复。
5. 页面在 Notion 里被删掉时，下次同步按原编号和原标题重建。

## 重建命令的保护

`--rebuild-stale` / `--rebuild-all` 会把页面移入 Notion 回收站（30 天内可恢复），再重新生成。下面这些页面会被跳过：

- 对应的会话文件已经不在了（Claude Code 默认约 30 天后清理旧会话）；
- 属于别的项目，或在别的父页面下；
- 用 `doc_to_notion.py` 往里写过手动内容。

## 安全设计

- **密钥**：只放在 `tools/qa_export/.env`（权限 600），只有脚本读取。
  - 安装时在项目设置里加 `Read(**/tools/qa_export/.env)` 拒绝规则，Skill 和约定也要求 AI 不读、不显示这个文件。
  - 拒绝规则挡得住 Read 工具和点名读取这个文件的命令，挡不住 `grep -r` 这类不点名的命令，也挡不住自己去打开文件的脚本。需要强制隔离时，请开启 Claude Code 的沙箱（sandbox）。
  - `setup_project.py --env-from` 在文件之间复制密钥，不会打印出来。
- **会话记录**：安装时加 `Read(~/.claude/projects/**/*.jsonl)` 拒绝规则；会话记录只由脚本解析。
- **打码**：写入 Notion 和本地副本之前，统一替换以下内容：
  - 形如 `api_key / secret / token / password = 值` 的赋值；
  - `sk-`、`ntn_`、`secret_`、`ghp_`、`github_pat_`、`xox?-` 开头的令牌；
  - 私钥块、JWT、AWS Access Key、链接里的账号密码、64 位密钥。
- **不进 git**：`.gitignore` 会加入工具目录、`docs/qa-logs/`、`docs/req-logs/`、本机命令文件、`settings.local.json(.bak)` 和 `code_sync.py` 的状态文件 `.notion_sync.json`。
- **代码同步**（可选的 `code_sync.py`）：不同步 `.env`、`*.env`、`config.env`、`tags.json`、点文件和本地副本，上传前同样打码。

打码是兜底手段，不能替代「不要把密钥贴进对话」。
