import copy
import hashlib
import json
import tempfile
import unittest
from datetime import date, time as dtime
from pathlib import Path

from xyz_notion.dates import day_title, local_midnight_ts, month_title, ts_to_date, week_title, year_title
from xyz_notion.sync import ALL_DB_NAMES, Syncer

PAGE_ID = "0123456789abcdef0123456789abcdef"


def _hid(seed: str) -> str:
    return hashlib.md5(seed.encode()).hexdigest()


class FakeNotion:
    def __init__(self, page_id: str = PAGE_ID):
        self.page_id = page_id
        self.calls = 0
        self.db_url = {n: f"https://app.notion.com/p/{_hid('db:' + n)}" for n in ALL_DB_NAMES}
        self.ds_url = {n: f"collection://{_hid('ds:' + n)[:8]}-{_hid('ds2:' + n)[:4]}-{_hid('ds3:' + n)[:4]}-{_hid('ds4:' + n)[:4]}-{_hid('ds5:' + n)[:12]}" for n in ALL_DB_NAMES}
        self.ds_to_name = {v: k for k, v in self.ds_url.items()}
        self.db_to_name = {v: k for k, v in self.db_url.items()}
        self.rows = {n: [] for n in ALL_DB_NAMES}
        self.page_content = {}
        self._seq = 0
        self.rows["设置"].append({
            "标题": "设置", "同步书签": "__YES__", "根据划线颜色设置文字颜色": "__YES__",
            "样式": "callout", "url": "https://app.notion.com/p/" + "0" * 32,
        })
        self.rows["书架分类"] = []

    def _new_id(self):
        self._seq += 1
        return format(self._seq, "032x")

    def fetch_text(self, entity_id: str) -> str:
        self.calls += 1
        if entity_id == self.page_id:
            parts = ["<page><content>"]
            for n in ALL_DB_NAMES:
                parts.append(f'<database url="{self.db_url[n]}" data-source-url="{self.ds_url[n]}" inline="true" icon="">\n{n}\n</database>')
            parts.append("</content></page>")
            return "\n".join(parts)
        if entity_id == self.ds_url["书架"]:
            return '<data-source-state>{"schema":{"书架分类":{"type":"select","options":[{"name":"在读"}]}}}</data-source-state>'
        if entity_id in self.db_url.values():
            name = self.db_to_name[entity_id]
            view_name = "全部（同步用）" if name in ("日", "周", "月", "年") else ""
            vtype = {"作者": "list", "分类": "list", "划线": "gallery", "笔记": "gallery"}.get(name, "table")
            cfg = {"name": view_name, "type": vtype}
            return f'<database><views><view url="view://{name}">{json.dumps(cfg)}</view></views></database>'
        return f"<page><content>\n{self.page_content.get(entity_id, '')}\n</content></page>"

    def views(self, database_url: str):
        for line_name, url in self.db_url.items():
            if url == database_url:
                view_name = "全部（同步用）" if line_name in ("日", "周", "月", "年") else ""
                vtype = {"作者": "list", "分类": "list", "划线": "gallery", "笔记": "gallery"}.get(line_name, "table")
                return [{"url": f"view://{line_name}", "config": {"name": view_name, "type": vtype}}]
        return []

    def query_view(self, view_url: str, filter_properties=None):
        self.calls += 1
        name = view_url.removeprefix("view://")
        return copy.deepcopy(self.rows.get(name, []))

    def create_pages(self, data_source_url: str, pages: list[dict]):
        self.calls += 1
        name = self.ds_to_name[data_source_url]
        out = []
        for page in pages:
            pid = self._new_id()
            url = f"https://app.notion.com/p/{pid}"
            row = copy.deepcopy(page.get("properties") or {})
            row["url"] = url
            if "content" in page:
                self.page_content[url] = page["content"]
            self.rows[name].append(row)
            out.append({"id": pid, "url": url})
        return out

    def update_page(self, page_id_or_url: str, properties=None, *, command="update_properties", icon=None, cover=None, content=None):
        self.calls += 1
        url = page_id_or_url if page_id_or_url.startswith("http") else f"https://app.notion.com/p/{page_id_or_url.replace('-', '')}"
        if command == "insert_content":
            self.page_content[url] = (self.page_content.get(url, "") + "\n\n" + (content or "")).strip()
            return {"page_id": url}
        for rows in self.rows.values():
            for row in rows:
                if row.get("url") == url:
                    for k, v in (properties or {}).items():
                        row[k] = copy.deepcopy(v)
                    return {"page_id": url}
        # Possibly a new page URL scheduled by content append before rows? create it in 书架 if unknown:
        for rows in self.rows.values():
            for row in rows:
                if row.get("url") == url:
                    break
        raise AssertionError(f"unknown page in fake notion: {url}")

    def create_view(self, database_id, data_source_url, name, view_type="table"):
        return f"view://{self.ds_to_name[data_source_url]}"


class FakeWeRead:
    def __init__(self):
        today = ts_to_date(__import__("time").time())
        self.day1 = date(today.year, today.month, today.day)
        d2 = date.fromordinal(self.day1.toordinal() - 1)
        self.dates = [d2, self.day1]
        self.ts1 = local_midnight_ts(self.dates[0])
        self.ts2 = local_midnight_ts(self.dates[1])
        self.event_ts = local_midnight_ts(self.dates[1])
        self.note_ts = local_midnight_ts(self.dates[1])

    def shelf_sync(self):
        return {
            "books": [{
                "bookId": "1001", "title": "测试书", "author": "作者甲", "cover": "https://cdn.weread.qq.com/s_cover.jpg",
                "category": "哲学", "readUpdateTime": self.event_ts, "finishReading": 0,
                "updateTime": 1, "secret": 0, "isTop": 0, "readerLink": "https://weread.qq.com/web/reader/x",
            }],
            "albums": [],
            "archive": [{"name": "在读", "bookIds": ["1001"]}],
        }

    def user_notebooks(self):
        return [{"bookId": "1001", "sort": 1764835336}]

    def book_info(self, book_id):
        return {"bookId": "1001", "title": "测试书", "author": "作者甲", "cover": "https://cdn.weread.qq.com/s_cover.jpg",
                "intro": "简介", "category": "哲学", "isbn": "9787", "newRating": 900,
                "readerLink": "https://weread.qq.com/web/reader/x"}

    def read_info(self, book_id):
        return {
            "readingProgress": 42, "markedStatus": 1, "readingTime": 3600,
            "readingBookDate": self.ts1, "readDetail": {
                "totalReadDay": 2, "beginReadingDate": self.ts1, "lastReadingDate": self.ts2,
                "data": [{"readDate": self.ts1, "readTime": 600}, {"readDate": self.ts2, "readTime": 1200}],
            },
        }

    def chapter_info(self, book_id):
        return [{"chapterUid": 1, "chapterIdx": 1, "title": "第一章", "level": 1, "updateTime": 0, "readAhead": 0}]

    def bookmark_list(self, book_id):
        return {"updated": [{
            "bookmarkId": "1001_1_10-20", "bookId": "1001", "chapterUid": 1, "markText": "一只猫",
            "createTime": self.note_ts, "type": 1, "range": "10-20", "colorStyle": 5, "style": 1, "bookVersion": 1,
        }], "chapters": [{"chapterUid": 1, "title": "第一章"}]}

    def review_list(self, book_id):
        return [{
            "reviewId": "rv1", "bookId": "1001", "content": "想法", "abstract": "原文", "range": "10-20",
            "chapterUid": 1, "chapterIdx": 1, "createTime": self.note_ts, "star": 0, "type": 1,
            "style": "", "bookVersion": 1,
        }]

    def readdata_detail(self, mode="monthly", base_time=0):
        if mode == "overall":
            return {"readTimes": {str(local_midnight_ts(date(self.day1.year, 1, 1))): 1800}}
        if mode == "annually":
            return {"totalReadTime": 1800, "dailyReadTimes": {
                str(self.ts1): 600, str(self.ts2): 1200,
            }}
        return {"readTimes": {}}


class SyncFlowTest(unittest.TestCase):
    def test_sync_is_idempotent(self):
        fake_notion = FakeNotion()
        wr = FakeWeRead()
        with tempfile.TemporaryDirectory() as tmp:
            first = Syncer(fake_notion, wr, page_id=PAGE_ID, state_dir=Path(tmp), log=lambda *a: None)
            s1 = first.run()
            self.assertTrue(s1["created"].get("书架", 0) >= 1)
            books = fake_notion.rows["书架"]
            self.assertEqual(len(books), 1)
            book = books[0]
            self.assertEqual(book["书名"], "测试书")
            self.assertAlmostEqual(book["阅读进度"], 0.42)
            self.assertEqual(book["阅读状态"], "在读")
            self.assertEqual(book["阅读时长"], 3600)
            self.assertTrue(book["作者"] and book["分类"] and book["封面"])
            # periods + stats
            day_titles = {r["标题"] for r in fake_notion.rows["日"]}
            self.assertIn(day_title(wr.dates[0]), day_titles)
            self.assertIn(day_title(wr.dates[1]), day_titles)
            day_row = next(r for r in fake_notion.rows["日"] if r["标题"] == day_title(wr.dates[1]))
            self.assertEqual(day_row["时长"], 1200)
            self.assertTrue(fake_notion.rows["年"] and fake_notion.rows["月"] and fake_notion.rows["周"])
            # records, chapters, notes
            self.assertEqual(len(fake_notion.rows["阅读记录"]), 2)
            self.assertEqual(len(fake_notion.rows["章节"]), 1)
            self.assertEqual(len(fake_notion.rows["划线"]), 1)
            self.assertEqual(len(fake_notion.rows["笔记"]), 1)
            self.assertEqual(fake_notion.rows["划线"][0]["Name"], "一只猫")
            self.assertEqual(fake_notion.rows["笔记"][0]["abstract"], "原文")
            # content appended
            content = fake_notion.page_content.get(book["url"], "")
            self.assertIn("一只猫", content)
            self.assertIn("第一章", content)
            self.assertIn("想法", content)
            # settings updated
            self.assertIn("date:最后同步时间:start", fake_notion.rows["设置"][0])

            second = Syncer(fake_notion, wr, page_id=PAGE_ID, state_dir=Path(tmp), log=lambda *a: None)
            s2 = second.run()
            self.assertEqual(sum(s2["created"].values()), 0, s2)
            self.assertEqual(len(fake_notion.rows["书架"]), 1)
            self.assertEqual(len(fake_notion.rows["划线"]), 1)
            self.assertEqual(len(fake_notion.rows["笔记"]), 1)
            self.assertEqual(len(fake_notion.rows["阅读记录"]), 2)
            self.assertEqual(len(fake_notion.rows["章节"]), 1)
            self.assertEqual(content, fake_notion.page_content.get(book["url"], ""))
            # only the settings timestamp should be updated on a no-op run
            self.assertEqual({k: v for k, v in s2["updated"].items() if k != "设置"}, {})

    def test_finished_date_sets_read_status(self):
        class FinishedWeRead(FakeWeRead):
            def read_info(self, book_id):
                data = super().read_info(book_id)
                data["finishedDate"] = self.event_ts
                data["readingProgress"] = 80
                return data

        fake_notion = FakeNotion()
        wr = FinishedWeRead()
        with tempfile.TemporaryDirectory() as tmp:
            syncer = Syncer(fake_notion, wr, page_id=PAGE_ID, state_dir=Path(tmp), log=lambda *a: None)
            syncer.run()
            book = fake_notion.rows["书架"][0]
            self.assertEqual(book["阅读状态"], "已读")
            self.assertEqual(book["阅读进度"], 1.0)

    def test_settings_can_disable_bookmark_sync(self):
        fake_notion = FakeNotion()
        fake_notion.rows["设置"][0]["同步书签"] = "__NO__"
        wr = FakeWeRead()
        with tempfile.TemporaryDirectory() as tmp:
            syncer = Syncer(fake_notion, wr, page_id=PAGE_ID, state_dir=Path(tmp), log=lambda *a: None)
            syncer.run()
            self.assertEqual(fake_notion.rows["划线"], [])
            self.assertEqual(len(fake_notion.rows["笔记"]), 1)
            content = fake_notion.page_content.get(fake_notion.rows["书架"][0]["url"], "")
            self.assertNotIn("一只猫", content)
            self.assertIn("想法", content)

    def test_dry_run_writes_nothing(self):
        fake_notion = FakeNotion()
        wr = FakeWeRead()
        with tempfile.TemporaryDirectory() as tmp:
            syncer = Syncer(fake_notion, wr, page_id=PAGE_ID, dry_run=True, state_dir=Path(tmp), log=lambda *a: None)
            summary = syncer.run()
            self.assertTrue(summary["dry_run"])
            for name, rows in fake_notion.rows.items():
                if name == "设置":
                    self.assertEqual(len(rows), 1)
                else:
                    self.assertEqual(rows, [], name)
            self.assertEqual(fake_notion.page_content, {})


if __name__ == "__main__":
    unittest.main()
