---
description: 把本项目的问答同步到 Notion「问答汇总」和 docs/qa-logs（只含问题和最终回答），并给本次会话的页面起标题
allowed-tools: Bash({{CMD}}:*)
argument-hint: "[页面标题，可留空由 AI 拟定]"
---
运行下面这条命令，把本项目的问答同步到 Notion「问答汇总」：

`{{CMD}} --project {{PROJECT}} --title "<标题>"`

<标题>：用户给了「$ARGUMENTS」就用它；否则根据本次对话的主题拟一个 8～20 字的中文标题，像「登录接口超时问题排查与修复」那样概括主题。不要加编号，脚本会保留原编号。

然后用一两句话转述脚本输出（新增几轮、页面标题和链接）。不要打开生成的文件，也不要打开 `{{CLAUDE_HOME}}/projects/` 下的会话记录。
