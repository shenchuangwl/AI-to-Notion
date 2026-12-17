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

- 约定：配置目录里的 `RECORD_PROMPT.md`（安装时由模板生成；Claude Code：按项目安装时由 CLAUDE.md 用 `@` 引入，集中安装时原文写进 CLAUDE.md，都在每个会话开始时生效；Codex 等按 AGENTS.md 的说明来读；文件名见 `config.env` 的 `REQ_PROMPT_FILE`）
- 位置：「问答汇总 / <REQ_DIR_TITLE>」目录页，每条一页「N. 【问题】标题 · BUG-20261129-01」
- 写入：`$REC --file - <<'REC_EOF' … REC_EOF`；查重：`--find 关键词`；列表：`--list`
- 模型标识：可选字段「模型」，不写时取当前 Claude Code 会话的模型（见「四、统一版式」）
- 本地副本：`docs/req-logs/<编号>.md`；Notion 不可用时暂存在 `docs/req-logs/_pending/`，恢复后 `--flush`

## 三、完整记录文档 / 一次性文档

`doc_to_notion.py --file DOC.md --parent <页面> [--title 标题] --dry-run` 先预览，确认后去掉 `--dry-run`；
写进已有页面用 `--page <页面>`：默认追加到页尾；`--top` 插到页面最前面，请求被拒绝时改为插在第一个块之后，写完读回核对顺序，不一致时以非 0 退出。内容为空时不写入。写进问答归档建的页面时，写进第一批就把该页标记为「含手动内容」，重建命令不会动它。
`--plain` 按原样转换；`--label auto|none|<模型>` 指定模型标识（见下一节）。

## 四、统一版式（记录和文档都和问答页一样）

以问答页的一轮为准（上面「页内排版」）：空行 = 空段落；分隔线 = 一行 50 个「—」；模型标识 = 粗斜体二级标题「#  Claude-<模型名>」，前空 3 行、后空 2 行。

| 写入方式 | 版式 |
|---|---|
| 问答归档（一轮） | 空 ×3、分隔线、《问题N》：、分隔线、空、提问、空 ×3、模型标识、空 ×2、回答、空 ×3、分隔线 |
| 记录新建 / 每次更新 | 同一轮的结构，单元标题是页首状态段（第 5 块）/ 「更新 · 时间」，没有提问 |
| `doc_to_notion.py --parent`（新建文档） | 空 ×3、分隔线、页首、分隔线、空、（模型标识）、各大节；大节之间空 ×3、分隔线、空；末尾空 ×3、分隔线 |
| `doc_to_notion.py --page`（追加，如经验条目） | 一个单元：第一行标题当单元标题 |

- 模型标识只来自可核实的元数据：问答取会话记录里该轮回复的模型；记录、文档默认取当前 Claude Code 会话最近一轮回复的模型（脚本读当前会话的会话记录，只取模型名和「有没有思考」）；读不到就不加，不猜。Codex 等工具里读不到（从 Claude Code 里启动的除外，见下）。
- 记录用字段「模型」指定（「无」= 不加）；文档用 `--label`：`auto`（默认）、`none`，或直接写，如 `--label "Claude Opus 5.5"`。写明模型或写「无」/ `none` 时不读会话记录。
- **子代理、工作流里的代理，以及从 Claude Code 里启动的其他程序**（例如在 Claude Code 里用命令启动的 Codex）继承主会话的会话号，读到的是主会话的模型：它们写记录要写明「模型」或「无」，写文档要写明 `--label`。
- 内容开头已经带着模型标识时（例如把导出的问答页再写回来），用内容里的，`--label` 不起作用；`--dry-run` 预览里的「模型标识」就是这一次运行会写入的（确认后在新的一轮里再写，自动读取会按那一轮重新取：要和预览一致，就用 `--label` 写明）。
- `--plain`（只有 `doc_to_notion.py` 有）按原样转换：不加空行、分隔线和模型标识。记录没有关闭版式的开关。
- 本地问答副本的「🤖 答」后面也写上模型；记录的本地副本在元信息里写「模型」（与页面上的标识相同）。

## 五、配置

| 文件 | 内容 | AI 可以看吗 |
|---|---|---|
| `.env` | `NOTION_TOKEN`、`NOTION_PARENT_PAGE_ID`、可选 `NOTION_REQ_PAGE_ID` / `NOTION_CODE_PARENT_PAGE_ID`、自动填的 `NOTION_REQ_DIR_ID` | 不可以（约定不读；Claude Code 安装时 settings 里还有 Read 拒绝规则） |
| `config.env` | `QA_AGENTS`（claude / codex / other，逗号分隔，由 `--agent` 设置）、`QA_PROJECT_ROOT`（集中安装时由安装程序写入）、`REQ_DIR_TITLE`、`REQ_SCOPE`、`REQ_MODULES`、`REQ_MODULE_ALIASES`、`REQ_PROMPT_FILE`、`QA_LOCAL_DIR`、`REQ_LOCAL_DIR`（每行「名称=值」，注释单独一行） | 可以 |
| `tags.json`（可选） | 本地副本的自动标签：`{"标签": ["关键词", …]}`，UTF-8 编码 | 可以 |

## 六、日常使用

- **什么都不用做**：会话结束时自动归档；约定范围内的需求 / 问题，AI 会在回答前自动记录
- Claude Code：`/save-qa [标题]` 立即同步，并给本次会话的页面起标题（不填由 AI 拟定）；`/save-req [提示]` 把本次对话里的需求 / 问题 / 决策整理成记录
- Codex：说「存一下问答」，AI 按 AGENTS.md 运行 `$QA --current codex --title "<标题>"`；说「记一下」时按记录约定写入
- 页面在 Notion 里改名、移动都可以，脚本不会覆盖手动标题

## 七、维护命令（`$QA`、`$REC`、`$CODE` 是 `setup_project.py <项目> --status` 给出的命令；按项目安装形如 `tools/qa_export/.venv/bin/python tools/qa_export/qa_to_notion.py`，集中安装带 `--home <配置目录>`）

| 命令 | 作用 |
|---|---|
| `$QA --check` | 检查密钥和「问答汇总」页面 |
| `$QA [--dry-run]` | 补传 / 重跑（可重复执行，不会重复）；`--dry-run` 只统计「待上传」轮数、写本地副本 |
| `$QA --retitle` | 按自动标题规则重算标题（不动手动改过的） |
| `$QA --rebuild-stale` | 解析规则改进后，按原编号重建受影响的页面 |
| `$QA --rebuild-all` | 按原编号重建本项目的全部页面（恢复侧边栏顺序） |
| | 重建前可加 `--dry-run` 预览。只动本项目的页面（被移到别的父页面下的也算，在原处重建），且会话文件还在、没有手动内容；含手动内容和会话文件已不在的页面会列出，别的项目的页面直接忽略 |
| `$REC --check` | 检查记录的目标页面 |
| `$REC --file F [--dry-run] [--force-new]`、`--find`、`--list`、`--init`、`--flush` | 写入 / 只校验 / 允许同名新建；查找；列表；建目录页；重传暂存 |
| `$CODE src/ --ext .py` | 把代码文件同步到 Notion（不传 `.env` 等本机文件，上传前打码） |
| 再运行一次 `setup_project.py` | 升级：集中安装时先在中央目录 `git pull`（代码只有那一份），再运行它同步 hook、命令和 CLAUDE.md 里的记录约定；按项目安装时它覆盖工具包代码；`.env`、`RECORD_PROMPT.md`、CLAUDE.md 里已有的一节不动；`config.env` 只补新配置项（`--agent` 会改 `QA_AGENTS`）；AGENTS.md 里带标记的一节按新版本更新。模板 `RECORD_PROMPT.template.md` 有新内容时（例如字段「模型」），要对照它手动补进 `RECORD_PROMPT.md`；CLAUDE.md 里问答归档那一节同理（对照 `claude_md_snippet.md`） |

后台日志：`~/.claude/qa_notion.log`；状态：`~/.claude/qa_notion_state.json`（本机所有项目共用）。

## 八、注意

- 会话被中途关闭时，还没有最终回答的那一轮会留到下次同步
- VS Code 被强制关闭可能不会触发 SessionEnd，下次运行 `/save-qa` 即可补齐；Codex 里运行 `$QA --current codex --title "<标题>"`
- Codex 的 hook 要项目受信任、hook 也在 `/hooks` 里信任过才会运行，hook 内容变了要重新信任；Codex 在会话开始时加载 hook，安装所在的会话要在之后的新会话里说一次「存一下问答」补上（在安装的那个会话里说，只能补上已经结束的轮次）；Codex 沙箱默认不联网，运行脚本时按提示批准在沙箱外运行
- 已经上传的轮次不会再改；想按新规则重排某一页，在 Notion 里删掉它再同步（按原编号重建）
- `.gitignore` 会加入工具目录、本地副本和本机文件；已被 git 跟踪的 `CLAUDE.md`、`AGENTS.md`、`.codex/hooks.json` 不会被忽略（安装时会提示）
