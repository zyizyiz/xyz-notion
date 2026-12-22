"""Command line entry point."""
from __future__ import annotations

import argparse
import getpass
import json
import os
import stat
import sys
import time
from pathlib import Path

from . import __version__
from .config import (
    PAGE_FILE,
    STATE_DIR,
    WEREAD_KEY_FILE,
    ConfigError,
    XyzNotionError,
    load_notion_mcp_token,
    load_weread_api_key,
    mask_key,
    notion_page_id,
    page_id as parse_page_id,
    save_notion_page_id,
    save_weread_api_key,
    validate_weread_api_key,
)
from .lock import LockBusy, sync_lock
from .notion import NotionMCP
from .sync import Syncer
from .weread import WeReadClient

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_BUSY = 75
EXIT_INTERRUPTED = 130


class RunLogger:
    """Timestamped console/file logger passed to Syncer."""

    def __init__(self, log_file: str | None = None, quiet: bool = False):
        self.quiet = quiet
        self._fh = None
        if log_file:
            path = Path(log_file).expanduser()
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                self._fh = open(path, "a", encoding="utf-8")
            except OSError as exc:
                raise ConfigError(f"无法打开日志文件 {path}: {exc}") from exc

    def __call__(self, message, *args) -> None:
        text = str(message) % args if args else str(message)
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}"
        if not self.quiet:
            print(line, flush=True)
        if self._fh:
            self._fh.write(line + "\n")
            self._fh.flush()

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


def _clients():
    return NotionMCP(load_notion_mcp_token()), WeReadClient(load_weread_api_key())


def cmd_setup(args) -> int:
    target_page = parse_page_id(args.page) if args.page else notion_page_id()
    existing = None
    try:
        existing = load_weread_api_key()
    except ConfigError:
        pass
    if existing:
        print(f"当前微信读书 Key: {mask_key(existing)}")
    if os.environ.get("WEREAD_API_KEY", "").strip():
        print("提示: 已设置环境变量 WEREAD_API_KEY，它优先于 Key 文件。")

    if args.key_stdin or not sys.stdin.isatty():
        key = sys.stdin.readline().strip()
        if not key and existing and not args.page:
            print("未输入新 Key，保留现有配置。")
            return EXIT_OK
    else:
        prompt = "请输入新的微信读书 API Key（wrk-...，回车保留现有）: " if existing else "请输入微信读书 API Key（wrk-...）: "
        key = getpass.getpass(prompt).strip()
        if not key and existing and not args.page:
            print("保留现有配置。")
            return EXIT_OK

    if not key and existing:
        key = existing
    key = validate_weread_api_key(key)
    print("正在验证微信读书连接...")
    profile = WeReadClient(key).profile()
    print("微信读书账号:", profile.get("name") or "?", "vid:", profile.get("userVid") or "?")

    print("正在验证 Notion 页面连接...")
    notion = NotionMCP(load_notion_mcp_token())
    syncer = Syncer(notion, WeReadClient(key), page_id=target_page, dry_run=True, log=lambda *_: None)
    syncer.discover()
    save_weread_api_key(key)
    print(f"已保存 Key 到 {WEREAD_KEY_FILE}（权限 600）")
    if args.page:
        save_notion_page_id(target_page)
        print(f"已保存目标页面到 {PAGE_FILE}（{target_page}）")
    print("Notion 页面连接正常。")
    print("下一步: xyz-notion check && xyz-notion sync")
    return EXIT_OK


def cmd_status(args) -> int:
    print(f"xyz-notion {__version__}")
    try:
        print(f"Notion 页面: {notion_page_id()}")
    except ConfigError:
        print("Notion 页面: 未配置（运行 xyz-notion setup --page <页面URL或ID>）")
    env_key = os.environ.get("WEREAD_API_KEY", "").strip()
    if env_key:
        print(f"微信读书 Key: 已由环境变量配置 {mask_key(env_key)}")
    else:
        try:
            key = load_weread_api_key()
            print(f"微信读书 Key: {mask_key(key)} ({WEREAD_KEY_FILE})")
        except ConfigError:
            print("微信读书 Key: 未配置（运行 xyz-notion setup）")
    try:
        mode = stat.S_IMODE(WEREAD_KEY_FILE.stat().st_mode)
        print(f"Key 文件权限: {mode:o}" + ("（建议 chmod 600）" if mode & 0o077 else ""))
    except OSError:
        pass
    try:
        load_notion_mcp_token()
        source = "环境变量 NOTION_MCP_TOKEN" if os.environ.get("NOTION_MCP_TOKEN", "").strip() else "本地 omp/Orca 凭据"
        print(f"Notion 登录: 可用（{source}）")
    except ConfigError as exc:
        print(f"Notion 登录: 不可用 - {exc}")
    state_path = STATE_DIR / "state.json"
    if not state_path.is_file():
        print(f"本地状态: 无 ({state_path})")
        return EXIT_OK
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"本地状态: 无法读取 ({exc})")
        return EXIT_OK
    print(f"本地状态: {state_path}")
    print("上次同步时间:", data.get("updated_at") or "未知")
    last_run = data.get("last_run")
    if isinstance(last_run, dict) and last_run:
        print("上次同步结果:", json.dumps(last_run, ensure_ascii=False))
    print(
        "状态记录:",
        f"书籍 {len(data.get('books') or {})}",
        f"笔记书 {len(data.get('notes') or {})}",
        f"页面笔记 {len(data.get('page_notes') or {})}",
    )
    return EXIT_OK


def cmd_check(args) -> int:
    notion, wr = _clients()
    page_id = args.page or notion_page_id()
    syncer = Syncer(notion, wr, page_id=page_id, dry_run=True, log=print)
    syncer.discover()
    print("Notion 页面数据库:")
    for name, info in syncer.schema.items():
        print(f"  {name}: {info['data_source']}")
    profile = wr.profile()
    print("微信读书账号:", profile.get("name") or "?", "vid:", profile.get("userVid") or "?")
    print("检查通过。")
    return EXIT_OK


def cmd_sync(args) -> int:
    page_id = args.page or notion_page_id()
    with RunLogger(args.log_file, args.quiet) as log:
        try:
            if args.dry_run:
                notion, wr = _clients()
                Syncer(notion, wr, page_id=page_id, dry_run=True, force=args.force, log=log).run()
                return EXIT_OK
            with sync_lock(STATE_DIR, wait=args.lock_wait):
                notion, wr = _clients()
                Syncer(notion, wr, page_id=page_id, dry_run=False, force=args.force, log=log).run()
            return EXIT_OK
        except LockBusy:
            raise
        except Exception as exc:
            log(f"同步失败: {exc}")
            raise


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="xyz-notion",
        description="微信读书 -> Notion 同步与 Notion 自动化工具",
        epilog="示例: xyz-notion setup; xyz-notion check; xyz-notion sync --dry-run; xyz-notion sync",
    )
    parser.add_argument("--version", action="version", version=f"xyz-notion {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    page_opt = argparse.ArgumentParser(add_help=False)
    page_opt.add_argument("--page", help="目标 Notion 页面 URL 或 ID（默认读取已保存配置或环境变量 XYZ_NOTION_PAGE）")

    setup = sub.add_parser("setup", parents=[page_opt], help="交互式保存微信读书 API Key 与目标页面并验证连接")
    setup.add_argument("--key-stdin", action="store_true", help="强制从标准输入读取 Key")
    setup.set_defaults(func=cmd_setup)

    check = sub.add_parser("check", parents=[page_opt], help="检查 Notion 与微信读书连接")
    check.set_defaults(func=cmd_check)

    status = sub.add_parser("status", help="查看配置与本地状态（不访问网络）")
    status.set_defaults(func=cmd_status)

    sync = sub.add_parser("sync", parents=[page_opt], help="同步微信读书数据到 Notion")
    sync.add_argument("--dry-run", action="store_true", help="只读取与统计，不写入 Notion")
    sync.add_argument("--force", action="store_true", help="忽略本地状态，重新拉取所有书籍与笔记")
    sync.add_argument("--lock-wait", type=float, default=0.0, metavar="SECONDS",
                      help="同步锁被占用时最多等待秒数，默认 0（立即跳过）")
    sync.add_argument("--log-file", metavar="PATH", help="同步日志追加写入该文件")
    sync.add_argument("--quiet", action="store_true", help="控制台只输出错误，不输出进度日志")
    sync.set_defaults(func=cmd_sync)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except LockBusy as exc:
        print(f"跳过: {exc}", file=sys.stderr)
        return EXIT_BUSY
    except XyzNotionError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        print("已取消", file=sys.stderr)
        return EXIT_INTERRUPTED


if __name__ == "__main__":
    raise SystemExit(main())
