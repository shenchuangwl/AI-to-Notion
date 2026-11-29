# AI 编程问答 → Notion 普通页面（→ Obsidian）

把 Claude Code、Codex 里的开发对话整理成**简洁的 Notion 页面**（不用数据库），Notion 再自动同步到 Obsidian，以后自己查、交给 AI 读都方便。
安装：`python3 <Skill 目录>/scripts/setup_project.py <项目目录> --agent <claude|codex|other> [--env-from <已配好的 .env>] [--parent <页面链接>]`

| `--agent` | 问答自动归档 | 约定写在 | 生效 |
|---|---|---|---|
| `claude` | ✅ `.claude/settings.local.json` 的 SessionEnd hook | `CLAUDE.md` | 重新加载 Claude Code 窗口 |
| `codex` | ✅ `.codex/hooks.json` 的 SessionEnd hook | `AGENTS.md` | 先信任项目（打开时答应提示，或 `codex exec --trust`），再在 `/hooks` 里信任这个 hook |
| `other` | ❌ | `AGENTS.md` | 新会话 |

可以用逗号连写，如 `--agent claude,codex`；记在 `config.env` 的 `QA_AGENTS`。

| 保存 | 不保存 |
|---|---|
| 你的问题（含工作中途补发的消息，标为【补充】） | 思考过程、中间过程文字（加 `--full` 可保留中间文字） |
| AI 每轮的**最终回答**（标题、表格、代码块、列表原样保留） | 工具调用、命令输出、文件读取内容 |
| | 斜杠命令、系统注入内容、后台任务通知、子代理对话 |
| | 密钥（API Key、Token、私钥、JWT、链接里的密码等自动打码） |

## 一、问答归档（全自动）

- 位置：`.env` 里 `NOTION_PARENT_PAGE_ID` 指向的「问答汇总」页面；每个会话一个子页面「N. 主题」，编号接着该页面下已有的编号往下排（不同项目共用一个页面时编号连续，用不同页面时各自编号）
- 续接（resume）的会话写回原来那一页；页面被删后下次同步按原编号重建
- 页内排版：

```
（空行 ×3）
——————————————————————————————————————————————————
《问题一》：
——————————————————————————————————————————————————
你的问题
（空行 ×3）
## ***#  Claude-<模型名>***          （Codex：#  Codex-<模型名> (<推理强度>)）
（空行 ×2）
AI 的最终回答
（空行 ×3）
——————————————————————————————————————————————————
```

- 本地副本：`docs/qa-logs/日期_会话.md`（不进 git，便于 `grep`）

```
会话结束 ──SessionEnd hook──▶ qa_to_notion.py（后台运行，不经过 AI）
                                 ├─ 解析会话记录（只取白名单内容）：Claude Code ~/.claude/projects/<项目>/<会话>.jsonl；
                                 │    Codex ~/.codex/sessions/**/rollout-*.jsonl（子代理、被当作 MCP 服务时的会话跳过）
                                 ├─ 写 docs/qa-logs/
                                 └─ 增量追加到 Notion「问答汇总 / N. 主题」（已上传的轮次自动跳过）
```

## 二、需求 / 问题 / 决策记录（AI 按约定自动写）

- 约定：`RECORD_PROMPT.md`（安装时由模板生成；Claude Code 由 CLAUDE.md 用 `@` 引入，每个会话自动生效；Codex 等按 AGENTS.md 的说明来读；文件名见 `config.env` 的 `REQ_PROMPT_FILE`）
- 位置：「问答汇总 / <REQ_DIR_TITLE>」目录页，每条一页「N. 【问题】标题 · BUG-20261129-01」
- 写入：`record_to_notion.py --file - <<'REC_EOF' … REC_EOF`；查重：`--find 关键词`；列表：`--list`
- 本地副本：`docs/req-logs/<编号>.md`；Notion 不可用时暂存在 `docs/req-logs/_pending/`，恢复后 `--flush`

## 三、完整记录文档 / 一次性文档

`doc_to_notion.py --file DOC.md --parent <页面> [--title 标题] --dry-run` 先预览，确认后去掉 `--dry-run`；
写进已有页面用 `--page <页面>`（`--top` 插到页首，即第一个块之后）。写进问答归档建的页面时，该页会被标记为「含手动内容」，重建命令不会动它。

## 四、配置

| 文件 | 内容 | AI 可以看吗 |
|---|---|---|
| `.env` | `NOTION_TOKEN`、`NOTION_PARENT_PAGE_ID`、可选 `NOTION_REQ_PAGE_ID` / `NOTION_CODE_PARENT_PAGE_ID`、自动填的 `NOTION_REQ_DIR_ID` | 不可以（约定不读；Claude Code 安装时 settings 里还有 Read 拒绝规则） |
| `config.env` | `QA_AGENTS`（claude / codex / other，逗号分隔，由 `--agent` 设置）、`REQ_DIR_TITLE`、`REQ_SCOPE`、`REQ_MODULES`、`REQ_MODULE_ALIASES`、`REQ_PROMPT_FILE`、`QA_LOCAL_DIR`、`REQ_LOCAL_DIR`（每行「名称=值」，注释单独一行） | 可以 |
| `tags.json`（可选） | 本地副本的自动标签：`{"标签": ["关键词", …]}`，UTF-8 编码 | 可以 |

## 五、日常使用

- **什么都不用做**：会话结束时自动归档；约定范围内的需求 / 问题，AI 会在回答前自动记录
- Claude Code：`/save-qa [标题]` 立即同步，并给本次会话的页面起标题（不填由 AI 拟定）；`/save-req [提示]` 把本次对话里的需求 / 问题 / 决策整理成记录
- Codex：说「存一下问答」，AI 按 AGENTS.md 运行 `qa_to_notion.py --current codex --title "<标题>"`；说「记一下」时按记录约定写入
- 页面在 Notion 里改名、移动都可以，脚本不会覆盖手动标题

## 六、维护命令（在项目根目录运行，`PY=tools/qa_export/.venv/bin/python`）

| 命令 | 作用 |
|---|---|
| `$PY tools/qa_export/qa_to_notion.py --check` | 检查密钥和「问答汇总」页面 |
| `$PY tools/qa_export/qa_to_notion.py [--dry-run]` | 补传 / 重跑（可重复执行，不会重复）；`--dry-run` 只统计「待上传」轮数、写本地副本 |
| `$PY tools/qa_export/qa_to_notion.py --retitle` | 按自动标题规则重算标题（不动手动改过的） |
| `$PY tools/qa_export/qa_to_notion.py --rebuild-stale` | 解析规则改进后，按原编号重建受影响的页面 |
| `$PY tools/qa_export/qa_to_notion.py --rebuild-all` | 按原编号重建本项目的全部页面（恢复侧边栏顺序） |
| | 重建前可加 `--dry-run` 预览。只动本项目的页面（被移到别的父页面下的也算，在原处重建），且会话文件还在、没有手动内容；含手动内容和会话文件已不在的页面会列出，别的项目的页面直接忽略 |
| `$PY tools/qa_export/record_to_notion.py --check` | 检查记录的目标页面 |
| `$PY tools/qa_export/record_to_notion.py --file F [--dry-run] [--force-new]`、`--find`、`--list`、`--init`、`--flush` | 写入 / 只校验 / 允许同名新建；查找；列表；建目录页；重传暂存 |
| `$PY tools/qa_export/code_sync.py src/ --ext .py` | 把代码文件同步到 Notion（不传 `.env` 等本机文件，上传前打码） |
| 再运行一次 `setup_project.py` | 升级到 Skill 里的最新版本：覆盖工具包代码；`.env`、`RECORD_PROMPT.md`、CLAUDE.md 里已有的一节不动；`config.env` 只补新配置项（`--agent` 会改 `QA_AGENTS`）；AGENTS.md 里带标记的一节按新版本更新 |

后台日志：`~/.claude/qa_notion.log`；状态：`~/.claude/qa_notion_state.json`（本机所有项目共用）。

## 七、注意

- 会话被中途关闭时，还没有最终回答的那一轮会留到下次同步
- VS Code 被强制关闭可能不会触发 SessionEnd，下次运行 `/save-qa` 即可补齐；Codex 里运行 `qa_to_notion.py --current codex --title "<标题>"`
- Codex 的 hook 要项目受信任、hook 也在 `/hooks` 里信任过才会运行，hook 内容变了要重新信任；Codex 在会话开始时加载 hook，安装所在的会话要在之后的新会话里说一次「存一下问答」补上（在安装的那个会话里说，只能补上已经结束的轮次）；Codex 沙箱默认不联网，运行脚本时按提示批准在沙箱外运行
- 已经上传的轮次不会再改；想按新规则重排某一页，在 Notion 里删掉它再同步（按原编号重建）
- `.gitignore` 会加入工具目录、本地副本和本机文件；已被 git 跟踪的 `CLAUDE.md`、`AGENTS.md`、`.codex/hooks.json` 不会被忽略（安装时会提示）
