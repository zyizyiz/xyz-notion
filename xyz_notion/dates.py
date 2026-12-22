"""Date/time and small text helpers."""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

SHANGHAI = ZoneInfo("Asia/Shanghai")
UTC = timezone.utc

_ESCAPE_RE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!~|>])")
_ID_RE = re.compile(r"[0-9a-fA-F]{32}")


def unescape_md(value) -> str:
    """Undo Notion markdown escaping returned by MCP view queries."""
    if value is None:
        return ""
    return _ESCAPE_RE.sub(r"\1", str(value))


def norm_text(value) -> str:
    return unescape_md(value).strip()


def ts_to_local(ts) -> datetime:
    return datetime.fromtimestamp(int(ts), SHANGHAI)


def ts_to_date(ts) -> date:
    return ts_to_local(ts).date()


def day_title(d: date) -> str:
    return f"{d.year}年{d.month:02d}月{d.day:02d}日"


def week_bounds(d: date) -> tuple[date, date]:
    start = date.fromordinal(d.toordinal() - d.weekday())
    return start, date.fromordinal(start.toordinal() + 6)


def week_title(d: date) -> str:
    iso = d.isocalendar()
    return f"{iso.year}年第{iso.week}周"


def month_bounds(d: date) -> tuple[date, date]:
    start = d.replace(day=1)
    nxt = date(d.year + 1, 1, 1) if d.month == 12 else date(d.year, d.month + 1, 1)
    return start, date.fromordinal(nxt.toordinal() - 1)


def month_title(d: date) -> str:
    return f"{d.year}年{d.month}月"


def year_bounds(d: date) -> tuple[date, date]:
    return date(d.year, 1, 1), date(d.year, 12, 31)


def year_title(d: date) -> str:
    return str(d.year)


def local_midnight_ts(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, tzinfo=SHANGHAI).timestamp())


def month_start_ts(d: date) -> int:
    return int(datetime(d.year, d.month, 1, tzinfo=SHANGHAI).timestamp())


def year_start_ts(d: date) -> int:
    return int(datetime(d.year, 1, 1, tzinfo=SHANGHAI).timestamp())


def date_prop(name: str, d: date) -> dict:
    return {f"date:{name}:start": d.isoformat(), f"date:{name}:is_datetime": 0}


def datetime_prop(name: str, ts) -> dict:
    dt = datetime.fromtimestamp(int(ts), UTC)
    return {
        f"date:{name}:start": dt.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        f"date:{name}:is_datetime": 1,
    }


def range_date_prop(name: str, start: date, end: date) -> dict:
    return {
        f"date:{name}:start": start.isoformat(),
        f"date:{name}:end": end.isoformat(),
        f"date:{name}:is_datetime": 0,
    }


def now_utc_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def rel_urls(value) -> list[str]:
    """Relation property from a view row (JSON string / list) -> list of URLs."""
    if value is None:
        return []
    if isinstance(value, list):
        return [str(x) for x in value]
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return [str(value)]
    return [str(x) for x in parsed] if isinstance(parsed, list) else []


def page_key(value) -> str:
    """Return 32-char page ID from a URL/ID, or ''."""
    match = _ID_RE.search((value or "").replace("-", ""))
    return match.group(0) if match else ""


def format_duration(seconds) -> str:
    seconds = int(seconds or 0)
    hours, minutes = divmod(seconds // 60, 60)
    return (f"{hours}时" if hours else "") + (f"{minutes}分" if minutes else "") or "0分"
