"""WeRead official Agent API Gateway client (skill_version 1.0.7)."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from .config import WEREAD_GATEWAY, WEREAD_SKILL_VERSION, XyzNotionError


class WeReadError(XyzNotionError):
    pass


class WeReadClient:
    def __init__(self, api_key: str, timeout: int = 30, retries: int = 3, interval: float = 0.12):
        if not api_key:
            raise WeReadError("Empty WeRead API key")
        self.api_key = api_key
        self.timeout = timeout
        self.retries = retries
        self.interval = interval

    def call(self, api_name: str, **params):
        body = {"api_name": api_name, "skill_version": WEREAD_SKILL_VERSION, **params}
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "xyz-notion/0.1",
        }
        last_error = None
        for attempt in range(1, self.retries + 1):
            req = urllib.request.Request(WEREAD_GATEWAY, data=data, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read().decode("utf-8")
                if self.interval:
                    time.sleep(self.interval)
                break
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:300]
                if exc.code in (401, 403):
                    raise WeReadError(
                        f"{api_name}: 微信读书 API Key 无效或已失效（HTTP {exc.code}）。"
                        "请重新获取 Key 并运行 `xyz-notion setup`。"
                    ) from None
                if exc.code in (429, 500, 502, 503, 504) and attempt < self.retries:
                    time.sleep(1.5 * attempt)
                    last_error = f"HTTP {exc.code}: {detail}"
                    continue
                raise WeReadError(f"{api_name}: HTTP {exc.code}: {detail}") from None
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                last_error = str(exc)
                if attempt < self.retries:
                    time.sleep(1.5 * attempt)
                    continue
                raise WeReadError(f"{api_name}: network error: {exc}") from None
        else:
            raise WeReadError(f"{api_name}: retries exhausted: {last_error}")
        try:
            payload = json.loads(raw)
        except ValueError:
            raise WeReadError(f"{api_name}: invalid JSON response: {raw[:200]}") from None
        if not isinstance(payload, dict):
            raise WeReadError(f"{api_name}: unexpected response type")
        errcode = payload.get("errcode", 0) or 0
        if errcode:
            errmsg = payload.get("errmsg") or payload.get("errMsg") or ""
            if errcode in (-2010, -2012):
                raise WeReadError(
                    f"{api_name}: WeRead 登录无效或 API Key 已失效（errcode {errcode}: {errmsg}）。"
                    "请重新获取 wrk- API Key 并更新本机配置。"
                )
            raise WeReadError(f"{api_name}: errcode {errcode}: {errmsg}")
        return payload

    # --- endpoints ---
    def profile(self):
        return self.call("/user")

    def shelf_sync(self):
        return self.call("/shelf/sync")

    def user_notebooks(self) -> list[dict]:
        books: list[dict] = []
        last_sort = None
        for _ in range(1000):
            params = {"count": 100}
            if last_sort is not None:
                params["lastSort"] = last_sort
            data = self.call("/user/notebooks", **params)
            page = data.get("books") or []
            books.extend(page)
            if not data.get("hasMore") or not page:
                break
            last_sort = page[-1].get("sort")
            if last_sort is None:
                break
        return books

    def book_info(self, book_id: str):
        return self.call("/book/info", bookId=str(book_id))

    def chapter_info(self, book_id: str) -> list[dict]:
        data = self.call("/book/chapterinfo", bookId=str(book_id))
        return extract_chapters(data)

    def get_progress(self, book_id: str):
        return self.call("/book/getprogress", bookId=str(book_id))

    def read_info(self, book_id: str):
        return self.call("/book/readinfo", bookId=str(book_id))

    def bookmark_list(self, book_id: str):
        return self.call("/book/bookmarklist", bookId=str(book_id))

    def review_list(self, book_id: str) -> list[dict]:
        reviews: list[dict] = []
        synckey = 0
        for _ in range(1000):
            data = self.call("/review/list/mine", bookid=str(book_id), synckey=synckey, count=100)
            page = data.get("reviews") or []
            for item in page:
                review = item.get("review") if isinstance(item, dict) and isinstance(item.get("review"), dict) else item
                if isinstance(review, dict):
                    reviews.append(review)
            if not data.get("hasMore"):
                break
            next_key = data.get("synckey")
            if next_key is None or next_key == synckey:
                break
            synckey = next_key
        return reviews

    def readdata_detail(self, mode: str = "monthly", base_time: int = 0):
        return self.call("/readdata/detail", mode=mode, baseTime=int(base_time))

    def album_info(self, album_id: str):
        return self.call("/album/info", albumId=str(album_id))


def extract_chapters(data) -> list[dict]:
    """Accept both documented {chapters:[...]} and older {data:[{updated:[...]}]} shapes."""
    if not isinstance(data, dict):
        return []
    if isinstance(data.get("chapters"), list):
        return [c for c in data["chapters"] if isinstance(c, dict)]
    items = data.get("data")
    if isinstance(items, list) and items:
        first = items[0]
        if isinstance(first, dict):
            for key in ("updated", "chapters"):
                if isinstance(first.get(key), list):
                    return [c for c in first[key] if isinstance(c, dict)]
    return []
