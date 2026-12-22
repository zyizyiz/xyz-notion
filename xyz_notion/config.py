"""Configuration, secret loading and ID helpers."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

NOTION_MCP_URL = "https://mcp.notion.com/mcp"
NOTION_MCP_CREDENTIAL = "mcp_oauth:profile:default:https://mcp.notion.com/mcp"
WEREAD_GATEWAY = "https://i.weread.qq.com/api/agent/gateway"
WEREAD_SKILL_VERSION = "1.0.7"

STATE_DIR = Path(os.environ.get("XYZ_NOTION_STATE_DIR", str(Path.home() / ".local/state/xyz-notion"))).expanduser()
WEREAD_KEY_FILE = Path(
    os.environ.get("XYZ_NOTION_WEREAD_KEY_FILE", str(Path.home() / ".config/xyz-notion/weread-api-key"))
).expanduser()
PAGE_FILE = Path(
    os.environ.get("XYZ_NOTION_PAGE_FILE", str(Path.home() / ".config/xyz-notion/page-id"))
).expanduser()

_ID_RE = re.compile(
    r"([0-9a-fA-F]{32}|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
)


class XyzNotionError(RuntimeError):
    pass


class ConfigError(XyzNotionError):
    pass


def page_id(value: str) -> str:
    """Return a 32-char Notion page/database ID from an ID or URL."""
    match = _ID_RE.search(value or "")
    if not match:
        raise ConfigError(f"无法解析 Notion 页面 ID: {value!r}")
    return match.group(1).replace("-", "")


def notion_page_id() -> str:
    value = os.environ.get("XYZ_NOTION_PAGE", "").strip()
    if not value and PAGE_FILE.is_file():
        try:
            value = PAGE_FILE.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ConfigError(f"无法读取页面配置文件 {PAGE_FILE}: {exc}") from exc
    if not value:
        raise ConfigError(
            "未配置目标 Notion 页面。\n"
            "请运行 `xyz-notion setup --page <页面URL或ID>` 保存，"
            "或传入 `--page`，或设置环境变量 XYZ_NOTION_PAGE"
        )
    return page_id(value)


def save_notion_page_id(value: str, path: Path | None = None) -> Path:
    target = path or PAGE_FILE
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(page_id(value) + "\n", encoding="utf-8")
        os.replace(tmp, target)
    except OSError as exc:
        raise ConfigError(f"无法保存页面配置到 {target}: {exc}") from exc
    return target


def validate_weread_api_key(key: str) -> str:
    key = (key or "").strip()
    if not key:
        raise ConfigError("微信读书 API Key 为空")
    if not key.startswith("wrk-"):
        raise ConfigError("微信读书 API Key 必须以 wrk- 开头")
    if any(ch.isspace() for ch in key):
        raise ConfigError("微信读书 API Key 不能包含空白字符")
    return key


def mask_key(key: str) -> str:
    key = key or ""
    if len(key) <= 10:
        return "••••"
    return f"{key[:4]}••••••••{key[-4:]}"


def load_weread_api_key() -> str:
    key = os.environ.get("WEREAD_API_KEY", "").strip()
    if not key and WEREAD_KEY_FILE.is_file():
        try:
            key = WEREAD_KEY_FILE.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ConfigError(f"无法读取微信读书 Key 文件 {WEREAD_KEY_FILE}: {exc}") from exc
    if not key:
        raise ConfigError(
            "未配置微信读书 API Key。\n"
            "1. 打开 https://weread.qq.com/r/weread-skills 登录并获取 wrk- 开头的 Key\n"
            "2. 运行 `xyz-notion setup`（或 `python3 -m xyz_notion setup`）交互式保存，\n"
            f"   也可写入 {WEREAD_KEY_FILE} 或设置环境变量 WEREAD_API_KEY"
        )
    return validate_weread_api_key(key)


def save_weread_api_key(key: str, path: Path | None = None) -> Path:
    """Atomically save the API key with 0600 permissions."""
    key = validate_weread_api_key(key)
    target = path or WEREAD_KEY_FILE
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(key + "\n", encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
        os.chmod(target, 0o600)
    except OSError as exc:
        raise ConfigError(f"无法保存微信读书 Key 到 {target}: {exc}") from exc
    return target


def load_notion_mcp_token() -> str:
    token = os.environ.get("NOTION_MCP_TOKEN", "").strip()
    if token:
        return token
    omp = shutil.which("omp") or str(Path.home() / ".local/bin/omp")
    try:
        proc = subprocess.run(
            [omp, "token", NOTION_MCP_CREDENTIAL],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except Exception as exc:  # noqa: BLE001 - surface actionable config error
        raise ConfigError(
            "无法通过 `omp token` 读取 Notion 登录凭据；请确认当前机器的 omp/Orca 已登录 Notion。"
        ) from exc
    token = proc.stdout.strip()
    if not token:
        raise ConfigError("Notion MCP 凭据为空；请确认 omp/Orca 已登录 Notion。")
    return token
