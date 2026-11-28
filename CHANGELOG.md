# 更新日志

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [未发布]

### 新增
- GitHub Actions CI：Python 3.10–3.13 上运行规范检查和离线测试，并上传打包好的 zip。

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
- **多项目支持**：不同父页面各自编号；重建命令只动本项目、本父页面的页面。
- **打码**：私钥、JWT、AWS Key、链接里的密码、GitHub / Slack 令牌等。
- **规范检查与打包**（`tools/build_zip.py`）、离线测试（在 Python 3.10–3.14 上通过）。

### 说明
- 工具包里不使用以 `.` 开头的文件（`env.example`），因为 claude.ai 上传 Skill 时会丢掉这类文件。
- **从仓库发布前的版本升级**：
  - 以前写死在代码里的项目专用模块别名和标签规则已经移除。需要的话，在 `config.env` 里写 `REQ_MODULE_ALIASES=别名=模块,…`，在工具目录放 `tags.json`。
  - 升级时，新配置项会自动补到 `config.env` 末尾，值为空。
