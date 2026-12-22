---
name: xyz-notion
description: >
  在本机执行微信读书到 Notion 的同步与检查。用户说同步微信读书、同步书架/划线/笔记到 Notion、
  查看 Notion 同步状态、检查微信读书连接、预览同步或重跑同步时使用。通过本机 xyz-notion CLI 执行，
  凭据来自本机 ~/.config/xyz-notion/weread-api-key 和 omp/Orca 的 Notion 登录，不要把 Key 发到聊天或写入仓库。
---

# xyz-notion — 微信读书 -> Notion

使用本机 `xyz-notion` 命令；它会读取本机凭据并更新目标 Notion 页面。默认页面是 **Bear‘s 微信读书**（`a8b2351a6496832db7d3818240a6ecfd`）。

## 命令选择

先根据用户意图选择最小命令，不要默认执行全量 `--force`：

| 用户想要 | 执行 |
|---|---|
| 看配置/上次同步结果（不联网） | `xyz-notion status` |
| 检查 Notion 页面数据库和微信读书连接 | `xyz-notion check` |
| 预览本次会同步什么（只读，不写 Notion） | `xyz-notion sync --dry-run` |
| 正式同步 | `xyz-notion sync` |
| 用户明确要求忽略本地缓存/全量重拉 | `xyz-notion sync --force` |
| 指定另一个 Notion 页面 | `xyz-notion sync --page <页面URL或ID>` |

工作目录任意；如果 `xyz-notion` 不在 PATH，使用：

```bash
cd /home/orca/orca/workspaces/notion/xyz-notion && python3 -m xyz_notion <command>
```

`xyz-notion sync` 通常需要 30–60 秒，请给 bash 足够超时（至少 120 秒），并等待完成后汇报结果。

## 执行规则

- 不要读取、打印、回显 `~/.config/xyz-notion/weread-api-key`，也不要让用户把 Key 发到聊天。若 `xyz-notion status` 显示 Key 未配置，让用户在本机终端运行 `xyz-notion setup`（交互式隐藏输入），或由用户自行写入 Key 文件。
- `xyz-notion setup` 会交互式要求输入 Key；除非用户明确要求，否则不要在代理里直接运行。用户提供了 Key 时也不要回显，可让用户自己运行 `xyz-notion setup`。
- 默认先按用户要求执行；用户没有特别要求预览时可以直接 `xyz-notion sync`。如果不确定是否会产生大量写入，先跑 `xyz-notion sync --dry-run`。
- `xyz-notion sync --force` 只对应用户明确要求“全量重拉/忽略缓存/重新同步”；它不会删除 Notion 中已有记录。
- 同步不会删除 Notion 中已有但微信读书已移除的记录；不会覆盖已有书籍正文，只会追加新笔记。不要向用户声称执行了清理或删除。
- 如果命令返回 `75`（另一个同步正在运行），说明有并发锁；可等待后使用 `xyz-notion sync --lock-wait 120` 重试，或告知用户稍后再试。
- 如果返回 `1`，根据错误信息判断是 Key 失效（重新 `xyz-notion setup`）、Notion 登录失效（在 omp/Orca 重新登录）还是网络问题；不要把失败说成成功。
- 汇报结果时给出 `created` / `updated` 的数据库计数、是否有错误，以及（如有）日志/状态文件路径。`xyz-notion status` 可查看上次同步时间和结果。

## 本机文件位置

- 项目：`/home/orca/orca/workspaces/notion/xyz-notion`
- 命令入口：`/home/orca/.local/bin/xyz-notion`（指向项目 `bin/xyz-notion`）
- Key 文件：`~/.config/xyz-notion/weread-api-key`（权限应为 `600`）
- 状态：`~/.local/state/xyz-notion/state.json`
- 锁：`~/.local/state/xyz-notion/sync.lock`
- 日志示例：`xyz-notion sync --quiet --log-file ~/.local/state/xyz-notion/sync.log`
