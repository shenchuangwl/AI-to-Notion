# AI-to-Notion · notion-project-sync

[![CI](https://github.com/shenchuangwl/AI-to-Notion/actions/workflows/ci.yml/badge.svg)](https://github.com/shenchuangwl/AI-to-Notion/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

把 **Claude Code** 里的开发问答、需求 / 问题 / 决策记录和整理好的文档，自动写成 **Notion 普通页面**（不用数据库），方便 Notion 再同步到 Obsidian，也方便以后交给 AI 阅读。

本仓库是一个 [Claude Code Skill](https://code.claude.com/docs/en/skills)：`notion-project-sync`。装好 Skill 后，在任意项目里对 Claude 说「给当前项目开启 Notion 问答归档」，它会把一套本地脚本装进项目，之后每次会话结束都会自动归档。

> English summary: a Claude Code skill that archives each session's prompts and final answers, plus requirement / issue / decision records, into plain Notion pages through a local script and a Notion internal integration. The Notion token stays in a local `.env` that the AI is instructed not to read (a Read deny rule is installed too), and raw transcripts are parsed only by the script.

---

## 目录

- [功能特性](#功能特性)
- [工作原理](#工作原理)
- [目录结构](#目录结构)
- [环境要求](#环境要求)
- [安装](#安装)
- [配置](#配置)
- [使用方法](#使用方法)
- [完整使用示例](#完整使用示例)
- [常见问题与故障排查](#常见问题与故障排查)
- [限制与未验证事项](#限制与未验证事项)
- [贡献](#贡献)
- [许可证](#许可证)

## 功能特性

| 功能 | 说明 |
|---|---|
| **问答自动归档** | 会话结束时由 SessionEnd hook 在后台运行，把「你的问题 + AI 的最终回答」写进「问答汇总 / N. 主题」页面。每个会话一页，编号自动递增；续接（resume）的会话写回原来那一页 |
| **只保存该保存的** | 不保存思考过程、工具调用、命令输出、系统注入内容和子代理对话；工作中途补发的消息标为【补充】 |
| **保留排版** | 回答里的标题、表格（Notion 原生表格）、代码块（带语言）、两级列表（更深的层级并入第二级）、待办都原样保留 |
| **需求 / 问题 / 决策记录** | 按项目 `CLAUDE.md` 里的约定，AI 在回答前调用脚本写记录：一条一页，自动编号（如 `REQ-20261129-01`），先查重，更新时追加进展 |
| **完整记录文档** | 「Hermes 两段式」：上半部分写实现过程，下半部分写代码 / 命令 / Skill 范式。写成普通页面，写入前先预览 |
| **多项目复用** | 一条命令装进任意项目，记录范围、模块、目录页标题按项目配置；多个项目可以共用一个「问答汇总」，也可以各用各的 |
| **增量与可恢复** | 已上传的轮次不会重复；上传中途失败，下次从断点续传；页面被删后按原编号重建 |
| **安全** | Notion 密钥只放在本地 `.env` 里，约定 AI 不读取，并在安装时写入 Read 拒绝规则；原始会话记录只由脚本读取；写入前自动给 API Key、令牌、私钥、JWT、链接里的密码等打码（限制见 [SECURITY.md](SECURITY.md)） |
| **本地副本** | 每个会话同时写一份 Markdown 到 `docs/qa-logs/`，方便 `grep`；这个目录会被加入 `.gitignore` |

## 工作原理

```
会话结束 ──SessionEnd hook──▶ tools/qa_export/qa_to_notion.py（后台运行，不经过 AI）
                                ├─ 读取 ~/.claude/projects/<项目>/<会话>.jsonl（只取白名单内容）
                                ├─ 写本地副本 docs/qa-logs/
                                └─ 增量追加到 Notion「问答汇总 / N. 主题」

AI 在对话中 ──按 CLAUDE.md 约定──▶ tools/qa_export/record_to_notion.py  → 「问答汇总 / <项目> · 需求与问题记录 / N. 【需求】…」
用户要完整记录 ─────────────────▶ tools/qa_export/doc_to_notion.py     → 指定页面下的新页面（先 --dry-run 预览）
```

脚本通过 Notion REST API（固定版本 `2022-06-28`）和你自己创建的 Notion **内部集成**写入。不依赖 Notion MCP，也不依赖 Claude 的 Notion 连接器。

## 目录结构

```
AI-to-Notion/
├── skills/
│   └── notion-project-sync/          # Skill 本体：整个目录复制到 ~/.claude/skills/ 即可使用
│       ├── SKILL.md                  # Skill 说明（触发条件、规则、流程）
│       ├── scripts/
│       │   └── setup_project.py      # 把工具包装进项目，或升级已装的版本
│       └── kit/                      # 装进项目 tools/qa_export/ 的工具包
│           ├── qa_to_notion.py       # 问答归档（hook、补传、改标题、重建）
│           ├── record_to_notion.py   # 需求 / 问题 / 决策记录
│           ├── doc_to_notion.py      # 完整记录文档 / 一次性文档
│           ├── code_sync.py          # 可选：把代码文件同步成 Notion 页面
│           ├── install.py            # 写 hook、斜杠命令、CLAUDE.md 约定、.gitignore
│           ├── env.example           # → .env（密钥）
│           ├── config.env.example    # → config.env（项目配置）
│           ├── RECORD_PROMPT.template.md  # → RECORD_PROMPT.md（记录约定）
│           ├── claude_md_*.md、save-*.md  # CLAUDE.md 片段和 /save-qa、/save-req 命令模板
│           ├── requirements.txt      # notion-client==3.1.0
│           └── README.md             # 工具包说明（装进项目后随附）
├── docs/
│   ├── notion-setup.md               # Notion 集成、页面授权、两种连接方式的区别
│   ├── page-format.md                # 归档页、记录页在 Notion 里的样子
│   └── how-it-works.md               # 数据流、状态文件、安全设计
├── examples/                         # 记录、完整记录文档、配置文件示例
├── tests/                            # 离线测试（不访问网络和 Notion）
├── tools/build_zip.py                # 规范检查 + 打包 claude.ai 上传用的 zip
├── .github/                          # CI、Issue / PR 模板
├── CHANGELOG.md  CONTRIBUTING.md  SECURITY.md  LICENSE
└── README.md
```

## 环境要求

| 项目 | 要求 |
|---|---|
| Claude Code | CLI 或 VS Code 扩展；开发和验证时用的是 2.1.332。账户 Skill 同步需要 2.1.273 或更新，并用 claude.ai 账户登录 |
| Python | 3.10 及以上（全部离线测试在 3.10、3.11、3.12、3.13、3.14 上跑过）；需要 `venv` 模块（Ubuntu：`sudo apt install python3-venv`） |
| 依赖 | `notion-client==3.1.0`，安装时自动装进项目自己的 `tools/qa_export/.venv` |
| Notion | 一个 Notion 账户、一个内部集成（密钥 `ntn_` 开头），以及一个已授权给该集成的「问答汇总」页面 |
| 操作系统 | 在 Ubuntu 24.04 上完整验证过；macOS、Windows 没有测试过 |
| 网络 | 安装依赖时访问 PyPI；运行时访问 `api.notion.com` |

## 安装

### 第 1 步：安装 Skill（二选一）

**A. 装到本机 Claude Code（推荐）**

```bash
git clone https://github.com/shenchuangwl/AI-to-Notion.git
mkdir -p ~/.claude/skills
cp -r AI-to-Notion/skills/notion-project-sync ~/.claude/skills/
```

打开新的 Claude Code 会话，运行 `/skills`，列表里应该能看到 `notion-project-sync`。

**B. 上传到 claude.ai 账户（多台电脑共用）**

1. 在仓库里运行 `python3 tools/build_zip.py`，生成 `dist/notion-project-sync.zip`。如果 [Releases](https://github.com/shenchuangwl/AI-to-Notion/releases) 里已经有这个文件，也可以直接下载。
2. claude.ai →「Customize → Skills」→ `+` →「Create skill」→「Upload a skill」，选这个 zip。如果已经上传过旧版本，先删掉旧的再上传。
3. 用同一个 claude.ai 账户登录的 Claude Code 会把它同步到 `~/.claude/skills/synced/`，名字是 `anthropic-skills:notion-project-sync`。

> 两种方式同时用时，本机 `~/.claude/skills/` 里的版本占用短名 `/notion-project-sync`，账户版本只能用全名调用。更新 Skill 后，两边都要更新。

### 第 2 步：准备 Notion（每个工作区一次）

1. 打开 Notion 集成管理页面（https://www.notion.so/profile/integrations ，新版界面叫开发者门户「Connections」），新建一个**内部集成**。工作区选「问答汇总」所在的那个，然后复制密钥。
2. 打开（或新建）一个页面作为「问答汇总」，点右上角 `•••` →（`More` →）`Connections` → `Add connections`，选刚建的集成。
3. 复制这个页面的链接。

详细说明和截图位置见 [docs/notion-setup.md](docs/notion-setup.md)。

### 第 3 步：装进项目

在项目里对 Claude 说「**给当前项目开启 Notion 问答归档**」，Skill 会运行下面这条命令。也可以自己运行：

```bash
python3 <Skill 目录>/scripts/setup_project.py <项目目录> \
  --parent "<「问答汇总」页面链接>"
```

`<Skill 目录>`：
- 方式 A 是 `~/.claude/skills/notion-project-sync`；
- 方式 B 是 `~/.claude/skills/synced/<账户目录>/notion-project-sync`。

- 本机已经有一个配好的项目时，加 `--env-from <那个项目>/tools/qa_export/.env`，直接复制密钥，不会显示内容。本项目 `.env` 里已经有密钥时不会覆盖，并会提示。
- 没有配好的项目时，安装完在 `<项目>/tools/qa_export/.env` 里填 `NOTION_TOKEN`，然后再运行一次同一条命令完成检查。

装完后重新加载 Claude Code 窗口（VS Code：`Developer: Reload Window`）。hook、`/save-qa`、`/save-req` 和 CLAUDE.md 约定从新会话开始生效。

`setup_project.py` 会做这些事，可以重复执行：

1. 复制工具包到 `<项目>/tools/qa_export/`；`.env`、`config.env`、`RECORD_PROMPT.md`、`tags.json` 不会被覆盖。
2. 建虚拟环境 `.venv` 并装依赖。
3. 填写 `.env`（权限 600）。
4. 运行 `install.py`：
   - 在 `.claude/settings.local.json` 里加入 SessionEnd hook，以及两条 Read 拒绝规则（会话记录、`.env`）。改动前备份一份到 `settings.local.json.bak`。
   - 安装 `/save-qa`、`/save-req` 命令。
   - 在 `CLAUDE.md` 里追加两节约定。
   - 把工具目录、本地副本和本机命令加入 `.gitignore`。还没被 git 跟踪的 `CLAUDE.md` 也会被忽略，因为约定里有本机绝对路径。要提交它，就删掉 `.gitignore` 里的 `/CLAUDE.md`；已被跟踪的 `CLAUDE.md` 不会被忽略，安装时会提示。
5. 检查 Notion 连接。检查没通过时，命令以非 0 退出，并说明原因（密钥无效、页面没授权等）。

## 配置

### `tools/qa_export/.env`（密钥，AI 不读取）

| 变量 | 必填 | 说明 |
|---|---|---|
| `NOTION_TOKEN` | 是 | 内部集成的密钥 |
| `NOTION_PARENT_PAGE_ID` | 是 | 「问答汇总」页面的链接或 32 位 ID |
| `NOTION_REQ_PAGE_ID` | 否 | 记录目录页放在哪个页面下（默认同上） |
| `NOTION_REQ_DIR_ID` | 自动 | 记录目录页 ID，第一次写记录时自动填；目标页面改了以后，会自动换到新位置下的目录页 |
| `NOTION_CODE_PARENT_PAGE_ID` | 否 | `code_sync.py` 的代码页放在哪个页面下（默认同 `NOTION_PARENT_PAGE_ID`） |

### `tools/qa_export/config.env`（项目配置，可直接修改）

| 变量 | 默认 | 说明 |
|---|---|---|
| `REQ_DIR_TITLE` | `<项目名> · 需求与问题记录` | 记录目录页标题（只在新建目录页时使用，之后可以在 Notion 里直接改名） |
| `REQ_SCOPE` | `本项目` | 记录范围的说明，例如「web/ 子目录」 |
| `REQ_MODULES` | `前端、后端、数据、接口、部署运维、测试、文档、其他` | 记录可选的模块（逗号或顿号分隔，模块名里不要用 `/`） |
| `REQ_MODULE_ALIASES` | 空 | 模块别名，格式为 `别名=模块`，多个用逗号分隔，例如 `api=接口,ui=前端` |
| `REQ_PROMPT_FILE` | `RECORD_PROMPT.md` | 记录约定文件名（CLAUDE.md 用 `@` 引入） |
| `QA_LOCAL_DIR` / `REQ_LOCAL_DIR` | `docs/qa-logs` / `docs/req-logs` | 本地副本目录 |

每行写成 `名称=值`；注释要单独一行，不能写在值后面。安装命令的 `--dir-title`、`--scope-text`、`--modules`、`--signals`、`--excludes` 只在首次生成这些文件时使用，之后直接改文件。升级时，新版本新增的配置项会自动补到 `config.env` 末尾。

可选：在 `tools/qa_export/` 放一个 `tags.json`（UTF-8 编码），自定义本地副本里的自动标签，格式见 [examples/tags.json](examples/tags.json)。

记录约定 `tools/qa_export/RECORD_PROMPT.md` 在安装时由模板生成。建议在「什么时候记录」一节写清本项目的判断依据，例如哪些目录、端口、专有名词算在范围内。

## 使用方法

### 触发 Skill

Skill 通过 `SKILL.md` 里的 `description` 自动触发，比如这样说：

- 「给当前项目开启 Notion 问答归档」「在这个项目里装一下 Notion 同步」
- 「存一下问答」「同步到 Notion」
- 「记一下这个需求 / 问题」
- 「完整保存这次对话」「按 Hermes 范式保存」

也可以直接调用：`/notion-project-sync`（本机 Skill），或 `/anthropic-skills:notion-project-sync`（账户 Skill）。

### 斜杠命令（装进项目后才有）

| 命令 | 参数 | 作用 |
|---|---|---|
| `/save-qa [标题]` | 可选：页面标题，不填由 AI 拟定 | 立即同步本项目的问答，并给本次会话的页面起标题（保留编号） |
| `/save-req [提示]` | 可选：要记录什么 | 把本次对话里的需求 / 问题 / 决策整理成记录 |

### 脚本参数

`PY=tools/qa_export/.venv/bin/python`，在项目根目录运行。所有脚本都支持 `--help`。

| 脚本 | 常用参数 |
|---|---|
| `setup_project.py [项目目录]` | `--parent 页面链接`、`--env-from 路径`、`--no-records`、`--dry-run`；`--dir-title`、`--scope-text`、`--modules`、`--signals`、`--excludes`（只在首次安装时生效） |
| `$PY tools/qa_export/qa_to_notion.py` | 不带参数：补传 / 重跑（可重复）；`--dry-run`：只统计（显示「待上传」轮数）、写本地副本；`--check`；`--title 标题`；`--retitle`；`--rebuild-stale` / `--rebuild-all`（加 `--dry-run` 先列出会重建和会跳过的页面）；`--full`：保留中间过程文字 |
| `$PY tools/qa_export/record_to_notion.py` | `--file 文件` 或 `--file -`（标准输入）；`--find 关键词`；`--list`；`--check`；`--flush`；`--dry-run`；`--force-new` |
| `$PY tools/qa_export/doc_to_notion.py` | `--file 文件`，配合 `--parent 页面 [--title 标题]` 新建子页面，或 `--page 页面 [--top]` 写入已有页面（`--top`：插到第一个块之后）；`--dry-run` |
| `$PY tools/qa_export/code_sync.py` | `路径…`、`--ext .py .md`、`--exclude 目录`、`--dry-run`。可选功能，把代码文件同步成页面；不同步 `.env`、`config.env`、点文件和本地副本，上传前打码 |

### 输入输出示例

**写一条记录**（这类内容通常由 AI 按约定自动生成；字段和模板见 `RECORD_PROMPT.md`，更多示例在 [examples/](examples/)）：

```bash
$PY tools/qa_export/record_to_notion.py --file - <<'REC_EOF'
---
类型: 问题
标题: 登录接口在高并发下偶发 502
模块: 后端
状态: 进行中
级别: 高
文件: server/auth/login.py
---
## 现象与影响
压测 200 并发时约 1% 请求返回 502，用户需要重新登录。只影响登录，其他接口正常。
## 根因
数据库连接池上限为 10，排队超过 5 秒后网关直接返回 502。
## 处理
连接池上限改为 50，并在排队超时时记录日志。
## 验证
压测 200 并发 10 分钟，没有出现 502。没有验证：生产环境的真实流量。
## 遗留与后续
- [ ] 上线后观察一周错误率
REC_EOF
```

输出（链接为示意；第一次写记录时还会先创建目录页）：

```
已新建 BUG-20261129-01「【问题】登录接口在高并发下偶发 502」→ https://www.notion.so/…
```

只校验、不上传：加 `--dry-run`，输出类似 `[校验通过] 新建 ｜ 类型：问题 ｜ 状态：进行中 ｜ 模块：后端 ｜ 标题：登录接口在高并发下偶发 502 ｜ 正文 198 字`。

**同步并起标题**：在对话中运行 `/save-qa 登录接口 502 排查`，输出类似：

```
新增 2 轮：a1b2c3d4 → 《17. 登录接口 502 排查》 https://www.notion.so/…
```

**完整记录文档**：先预览，确认后再写入：

```bash
$PY tools/qa_export/doc_to_notion.py --file <你的文档>.md --parent "<页面链接>" --dry-run   # 示例文档见本仓库 examples/full-record-doc.md
```

```
# 写入预览
- 动作：新建子页面《登录接口 502：实现过程、完整记录与 Skill 范式》
- 目标：<页面 ID>
- 内容：32 个块，分 1 次写入；打码 0 处
- 小节：上半部分：完整实现过程记录 / 一、问题背景 / 二、用户原始提示词 / 三、初始诊断 / …
（预览，未写入）
```

## 完整使用示例

下面是从零开始的一遍完整流程（2026-11-29 在一个新建的空项目里实际跑过）：

1. **装 Skill**：见「安装」第 1 步，例如 `mkdir -p ~/.claude/skills && cp -r AI-to-Notion/skills/notion-project-sync ~/.claude/skills/`。
2. **在新项目里开启归档**：在 Claude Code 里说：

   > 请给当前项目开启 Notion 问答自动归档，以及需求 / 问题 / 决策记录。Notion 凭据从 `<已配好的项目>/tools/qa_export/.env` 复制，「问答汇总」用这个页面：`<链接>`。记录模块用「前端、后端、测试、其他」。

   Claude 加载 Skill，运行 `setup_project.py`，然后报告两项检查都通过、记录目录页会在第一次写记录时创建，并提醒你重新加载窗口。
3. **正常开发**：比如说「我们确定一个需求：加一个导出为 Markdown 的按钮……请记下来」。Claude 会先用 `--find` 查重，再写入记录，并在回答末尾加一行：

   ```
   📌 已记录：REQ-20261129-01「新增「导出为 Markdown」按钮」→ https://www.notion.so/…
   ```
4. **会话结束**：hook 在后台把这次问答写成「问答汇总 / N. 主题」，日志在 `~/.claude/qa_notion.log`。
5. **在 Notion 里查看**：归档页和记录页的样子见 [docs/page-format.md](docs/page-format.md)。

## 常见问题与故障排查

| 现象 | 原因 | 处理 |
|---|---|---|
| `--check` 报「密钥无效（unauthorized）」 | `NOTION_TOKEN` 填错或已被重新生成 | 在 Notion 集成管理页面重新复制密钥，填进 `.env` |
| 脚本报「找不到页面（object_not_found）」 | 页面没有授权给你的内部集成，或页面不在集成所属的工作区 | 在页面 `•••` → `Connections` 里加上集成；内部集成只能访问创建它的那个工作区 |
| claude.ai 网页版（Notion 连接器）读不到这些页面，返回 404 | Notion 连接器按你本人的权限访问，但**一次只连一个工作区**；页面的 Connections 菜单对它不起作用 | 在 claude.ai「Customize → Connectors → Notion」断开后重新连接，选页面所在的工作区（会失去原工作区的访问）。日常归档不需要连接器，详见 [docs/notion-setup.md](docs/notion-setup.md) |
| `Notion 未配置完整` / `缺少 NOTION_TOKEN` | `.env` 没填 | 填写 `.env`，或用 `--env-from` 复制 |
| 会话结束后没有归档 | 没重新加载窗口；VS Code 被强制关闭时 SessionEnd 可能不触发 | 重新加载窗口；运行 `/save-qa` 补齐；看 `~/.claude/qa_notion.log` |
| `记录未保存，请修改后重试` | 字段不合格（类型、模块不在可选范围等） | 按提示改正后重试；可选模块在 `config.env` 的 `REQ_MODULES` |
| `已暂存` | Notion 暂时不可用 | 恢复后运行 `record_to_notion.py --flush` |
| 安装时报 `工具包不完整` | Skill 目录缺文件（例如上传时丢了文件） | 重新复制或上传完整的 Skill；本仓库不使用以 `.` 开头的文件，因为 claude.ai 上传时会丢掉它们 |
| `/skills` 里有两个 notion-project-sync | 本机和账户各有一份 | 本机版本占用短名；保留一份即可，或保证两份内容一致 |
| 重建命令跳过了一些页面 | 会话文件已被 Claude Code 清理（默认约 30 天）、页面含手动内容，或属于别的项目 | 这是保护，不是错误；这些页面不会被改动 |
| 创建虚拟环境失败 | 系统没有 `venv` 模块 | Ubuntu：`sudo apt install python3-venv`，然后重新运行安装命令（失败时留下的半成品会被自动清理或重建） |
| 想先看重建会动哪些页面 | — | `qa_to_notion.py --rebuild-all --dry-run` 只列出会重建和会跳过的页面，不做改动 |

## 限制与未验证事项

- **只支持 Claude Code 的会话记录**：Codex 等其他工具的会话格式不同，目前没有实现。
- **只写普通页面**：不建数据库，也不上传附件（这是设计选择）。
- **没有测试过**：macOS、Windows，以及通过 Notion 连接器（claude.ai 网页版）写入的路径。
- **依赖 Claude Code 会话记录的内部格式**：Claude Code 升级后，解析规则可能需要调整（有离线测试覆盖已知格式）。

## 贡献

欢迎提 Issue 和 Pull Request，开发流程、测试和提交规范见 [CONTRIBUTING.md](CONTRIBUTING.md)。安全问题请按 [SECURITY.md](SECURITY.md) 私下报告，不要公开提交。

```bash
python3 tests/run_all.py          # 离线测试（装了 notion-client 时会多跑安装测试）
python3 tools/build_zip.py        # 规范检查 + 打包
```

## 许可证

[Apache License 2.0](LICENSE) © 2026 shenchuangwl
