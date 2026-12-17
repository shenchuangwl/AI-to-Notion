# AI-to-Notion · notion-project-sync

[![CI](https://github.com/shenchuangwl/AI-to-Notion/actions/workflows/ci.yml/badge.svg)](https://github.com/shenchuangwl/AI-to-Notion/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

把 **Claude Code**、**Codex** 等 AI 编程工具里的开发问答、需求 / 问题 / 决策记录和整理好的文档，自动写成 **Notion 普通页面**（不用数据库），方便 Notion 再同步到 Obsidian，也方便以后交给 AI 阅读。

本仓库是一个符合 [Agent Skills 规范](https://agentskills.io/specification) 的 Skill：`notion-project-sync`。装好 Skill 后，在任意项目里对 AI 说「给当前项目开启 Notion 问答归档」，它会把一套本地脚本装进项目，之后每次会话结束都会自动归档。

> English summary: an Agent Skill that archives each session's prompts and final answers (Claude Code and Codex), plus requirement / issue / decision records and full write-ups (any agent that can run shell and Python), into plain Notion pages through local scripts and a Notion internal integration. The Notion token stays in a local `.env` that the AI is instructed not to read, and raw transcripts are parsed only by the scripts (the record and doc scripts take only the model name and thinking flag of the current Claude Code session's latest reply, for the model label).

---

## 目录

- [功能特性](#功能特性)
- [支持的工具](#支持的工具)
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
| **问答自动归档** | Claude Code 和 Codex：会话结束时由 SessionEnd hook 在后台运行，把「你的问题 + AI 的最终回答」写进「问答汇总 / N. 主题」页面。每个会话一页，编号自动递增；续接（resume）的会话写回原来那一页 |
| **只保存该保存的** | 不保存思考过程、工具调用、命令输出、系统注入内容、子代理对话，以及 Codex 被别的程序当作 MCP 服务时的会话；工作中途补发的消息标为【补充】 |
| **保留排版** | 回答里的标题、表格（Notion 原生表格）、代码块（带语言）、两级列表（更深的层级并入第二级）、待办都原样保留 |
| **统一版式** | 记录和文档也按问答页一轮的样子排：空行、50 个「—」的分隔线、粗斜体的模型标识（取当前 Claude Code 会话的模型，读不到就不加），见 [docs/page-format.md](docs/page-format.md) |
| **需求 / 问题 / 决策记录** | 按项目 `CLAUDE.md`（Claude Code）或 `AGENTS.md`（Codex 等）里的约定，AI 在回答前调用脚本写记录：一条一页，自动编号（如 `REQ-20261129-01`），先查重，更新时追加进展 |
| **完整记录文档** | 「Hermes 两段式」：上半部分写实现过程，下半部分写代码 / 命令 / Skill 范式。写成普通页面，写入前先预览 |
| **多项目复用** | 一条命令装进任意项目，记录范围、模块、目录页标题按项目配置；多个项目可以共用一个「问答汇总」，也可以各用各的 |
| **增量与可恢复** | 已上传的轮次不会重复；上传中途失败，下次从断点续传；页面被删后按原编号重建 |
| **安全** | Notion 密钥只放在本地 `.env` 里，约定 AI 不读取（Claude Code 还会写入 Read 拒绝规则）；原始会话记录只由脚本读取（记录和文档脚本只取当前会话的模型名和有没有思考）；写入前自动给 API Key、令牌、私钥、JWT、链接里的密码等打码（限制见 [SECURITY.md](SECURITY.md)） |
| **本地副本** | 每个会话同时写一份 Markdown 到 `docs/qa-logs/`，方便 `grep`；这个目录会被加入 `.gitignore` |

## 支持的工具

Skill 本身是一个普通目录（`SKILL.md` + 脚本），任何支持 Agent Skills、能运行 shell 和 Python 的工具都能加载。各工具能用的功能不同：

| 工具 | Skill 放在 | 安装参数 | 问答自动归档 | 记录 / 完整记录文档 | 验证情况 |
|---|---|---|---|---|---|
| Claude Code（CLI、VS Code） | `~/.claude/skills/` | `--agent claude` | ✅ SessionEnd hook、`/save-qa` | ✅ 约定写在 `CLAUDE.md`，有 `/save-req` | 新项目端到端实测通过（Ubuntu） |
| Codex（CLI、IDE 扩展） | `~/.agents/skills/` 或 `<仓库>/.agents/skills/` | `--agent codex` | ✅ `.codex/hooks.json` 的 SessionEnd hook（项目和 hook 都要先信任） | ✅ 约定写在 `AGENTS.md` | `codex exec` 新项目端到端实测通过（0.172，Ubuntu）；IDE 扩展未单独测试 |
| 其他支持 Agent Skills 的工具 | 该工具读取 Skill 的目录（见它的文档） | `--agent other` | ❌ 没有 | ✅ 约定写在 `AGENTS.md` | 只有离线测试 |
| claude.ai 网页版 | 上传 zip | 不安装 | ❌ 网页版不能运行本地脚本 | 只能改用 Notion 连接器（未验证） | 上传后同步到 Claude Code 的版本已核对一致 |

一个项目同时用几个工具时，参数用逗号连写，例如 `--agent claude,codex`。

## 工作原理

```
会话结束 ──SessionEnd hook──▶ qa_to_notion.py（后台运行，不经过 AI）
                                ├─ 读取会话记录（只取白名单内容）：
                                │    Claude Code  ~/.claude/projects/<项目>/<会话>.jsonl
                                │    Codex        ~/.codex/sessions/**/rollout-*.jsonl（含 archived_sessions）
                                ├─ 写本地副本 docs/qa-logs/
                                └─ 增量追加到 Notion「问答汇总 / N. 主题」

AI 在对话中 ──按 CLAUDE.md / AGENTS.md 约定──▶ record_to_notion.py → 「问答汇总 / <项目> · 需求与问题记录 / N. 【需求】…」
用户要完整记录 ─────────────────────────────▶ doc_to_notion.py    → 指定页面下的新页面（先 --dry-run 预览）
```

记录和文档按问答页的版式写，带模型标识。为此 `record_to_notion.py`、`doc_to_notion.py` 会读当前 Claude Code 会话的会话记录，只取最近一轮回复的模型名和有没有思考；写出去的只有生成的模型标识，会话记录里的其他内容都不写出。记录写「模型: 无」、文档加 `--label none`（或写明模型）就不读。

脚本在哪里运行取决于安装方式（见「安装」第 3 步）：按项目安装时在 `<项目>/tools/qa_export/`，集中安装时就在本仓库的 `skills/notion-project-sync/kit/`（带 `--home <配置目录>`）。

脚本通过 Notion REST API（固定版本 `2022-06-28`）和你自己创建的 Notion **内部集成**写入。不依赖 Notion MCP，也不依赖 Claude 的 Notion 连接器。Codex 的会话按每轮的用户消息和 `task_complete` 里的最终回答整理（被中断且没续跑的一轮，用已给出的最后一条非过程说明的回复），子代理的会话、Codex 被别的程序当作 MCP 服务调用时的会话（提问来自那个程序，不是用户）不归档，详见 [docs/how-it-works.md](docs/how-it-works.md)。

## 目录结构

```
AI-to-Notion/
├── skills/
│   └── notion-project-sync/          # Skill 本体：整个目录复制到工具的 Skill 目录即可使用
│       ├── SKILL.md                  # Skill 说明（触发条件、规则、流程）
│       ├── scripts/
│       │   └── setup_project.py      # 把工具包装进项目，或升级已装的版本
│       └── kit/                      # 工具包：集中安装时直接在这里运行；按项目安装时复制到 <项目>/tools/qa_export/
│           ├── qa_to_notion.py       # 问答归档（hook、补传、改标题、重建）
│           ├── record_to_notion.py   # 需求 / 问题 / 决策记录
│           ├── doc_to_notion.py      # 完整记录文档 / 一次性文档
│           ├── code_sync.py          # 可选：把代码文件同步成 Notion 页面
│           ├── install.py            # 按 --agent 写 hook、斜杠命令、CLAUDE.md / AGENTS.md 约定、.gitignore
│           ├── env.example           # → .env（密钥）
│           ├── config.env.example    # → config.env（项目配置）
│           ├── RECORD_PROMPT.template.md  # → RECORD_PROMPT.md（记录约定）
│           ├── claude_md_*.md、save-*.md  # CLAUDE.md 片段和 /save-qa、/save-req 命令模板
│           ├── requirements.txt      # notion-client==3.1.0
│           └── README.md             # 工具包说明（装进项目后随附）
├── docs/
│   ├── notion-setup.md               # Notion 集成、页面授权、两种连接方式的区别
│   ├── page-format.md                # 归档页、记录页、文档在 Notion 里的样子（统一版式）
│   └── how-it-works.md               # 数据流、状态文件、安全设计
├── examples/                         # 记录、完整记录文档、配置文件示例
├── tests/                            # 离线测试（不访问网络和 Notion）
├── tools/build_zip.py                # 规范检查 + 打包 claude.ai 上传用的 zip
├── .github/                          # CI、Issue / PR 模板
├── projects/、.venv/                 # 集中安装时在本机生成：每个项目的配置和密钥、共用的运行环境（已在 .gitignore 里，不会提交）
├── CHANGELOG.md  CONTRIBUTING.md  SECURITY.md  LICENSE
└── README.md
```

## 环境要求

| 项目 | 要求 |
|---|---|
| Claude Code | CLI 或 VS Code 扩展；开发和验证时用的是 2.1.332。账户 Skill 同步需要 2.1.273 或更新，并用 claude.ai 账户登录 |
| Codex | 需要支持 hooks 的版本（hooks 默认开启，`[features] hooks = false` 会关掉）；会话格式按 0.155～0.172 的记录核对过 |
| Python | 3.10 及以上（全部离线测试在 3.10、3.11、3.12、3.13、3.14 上跑过）；需要 `venv` 模块（Ubuntu：`sudo apt install python3-venv`） |
| 依赖 | `notion-client==3.1.0`，安装时自动装进虚拟环境：按项目安装是 `tools/qa_export/.venv`，集中安装共用 `<中央目录>/.venv` |
| Notion | 一个 Notion 账户、一个内部集成（密钥 `ntn_` 开头），以及一个已授权给该集成的「问答汇总」页面 |
| 操作系统 | 在 Ubuntu 24.04 上完整验证过；macOS、Windows 没有测试过 |
| 网络 | 安装依赖时访问 PyPI；运行时访问 `api.notion.com` |

## 安装

### 第 1 步：安装 Skill（按你用的工具选）

**A. Claude Code**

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

> A、B 同时用时，本机 `~/.claude/skills/` 里的版本占用短名 `/notion-project-sync`，账户版本只能用全名调用。更新 Skill 后，两边都要更新。

**C. Codex**

```bash
git clone https://github.com/shenchuangwl/AI-to-Notion.git
mkdir -p ~/.agents/skills
cp -r AI-to-Notion/skills/notion-project-sync ~/.agents/skills/
```

重启 Codex，运行 `/skills`，列表里应该能看到 `notion-project-sync`。只想在某个仓库里用时，放到 `<仓库>/.agents/skills/`。同一台电脑上 Claude Code 也装了时，可以用软链接共用一份：`ln -s ~/.claude/skills/notion-project-sync ~/.agents/skills/notion-project-sync`（Codex 会跟随软链接）。

**D. 其他支持 Agent Skills 的工具**

把 `skills/notion-project-sync` 整个目录复制到该工具读取 Skill 的目录（以它的文档为准），第 3 步用 `--agent other`。

### 第 2 步：准备 Notion（每个工作区一次）

1. 打开 Notion 集成管理页面（https://www.notion.so/profile/integrations ，新版界面叫开发者门户「Connections」），新建一个**内部集成**。工作区选「问答汇总」所在的那个，然后复制密钥。
2. 打开（或新建）一个页面作为「问答汇总」，点右上角 `•••` →（`More` →）`Connections` → `Add connections`，选刚建的集成。
3. 复制这个页面的链接。

详细说明和截图位置见 [docs/notion-setup.md](docs/notion-setup.md)。

### 第 3 步：选安装方式（集中安装 / 按项目安装）

| | 集中安装（多个项目时推荐） | 按项目安装 |
|---|---|---|
| 代码 | 只有一份：仓库克隆里的 `skills/notion-project-sync/kit/` | 每个项目复制一份到 `<项目>/tools/qa_export/` |
| 运行环境 | 共用 `<中央目录>/.venv` | 每个项目一个 `.venv` |
| 项目的配置和密钥 | `<中央目录>/projects/<项目名>/`（不进 git） | `<项目>/tools/qa_export/` |
| 项目里留下的 | 只有 hook、`/save-qa` 等命令、CLAUDE.md / AGENTS.md 约定 | 再加上整个工具目录 |
| 升级 | 在中央目录 `git pull`，所有项目一起升级 | 每个项目重新运行安装命令 |

`<中央目录>` 是这个仓库的一个克隆。集中安装的准备工作（每台电脑一次）：

```bash
git clone https://github.com/shenchuangwl/AI-to-Notion.git <中央目录>     # 例如 ~/AI_to_Notion
mkdir -p <中央目录>/projects                                               # 有这个目录，安装时默认集中安装
ln -s <中央目录>/skills/notion-project-sync ~/.claude/skills/notion-project-sync   # Claude Code
ln -s <中央目录>/skills/notion-project-sync ~/.agents/skills/notion-project-sync   # Codex（可选）
```

如果第 1 步已经用 `cp -r` 复制过，先删掉那份副本再建软链接：`rm -rf ~/.claude/skills/notion-project-sync ~/.agents/skills/notion-project-sync`。否则 `ln -s` 会把链接建在副本里面，生效的仍然是旧副本。

这样所有项目、所有工具用的都是同一份 Skill 和同一份代码。`setup_project.py --list` 列出所有集中安装的项目；项目移动或改名后，在新位置重新运行一次安装命令即可。没有 `projects/` 目录，或 Skill 不在仓库克隆里（例如复制到 `~/.claude/skills/`、从 claude.ai 同步下来）时，自动按项目安装。

**从按项目安装迁移**：对已经按项目安装的项目，运行 `setup_project.py <项目> --layout shared`，最好先加 `--dry-run` 看计划。迁移会做这些事：
- 把 `.env`、`config.env`、记录约定等配置搬到 `<中央目录>/projects/<项目名>/`；
- 把项目里 hook、命令、CLAUDE.md 中的旧路径改成新的；
- 删掉 `<项目>/tools/qa_export/`；
- 改动前的文件备份在配置目录的 `migration-backup/` 里。

### 第 4 步：装进项目

在项目里对 AI 说「**给当前项目开启 Notion 问答归档**」，Skill 会运行下面这条命令。也可以自己运行：

```bash
python3 <Skill 目录>/scripts/setup_project.py <项目目录> --agent claude \
  --parent "<「问答汇总」页面链接>"
```

`--agent`：`claude`（默认）、`codex`、`other`，可以用逗号连写。不写时沿用这个项目上次安装时的选择。`--layout shared|project` 指定安装方式（不写时自动选，见第 3 步）。`--status` 查看某个项目装在哪里、该用什么命令。

`<Skill 目录>`：
- 方式 A 是 `~/.claude/skills/notion-project-sync`；
- 方式 B 是 `~/.claude/skills/synced/<账户目录>/notion-project-sync`；
- 方式 C 是 `~/.agents/skills/notion-project-sync`。

- 本机已经有一个配好的项目时，加 `--env-from <那个项目的配置目录>/.env`，直接复制密钥，不会显示内容。本项目 `.env` 里已经有密钥时不会覆盖，并会提示。
- 没有配好的项目时，安装完在配置目录的 `.env` 里填 `NOTION_TOKEN`（路径见安装输出），然后再运行一次同一条命令完成检查。
- 集中安装时，记录约定的原文会写进项目的 `CLAUDE.md`。原因是 Claude Code 在无界面运行时不加载项目外的 `@` 引入，实测过。改了 `<配置目录>/RECORD_PROMPT.md` 之后，要再运行一次安装命令，`CLAUDE.md` 里那一节才会同步。

装完后，从新会话开始生效：
- **Claude Code**：重新加载窗口（VS Code：`Developer: Reload Window`）。hook、`/save-qa`、`/save-req` 和 CLAUDE.md 约定随之生效。
- **Codex**：两步信任，缺一步 hook 都不会运行。
  1. **信任项目**：第一次在这个项目里打开 Codex 时，答应「信任这个目录」的提示（非交互运行时用 `codex exec --trust`）。没有信任的项目，Codex 不加载项目里的 `.codex/` 配置。
  2. **信任 hook**：在 Codex 里运行 `/hooks`，审核并信任 `qa_to_notion.py --hook` 这个 SessionEnd hook。hook 内容改了要重新审核。

  Codex 在会话开始时加载 hook：安装所在的那个会话不会被自动归档，在之后的新会话里说一次「存一下问答」就会补上（在安装的那个会话里说，只能补上已经结束的轮次）。Codex 在正常退出、归档会话，或没有客户端连接满 30 分钟时触发 SessionEnd；想马上归档也是说「存一下问答」。
- **其他工具**：约定写在 `AGENTS.md`。工具不读 `AGENTS.md` 时，把其中带 `<!-- notion-project-sync -->` 标记的一节复制到它读取的说明文件里。

在 Codex 等带沙箱的工具里，安装和写 Notion 都要联网（PyPI、`api.notion.com`），还会写 `~/.claude/` 下的归档状态文件（集中安装时还有项目外的 `<中央目录>`）；沙箱默认不允许时，按提示批准在沙箱外运行。

`setup_project.py` 会做这些事，可以重复执行：

1. 按项目安装：复制工具包到 `<项目>/tools/qa_export/`。集中安装：不复制代码，只在 `<中央目录>/projects/<项目名>/` 准备配置。`.env`、`config.env`、`RECORD_PROMPT.md`、`tags.json` 都不会被覆盖。
2. 建虚拟环境并装依赖（集中安装共用 `<中央目录>/.venv`）。
3. 填写 `.env`（权限 600）。
4. 运行 `install.py`，按 `--agent` 安装：
   - `claude`：在 `.claude/settings.local.json` 里加入 SessionEnd hook，以及两条 Read 拒绝规则（会话记录、`.env`），改动前备份到 `settings.local.json.bak`；安装 `/save-qa`、`/save-req` 命令；在 `CLAUDE.md` 里追加两节约定。
   - `codex`：在 `.codex/hooks.json` 里加入 SessionEnd hook（改动前备份到 `hooks.json.bak`）；在 `AGENTS.md` 里写入带标记的一节约定（只更新这一节，其余内容不动）。
   - `other`：只在 `AGENTS.md` 里写入约定。
   - 把工具目录、本地副本和本机文件加入 `.gitignore`。`CLAUDE.md`、`AGENTS.md`、`.codex/hooks.json` 里有本机绝对路径：还没被 git 跟踪时会被忽略，要提交就删掉 `.gitignore` 里对应的一行；已被跟踪的不会被忽略，安装时会提示。
5. 检查 Notion 连接。检查没通过时，命令以非 0 退出，并说明原因（密钥无效、页面没授权等）。

## 配置

配置目录：按项目安装是 `<项目>/tools/qa_export/`，集中安装是 `<中央目录>/projects/<项目名>/`。所有脚本都支持 `--home <配置目录>`，集中安装时命令里都带着它。

### `<配置目录>/.env`（密钥，AI 不读取）

| 变量 | 必填 | 说明 |
|---|---|---|
| `NOTION_TOKEN` | 是 | 内部集成的密钥 |
| `NOTION_PARENT_PAGE_ID` | 是 | 「问答汇总」页面的链接或 32 位 ID |
| `NOTION_REQ_PAGE_ID` | 否 | 记录目录页放在哪个页面下（默认同上） |
| `NOTION_REQ_DIR_ID` | 自动 | 记录目录页 ID，第一次写记录时自动填；目标页面改了以后，会自动换到新位置下的目录页 |
| `NOTION_CODE_PARENT_PAGE_ID` | 否 | `code_sync.py` 的代码页放在哪个页面下（默认同 `NOTION_PARENT_PAGE_ID`） |

### `<配置目录>/config.env`（项目配置，可直接修改）

| 变量 | 默认 | 说明 |
|---|---|---|
| `QA_PROJECT_ROOT` | 空 | 集中安装时由安装程序写入：这份配置属于哪个项目。按项目安装时留空 |
| `QA_AGENTS` | `claude` | 这个项目用哪些工具（`claude`、`codex`、`other`，逗号分隔）。问答自动归档只处理 `claude` 和 `codex` 的会话（hook 也按它过滤）。一般由安装命令的 `--agent` 设置，`--agent` 是整体替换，不是追加 |
| `REQ_DIR_TITLE` | `<项目名> · 需求与问题记录` | 记录目录页标题（只在新建目录页时使用，之后可以在 Notion 里直接改名） |
| `REQ_SCOPE` | `本项目` | 记录范围的说明，例如「web/ 子目录」 |
| `REQ_MODULES` | `前端、后端、数据、接口、部署运维、测试、文档、其他` | 记录可选的模块（逗号或顿号分隔，模块名里不要用 `/`） |
| `REQ_MODULE_ALIASES` | 空 | 模块别名，格式为 `别名=模块`，多个用逗号分隔，例如 `api=接口,ui=前端` |
| `REQ_PROMPT_FILE` | `RECORD_PROMPT.md` | 记录约定文件名（CLAUDE.md 用 `@` 引入；AGENTS.md 里写明让 AI 去读） |
| `QA_LOCAL_DIR` / `REQ_LOCAL_DIR` | `docs/qa-logs` / `docs/req-logs` | 本地副本目录 |

每行写成 `名称=值`；注释要单独一行，不能写在值后面。安装命令的 `--dir-title`、`--scope-text`、`--modules`、`--signals`、`--excludes` 只在首次生成这些文件时使用，之后直接改文件。升级时，新版本新增的配置项会自动补到 `config.env` 末尾。

可选：在配置目录放一个 `tags.json`（UTF-8 编码），自定义本地副本里的自动标签，格式见 [examples/tags.json](examples/tags.json)。

记录约定 `<配置目录>/RECORD_PROMPT.md` 在安装时由模板生成（按项目安装时 CLAUDE.md 用 `@` 引入；集中安装时原文写进 CLAUDE.md，改完要再运行一次安装命令）。建议在「什么时候记录」一节写清本项目的判断依据，例如哪些目录、端口、专有名词算在范围内。升级时它不会被覆盖：新版本模板（工具包里的 `RECORD_PROMPT.template.md`）新增的内容要自己对照补上，例如可选字段「模型」；CLAUDE.md 里问答归档那一节（来自 `claude_md_snippet.md`）同理（见 [CHANGELOG.md](CHANGELOG.md)）。

## 使用方法

### 触发 Skill

Skill 通过 `SKILL.md` 里的 `description` 自动触发，比如这样说：

- 「给当前项目开启 Notion 问答归档」「在这个项目里装一下 Notion 同步」
- 「存一下问答」「同步到 Notion」
- 「记一下这个需求 / 问题」
- 「完整保存这次对话」「按 Hermes 范式保存」

也可以直接调用：Claude Code 用 `/notion-project-sync`（本机 Skill）或 `/anthropic-skills:notion-project-sync`（账户 Skill）；Codex 在提示里写 `$notion-project-sync`。

### 斜杠命令（Claude Code，装进项目后才有）

| 命令 | 参数 | 作用 |
|---|---|---|
| `/save-qa [标题]` | 可选：页面标题，不填由 AI 拟定 | 立即同步本项目的问答，并给本次会话的页面起标题（保留编号） |
| `/save-req [提示]` | 可选：要记录什么 | 把本次对话里的需求 / 问题 / 决策整理成记录 |

Codex 没有这两个命令：说「存一下问答」，AI 会按 `AGENTS.md` 运行 `$QA --current codex --title "<标题>"`；说「记一下」时按记录约定写入。

### 脚本参数

下面的 `$QA`、`$REC`、`$DOC`、`$CODE` 指 `setup_project.py <项目> --status` 给出的命令（项目的 CLAUDE.md / AGENTS.md 里也写着）。按项目安装时形如 `tools/qa_export/.venv/bin/python tools/qa_export/qa_to_notion.py`；集中安装时形如 `<中央目录>/.venv/bin/python <中央目录>/skills/notion-project-sync/kit/qa_to_notion.py --home <配置目录>`。所有脚本都支持 `--help`。

| 脚本 | 常用参数 |
|---|---|
| `setup_project.py [项目目录]` | `--status`（看装在哪里、用什么命令）、`--layout shared\|project`、`--agent claude,codex,other`、`--parent 页面链接`、`--env-from 路径`、`--no-records`、`--dry-run`；`--dir-title`、`--scope-text`、`--modules`、`--signals`、`--excludes`（只在首次安装时生效） |
| `$QA`（qa_to_notion.py） | 不带参数：补传 / 重跑（可重复）；`--dry-run`：只统计（显示「待上传」轮数）、写本地副本；`--check`；`--title 标题`（Codex 里配 `--current codex`：当前会话 = 本项目最近更新的 Codex 会话）；`--retitle`；`--rebuild-stale` / `--rebuild-all`（加 `--dry-run` 先列出会重建和会跳过的页面）；`--full`：保留中间过程文字 |
| `$REC`（record_to_notion.py） | `--file 文件` 或 `--file -`（标准输入）；`--find 关键词`；`--list`；`--check`；`--flush`；`--dry-run`；`--force-new`。记录的字段区可选「模型」：不写时取当前 Claude Code 会话的模型，写「无」不加；在子代理、工作流或从 Claude Code 里启动的其他程序（如 Codex）里写记录时要写明 |
| `$DOC`（doc_to_notion.py） | `--file 文件`，配合 `--parent 页面 [--title 标题]` 新建子页面，或 `--page 页面 [--top]` 写入已有页面（`--top`：插到页面最前面；请求被拒绝时改为插在第一个块之后；写完读回核对顺序，不一致时以非 0 退出）；`--plain`：按原样转换，不加版式；`--label auto\|none\|<模型>`：模型标识（默认 `auto`，取当前 Claude Code 会话的模型；内容开头自带的优先）；`--dry-run` |
| `$CODE`（code_sync.py） | `路径…`、`--ext .py .md`、`--exclude 目录`、`--dry-run`。可选功能，把代码文件同步成页面；不同步 `.env`、`config.env`、点文件和本地副本，上传前打码 |

### 输入输出示例

**写一条记录**（这类内容通常由 AI 按约定自动生成；字段和模板见 `RECORD_PROMPT.md`，更多示例在 [examples/](examples/)）：

```bash
$REC --file - <<'REC_EOF'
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
$DOC --file <你的文档>.md --parent "<页面链接>" --dry-run   # 示例文档见本仓库 examples/full-record-doc.md
```

```
# 写入预览
- 动作：新建子页面《登录接口 502：实现过程、完整记录与 Skill 范式》
- 目标：0123456789abcdef0123456789abcdef
- 内容：52 个块，分 1 次写入；打码 0 处
- 版式：文档版式；模型标识：Claude-Claude Opus 5.5 (Thinking)
- 小节：上半部分：完整实现过程记录 / 一、问题背景 / 二、用户原始提示词 / 三、初始诊断 / 四、日志与现状分析 / 五、根因判断 / 六、方案决策 / 七、执行过程 / 八、验证结果 / 下半部分：完整代码实现 / 命令过程 / Skill 范式 / 一、完整命令 / 二、AI 详细解答 …
（预览，未写入）
```

这是示例文档在 Claude Code 会话里预览的输出：最近一轮回复的模型是 Claude Opus 5.5，有思考；页面 ID 是示意。读不到会话模型或加 `--label none` 时是 47 个块，模型标识显示「无（读不到会话模型或指定不加）」；加 `--plain` 是 32 个块，版式显示「原样转换」。

## 完整使用示例

下面是从零开始的一遍完整流程（2026-11-29 在一个新建的空项目里实际跑过）：

1. **装 Skill**：见「安装」第 1 步，例如 `mkdir -p ~/.claude/skills && cp -r AI-to-Notion/skills/notion-project-sync ~/.claude/skills/`。
2. **在新项目里开启归档**：在 Claude Code 里说：

   > 请给当前项目开启 Notion 问答自动归档，以及需求 / 问题 / 决策记录。Notion 凭据从 `<已配好的项目的配置目录>/.env` 复制，「问答汇总」用这个页面：`<链接>`。记录模块用「前端、后端、测试、其他」。

   Claude 加载 Skill，运行 `setup_project.py`，然后报告两项检查都通过、记录目录页会在第一次写记录时创建，并提醒你重新加载窗口。
3. **正常开发**：比如说「我们确定一个需求：加一个导出为 Markdown 的按钮……请记下来」。Claude 会先用 `--find` 查重，再写入记录，并在回答末尾加一行：

   ```
   📌 已记录：REQ-20261129-01「新增「导出为 Markdown」按钮」→ https://www.notion.so/…
   ```
4. **会话结束**：hook 在后台把这次问答写成「问答汇总 / N. 主题」，日志在 `~/.claude/qa_notion.log`。
5. **在 Notion 里查看**：归档页、记录页和文档的样子见 [docs/page-format.md](docs/page-format.md)。

## 常见问题与故障排查

| 现象 | 原因 | 处理 |
|---|---|---|
| `--check` 报「密钥无效（unauthorized）」 | `NOTION_TOKEN` 填错或已被重新生成 | 在 Notion 集成管理页面重新复制密钥，填进 `.env` |
| 脚本报「找不到页面（object_not_found）」 | 页面没有授权给你的内部集成，或页面不在集成所属的工作区 | 在页面 `•••` → `Connections` 里加上集成；内部集成只能访问创建它的那个工作区 |
| claude.ai 网页版（Notion 连接器）读不到这些页面，返回 404 | Notion 连接器按你本人的权限访问，但**一次只连一个工作区**；页面的 Connections 菜单对它不起作用 | 在 claude.ai「Customize → Connectors → Notion」断开后重新连接，选页面所在的工作区（会失去原工作区的访问）。日常归档不需要连接器，详见 [docs/notion-setup.md](docs/notion-setup.md) |
| `Notion 未配置完整` / `缺少 NOTION_TOKEN` | `.env` 没填 | 填写 `.env`，或用 `--env-from` 复制 |
| 会话结束后没有归档（Claude Code） | 没重新加载窗口；VS Code 被强制关闭时 SessionEnd 可能不触发 | 重新加载窗口；运行 `/save-qa` 补齐；看 `~/.claude/qa_notion.log` |
| 会话结束后没有归档（Codex） | 项目没有被信任（`codex exec` 会提示「Untrusted project-local configuration is disabled」）、hook 还没在 `/hooks` 里信任，或 hooks 被关掉 | 信任项目（交互式打开时答应提示，或 `codex exec --trust`），再在 `/hooks` 里信任 hook；检查 `~/.codex/config.toml` 没有 `hooks = false`；用 `qa_to_notion.py --current codex --title …` 补齐；看 `~/.claude/qa_notion.log` |
| Codex 里运行脚本报网络错误，或写不了 `~/.claude/` | Codex 沙箱默认不联网，只能写项目目录 | 批准这条命令在沙箱外运行 |
| Codex 升级后归档的轮数变少 | OpenAI 说明 Codex 的会话记录格式不是稳定接口 | 用 `$QA --dry-run` 看解析出的轮数；请提 Issue，附上 Codex 版本号 |
| `记录未保存，请修改后重试` | 字段不合格（类型、模块不在可选范围等） | 按提示改正后重试；可选模块在 `config.env` 的 `REQ_MODULES` |
| `已暂存` | Notion 暂时不可用 | 恢复后运行 `$REC --flush` |
| `模型「…」认不出` / `--label「…」认不出` | 模型的写法认不出，脚本不猜 | 写成 `Claude Opus 5.5`、`claude-opus-5-5`、`gpt-5.5`，或写「无」/ `--label none` |
| 记录或文档上没有模型标识 | 读不到当前会话的模型：不在 Claude Code 里运行（例如在 Codex 里）、运行环境读不到会话记录、当前这一轮还没有回复；或者写了「模型: 无」/ `--label none`，或用了 `--plain` | 需要标识时写明：记录加「模型: …」，文档加 `--label "…"` |
| 记录或文档上的模型标识不是写它的那个模型 | 在子代理、工作流里的代理，或从 Claude Code 里启动的其他程序（例如在 Claude Code 里用命令启动的 Codex）里写的：它们继承主会话的会话号，读到的是主会话的模型 | 写明模型：记录加「模型: …」，文档加 `--label "…"`；不要标识就写「无」/ `--label none` |
| `doc_to_notion.py --top` 报「已写入，但页首顺序和预期不一致」 | 写完读回页首核对时，新块的位置或顺序和预期不一致 | 内容已经写入：到 Notion 核对、手动调整，不要直接重跑 |
| 安装时报 `工具包不完整` | Skill 目录缺文件（例如上传时丢了文件） | 重新复制或上传完整的 Skill；本仓库不使用以 `.` 开头的文件，因为 claude.ai 上传时会丢掉它们 |
| `/skills` 里有两个 notion-project-sync | 本机和账户各有一份 | 本机版本占用短名；保留一份即可，或保证两份内容一致 |
| 重建命令跳过了一些页面 | 会话文件已被清理（Claude Code 默认约 30 天）、页面含手动内容，或属于别的项目 | 这是保护，不是错误；这些页面不会被改动 |
| 创建虚拟环境失败 | 系统没有 `venv` 模块 | Ubuntu：`sudo apt install python3-venv`，然后重新运行安装命令（失败时留下的半成品会被自动清理或重建） |
| 想先看重建会动哪些页面 | — | `$QA --rebuild-all --dry-run` 只列出会重建和会跳过的页面，不做改动 |

## 限制与未验证事项

- **问答自动归档只支持 Claude Code 和 Codex**：其他工具的会话格式和 hook 各不相同，目前没有实现；这些工具可以用记录和完整记录文档功能。
- **Codex 的验证范围**：2026-11-29 在全新项目里用 Codex 0.172（`codex exec`，Ubuntu）实测过：Skill 自动触发 → 选 `--agent codex` 安装 → 写记录 → 「存一下问答」起标题 → 会话结束 hook 自动归档，全部通过。解析规则另有离线测试，并用本机真实的 Codex 会话记录（0.155～0.172，只统计结构和轮数，没有查看内容）核对过。Codex 的 IDE 扩展和桌面版没有单独测试。
- **只写普通页面**：不建数据库，也不上传附件（这是设计选择）。
- **没有测试过**：macOS、Windows，以及通过 Notion 连接器（claude.ai 网页版）写入的路径。
- **依赖会话记录的内部格式**：Claude Code、Codex 升级后，解析规则可能需要调整（有离线测试覆盖已知格式）。
- **自动模型标识只认 Claude Code**：记录和文档脚本靠 `CLAUDE_CODE_SESSION_ID` 找当前会话的会话记录。在 Codex 等工具里读不到，不加标识（从 Claude Code 里启动的会继承这个变量，读到的是 Claude Code 会话的模型）；需要时写明「模型」或 `--label`。

## 贡献

欢迎提 Issue 和 Pull Request，开发流程、测试和提交规范见 [CONTRIBUTING.md](CONTRIBUTING.md)。安全问题请按 [SECURITY.md](SECURITY.md) 私下报告，不要公开提交。

```bash
python3 tests/run_all.py          # 离线测试（装了 notion-client 时会多跑安装测试）
python3 tools/build_zip.py        # 规范检查 + 打包
```

## 许可证

[Apache License 2.0](LICENSE) © 2026 shenchuangwl
