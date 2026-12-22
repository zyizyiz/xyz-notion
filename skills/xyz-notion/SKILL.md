---
name: xyz-notion
description: >
  执行微信读书到 Notion 的同步与检查。用户说同步微信读书、同步书架/划线/笔记到 Notion、
  查看 Notion 同步状态、检查微信读书连接、预览同步或重跑同步时使用。通过 xyz-notion CLI 执行，
  凭据来自本机 ~/.config/xyz-notion/weread-api-key 和 omp/Orca 的 Notion 登录
  （或环境变量 NOTION_MCP_TOKEN），不要把 Key 发到聊天或写入仓库。
---

# xyz-notion — 微信读书 -> Notion

使用本机 `xyz-notion` 命令；它会读取本机凭据并更新目标 Notion 页面。
目标页面按以下顺序确定：`--page` 参数、环境变量 `XYZ_NOTION_PAGE`、配置文件
`~/.config/xyz-notion/page-id`（由 `xyz-notion setup --page <页面URL或ID>` 保存）。
页面需包含同步模板里的数据库；`xyz-notion check` 会验证数据库是否齐全。

## 命令选择

先根据用户意图选择最小命令，不要默认执行全量 `--force`：

| 用户想要 | 执行 |
|---|---|
| 看配置/上次同步结果（不联网） | `xyz-notion status` |
| 保存微信读书 Key / 目标页面并验证连接 | `xyz-notion setup --page <页面URL或ID>` |
| 检查 Notion 页面数据库和微信读书连接 | `xyz-notion check` |
| 预览本次会同步什么（只读，不写 Notion） | `xyz-notion sync --dry-run` |
| 正式同步 | `xyz-notion sync` |
| 用户明确要求忽略本地缓存/全量重拉 | `xyz-notion sync --force` |
| 指定另一个 Notion 页面 | `xyz-notion sync --page <页面URL或ID>` |

工作目录任意；如果 `xyz-notion` 不在 PATH，在项目目录使用：

```bash
python3 -m xyz_notion <command>
```

`xyz-notion sync` 通常需要 30–60 秒，请给 bash 足够超时（至少 120 秒），并等待完成后汇报结果。

## 执行规则

- 不要读取、打印、回显 `~/.config/xyz-notion/weread-api-key`，也不要让用户把 Key 发到聊天。若 `xyz-notion status` 显示 Key 未配置，让用户在本机终端运行 `xyz-notion setup`（交互式隐藏输入），或由用户自行写入 Key 文件。
- `xyz-notion setup` 会交互式要求输入 Key；除非用户明确要求，否则不要在代理里直接运行。用户提供了目标页面但尚未配置时，可让用户自行运行 `xyz-notion setup --page <页面URL或ID>`，或用 `--page` 单独指定页面。
- 如果 `xyz-notion status` 显示 Notion 页面未配置，向用户询问目标页面 URL/ID，不要猜测。
- 默认先按用户要求执行；用户没有特别要求预览时可以直接 `xyz-notion sync`。如果不确定是否会产生大量写入，先跑 `xyz-notion sync --dry-run`。
- `xyz-notion sync --force` 只对应用户明确要求“全量重拉/忽略缓存/重新同步”；它不会删除 Notion 中已有记录。
- 同步不会删除 Notion 中已有但微信读书已移除的记录；不会覆盖已有书籍正文，只会追加新笔记。不要向用户声称执行了清理或删除。
- 如果命令返回 `75`（另一个同步正在运行），说明有并发锁；可等待后使用 `xyz-notion sync --lock-wait 120` 重试，或告知用户稍后再试。
- 如果返回 `1`，根据错误信息判断是 Key 失效（重新 `xyz-notion setup`）、Notion 登录失效（在 omp/Orca 重新登录或设置 `NOTION_MCP_TOKEN`）还是网络问题；不要把失败说成成功。
- 汇报结果时给出 `created` / `updated` 的数据库计数、是否有错误，以及（如有）日志/状态文件路径。`xyz-notion status` 可查看上次同步时间和结果。

## 本机文件位置

- Key 文件：`~/.config/xyz-notion/weread-api-key`（权限应为 `600`）
- 页面配置：`~/.config/xyz-notion/page-id`
- 状态：`~/.local/state/xyz-notion/state.json`
- 锁：`~/.local/state/xyz-notion/sync.lock`
- 日志示例：`xyz-notion sync --quiet --log-file ~/.local/state/xyz-notion/sync.log`
