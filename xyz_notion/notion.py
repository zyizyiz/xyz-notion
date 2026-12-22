"""Minimal Notion hosted MCP client (streamable HTTP, JSON-RPC)."""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Any

from .config import NOTION_MCP_URL, XyzNotionError
from .dates import page_key


class NotionError(XyzNotionError):
    pass


class NotionMCP:
    def __init__(self, token: str, timeout: int = 90, retries: int = 3):
        if not token:
            raise NotionError("Empty Notion MCP token")
        self.token = token
        self.timeout = timeout
        self.retries = retries
        self._req_id = 0
        self.calls = 0

    def call(self, method: str, params: dict | None = None) -> dict:
        self._req_id += 1
        req_id = self._req_id
        body = json.dumps(
            {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}},
            ensure_ascii=False,
        ).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-03-26",
            "User-Agent": "xyz-notion/0.1",
        }
        last_error = None
        for attempt in range(1, self.retries + 1):
            req = urllib.request.Request(NOTION_MCP_URL, data=body, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read().decode("utf-8")
                self.calls += 1
                break
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:300]
                if exc.code in (401, 403):
                    raise NotionError(
                        f"Notion MCP 登录已失效（HTTP {exc.code}）；请在 omp/Orca 中重新登录 Notion。"
                    ) from None
                if exc.code in (429, 500, 502, 503, 504) and attempt < self.retries:
                    wait = exc.headers.get("Retry-After") if exc.headers else None
                    try:
                        delay = min(float(wait), 30.0) if wait else 1.5 * attempt
                    except ValueError:
                        delay = 1.5 * attempt
                    time.sleep(delay)
                    last_error = f"HTTP {exc.code}: {detail}"
                    continue
                raise NotionError(f"Notion MCP {method}: HTTP {exc.code}: {detail}") from None
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                last_error = str(exc)
                if attempt < self.retries:
                    time.sleep(1.5 * attempt)
                    continue
                raise NotionError(f"Notion MCP {method}: network error: {exc}") from None
        else:
            raise NotionError(f"Notion MCP {method}: retries exhausted: {last_error}")
        message = _parse_rpc(raw, req_id)
        if "error" in message:
            raise NotionError(f"Notion MCP {method}: {message['error']}")
        return message.get("result", {})

    def tool(self, name: str, arguments: dict | None = None) -> str:
        result = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        texts = [c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"]
        text = "\n".join(texts)
        if result.get("isError"):
            raise NotionError(f"{name}: {text[:500]}")
        return text

    def tool_json(self, name: str, arguments: dict | None = None):
        text = self.tool(name, arguments)
        try:
            parsed = json.loads(text)
        except ValueError:
            return {"text": text}
        if isinstance(parsed, dict) and parsed.get("code") and parsed.get("message") and not (
            "results" in parsed or "pages" in parsed
        ):
            raise NotionError(f"{name}: {parsed.get('code')}: {parsed.get('message')}")
        return parsed

    def fetch(self, entity_id: str) -> dict:
        data = self.tool_json("notion-fetch", {"id": entity_id})
        if isinstance(data, dict) and isinstance(data.get("text"), str):
            return data
        # Be tolerant of a raw markdown response.
        return {"text": json.dumps(data, ensure_ascii=False)}

    def fetch_text(self, entity_id: str) -> str:
        data = self.fetch(entity_id)
        text = data.get("text", "") if isinstance(data, dict) else ""
        return text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)

    def fetch_page(self, page_url: str) -> str:
        return self.fetch_text(page_url)

    def views(self, database_id_or_url: str) -> list[dict]:
        text = self.fetch_text(database_id_or_url)
        out = []
        for match in re.finditer(r'<view url="(view://[^"]+)">\s*(\{.*?\})\s*</view>', text, re.S):
            try:
                config = json.loads(match.group(2))
            except ValueError:
                config = {}
            out.append({"url": match.group(1), "config": config})
        return out

    def query_view(self, view_url: str, filter_properties: list[str] | None = None, max_pages: int = 200) -> list[dict]:
        rows: list[dict] = []
        cursor = None
        for _ in range(max_pages):
            data: dict[str, Any] = {"mode": "view", "view_url": view_url, "page_size": 100}
            if filter_properties:
                data["filter_properties"] = filter_properties
            if cursor:
                data["start_cursor"] = cursor
            result = self.tool_json("notion-query-data-sources", {"data": data})
            if not isinstance(result, dict) or "results" not in result:
                raise NotionError(f"notion-query-data-sources: unexpected result: {str(result)[:300]}")
            rows.extend(result.get("results") or [])
            cursor = result.get("next_cursor")
            if not result.get("has_more") or not cursor:
                break
        return rows

    def create_pages(self, data_source_url: str, pages: list[dict]) -> list[dict]:
        created: list[dict] = []
        for start in range(0, len(pages), 100):
            chunk = pages[start : start + 100]
            result = self.tool_json(
                "notion-create-pages",
                {
                    "parent": {"data_source_id": data_source_url},
                    "pages": chunk,
                    "allow_async": False,
                },
            )
            items = result.get("pages") if isinstance(result, dict) else None
            if not isinstance(items, list):
                raise NotionError(f"notion-create-pages: unexpected result: {str(result)[:300]}")
            for item in items:
                pid = item.get("id") or page_key(item.get("url", ""))
                if not pid:
                    raise NotionError("notion-create-pages: missing page id")
                created.append(
                    {
                        "id": pid.replace("-", ""),
                        "url": f"https://app.notion.com/p/{pid.replace('-', '')}",
                    }
                )
        return created

    def update_page(
        self,
        page_id_or_url: str,
        properties: dict | None = None,
        *,
        command: str = "update_properties",
        icon: str | None = None,
        cover: str | None = None,
        content: str | None = None,
    ) -> dict:
        args: dict[str, Any] = {
            "page_id": page_id_or_url,
            "command": command,
            "allow_async": False,
        }
        if properties is not None:
            args["properties"] = properties
        if icon is not None:
            args["icon"] = icon
        if cover is not None:
            args["cover"] = cover
        if content is not None:
            args["content"] = content
        return self.tool_json("notion-update-page", args)

    def delete_pages(self, page_ids: list[str]) -> dict:
        return self.tool_json(
            "notion-delete-pages", {"page_ids": page_ids, "user_confirmed": True}
        )

    def create_view(self, database_id: str, data_source_url: str, name: str, view_type: str = "table") -> str:
        result = self.tool(
            "notion-create-view",
            {
                "database_id": database_id,
                "data_source_id": data_source_url,
                "name": name,
                "type": view_type,
            },
        )
        match = re.search(r"view://[0-9a-fA-F-]+", result)
        if not match:
            raise NotionError(f"notion-create-view: no view url in response: {result[:200]}")
        return match.group(0)


def _parse_rpc(raw: str, req_id: int) -> dict:
    candidates: list[str] = []
    if raw.lstrip().startswith(("{", "[")):
        candidates.append(raw)
    else:
        data_lines = []
        for line in raw.splitlines():
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip(" "))
        if data_lines:
            candidates.append("\n".join(data_lines))
            candidates.append("".join(data_lines))
            candidates.extend(data_lines)
    last_value_error = None
    for candidate in candidates:
        candidate = candidate.strip()
        if not candidate:
            continue
        try:
            data = json.loads(candidate)
        except ValueError as exc:
            last_value_error = exc
            continue
        messages = data if isinstance(data, list) else [data]
        for message in messages:
            if isinstance(message, dict) and (message.get("id") == req_id or "error" in message):
                return message
        if messages and isinstance(messages[-1], dict):
            return messages[-1]
    raise NotionError(f"invalid/empty MCP response ({last_value_error or 'no data'}): {raw[:500]}")
