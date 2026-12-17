# 更新日志

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [未发布]

## [1.3.0] - 2026-12-17

### 新增
- **统一版式**：记录（新建和每次更新）和 `doc_to_notion.py` 写的内容，都按「问答汇总」问答页一轮的样子排：空行、50 个「—」的分隔线、粗斜体的模型标识「#  Claude-…」。记录页和每次更新各是一个单元；`--parent` 新建的页面，大节之间空 3 行、分隔线、空 1 行；`--page` 追加一个单元，内容以标题开头时这个标题当单元标题（不以标题开头时没有单元标题，整段都是正文）。首尾多余的空段落、分隔线和手写的分隔线行会被去掉，不和版式重复。新建的记录目录页，开头的说明段也夹在分隔线之间。样子见 [docs/page-format.md](docs/page-format.md)。
- **模型标识**：取当前 Claude Code 会话最近一轮回复的模型（只取模型名和有没有思考），读不到就不加，不猜。记录新增可选字段「模型」：不写、留空或写 `auto` 从会话读，写「无」不加，也可以直接写 `Claude Opus 5.5 (Thinking)`、`claude-opus-5-5`、`gpt-5.5` 等。`doc_to_notion.py` 新增 `--label auto|none|<模型>`（默认 `auto`）。「模型」和 `--label` 的值也和其他文字一样打码。写法认不出时：记录报「模型「…」认不出」、不保存（改正后重试）；文档报「--label「…」认不出」并退出。内容开头已经带着模型标识（例如把导出的问答页再写回来）时，用内容里的。
- `doc_to_notion.py --plain`：按原样转换，不加空行、分隔线和模型标识。预览多一行「- 版式：…」：默认版式写「文档版式 / 单元版式；模型标识：…」（就是这一次运行会写入的标识），`--plain` 写「原样转换」。
- 本地问答副本每轮的「🤖 答」后面写上模型（如 `**🤖 答** · Claude-Claude Opus 5.5 (Thinking)`）；记录的本地副本在元信息里写「模型」（与页面上的标识相同）。

### 变更（升级须知）
- **记录和文档默认用统一版式**（新建记录、每次更新和 `doc_to_notion.py` 的输出）。已有页面不会被改写；给旧记录追加的更新用新版式；问答页不变。记录没有关闭版式的开关（「模型: 无」只去掉模型标识），`--plain` 只有 `doc_to_notion.py` 有。
- **记录页的页首状态段从第 2 块移到第 5 块**。用编号更新时脚本在前 10 块里找它，新旧页面都能更新；按位置读记录页的工具要跟着改。
- **`doc_to_notion.py --top` 插到页面最前面**（`position=start`，已用 2022-06-28 版接口在真实页面上实测），以前插在第一个块之后。请求被拒绝（400 / `validation_error`）时才改为插在第一个块之后。写完读回页首核对顺序，不一致时以非 0 退出（内容已写入，请到 Notion 核对，不要直接重跑）。
- **`record_to_notion.py`、`doc_to_notion.py` 会读当前 Claude Code 会话的会话记录**（`CLAUDE_CODE_SESSION_ID` 指定的会话；记录写了「会话」字段时用它），只取最近一轮回复的模型名和有没有思考；除了生成的模型标识，不写出会话记录里的任何内容。AI 本身仍然不打开会话记录。不想读：记录写「模型: 无」或写明模型；文档加 `--label none`、写明模型或用 `--plain`。记录的 `--dry-run` 和 `--flush` 不读。
- **子代理、工作流里的代理，以及从 Claude Code 里启动的其他程序**（例如在 Claude Code 里用命令启动的 Codex）继承主会话的会话号（`CLAUDE_CODE_SESSION_ID`），读到的是主会话的模型：它们写记录要写明「模型」或写「无」，写文档要写明 `--label`。
- **暂存文件多一行「模型」**：写入当时定下的模型（读不到时是「无」），`--flush` 只用它，不读会话；旧版本留下的暂存文件补传时不加模型标识。v1.2.0 的 `--flush` 不认这一行，会跳过这些文件：要降级，先用 1.3.0 补传完。
- **`doc_to_notion.py --page`**：写进第一批就把问答归档建的页面标记为「含手动内容」（以前全部写完才标记，中途失败时页面没有标记，可能被重建命令连同已写入的内容重建掉）。内容为空（默认版式下只有空行和分隔线也算空）时不写入，报「内容为空，没有写入」并以非 0 退出；v1.2.0 什么都不写，却照样标记「含手动内容」、显示完成。
- **记录正文只有分隔线或只有模型标识时拒绝**：报「正文为空：只有分隔线，没有内容」或「正文为空：只有模型标识，没有内容」。
- **已安装的项目**：重新运行安装命令不会改配置目录里的 `RECORD_PROMPT.md`，所以 AI 看不到字段「模型」的说明。不补也能用（不写「模型」时照常从会话读）。要补，就对照工具包里的新模板 `RECORD_PROMPT.template.md`，把字段表里「模型」一行（含子代理的注意事项）和「写作要求」里讲版式的一条抄进 `RECORD_PROMPT.md`；集中安装时再运行一次安装命令，CLAUDE.md 里记录约定那一节才会同步（这一节每次运行都按 `RECORD_PROMPT.md` 重新生成，直接改在 CLAUDE.md 里的会被覆盖）。CLAUDE.md 里问答归档那一节（来自 `claude_md_snippet.md`；`--scope user` 安装时在 `~/.claude/CLAUDE.md`）也不会更新，还写着会话记录「只由上述脚本处理」：可以不补（AI 照样不打开会话记录）；要补，就把工具包 `claude_md_snippet.md` 里「会话原始记录文件」那一条照抄过去，`{{CLAUDE_HOME}}`、`{{CODEX_HOME}}` 换成原来那一节里的目录。`/save-req` 命令每次运行安装命令都会按新版本重写。

### 修正
- `doc_to_notion.py --top` 要分多批写入时（超过 100 个块等），第二批起被写到了页面末尾；现在各批按顺序接在前一批后面。
- `doc_to_notion.py` 某一批写入失败时，以前提示「已写入的前 n−1 批保留在页面里」，但超时等情况下这一批可能已经写进去了；现在提示这一批可能已部分或全部写入，请在 Notion 核对后再决定是否重跑。
- `record_to_notion.py --file -`：从标准输入传入、用 Windows 换行（CRLF）的记录，以前报「记录必须以两行 --- 包住的字段区开头」；现在先统一换行再解析（从文件读入的一直正常）。

### 说明
- 自动读取模型只支持 Claude Code。在 Codex 等工具里读不到，不加模型标识（从 Claude Code 里启动的除外，读到的是 Claude Code 会话的模型，见上）；需要时写明「模型」或 `--label`。

## [1.2.0] - 2026-11-29

### 新增
- **集中安装**（`setup_project.py --layout shared`）：代码只有一份（Skill 的 `kit/`），共用 `<中央目录>/.venv`，每个项目的配置和密钥放在 `<中央目录>/projects/<项目名>/`，项目里只留 hook、命令和 CLAUDE.md / AGENTS.md 约定。`<中央目录>` 是仓库克隆；有 `projects/` 目录时默认集中安装。升级时在中央目录 `git pull`。
- 所有脚本支持 `--home <配置目录>`；`config.env` 新增 `QA_PROJECT_ROOT`（集中安装时由安装程序写入）。
- **迁移**：已按项目安装的项目加 `--layout shared`，配置和密钥搬到中央目录，项目里 hook、命令、CLAUDE.md、记录约定中的旧路径改写，删除 `<项目>/tools/qa_export/`，改动前的文件备份在配置目录的 `migration-backup/`。
- `setup_project.py --status`：查看项目装在哪里、该用什么命令。

### 修正
- 已有的 hook 指向旧路径时，重新安装会就地更新命令（以前只要有 qa_to_notion.py 的 hook 就不改）。

### 说明
- 集中安装时记录约定的原文写进项目 CLAUDE.md（带标记，重新运行安装命令时从配置目录同步）：实测 Claude Code 在无界面运行时不加载项目外的 `@` 引入（绝对路径、`~` 路径、指向项目外的软链接都不行）。

## [1.1.0] - 2026-11-29

### 新增
- **Codex 支持**：
  - 问答自动归档：解析 Codex 会话记录（`~/.codex/sessions/**/rollout-*.jsonl`，含 `archived_sessions/`），每轮取用户消息和 `task_complete` 里的最终回答（被中断且没续跑的一轮，取已给出的最后一条非过程说明的回复）；Codex IDE 扩展拼在提问前面的「当前文件 / 选中代码 / 打开的标签页」不导出；子代理的会话、Codex 被别的程序当作 MCP 服务调用时的会话（提问来自那个程序，不是用户）不归档。
  - `setup_project.py` / `install.py` 新增 `--agent claude|codex|other`（可用逗号连写）：`codex` 写入 `.codex/hooks.json` 的 SessionEnd hook 和 `AGENTS.md` 约定；`other` 只写 `AGENTS.md` 约定（记录和文档可用，没有问答自动归档）。
  - `qa_to_notion.py --current codex`：在 Codex 里给当前会话的页面起标题。
  - `config.env` 新增 `QA_AGENTS`（升级时自动补上；没写时等于 `claude`，和旧版本行为一致）。
- `SKILL.md` 加 `compatibility` 字段；`tools/build_zip.py` 按 Agent Skills 规范检查 `compatibility` 长度和 SKILL.md 行数。
- GitHub Actions CI：Python 3.10–3.13 上运行规范检查和离线测试，并上传打包好的 zip。

### 修正
- `qa_to_notion.py --title` 配 `--transcript` 时，按会话 ID 匹配（以前按文件名，Codex 的文件名不是会话 ID）。
- 在会话的第一轮就运行 `/save-qa 标题`（或 Codex 的 `--current codex --title`）时，标题以前会悄悄丢掉：现在先记下，这个会话第一次归档时使用，并在输出里说明。
- 一个会话文件解析出错时只跳过这一个，不再让整次同步失败。
- `qa_to_notion.py --dry-run` 不再写 `~/.claude/` 下的文件（不加锁，也不改名旧的或损坏的状态文件）。
- 状态文件损坏时改名备份成 `qa_notion_state.corrupt-<时间>.json`（以前和旧版本状态一样改名成 `.v1-database.json`）。
- `setup_project.py` 在 Python 低于 3.10 时直接说明原因并退出；项目里旧的低版本虚拟环境会重建。
- 设了 `CLAUDE_CONFIG_DIR` / `CODEX_HOME` 时，禁读规则和约定里的路径用真实目录（家目录外的绝对路径按 Claude Code 的规则写成 `//…`）。

## [1.0.0] - 2026-11-29

首个公开版本。

### 新增
- **问答归档**：Claude Code SessionEnd hook 自动把问答写成 Notion「问答汇总 / N. 主题」普通页面。
  - 增量上传，中断后续传；页面被删后按原编号重建。
  - 本地 Markdown 副本。
  - `/save-qa` 命令。
- **需求 / 问题 / 决策记录**（`record_to_notion.py`）：自动编号，先查重，更新时追加进展，Notion 不可用时先暂存。附 `/save-req` 命令。
- **文档写入**（`doc_to_notion.py`）：先预览，可以插到页首；会标记页面「含手动内容」，避免被重建。
- **一键安装和升级**（`setup_project.py`）：可以从已配好的项目复制密钥（不显示）；安装前检查工具包是否完整。
- **按项目配置**（`config.env`）：记录范围、模块、模块别名、目录页标题；可选 `tags.json` 自定义标签。
- **多项目支持**：不同父页面各自编号；重建命令只动本项目的页面（被移到别的父页面下的在原处重建）。
- **打码**：私钥、JWT、AWS Key、链接里的密码、GitHub / Slack 令牌等。
- **规范检查与打包**（`tools/build_zip.py`）、离线测试（在 Python 3.10–3.14 上通过）。

### 说明
- 工具包里不使用以 `.` 开头的文件（`env.example`），因为 claude.ai 上传 Skill 时会丢掉这类文件。
- **从仓库发布前的版本升级**：
  - 以前写死在代码里的项目专用模块别名和标签规则已经移除。需要的话，在 `config.env` 里写 `REQ_MODULE_ALIASES=别名=模块,…`，在工具目录放 `tags.json`。
  - 升级时，新配置项会自动补到 `config.env` 末尾，值为空。
