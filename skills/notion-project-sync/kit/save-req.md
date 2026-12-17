---
description: 把本次对话中{{SCOPE}}的需求 / 问题 / 决策整理成记录，写入 Notion「{{DIRTITLE}}」
allowed-tools: Bash({{REC}}:*)
argument-hint: "[要记录的内容提示，可留空]"
---
按 `{{KIT}}/{{RECPROMPT}}`（需求 / 问题 / 决策记录约定）执行：

1. 把本次对话里属于{{SCOPE}}、还没记录过的需求 / 问题 / 决策逐条列出来；不在范围内的不记。
2. 每条先用 `{{REC}} --find "<关键词>"` 查重；已有的按编号追加进展，没有的新建。
3. 用 `{{REC}} --file - <<'REC_EOF' … REC_EOF` 写入，字段区和正文按约定里的模板。字段「模型」一般不写（脚本自动取当前会话的模型）；交给子代理、工作流或从 Claude Code 里启动的其他程序（如 Codex）去写时，要写明它自己的模型或「无」。

用户补充说明：$ARGUMENTS

最后列出每条的编号、标题和链接；有失败或暂存的如实说明。不要读取 `{{KIT}}/.env`，也不要打开 `{{CLAUDE_HOME}}/projects/` 下的会话记录。
