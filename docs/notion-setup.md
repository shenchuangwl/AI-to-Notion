# Notion 准备与两种连接方式

本 Skill 用 **Notion 内部集成**（REST API）写入。Claude 的 **Notion 连接器**（Notion MCP）是另一套授权，日常归档用不到它。两者的区别决定了遇到 404 时该怎么处理。

> 下面的界面名称参考 Notion 和 Claude 的官方文档（2026-11 查阅）。Notion 近来把「集成（integration）」改称「连接（connection）」，新旧界面的按钮名称可能不同，以你看到的为准。

## 一、创建内部集成，授权「问答汇总」页面

1. **新建集成**：打开 Notion 集成管理页面：<https://www.notion.so/profile/integrations>。Notion 新版文档把它叫开发者门户，地址是 `app.notion.com/developers/connections`。
   - 新建一个**内部集成**（Internal integration / Internal connection）。
   - **工作区选「问答汇总」所在的那个。** 内部集成只属于创建它的那个工作区，以后不能移到别的工作区。
2. **复制密钥**：`ntn_` 开头。这个密钥填进项目配置目录的 `.env`（按项目安装是 `<项目>/tools/qa_export/.env`，集中安装是 `<中央目录>/projects/<项目名>/.env`；`setup_project.py <项目> --status` 会告诉你），**不要**发到聊天里。
3. **授权页面**：打开「问答汇总」页面（没有就先新建一个普通页面），任选一种方式：
   - 页面右上角 `•••` →（`More` →）`Connections` → `Add connections`，搜索并选中刚建的集成；
   - 在集成设置的 `Content access`（访问权限）里选中这个页面。

   子页面自动继承授权，所以只需要授权「问答汇总」这一页。
4. **复制页面链接**：页面右上角 `Share` → `Copy link`。链接里的 32 位 ID 就是 `NOTION_PARENT_PAGE_ID`，直接填整个链接也可以。

检查：运行 `--status` 给出的问答命令加 `--check`。正常时输出 `Token 正常` 和 `「问答汇总」页面可访问`。

## 二、两种连接方式的区别

| | 内部集成（本 Skill 用的） | Claude 的 Notion 连接器（Notion MCP） |
|---|---|---|
| 在哪里配置 | Notion 集成管理页面；密钥放在本地 `.env` | claude.ai「Customize → Connectors → Notion」 |
| 能访问什么 | 只能访问**授权给它的页面**，且只限创建它的那个工作区 | 能访问**你本人**能看到的内容，但只限连接时选定的**一个工作区** |
| 页面 `•••` → `Connections` 菜单 | 有效，用来授权页面 | 不起作用 |
| 谁在用 | 本仓库的脚本 | claude.ai 网页版、Claude Code 里的 `claude.ai Notion` 工具 |

## 三、Notion 连接器读不到归档页面（404）

**原因**：连接器连的是另一个工作区。Notion 的说明是连接器「一次只连一个工作区，其他工作区的页面打不开」。这种情况在页面上加 Connections 没有用。

**先想清楚要不要处理**：归档、记录、文档都由本地脚本写，**不需要连接器**。只有想让 claude.ai 网页版也能读写这些页面时，才需要下面的操作。

### 做法 A：把 claude.ai 的 Notion 连接器改连到页面所在的工作区

1. 打开 claude.ai →「Customize → Connectors」（直达：<https://claude.ai/customize/connectors>）。桌面 App 在侧边栏的 Customize 里；如果侧边栏显示的是 Plugins，就选 Plugins。
2. 点开 Notion，选 **Disconnect**（断开）。不要选 Remove，那会把连接器整个删掉。
3. 页面出现 **Connect** 后点它，跳转到 Notion 登录授权页。
4. 用页面所在工作区的**成员**账户登录（访客不能连接）。**选择页面所在的那个工作区**，然后允许连接。
   - 官方文档没有写明 MCP 授权页上的工作区选择器在什么位置。如果默认选的是另一个工作区，找一下页面上的工作区名称或下拉框。
5. 回到 claude.ai，确认 Notion 显示为已连接（不再有 Connect 按钮）。
6. 在 Claude Code 里：开一个新会话，或在当前会话运行 `/mcp reconnect claude.ai Notion`。也可以运行 `/mcp` 查看 `claude.ai Notion` 是否显示为已连接。
7. 验证：让 Claude 调用 `notion-get-self`，返回的工作区名称应该是新选的那个；再让它读取一个归档页面。

**代价**：一个连接器只连一个工作区。改连之后，原来那个工作区的页面大概率无法再通过连接器访问。这一点是根据「一次一个工作区」的设计推断的，官方没有明说。

### 做法 B：只在 Claude Code 里加一个连到另一工作区的 Notion MCP

claude.ai 网页版保持原来的工作区，只让 Claude Code 连到页面所在的工作区：

```bash
claude mcp add --transport http notion https://mcp.notion.com/mcp
```

然后在 Claude Code 里运行 `/mcp`，对 `notion` 完成授权，选页面所在的工作区。根据 Claude Code 文档，本地添加的同一地址的服务器优先，所以 `claude.ai Notion` 在 Claude Code 里会被隐藏，网页版不受影响。这个做法没有在本项目里测试过。

## 四、换「问答汇总」页面或换工作区

- **换页面（同一工作区）**：新页面也要授权给集成，然后运行 `setup_project.py <项目> --parent <新页面链接>`。不同父页面的编号各自从 0 开始。
- **换工作区**：要在新工作区新建内部集成，并换掉 `.env` 里的 `NOTION_TOKEN`。Notion 跨工作区「移动」页面，实际上是复制出一个新页面（新 ID），所以要在新工作区重新授权，并更新 `NOTION_PARENT_PAGE_ID`。
