---
name: notion-project-sync
license: Apache-2.0
compatibility: 需要 shell 和 Python 3.10+，能访问 api.notion.com 和 PyPI。问答自动归档支持 Claude Code 和 Codex；其他支持 Agent Skills 的工具可用需求 / 问题 / 决策记录和文档功能。
description: Use when 用户要把 Claude Code、Codex 等 AI 编程工具的项目里的问答、需求 / 问题 / 决策记录或整理好的文档保存、同步、归档到 Notion（会再同步到 Obsidian），要在新项目里开启问答自动归档，或说「存一下问答」「同步到 Notion」「记一下这个需求 / 问题」「完整保存这次对话」「按 Hermes 范式保存」时。
---

# notion-project-sync：AI 编程项目 → Notion 普通页面

本机脚本负责写 Notion。密钥放在工具配置目录的 `.env` 里，AI 不接触；Notion 里只用普通页面，不用数据库。

**两种安装方式**（安装脚本自动选择，`--status` 会告诉你是哪种）：
- **集中安装**：代码只有一份，就是本 Skill 的 `kit/`。每个项目的配置和密钥放在 `<中央目录>/projects/<项目>/`（以下叫「配置目录」）。项目里只有 hook、命令和 CLAUDE.md / AGENTS.md 约定。所有命令都带 `--home <配置目录>`。`<中央目录>` 是本 Skill 所在的仓库克隆（`skills/notion-project-sync` 往上两级）。
- **按项目安装**：工具包复制在 `<项目>/tools/qa_export/`，配置目录就是它。

## 必守规则

1. **只用普通页面**：不建数据库，也不建视图（项目负责人定的，Notion 会同步到 Obsidian，普通页面更简洁）。
2. **不碰密钥和原始记录**：不读、不显示配置目录里的 `.env`；`~/.claude/projects/`、`~/.codex/sessions/`、`~/.codex/archived_sessions/` 下的会话记录只交给脚本处理，不要打开（记录和文档脚本要加模型标识时，自己从当前会话的记录里取模型名，不用你读）。
3. **只用本地脚本写**：脚本可用时只用它写 Notion，不用 curl，也不用 Notion MCP 直接写。
4. **一次性的批量写入先预览**：补传历史、写完整记录文档、重建页面、往已有页面插内容，都先 `--dry-run`，用户确认后再写。`--retitle` 没有预览，用之前先告诉用户：它只改脚本自动起的标题。会话结束时的自动归档，以及项目 CLAUDE.md / AGENTS.md 约定里的自动记录，已经得到授权，不用每次确认。
5. **不编造**：只写确认过的事实，分清已执行、未执行和建议；时间只用可靠来源，拿不准就写「时间未知」。
6. **目标打不开就停下**：遇到 404 / 403，说明原因和办法（见「常见错误」），不要改写到别的位置。
7. **失败如实说**：照实转述脚本给出的原因，不绕过权限或接口限制。

## 第 1 步：确认在哪个工具里、当前项目装没装

| 你运行在 | 安装时用 | 能用的功能 |
|---|---|---|
| Claude Code | `--agent claude` | 问答自动归档（SessionEnd hook）、`/save-qa`、`/save-req`、记录、完整记录文档 |
| Codex | `--agent codex` | 问答自动归档（`.codex/hooks.json`，要在 Codex 里 `/hooks` 信任）、记录、完整记录文档 |
| 其他能运行 shell 和 Python 的 Agent | `--agent other` | 记录、完整记录文档；**没有**问答自动归档 |
| 不能运行本地命令（claude.ai 网页版等） | 不安装 | 见「没有本地脚本时」 |

一个项目用了几个工具时用逗号连写，如 `--agent claude,codex`。

然后运行 `python3 <Skill 目录>/scripts/setup_project.py <项目目录> --status`，它会告诉你：
- **已安装**：会给出安装方式、配置目录和各个命令（项目 CLAUDE.md / AGENTS.md 里也写着同样的命令）。
  - 输出里「使用的工具」（即配置目录里 `config.env` 的 `QA_AGENTS`）有你所在的工具：直接看「日常用法」。
  - 没有你所在的工具：按下一节重新运行一次，`--agent` 写上全部要用的工具（它整体替换原来的选择）。`QA_AGENTS` 没写或为空表示 `claude`；`.claude/settings.local.json` 或 `.codex/hooks.json` 里有 `qa_to_notion.py` 的 hook，也说明那个工具在用。这些工具都要保留在 `--agent` 里，除非用户说不用了；安装输出里以 `!` 开头的提醒要转述给用户。
- **还没安装**：按下一节安装。

## 安装到当前项目（或升级）

`<Skill 目录>` 是本 SKILL.md 所在的目录（Claude Code 加载时会给出 Base directory）：

```bash
python3 <Skill 目录>/scripts/setup_project.py <项目目录> --agent <claude|codex|other> \
  --env-from <已配好的项目的配置目录>/.env      # 本机已有项目配好时用
  # --parent <「问答汇总」页面链接>              # 想用另一个页面时加
```

- **安装方式**：
  - 不写 `--layout` 时，`<中央目录>/projects/` 存在就集中安装，否则按项目安装。
  - 已按项目安装的项目，加 `--layout shared` 迁移到集中安装：配置和密钥搬过去，项目里的路径改写好，`tools/qa_export` 删掉，改动前的文件备份在配置目录的 `migration-backup/`。
  - 先用 `--dry-run` 看计划，用户确认后再执行。迁移的那个会话里已经加载的 CLAUDE.md / AGENTS.md 还是旧路径：本会话剩下的操作改用 `--status` 给出的新命令，并提醒用户重新加载窗口后，在新会话里说一次「存一下问答」，把这个会话补齐。
  - 集中安装要求运行的是中央目录里那一份 Skill（`~/.claude/skills/`、`~/.agents/skills/` 里放指向它的软链接）。`--status` 提示「不是用这一份 Skill 装的」时，改用它给出的那条 `setup_project.py` 命令。
  - `--list` 列出所有集中安装的项目。项目移动或改名后，在新位置重新运行一次安装命令，路径会自动更新。
- **凭据**：本机已有配好的项目时，用 `--env-from` 复制。脚本只在文件之间复制密钥，不会显示。没有配好的项目时，请用户自己在配置目录的 `.env` 里填 `NOTION_TOKEN` 和 `NOTION_PARENT_PAGE_ID`（安装输出里有路径），并在该 Notion 页面的 ··· → Connections 里加上这个集成。
- **父页面**：不加 `--parent` 时沿用来源项目的「问答汇总」，编号接着往下排。
- **记录配置**：用 `--scope-text`（记录范围，如「web/ 子目录」）、`--modules`（如「前端、后端、测试」）、`--dir-title` 设置；不需要记录时用 `--no-records`。装好后也可以改配置目录里的 `config.env`，并在 `RECORD_PROMPT.md` 的「什么时候记录」一节补上本项目的判断依据。集中安装时，记录约定的原文会写进项目的 CLAUDE.md（Claude Code 无界面运行时不加载项目外的 `@` 引入），所以改完约定要再运行一次安装命令，CLAUDE.md 里那一节才会更新。
- **沙箱**：安装和写 Notion 都要联网（PyPI、api.notion.com），还会写 `~/.claude/` 下的归档状态文件；集中安装时还会写项目外的 `<中央目录>`（配置目录和 `.venv`）。Codex 等工具的沙箱默认不允许时，请用户批准在沙箱外运行。
- **装完之后**：
  1. 转述检查结果。
  2. Claude Code / Codex：历史会话先用 `<问答命令> --dry-run` 报「待上传」的轮数，用户同意后再补传。
  3. 告诉用户怎样生效（都从新会话开始）：
     - Claude Code：重新加载窗口（VS Code：Developer: Reload Window）。
     - Codex：两步信任，缺一步 hook 都不会运行。① 信任项目：第一次在这个项目里打开 Codex 时答应信任提示（非交互运行用 `codex exec --trust`）；② 运行 `/hooks`，审核并信任 `qa_to_notion.py --hook` 这个 SessionEnd hook。Codex 在会话开始时加载 hook，所以安装所在的这个会话不会被自动归档：在之后的新会话里说一次「存一下问答」就会补上（在安装的那个会话里说，只能补上已经结束的轮次）。
     - 其他工具：约定写在 AGENTS.md；工具不读 AGENTS.md 时，请用户把那一节复制到它读取的说明文件里。
- **升级**：集中安装时，在 `<中央目录>` 里 `git pull` 就升级了所有项目的代码；之后对每个项目再运行一次安装命令，同步 hook、命令和 CLAUDE.md 里的记录约定（CLAUDE.md 里已有的其他节、`RECORD_PROMPT.md` 本身不会被改）。按项目安装时，再运行一次同一条命令：覆盖工具包代码；`.env`、`RECORD_PROMPT.md`、CLAUDE.md 里已有的一节不动；`config.env` 只补新配置项（`--agent` 会改 `QA_AGENTS`）；AGENTS.md 里带标记的一节按新版本更新。新版本的记录约定模板有新内容时（例如字段「模型」），`RECORD_PROMPT.md` 不会自动更新：征得用户同意后，对照 `kit/RECORD_PROMPT.template.md` 把新内容补进去，集中安装时再运行一次安装命令；CLAUDE.md 里问答归档那一节同理（对照 `kit/claude_md_snippet.md`）。
- **Python**：需要 3.10 或更新。`python3 --version` 低于 3.10（例如 macOS 自带的 3.9）时，改用 `python3.12` 之类的命令运行安装脚本。

## 日常用法

下面的 `<问答命令>`、`<记录命令>`、`<文档命令>` 指 `--status` 给出的命令（项目 CLAUDE.md / AGENTS.md 里也有）。集中安装时形如 `<中央目录>/.venv/bin/python <Skill 目录>/kit/qa_to_notion.py --home <配置目录>`；按项目安装时是 `tools/qa_export/.venv/bin/python tools/qa_export/qa_to_notion.py`。

| 要做的事 | 做法 |
|---|---|
| 问答归档 | 自动：会话结束时由 hook 写入「问答汇总 / N. 主题」。想马上同步并起标题：Claude Code 用 `/save-qa [标题]`；Codex 运行 `<问答命令> --current codex --title "<标题>"`。其他工具没有这项功能 |
| 需求 / 问题 / 决策记录 | 按记录约定（配置目录里的 `RECORD_PROMPT.md`；Claude Code 由 CLAUDE.md 引入或写在 CLAUDE.md 里，其他工具先读这个文件），在最终回答**之前**调用 `<记录命令>`（先 `--find` 查重）；Claude Code 手动整理：`/save-req`。字段「模型」一般不写（脚本取当前会话的模型）；在子代理、工作流或从 Claude Code 里启动的其他程序（如 Codex）里写记录时，写自己的模型或「无」 |
| 完整记录文档 | 见下一节 |
| 检查连接 | `<问答命令> --check`，`<记录命令> --check` |
| 重建、改标题 | `<问答命令> --rebuild-stale`、`--rebuild-all`、`--retitle`，用前先确认。含手动内容的页面、别的项目的页面会被跳过 |

## 完整记录文档（Hermes 两段式）

用户要「完整保存这次对话」「按 Hermes 范式保存」或要一份技术排查记录时：

1. 用户给了模板页：先读模板，按它的结构写；读不到就告诉用户，改用下面的结构。
2. 在临时目录里写 Markdown（Claude Code 用 scratchpad，其他工具用系统临时目录，例如 `/tmp`），不要写进项目里会被提交的位置：
   - **标题**：`# {主题}：实现过程、完整记录与 Skill 范式`
   - **开头**：元数据，包括类型、标签、一句话摘要、日期。
   - **上半部分**：问题背景 → 用户原始提示词（用代码块保留原文）→ 初始诊断 → 日志与现状 → 根因（分开写事实、推断、结论）→ 方案决策 → 执行过程（按时间顺序）→ 验证结果（量化）。
   - **下半部分**：完整命令或脚本（破坏性操作标明风险）→ AI 的最终解答 → 可复用的 Skill 或标准范式（用户要求时才写）。
3. 先运行 `<文档命令> --file DOC.md --parent <页面> --dry-run`，把预览给用户看；确认后去掉 `--dry-run` 再写，并加上 `--label "<预览里「模型标识：」后面的文字，去掉全角括号里的说明>"`（预览显示「无」时用 `--label none`）：确认通常已是新的一轮，自动读取会按那一轮重新取，可能和预览不同（例如那一轮没有思考）。要写进已有页面，用 `--page <页面>`，加 `--top` 插到页面最前面。
4. 版式由脚本统一加（与问答页一致：空行、50 个「—」的分隔线、粗斜体模型标识「#  Claude-…」），Markdown 里不要自己写分隔线行或空段落。模型标识默认从当前 Claude Code 会话读取（`--label auto`：脚本读当前会话的会话记录，只取最近一轮回复的模型名和有没有思考），读不到就不加；文档不是 AI 写的就加 `--label none`；`--plain` 按原样转换（不加空行、分隔线和模型标识）。内容开头已经带着模型标识时（例如导出的问答页）用内容里的，`--label` 不起作用；预览里的「模型标识」就是这一次运行会写入的。
5. **在子代理、工作流或从 Claude Code 里启动的其他程序（如 Codex）里运行时**：它们继承主会话的会话号，自动读到的是主会话的模型，所以要写明 `--label <自己的模型>`（写成 `claude-opus-5-5`、`Claude Opus 5.5 (Thinking)`、`gpt-5.5` 这类形式，带 `[1m]` 之类后缀的认不出）或 `--label none`。

## 没有本地脚本时（claude.ai 网页版等）

改用 Notion 连接器，按同样的普通页面格式写：

```
（空段落 ×3）
——————（50 个「—」）
《问题一》：
——————（50 个「—」）
（空段落）问题原文（空段落 ×3）
## ***#  Claude-<模型名>***          ← 二级标题，粗斜体
（空段落 ×2）最终回答（空段落 ×3）
——————（50 个「—」）
```

连接器和本机集成是两套授权。连接器按登录用户本人的权限访问，但一次只连**一个工作区**（连接时选定）；页面 ··· → Connections 菜单只对 API 集成有效，对连接器不起作用。页面不在连接器所连的工作区时会返回 404，这时要么在 claude.ai「Customize → Connectors → Notion」断开后重新连接并选对工作区，要么改用本地脚本。这条路径没在本机验证过，写入前必须先预览、得到确认。

## 常见错误

| 现象 | 原因 | 处理 |
|---|---|---|
| 404 object_not_found（本地脚本） | 页面没共享给本机集成，或不在集成所属的工作区 | 在页面 ··· → Connections 加上该集成；集成只能访问创建它的那个工作区 |
| 404 object_not_found（Notion 连接器） | 页面不在连接器所连的工作区 | 在 claude.ai 断开 Notion 连接器后重新连接并选对工作区；或改用本地脚本 |
| unauthorized（密钥无效） | `NOTION_TOKEN` 填错或已重新生成 | 请用户在 Notion 集成管理页面重新复制密钥，填进 `.env` |
| 403 restricted_resource | 没有编辑权限 | 换一个有权限的页面 |
| 「Notion 未配置完整」 | `.env` 没填 | 请用户填写，或用 `--env-from` 复制 |
| 会话结束后没有归档（Claude Code） | 没重新加载窗口，或 VS Code 被强制关闭 | 重新加载窗口；运行 `/save-qa` 补齐；日志在 `~/.claude/qa_notion.log` |
| 会话结束后没有归档（Codex） | 项目没被信任，或 hook 还没在 `/hooks` 里信任 | 请用户先信任项目、再在 `/hooks` 里信任 hook；用 `--current codex --title` 补齐；日志同上 |
| Codex 升级后解析出的轮数变少 | Codex 的会话记录格式不是稳定接口 | 用 `--dry-run` 看轮数，如实告诉用户，并建议到仓库提 Issue（附 Codex 版本号） |
| 脚本报网络错误，或写不了 `~/.claude/` | 沙箱不允许联网或写这个目录 | 请用户批准在沙箱外运行这条命令 |
| 「记录未保存，请修改后重试」 | 字段不合格 | 按提示改正，重试一次 |
| 「已暂存」 | Notion 暂时不可用 | 恢复后运行 `<记录命令> --flush` |

工具包说明（页面格式、全部命令、配置项）见 `kit/README.md`。
