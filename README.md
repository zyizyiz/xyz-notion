# xyz-notion — 个人 Notion 自动化

当前第一个模块：把 **微信读书** 的书架、阅读统计、章节、划线和笔记同步到 Notion 页面（目标页面通过 `--page`、环境变量 `XYZ_NOTION_PAGE` 或配置文件保存）。后续 Notion 相关需求继续放在这个项目里。

## 命名约定

后续与 `xyz` 相关的工具统一使用下面的命名规则：

- 项目/仓库/CLI：`xyz-<领域>`，当前为 `xyz-notion`
- Python 包：`xyz_<领域>`，当前为 `xyz_notion`
- 环境变量：`XYZ_<领域>_<项>`，当前为 `XYZ_NOTION_*`
- 本机配置/状态目录：`~/.config/xyz-<领域>`、`~/.local/state/xyz-<领域>`

## 依赖

- Python 3.10+（仅标准库，无第三方依赖）
- 本机 omp/Orca 已登录 Notion（通过 Notion 托管 MCP，凭据由 `omp token` 自动读取），或提供环境变量 `NOTION_MCP_TOKEN`
- 微信读书官方 Skill API Key（`wrk-...`）

## 安装命令入口

建议把仓库里的启动脚本链接到 `~/.local/bin`（该目录通常已在 PATH 中）：

```bash
ln -sf "$(pwd)/bin/xyz-notion" ~/.local/bin/xyz-notion
xyz-notion --version
```

不使用链接时，以下命令也可直接运行：

```bash
python3 -m xyz_notion --help
```

## 一次性配置

推荐交互式执行（会先验证 Key 和 Notion 连接，再以 0600 权限保存）：

```bash
xyz-notion setup --page <目标Notion页面URL或ID>
```

`setup` 会验证 Key 和 Notion 页面连接，保存 Key 与页面配置到 `~/.config/xyz-notion/`。目标页面需包含同步模板中的数据库；再次运行时不传 `--page` 会沿用已保存的页面。

也可以手动保存：

```bash
mkdir -p ~/.config/xyz-notion
printf '%s\n' '<你的 wrk- API Key>' > ~/.config/xyz-notion/weread-api-key
chmod 600 ~/.config/xyz-notion/weread-api-key
printf '%s\n' '<目标 Notion 页面 URL 或 ID>' > ~/.config/xyz-notion/page-id
```

或设置环境变量 `WEREAD_API_KEY`（优先级高于文件）。Key 获取入口：<https://weread.qq.com/r/weread-skills>。

## 给模型直接执行（Skill）

已提供本地 Skill：`skills/xyz-notion/SKILL.md`，可链接到 OMP 的 Skill 目录：

```bash
ln -sfn "$(pwd)/skills/xyz-notion" ~/.omp/agent/skills/xyz-notion
```

在 OMP/Orca 中直接说“同步微信读书到 Notion”“查看同步状态”“检查微信读书连接”，模型会加载 `xyz-notion` Skill 并执行对应的 `xyz-notion` 命令。Skill 只负责告诉模型何时调用哪个命令，实际执行仍由本机 CLI 完成，因此不需要常驻 MCP 服务，也不复制凭据。

## 常用命令

```bash
xyz-notion status              # 查看 Key 文件、Notion 登录和本地状态（不访问网络）
xyz-notion setup --page <URL>  # 保存 Key 与目标 Notion 页面并验证连接
xyz-notion check               # 检查 Notion 页面数据库与微信读书连接
xyz-notion sync --dry-run      # 预览同步，只读不写
xyz-notion sync                # 正式同步
xyz-notion sync --force        # 忽略本地状态，重新拉取所有书籍和笔记
xyz-notion sync --page <URL>   # 临时指定另一个目标页面
xyz-notion sync --log-file ~/.local/state/xyz-notion/sync.log --quiet
```

`sync` 参数：

- `--lock-wait SECONDS`：已有同步在运行时最多等待多少秒，默认 0（立即跳过）
- `--log-file PATH`：同时把带时间戳的日志追加到文件
- `--quiet`：控制台不输出进度，只保留错误

退出码：`0` 成功，`1` 配置/网络/同步错误，`75` 另一个同步正在运行，`130` 手动取消。

## 定时运行

不需要常驻服务器，一次同步约 30–40 秒；建议每 6 小时或每天运行一次：

```cron
17 */6 * * * cd /path/to/xyz-notion && "$HOME/.local/bin/xyz-notion" sync --quiet --log-file "$HOME/.local/state/xyz-notion/sync.log" >> "$HOME/.local/state/xyz-notion/cron.log" 2>&1
```

脚本用 `~/.local/state/xyz-notion/sync.lock` 防止并发运行；如果定时任务和手动同步撞上，后启动的会跳过并返回 75。

## 同步内容

- **书架**：书名、BookId、ISBN、链接、简介、封面、评分、阅读进度/时长/天数、阅读状态、书架分类、作者/分类关系、年/月/周/日关系。只同步电子书；有声书专辑会在日志中提示但不写入模板。
- **作者 / 分类**：自动创建缺失页面并建立关系。
- **日 / 周 / 月 / 年**：从 `/readdata/detail` 获取每日阅读时长，写入 `日`；`周/月/年` 自动创建并依赖 Notion 原生 rollup 汇总。
- **章节 / 划线 / 笔记**：按 `/book/chapterinfo`、`/book/bookmarklist`、`/review/list/mine` 创建缺失的行；新笔记按章节生成 Markdown 追加到对应书籍页面正文。
- **阅读记录**：按单书 `/book/readinfo` 的逐日明细写入 `阅读记录` 数据库。
- **设置**：读取模板里的 `同步书签` / `根据划线颜色设置文字颜色` / `样式`（`同步书签` 关闭时不创建划线、不追加划线正文）；只更新 `最后同步时间`，不覆盖模板里已有的 `WeReadCookie` / `NotinToken` / `NotinPage`。

## 设计说明

本项目不与旧模板逐字段一比一兼容；以数据正确、可重跑、少写 Notion 为优先：

- 不依赖旧模板的 `blockId` 字段；状态与去重使用 BookId / bookmarkId / reviewId / 标题。
- 书籍封面使用外部 URL（不重复上传文件）；只有 API 返回有效评分时才写 `评分`，`我的评分` 只在用户确有评分时写入。
- 阅读状态以 `finishReading=1` 或 `finishedDate` 判定。
- 书籍页面正文采用“只追加新笔记”策略，不覆盖已有正文；新书首页生成目录。
- 只创建有阅读时长的日期行，不批量创建 0 秒的空白日。
- 不删除 Notion 中已有但微信读书已移除的记录（所以页面原有的旧账号数据会保留）。
- 由于本机 Notion 是用户态 OAuth 登录（不是可共享页面的 Integration Token），写入走 Notion 托管 MCP；查询用数据库视图模式，避免消耗 MCP 的 SQL/rows 查询额度。
- 首次运行会在 `日/周/月/年` 数据库创建名为 **全部（同步用）** 的表格视图用于读取全部历史行；之后复用它。
- 状态文件保存在 `~/.local/state/xyz-notion/state.json`，用于增量跳过未变化的书籍/笔记。删除本地状态后下次会重新校验全部数据。
- 失败时不会写入状态，可安全重跑；多并发运行有文件锁保护。

## 环境变量

- `WEREAD_API_KEY`：覆盖 Key 文件
- `XYZ_NOTION_WEREAD_KEY_FILE`：自定义 Key 文件路径
- `XYZ_NOTION_PAGE`：目标 Notion 页面 URL/ID（优先级高于配置文件）
- `XYZ_NOTION_PAGE_FILE`：自定义页面配置文件路径（默认 `~/.config/xyz-notion/page-id`）
- `XYZ_NOTION_STATE_DIR`：自定义状态/锁文件目录
- `NOTION_MCP_TOKEN`：跳过 `omp token`，直接提供 Notion MCP token

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试使用内存假后端覆盖日期/标题映射、Markdown 渲染、首次同步、二次幂等、完成状态、页面配置、设置开关、Key 保存权限和并发锁。
