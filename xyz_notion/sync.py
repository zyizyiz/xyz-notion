"""WeRead -> Notion sync against the Bear‘s 微信读书 template."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from collections import Counter
from datetime import date
from pathlib import Path

from .config import STATE_DIR, XyzNotionError, notion_page_id
from .dates import (
    date_prop,
    datetime_prop,
    day_title,
    month_bounds,
    month_start_ts,
    month_title,
    norm_text,
    now_utc_iso,
    page_key,
    range_date_prop,
    rel_urls,
    local_midnight_ts,
    ts_to_date,
    week_bounds,
    week_title,
    year_bounds,
    year_start_ts,
    year_title,
)
from .notion import NotionError
from .render import render_note_chunks
from .weread import WeReadError, extract_chapters

# Property names requested from each data source view. Relations are kept where
# needed for de-duplication; everything else is omitted to stay under Notion's
# mention-target limit for view queries.
READ_PROPERTIES = {
    "书架": [
        "书名", "BookId", "Sort", "书架分类", "阅读状态", "我的评分", "豆瓣短评",
        "阅读时长", "阅读进度", "阅读天数", "链接", "ISBN", "简介", "封面",
        "时间", "开始阅读时间", "最后阅读时间",
    ],
    "作者": ["标题"],
    "分类": ["标题"],
    "章节": ["Name", "chapterUid", "chapterIdx", "level", "readAhead", "updateTime", "tar", "blockId", "书籍"],
    "阅读记录": ["标题", "时长", "时间戳", "日期", "书架"],
    "笔记": [
        "Name", "bookId", "reviewId", "blockId", "chapterUid", "range", "star", "abstract",
        "type", "style", "bookVersion", "Date", "书籍",
    ],
    "划线": [
        "Name", "bookId", "bookmarkId", "blockId", "chapterUid", "range", "colorStyle", "type",
        "style", "bookVersion", "Date", "书籍",
    ],
    "日": ["标题", "日期", "时长", "时间戳"],
    "周": ["标题", "日期"],
    "月": ["标题", "日期"],
    "年": ["标题", "日期"],
    "设置": [
        "标题", "同步书签", "根据划线颜色设置文字颜色", "样式", "最后同步时间",
        "WeReadCookie", "NotinToken", "NotinPage",
    ],
}
ALL_DB_NAMES = list(READ_PROPERTIES)
PERIOD_VIEW_NAME = "全部（同步用）"
RATING_MAP = {"poor": "⭐️", "fair": "⭐️⭐️⭐️", "good": "⭐️⭐️⭐️⭐️⭐️"}


def _atomic_dump(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _fake_url(seed: str) -> str:
    return "https://app.notion.com/p/" + hashlib.md5(seed.encode()).hexdigest()


class Syncer:
    def __init__(self, notion, weread, *, page_id: str | None = None, dry_run: bool = False,
                 force: bool = False, state_dir: Path | None = None, log=print):
        self.notion = notion
        self.wr = weread
        self.page_id = page_id or notion_page_id()
        self.dry_run = dry_run
        self.force = force
        self.state_path = (state_dir or STATE_DIR) / "state.json"
        self.log = log
        self.schema: dict[str, dict] = {}
        self.views: dict[str, str] = {}
        self.existing: dict[str, list[dict]] = {}
        self.created: Counter = Counter()
        self.updated: Counter = Counter()
        self.state = self._load_state()
        self.year_pages: dict[int, str] = {}
        self.month_pages: dict[tuple[int, int], str] = {}
        self.week_pages: dict[tuple[int, int], str] = {}
        self.day_pages: dict[date, str] = {}
        self.new_period_days: set[date] = set()
        self.book_select_options: set[str] = set()
        self.book_urls: dict[str, str] = {}
        self.author_pages: dict[str, str] = {}
        self.category_pages: dict[str, str] = {}
        self.chapter_keys: set[tuple[str, int]] = set()
        self.read_records: dict[tuple[str, str], dict] = {}
        self.bookmark_ids: set[str] = set()
        self.review_ids: set[str] = set()

    # ------------------------------------------------------------------ state
    def _load_state(self) -> dict:
        if self.state_path.is_file():
            try:
                data = json.loads(self.state_path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("page_id") == self.page_id:
                    data.setdefault("books", {})
                    data.setdefault("notes", {})
                    data.setdefault("page_notes", {})
                    return data
            except (ValueError, OSError):
                pass
        return {"page_id": self.page_id, "books": {}, "notes": {}, "page_notes": {}}

    def _save_state(self) -> None:
        if self.dry_run:
            return
        self.state["updated_at"] = now_utc_iso()
        _atomic_dump(self.state_path, self.state)

    # ------------------------------------------------------------ discovery
    def discover(self) -> None:
        text = self.notion.fetch_text(self.page_id)
        for match in re.finditer(
            r'<database url="([^"]+)"[^>]*data-source-url="(collection://[^"]+)"[^>]*>\s*([^<\n]+)\s*</database>',
            text,
        ):
            db_url, ds_url, name = match.group(1), match.group(2), norm_text(match.group(3))
            self.schema[name] = {"database_url": db_url, "database_id": page_key(db_url), "data_source": ds_url}
        missing = [name for name in ALL_DB_NAMES if name not in self.schema]
        if missing:
            raise XyzNotionError(f"目标页面缺少数据库: {', '.join(missing)}")
        # Select options for 书架分类 so we never send a rejected option.
        book_ds = self.notion.fetch_text(self.schema["书架"]["data_source"])
        state_match = re.search(r"<data-source-state>\s*(\{.*?\})\s*</data-source-state>", book_ds, re.S)
        if state_match:
            try:
                state_json = json.loads(state_match.group(1))
                opts = state_json.get("schema", {}).get("书架分类", {}).get("options") or []
                self.book_select_options = {o.get("name") for o in opts if o.get("name")}
            except ValueError:
                pass

    def resolve_views(self) -> None:
        for name, info in self.schema.items():
            views = self.notion.views(info["database_url"])
            chosen = None
            if name in ("日", "周", "月", "年"):
                for view in views:
                    if view["config"].get("name") == PERIOD_VIEW_NAME:
                        chosen = view["url"]
                        break
                if not chosen:
                    if self.dry_run:
                        raise XyzNotionError(f"{name} 数据库缺少视图「{PERIOD_VIEW_NAME}」，请先非 dry-run 运行一次")
                    chosen = self.notion.create_view(
                        info["database_id"], info["data_source"], PERIOD_VIEW_NAME, "table"
                    )
            else:
                preferred = {
                    "书架": "table", "章节": "table", "阅读记录": "table", "设置": "table",
                    "分类": "list", "作者": "list", "划线": "gallery", "笔记": "gallery",
                }.get(name, "table")
                candidates = [
                    v for v in views
                    if not v["config"].get("simpleFilters") and not v["config"].get("filters")
                ]
                candidates.sort(key=lambda v: (0 if v["config"].get("type") == preferred else 1,
                                               0 if name != "阅读记录" or v["config"].get("name") == "阅读记录" else 1))
                if candidates:
                    chosen = candidates[0]["url"]
                elif views:
                    chosen = views[0]["url"]
            if not chosen:
                raise XyzNotionError(f"无法为数据库 {name} 找到可读视图")
            self.views[name] = chosen

    def load_existing(self) -> None:
        for name in ALL_DB_NAMES:
            rows = self.notion.query_view(self.views[name], READ_PROPERTIES.get(name))
            self.existing[name] = rows
        self._build_maps()
        self.log("Notion 现有数据: " + ", ".join(f"{n}={len(self.existing[n])}" for n in ALL_DB_NAMES))

    def _build_maps(self) -> None:
        self.book_by_id: dict[str, dict] = {}
        self.page_to_book_id: dict[str, str] = {}
        for row in self.existing["书架"]:
            bid = norm_text(row.get("BookId"))
            if not bid:
                continue
            self.book_by_id[bid] = row
            self.book_urls[bid] = row.get("url") or ""
            pid = page_key(row.get("url"))
            if pid:
                self.page_to_book_id[pid] = bid
        self.author_pages = {norm_text(r.get("标题")): r.get("url") for r in self.existing["作者"] if norm_text(r.get("标题"))}
        self.category_pages = {norm_text(r.get("标题")): r.get("url") for r in self.existing["分类"] if norm_text(r.get("标题"))}
        self.year_rows_by_title = {norm_text(r.get("标题")): r for r in self.existing["年"]}
        self.month_rows_by_title = {norm_text(r.get("标题")): r for r in self.existing["月"]}
        self.week_rows_by_title = {norm_text(r.get("标题")): r for r in self.existing["周"]}
        self.day_rows_by_title = {norm_text(r.get("标题")): r for r in self.existing["日"] if norm_text(r.get("标题"))}
        self.chapter_rows: dict[tuple[str, int], dict] = {}
        for row in self.existing["章节"]:
            bids = rel_urls(row.get("书籍"))
            if not bids:
                continue
            bid = self.page_to_book_id.get(page_key(bids[0]))
            try:
                uid = int(row.get("chapterUid"))
            except (TypeError, ValueError):
                continue
            if bid:
                self.chapter_rows[(bid, uid)] = row
        self.chapter_keys = set(self.chapter_rows)
        self.read_records = {}
        for row in self.existing["阅读记录"]:
            bids = rel_urls(row.get("书架"))
            if not bids:
                continue
            bid = self.page_to_book_id.get(page_key(bids[0]))
            if bid:
                self.read_records[(bid, norm_text(row.get("标题")))] = row
        self.bookmark_by_id = {norm_text(r.get("bookmarkId")): r for r in self.existing["划线"] if norm_text(r.get("bookmarkId"))}
        self.review_by_id = {norm_text(r.get("reviewId")): r for r in self.existing["笔记"] if norm_text(r.get("reviewId"))}
        self.bookmark_ids = set(self.bookmark_by_id)
        self.review_ids = set(self.review_by_id)
        self.bookmark_count = Counter(norm_text(r.get("bookId")) for r in self.existing["划线"] if norm_text(r.get("bookId")))
        self.review_count = Counter(norm_text(r.get("bookId")) for r in self.existing["笔记"] if norm_text(r.get("bookId")))
        # Period caches
        for title, row in self.year_rows_by_title.items():
            if title.isdigit():
                self.year_pages[int(title)] = row.get("url")
        for title, row in self.month_rows_by_title.items():
            m = re.match(r"(\d{4})年(\d{1,2})月$", title)
            if m:
                self.month_pages[(int(m.group(1)), int(m.group(2)))] = row.get("url")
        for title, row in self.week_rows_by_title.items():
            m = re.match(r"(\d{4})年第(\d{1,2})周$", title)
            if m:
                self.week_pages[(int(m.group(1)), int(m.group(2)))] = row.get("url")
        for row in self.existing["日"]:
            d = None
            title = norm_text(row.get("标题"))
            m = re.match(r"(\d{4})年(\d{1,2})月(\d{1,2})日$", title)
            if m:
                try:
                    d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                except ValueError:
                    d = None
            if d is None and row.get("date:日期:start"):
                try:
                    d = date.fromisoformat(str(row["date:日期:start"])[:10])
                except ValueError:
                    d = None
            if d is not None:
                self.day_pages[d] = row.get("url")

    # ---------------------------------------------------------- write helpers
    def _create(self, ds_name: str, payloads: list[dict]) -> list[dict]:
        if not payloads:
            return []
        self.created[ds_name] += len(payloads)
        if self.dry_run:
            return [{"id": "", "url": _fake_url(f"{ds_name}:{i}:{json.dumps(p, sort_keys=True, ensure_ascii=False)}")}
                    for i, p in enumerate(payloads)]
        return self.notion.create_pages(self.schema[ds_name]["data_source"], payloads)

    def _update(self, ds_name: str, page_url: str, properties: dict, icon: str | None = None) -> None:
        self.updated[ds_name] += 1
        if self.dry_run:
            return
        self.notion.update_page(page_url, properties, command="update_properties", icon=icon)

    def _append_content(self, page_url: str, content: str) -> None:
        if self.dry_run:
            return
        self.notion.update_page(page_url, command="insert_content", content=content)

    # ---------------------------------------------------------- named entities
    def ensure_named(self, ds_name: str, icon: str, names: list[str], cache: dict[str, str]) -> None:
        missing = []
        seen = set()
        for raw in names:
            name = norm_text(raw)
            if not name or name in cache or name in seen:
                continue
            seen.add(name)
            missing.append(name)
        if not missing:
            return
        payloads = [{"properties": {"标题": name}, "icon": icon} for name in missing]
        results = self._create(ds_name, payloads)
        for name, res in zip(missing, results):
            cache[name] = res["url"]

    # ------------------------------------------------------------ periods
    def ensure_periods(self, dates: set[date]) -> None:
        if not dates:
            return
        # years
        missing_years = sorted({d.year for d in dates if d.year not in self.year_pages})
        if missing_years:
            payloads = []
            for y in missing_years:
                start, end = year_bounds(date(y, 1, 1))
                payloads.append({"properties": {"标题": str(y), **range_date_prop("日期", start, end)},
                                 "icon": "icons/target_gray"})
            for y, res in zip(missing_years, self._create("年", payloads)):
                self.year_pages[y] = res["url"]
        # months
        month_keys = sorted({(d.year, d.month) for d in dates if (d.year, d.month) not in self.month_pages})
        if month_keys:
            payloads = []
            for y, m in month_keys:
                d = date(y, m, 1)
                start, end = month_bounds(d)
                payloads.append({"properties": {"标题": month_title(d), **range_date_prop("日期", start, end)},
                                 "icon": "icons/target_gray"})
            for key, res in zip(month_keys, self._create("月", payloads)):
                self.month_pages[key] = res["url"]
        # weeks
        week_reps: dict[tuple[int, int], date] = {}
        for d in dates:
            iso = d.isocalendar()
            week_reps.setdefault((iso.year, iso.week), d)
        missing_weeks = sorted(k for k in week_reps if k not in self.week_pages)
        if missing_weeks:
            payloads = []
            for key in missing_weeks:
                d = week_reps[key]
                start, end = week_bounds(d)
                payloads.append({"properties": {"标题": week_title(d), **range_date_prop("日期", start, end)},
                                 "icon": "icons/target_gray"})
            for key, res in zip(missing_weeks, self._create("周", payloads)):
                self.week_pages[key] = res["url"]
        # days
        missing_days = sorted(d for d in dates if d not in self.day_pages)
        if missing_days:
            payloads = []
            for d in missing_days:
                iso = d.isocalendar()
                props = {
                    "标题": day_title(d),
                    **date_prop("日期", d),
                    "时长": 0,
                    "时间戳": local_midnight_ts(d),
                    "年": [self.year_pages[d.year]],
                    "月": [self.month_pages[(d.year, d.month)]],
                    "周": [self.week_pages[(iso.year, iso.week)]],
                }
                payloads.append({"properties": props, "icon": "icons/target_gray"})
            for d, res in zip(missing_days, self._create("日", payloads)):
                self.day_pages[d] = res["url"]
                self.new_period_days.add(d)

    # ------------------------------------------------------------ read data
    def fetch_read_days(self) -> dict[date, int]:
        days: dict[date, int] = {}
        try:
            overall = self.wr.readdata_detail("overall", 0)
        except WeReadError as exc:
            self.log(f"阅读统计读取失败，跳过: {exc}")
            return days
        years = {ts_to_date(time.time()).year}
        for key, value in (overall.get("readTimes") or {}).items():
            try:
                if int(value or 0) > 0:
                    years.add(ts_to_date(key).year)
            except (TypeError, ValueError, OSError):
                pass
        now_year = ts_to_date(time.time()).year

        def merge(mapping):
            for key, value in (mapping or {}).items():
                try:
                    ts = int(key)
                    seconds = int(value)
                except (TypeError, ValueError):
                    continue
                if seconds < 0:
                    continue
                days[ts_to_date(ts)] = days.get(ts_to_date(ts), 0) + seconds

        for year in sorted(y for y in years if y <= now_year):
            try:
                annual = self.wr.readdata_detail("annually", year_start_ts(date(year, 1, 1)))
            except WeReadError as exc:
                self.log(f"获取 {year} 年阅读统计失败: {exc}")
                continue
            daily = annual.get("dailyReadTimes")
            if isinstance(daily, dict) and daily:
                merge(daily)
                continue
            buckets = annual.get("readTimes") or {}
            if not buckets and not annual.get("totalReadTime"):
                continue
            active_months = set()
            for key, value in buckets.items():
                try:
                    if int(value) > 0:
                        d = ts_to_date(key)
                        if d.year == year:
                            active_months.add(d.month)
                except (TypeError, ValueError, OSError):
                    continue
            if not active_months:
                active_months = set(range(1, 13))
            for month in sorted(active_months):
                if year == now_year and month > ts_to_date(time.time()).month:
                    break
                try:
                    monthly = self.wr.readdata_detail(
                        "monthly", month_start_ts(date(year, month, 1))
                    )
                except WeReadError as exc:
                    self.log(f"获取 {year}-{month:02d} 阅读统计失败: {exc}")
                    continue
                if isinstance(monthly.get("dailyReadTimes"), dict) and monthly["dailyReadTimes"]:
                    merge(monthly["dailyReadTimes"])
                else:
                    merge(monthly.get("readTimes") or {})
        return days

    # ------------------------------------------------------------ book data
    def _book_signature(self, item: dict, archive: str, notebook_sort) -> dict:
        return {
            "readUpdateTime": int(item.get("readUpdateTime") or 0),
            "finishReading": int(item.get("finishReading") or 0),
            "updateTime": int(item.get("updateTime") or 0),
            "secret": int(item.get("secret") or 0),
            "isTop": int(item.get("isTop") or 0),
            "title": item.get("title") or "",
            "cover": item.get("cover") or "",
            "author": item.get("author") or "",
            "category": item.get("category") or "",
            "archive": archive or "",
            "notebook_sort": notebook_sort if notebook_sort is not None else None,
        }

    def prepare_book(self, item: dict, archive: str, notebook_sort, existing_row: dict | None) -> dict:
        book_id = str(item.get("bookId"))
        info, read = {}, {}
        try:
            info = self.wr.book_info(book_id) or {}
        except WeReadError as exc:
            self.log(f"书籍信息失败 {book_id}: {exc}")
        try:
            read = self.wr.read_info(book_id) or {}
        except WeReadError as exc:
            self.log(f"阅读明细失败 {book_id}: {exc}")
        detail = read.get("readDetail") if isinstance(read.get("readDetail"), dict) else {}
        existing_props = existing_row or {}
        reading_time = read.get("readingTime")
        if reading_time is None:
            reading_time = detail.get("totalReadingTime")
        if reading_time is None:
            reading_time = existing_props.get("阅读时长") or 0
        reading_time = int(reading_time or 0)
        progress = read.get("readingProgress")
        if progress is None:
            progress = 0
        marked_done = bool(read.get("finishedDate")) or int(item.get("finishReading") or 0) == 1
        if marked_done:
            progress = 100
        status = "已读" if marked_done else ("在读" if reading_time >= 60 else "想读")
        event_ts = (read.get("finishedDate") or detail.get("lastReadingDate")
                    or read.get("lastReadingDate") or read.get("readingBookDate")
                    or item.get("readUpdateTime"))
        start_ts = detail.get("beginReadingDate") or read.get("readingBookDate")
        last_ts = detail.get("lastReadingDate") or read.get("lastReadingDate") or item.get("readUpdateTime")
        cover = info.get("cover") or item.get("cover") or (existing_props.get("封面") if isinstance(existing_props.get("封面"), str) and existing_props["封面"].startswith("http") else "")
        if cover and "/s_" in cover:
            cover = cover.replace("/s_", "/t7_")
        link = (info.get("readerLink") or item.get("readerLink") or info.get("deepLink")
                or item.get("deepLink") or existing_props.get("链接") or "")
        author_text = info.get("author") or item.get("author") or ""
        authors = [a for a in re.split(r"\s+", str(author_text).strip()) if a]
        categories = []
        if isinstance(info.get("categories"), list):
            categories = [c.get("title") or c.get("name") for c in info["categories"] if isinstance(c, dict)]
        if not categories:
            cat = info.get("category") or item.get("category") or ""
            if cat:
                categories = [str(cat)]
        categories = [c for c in categories if c]
        rating = None
        rating_detail = info.get("newRatingDetail")
        if isinstance(rating_detail, dict):
            rating = RATING_MAP.get(rating_detail.get("myRating"))
        if not rating and not existing_props.get("我的评分") and status == "已读":
            rating = "未评分"
        read_entries = []
        for row in detail.get("data") or []:
            if not isinstance(row, dict):
                continue
            try:
                ts = int(row.get("readDate"))
                seconds = int(row.get("readTime") or 0)
            except (TypeError, ValueError):
                continue
            if seconds > 0:
                read_entries.append((ts, seconds))
        new_rating = info.get("newRating")
        if new_rating in (None, "", 0, "0"):
            new_rating = existing_props.get("评分")
        raw = {
            "book_id": book_id,
            "title": info.get("title") or item.get("title") or existing_props.get("书名") or "",
            "isbn": info.get("isbn") or existing_props.get("ISBN") or "",
            "intro": info.get("intro") or item.get("intro") or "",
            "link": link,
            "sort": int(notebook_sort) if notebook_sort is not None else int(existing_props.get("Sort") or 0),
            "rating": new_rating,
            "my_rating": rating or existing_props.get("我的评分"),
            "progress": max(0.0, min(1.0, float(progress) / 100.0)),
            "reading_time": reading_time,
            "reading_days": int(detail.get("totalReadDay") or 0),
            "status": status,
            "cover": cover,
            "archive": archive or existing_props.get("书架分类") or "",
            "authors": authors,
            "categories": categories,
            "event_ts": int(event_ts) if event_ts else None,
            "start_ts": int(start_ts) if start_ts else None,
            "last_ts": int(last_ts) if last_ts else None,
            "read_entries": read_entries,
            "existing_row": existing_row,
            "is_new": existing_row is None,
        }
        return raw

    def write_books(self, plans: list[dict]) -> None:
        new_pages = []
        new_ids = []
        for plan in plans:
            if plan["archive"] and self.book_select_options and plan["archive"] not in self.book_select_options:
                fallback = (plan["existing_row"] or {}).get("书架分类") or ""
                if fallback not in self.book_select_options:
                    fallback = ""
                self.log(f"跳过未知书架分类选项: {plan['archive']!r}")
                plan["archive"] = fallback
            props = self._book_props(plan)
            cover = plan.get("cover") or None
            if plan.get("is_new"):
                page = {"properties": props}
                if cover:
                    page["icon"] = cover
                new_pages.append(page)
                new_ids.append(plan["book_id"])
            else:
                row = plan["existing_row"]
                self._update("书架", row.get("url") or self.book_urls[plan["book_id"]], props, icon=cover)
                row["Sort"] = plan["sort"]
                self.state["books"][plan["book_id"]] = plan["signature"]
        if new_pages:
            results = self._create("书架", new_pages)
            for bid, res in zip(new_ids, results):
                self.book_urls[bid] = res["url"]
                pid = page_key(res["url"])
                if pid:
                    self.page_to_book_id[pid] = bid
            for plan in plans:
                if plan["is_new"]:
                    self.state["books"][plan["book_id"]] = plan["signature"]

    def _book_props(self, plan: dict) -> dict:
        props: dict = {
            "书名": plan["title"][:2000],
            "BookId": plan["book_id"],
            "Sort": plan["sort"],
            "阅读进度": plan["progress"],
            "阅读时长": plan["reading_time"],
            "阅读天数": plan["reading_days"],
            "阅读状态": plan["status"],
        }
        if plan["isbn"]:
            props["ISBN"] = plan["isbn"]
        if plan["link"]:
            props["链接"] = plan["link"]
        if plan["intro"]:
            props["简介"] = plan["intro"]
        if plan["rating"] is not None:
            props["评分"] = plan["rating"]
        if plan["my_rating"]:
            props["我的评分"] = plan["my_rating"]
        if plan["cover"]:
            props["封面"] = [plan["cover"]]
        if plan["archive"]:
            if not self.book_select_options or plan["archive"] in self.book_select_options:
                props["书架分类"] = plan["archive"]
        if plan["event_ts"]:
            d = ts_to_date(plan["event_ts"])
            iso = d.isocalendar()
            props.update(datetime_prop("时间", plan["event_ts"]))
            props.update({
                "年": [self.year_pages[d.year]],
                "月": [self.month_pages[(d.year, d.month)]],
                "周": [self.week_pages[(iso.year, iso.week)]],
                "日": [self.day_pages[d]],
            })
        if plan["start_ts"]:
            props.update(datetime_prop("开始阅读时间", plan["start_ts"]))
        if plan["last_ts"]:
            props.update(datetime_prop("最后阅读时间", plan["last_ts"]))
        if plan["is_new"]:
            props["作者"] = [self.author_pages[norm_text(a)] for a in plan["authors"] if norm_text(a) in self.author_pages]
            props["分类"] = [self.category_pages[norm_text(c)] for c in plan["categories"] if norm_text(c) in self.category_pages]
        return props

    # ------------------------------------------------------------ notes data
    def prepare_notes(self, notebooks: dict[str, dict], shelf_ids: set[str]) -> list[dict]:
        plans = []
        for book_id, nb in notebooks.items():
            existing_row = self.book_by_id.get(book_id)
            if existing_row is None and book_id not in shelf_ids:
                continue
            sort = int(nb.get("sort") or 0)
            expected_reviews = nb.get("reviewCount")
            expected_bookmarks = nb.get("noteCount")
            counts_match = (
                (expected_reviews is None or int(expected_reviews) == self.review_count[book_id])
                and (expected_bookmarks is None or int(expected_bookmarks) == self.bookmark_count[book_id])
            )
            if not self.force and self.state["notes"].get(book_id) == sort and counts_match:
                continue
            try:
                chapters_raw = self.wr.chapter_info(book_id)
            except WeReadError as exc:
                self.log(f"章节读取失败 {book_id}: {exc}")
                chapters_raw = []
            try:
                bm_data = self.wr.bookmark_list(book_id) or {}
            except WeReadError as exc:
                self.log(f"划线读取失败 {book_id}: {exc}")
                bm_data = {}
            try:
                reviews_raw = self.wr.review_list(book_id)
            except WeReadError as exc:
                self.log(f"笔记读取失败 {book_id}: {exc}")
                reviews_raw = []
            chapter_info: dict[int, dict] = {}
            for ch in list(chapters_raw) + extract_chapters(bm_data):
                try:
                    uid = int(ch.get("chapterUid"))
                except (TypeError, ValueError):
                    continue
                chapter_info[uid] = {
                    "title": ch.get("title") or "",
                    "level": ch.get("level") or 1,
                    "chapterIdx": ch.get("chapterIdx"),
                    "readAhead": ch.get("readAhead") or 0,
                    "updateTime": ch.get("updateTime") or 0,
                    "tar": ch.get("tar") or "",
                }
            bookmarks = [b for b in (bm_data.get("updated") or bm_data.get("bookmarks") or []) if isinstance(b, dict)]
            new_items = []
            seen_bm, seen_rv = set(), set()
            for b in bookmarks:
                bid = norm_text(b.get("bookmarkId"))
                if not bid or bid in self.bookmark_ids or bid in seen_bm:
                    continue
                if b.get("type") == 0:
                    continue
                seen_bm.add(bid)
                uid = int(b.get("chapterUid") or 0)
                new_items.append({"kind": "bookmark", "id": bid, "chapterUid": uid, "data": b})
            for review in reviews_raw:
                if not isinstance(review, dict):
                    continue
                rid = norm_text(review.get("reviewId"))
                if not rid or rid in self.review_ids or rid in seen_rv:
                    continue
                seen_rv.add(rid)
                if review.get("type") == 4 or not review.get("chapterUid"):
                    uid = 1000000
                    if 1000000 not in chapter_info:
                        chapter_info[1000000] = {"title": "点评", "level": 1, "chapterIdx": 1000000,
                                                "readAhead": 0, "updateTime": 0, "tar": ""}
                else:
                    try:
                        uid = int(review.get("chapterUid"))
                    except (TypeError, ValueError):
                        uid = 0
                new_items.append({"kind": "review", "id": rid, "chapterUid": uid, "data": review})
            chapters_to_add = {}
            for item in new_items:
                uid = item["chapterUid"]
                if (book_id, uid) not in self.chapter_rows and uid not in chapters_to_add:
                    chapters_to_add[uid] = chapter_info.get(uid) or {
                        "title": f"章节 {uid}" if uid else "", "level": 1, "chapterIdx": uid,
                        "readAhead": 0, "updateTime": 0, "tar": "",
                    }
            plans.append({
                "book_id": book_id, "sort": sort, "new_items": new_items,
                "chapter_info": chapter_info, "chapters_to_add": chapters_to_add,
                "existing_row": existing_row,
            })
        return plans

    def write_chapters(self, plans: list[dict]) -> None:
        payloads = []
        keys = []
        for plan in plans:
            book_id = plan["book_id"]
            book_url = self.book_urls.get(book_id)
            if not book_url:
                continue
            for uid, info in plan["chapters_to_add"].items():
                if (book_id, uid) in self.chapter_rows:
                    continue
                try:
                    idx = int(info.get("chapterIdx") if info.get("chapterIdx") is not None else uid)
                except (TypeError, ValueError):
                    idx = uid
                props = {
                    "Name": str(info.get("title") or f"章节 {uid}")[:2000],
                    "blockId": "",
                    "chapterUid": int(uid),
                    "chapterIdx": idx,
                    "level": int(info.get("level") or 1),
                    "readAhead": int(info.get("readAhead") or 0),
                    "updateTime": int(info.get("updateTime") or 0),
                    "tar": str(info.get("tar") or ""),
                    "书籍": [book_url],
                }
                payloads.append({"properties": props, "icon": "icons/tag_gray"})
                keys.append((book_id, uid))
        if not payloads:
            return
        results = self._create("章节", payloads)
        for key, res in zip(keys, results):
            self.chapter_rows[key] = {"url": res["url"]}

    def write_book_page_content(self, plans: list[dict]) -> None:
        for plan in plans:
            book_id = plan["book_id"]
            book_url = self.book_urls.get(book_id)
            if not book_url or not plan["new_items"]:
                continue
            done = set(self.state["page_notes"].get(book_id, []))
            items = [it for it in plan["new_items"] if it["id"] not in done]
            if not items:
                continue
            if self.dry_run:
                self.log(f"将为《{self.book_by_id.get(book_id, {}).get('书名', book_id)}》追加 {len(items)} 条笔记内容")
                continue
            existing_content = ""
            if plan["existing_row"] is not None:
                try:
                    text = self.notion.fetch_text(book_url)
                    m = re.search(r"<content>\s*(.*?)\s*</content>", text, re.S)
                    existing_content = m.group(1) if m else ""
                except NotionError as exc:
                    self.log(f"读取书籍页面失败 {book_id}: {exc}")
            chunks = render_note_chunks(
                items, plan["chapter_info"], existing_content,
                show_color=self.show_color, block_style=self.block_style,
            )
            if plan["existing_row"] is None and not existing_content and chunks:
                chunks[0] = "<table-of-contents />\n\n" + chunks[0]
            for chunk in chunks:
                self._append_content(book_url, chunk)
            self.state["page_notes"][book_id] = sorted(done | {it["id"] for it in items})
            self._save_state()

    def write_note_rows(self, plans: list[dict]) -> None:
        bm_payloads, rv_payloads = [], []
        for plan in plans:
            book_id = plan["book_id"]
            book_url = self.book_urls.get(book_id)
            if not book_url:
                continue
            for item in plan["new_items"]:
                data = item["data"]
                raw_date = data.get("createTime")
                try:
                    create_ts = int(raw_date) if raw_date else None
                except (TypeError, ValueError):
                    create_ts = None
                date_props = {}
                if create_ts:
                    d = ts_to_date(create_ts)
                    iso = d.isocalendar()
                    date_props = {
                        **datetime_prop("Date", create_ts),
                        "书籍": [book_url],
                        "日": [self.day_pages[d]],
                        "周": [self.week_pages[(iso.year, iso.week)]],
                        "月": [self.month_pages[(d.year, d.month)]],
                        "年": [self.year_pages[d.year]],
                    }
                if item["kind"] == "bookmark":
                    props = {
                        "Name": str(data.get("markText") or "")[:2000],
                        "bookId": str(data.get("bookId") or book_id),
                        "bookmarkId": str(data.get("bookmarkId") or item["id"]),
                        "chapterUid": int(data.get("chapterUid") or 0),
                        "range": str(data.get("range") or ""),
                        "bookVersion": int(data.get("bookVersion") or 0),
                        "colorStyle": int(data.get("colorStyle") or 0),
                        "type": int(data.get("type") or 1),
                        "style": int(data.get("style") or 0),
                        "书籍": [book_url],
                    }
                    props.update(date_props)
                    bm_payloads.append({"properties": props, "icon": "icons/bookmark_gray"})
                else:
                    content = str(data.get("content") or data.get("abstract") or "点评")
                    props = {
                        "Name": content[:2000],
                        "bookId": str(data.get("bookId") or book_id),
                        "reviewId": str(data.get("reviewId") or item["id"]),
                        "bookVersion": int(data.get("bookVersion") or 0),
                        "chapterUid": int(item["chapterUid"]),
                        "type": int(data.get("type") or 1),
                        "style": str(data.get("style") or ""),
                        "书籍": [book_url],
                    }
                    for key, src in (("abstract", "abstract"), ("range", "range"), ("star", "star")):
                        if data.get(src) is not None:
                            props[key] = data[src] if key == "star" else str(data[src])
                    props.update(date_props)
                    rv_payloads.append({"properties": props, "icon": "icons/tag_gray"})
        if bm_payloads:
            self._create("划线", bm_payloads)
        if rv_payloads:
            self._create("笔记", rv_payloads)
        # Sort updates for notebook books that were not rewritten in the shelf pass.
        for plan in plans:
            book_id = plan["book_id"]
            row = plan["existing_row"]
            if row is not None and row.get("Sort") != plan["sort"]:
                self._update("书架", row.get("url") or self.book_urls[book_id], {"Sort": plan["sort"]})
                self.state["books"].setdefault(book_id, {})["notebook_sort"] = plan["sort"]
            self.state["notes"][book_id] = plan["sort"]

    # ------------------------------------------------------------ stats data
    def write_read_records(self, plans: list[dict]) -> None:
        updates, payloads = [], []
        for plan in plans:
            book_id = plan["book_id"]
            book_url = self.book_urls.get(book_id)
            if not book_url:
                continue
            for ts, seconds in plan["read_entries"]:
                d = ts_to_date(ts)
                title = d.isoformat()
                existing = self.read_records.get((book_id, title))
                if existing is not None:
                    if int(existing.get("时长") or 0) != seconds:
                        updates.append((existing.get("url"), seconds))
                    continue
                props = {
                    "标题": title,
                    **date_prop("日期", d),
                    "时长": seconds,
                    "时间戳": int(ts),
                    "书架": [book_url],
                }
                payloads.append({"properties": props, "icon": "icons/target_red"})
                self.read_records[(book_id, title)] = {"url": ""}
        for url, seconds in updates:
            self._update("阅读记录", url, {"时长": seconds})
        if payloads:
            self._create("阅读记录", payloads)

    def write_stats(self, read_days: dict[date, int]) -> None:
        updates, payloads = [], []
        for d, seconds in sorted(read_days.items()):
            title = day_title(d)
            existing = self.day_rows_by_title.get(title)
            if existing is not None:
                # A zero from WeRead means this account did not read that day; never
                # clobber historical rows that may belong to another synced account.
                if seconds > 0 and int(existing.get("时长") or 0) != seconds:
                    updates.append((existing.get("url"), seconds))
            elif seconds <= 0:
                continue
            elif d in self.new_period_days:
                updates.append((self.day_pages[d], seconds))
            else:
                iso = d.isocalendar()
                props = {
                    "标题": title,
                    **date_prop("日期", d),
                    "时长": int(seconds),
                    "时间戳": local_midnight_ts(d),
                    "年": [self.year_pages[d.year]],
                    "月": [self.month_pages[(d.year, d.month)]],
                    "周": [self.week_pages[(iso.year, iso.week)]],
                }
                payloads.append({"properties": props, "icon": "icons/target_gray"})
        for url, seconds in updates:
            if url:
                self._update("日", url, {"时长": int(seconds)})
        if payloads:
            self._create("日", payloads)

    def write_settings(self) -> None:
        rows = self.existing.get("设置") or []
        row = next((r for r in rows if norm_text(r.get("标题")) == "设置"), rows[0] if rows else None)
        if not row:
            return
        props = {"date:最后同步时间:start": now_utc_iso(), "date:最后同步时间:is_datetime": 1}
        self._update("设置", row.get("url"), props)

    def _load_settings(self) -> None:
        rows = self.existing.get("设置") or []
        row = next((r for r in rows if norm_text(r.get("标题")) == "设置"), rows[0] if rows else None)
        if not row:
            self.show_color, self.block_style, self.sync_bookmark = True, "callout", True
            return
        show = row.get("根据划线颜色设置文字颜色")
        self.show_color = show in (True, "__YES__", "Yes", "true")
        style = norm_text(row.get("样式")) or "callout"
        self.block_style = style if style in ("callout", "quote", "paragraph", "bulleted_list_item", "numbered_list_item") else "callout"
        sb = row.get("同步书签")
        self.sync_bookmark = sb in (True, "__YES__", "Yes", "true")

    # ------------------------------------------------------------ main flow
    def run(self) -> dict:
        self.log("发现 Notion 数据库...")
        self.discover()
        self.resolve_views()
        self.log("读取 Notion 现有数据...")
        self.load_existing()
        self._load_settings()

        self.log("读取微信读书书架与笔记本...")
        shelf = self.wr.shelf_sync()
        notebooks_list = self.wr.user_notebooks()
        notebooks = {str(nb.get("bookId")): nb for nb in notebooks_list if nb.get("bookId")}
        shelf_books = [b for b in (shelf.get("books") or []) if isinstance(b, dict) and b.get("bookId")]
        albums = shelf.get("albums") or []
        if albums:
            self.log(f"提示: 微信读书返回 {len(albums)} 个有声书专辑，当前模板书架只同步电子书")
        archive_map = {}
        for arch in shelf.get("archive") or []:
            name = arch.get("name") or ""
            for bid in arch.get("bookIds") or []:
                archive_map[str(bid)] = name
        shelf_ids = {str(b.get("bookId")) for b in shelf_books}

        # ---- prepare books needing metadata sync
        book_plans = []
        author_names: list[str] = []
        category_names: list[str] = []
        for item in shelf_books:
            book_id = str(item.get("bookId"))
            archive = archive_map.get(book_id, "")
            nb_sort = notebooks.get(book_id, {}).get("sort")
            existing_row = self.book_by_id.get(book_id)
            sig = self._book_signature(item, archive, nb_sort)
            if (
                not self.force
                and existing_row is not None
                and self.state["books"].get(book_id) == sig
            ):
                continue
            plan = self.prepare_book(item, archive, nb_sort, existing_row)
            plan["signature"] = sig
            if plan["is_new"]:
                author_names.extend(plan["authors"])
                category_names.extend(plan["categories"])
            book_plans.append(plan)
        # Make sure titles of books not on shelf but in Notion still have URLs.
        for bid, row in self.book_by_id.items():
            self.book_urls.setdefault(bid, row.get("url") or "")

        # ---- prepare notes
        self.log(f"准备同步：{len(book_plans)} 本书，检查 {len(notebooks)} 本有笔记的书...")
        note_plans = self.prepare_notes(notebooks, shelf_ids | set(self.book_by_id))

        # ---- prepare stats
        self.log("读取微信读书阅读统计...")
        read_days = self.fetch_read_days()

        # ---- ensure authors / categories
        if author_names:
            self.ensure_named("作者", "icons/user-circle-filled_gray", author_names, self.author_pages)
        if category_names:
            self.ensure_named("分类", "icons/tag_gray", category_names, self.category_pages)

        # ---- ensure all period pages needed
        period_dates: set[date] = {d for d, seconds in read_days.items() if seconds > 0}
        for plan in book_plans:
            if plan.get("event_ts"):
                period_dates.add(ts_to_date(plan["event_ts"]))
        for plan in note_plans:
            for item in plan["new_items"]:
                raw = item["data"].get("createTime")
                if raw:
                    try:
                        period_dates.add(ts_to_date(int(raw)))
                    except (TypeError, ValueError):
                        pass
        self.ensure_periods(period_dates)

        # ---- writes
        self.log("写入书架...")
        self.write_books(book_plans)
        if not self.dry_run:
            self._save_state()
        self.log("写入阅读记录...")
        self.write_read_records(book_plans)
        self.log("写入阅读统计...")
        self.write_stats(read_days)
        if not self.dry_run:
            self._save_state()
        self.log("写入章节与笔记...")
        self.write_chapters(note_plans)
        self.write_book_page_content(note_plans)
        self.write_note_rows(note_plans)
        if not self.dry_run:
            self.write_settings()
        summary = {
            "dry_run": self.dry_run,
            "created": dict(self.created),
            "updated": dict(self.updated),
            "mcp_calls": getattr(self.notion, "calls", 0),
        }
        if not self.dry_run:
            self.state["last_run"] = summary
            self._save_state()
        self.log("同步结果: " + json.dumps(summary, ensure_ascii=False))
        return summary
