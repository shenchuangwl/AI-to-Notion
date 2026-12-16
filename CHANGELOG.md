# 更新日志

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [未发布]

### 新增
- **统一版式**：记录（新建和每次更新）、`doc_to_notion.py` 写的文档和追加条目，都按问答页一轮的结构排：空行、50 个「—」的分隔线、粗斜体模型标识「#  Claude-…」。新建文档的大节之间加空行和分隔线；页首里手写的分隔线行、首尾多余的空段落和分割线会被收拾掉。`--layout plain` 可退回原样转换。
- **模型标识**：`session_label()` 从当前 Claude Code 会话记录读取最近一轮回复的模型（只读模型名和有没有思考），读不到就不加；记录新增可选字段「模型」（「无」= 不加），`doc_to_notion.py` 新增 `--label`。
- 本地问答副本的「🤖 答」后面写上该轮的模型；记录的本地副本在元信息里写「模型」。

### 修正
- `doc_to_notion.py --top` 分多批写入时，后面的批次被放到页面末尾：带 `after` 插入时接口返回的是新块加上其后的所有块，原来取最后一个当锚点。现在取本批最后一块；第一批用 `position=start` 插到页面最前面（实测 2022-06-28 版接口可用），不再插在第一个块之后。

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
