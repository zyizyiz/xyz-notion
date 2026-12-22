import unittest
from datetime import date

from xyz_notion.dates import (
    day_title, local_midnight_ts, month_bounds, month_title, norm_text,
    rel_urls, ts_to_date, unescape_md, week_bounds, week_title, year_bounds,
)
from xyz_notion.render import render_note_chunks


class DateHelpersTest(unittest.TestCase):
    def test_titles_and_bounds(self):
        d = date(2026, 6, 15)
        self.assertEqual(day_title(d), "2026年06月15日")
        self.assertEqual(week_title(d), "2026年第25周")
        self.assertEqual(week_bounds(d), (date(2026, 6, 15), date(2026, 6, 21)))
        self.assertEqual(month_title(d), "2026年6月")
        self.assertEqual(month_bounds(d), (date(2026, 6, 1), date(2026, 6, 30)))
        self.assertEqual(year_bounds(d), (date(2026, 1, 1), date(2026, 12, 31)))

    def test_timestamp_local_date(self):
        ts = local_midnight_ts(date(2026, 4, 27))
        self.assertEqual(ts_to_date(ts), date(2026, 4, 27))

    def test_markdown_unescape_and_relations(self):
        self.assertEqual(unescape_md(r"11907464\_858SQdUgN"), "11907464_858SQdUgN")
        self.assertEqual(norm_text(r" a\_b "), "a_b")
        self.assertEqual(rel_urls('["https://app.notion.com/p/abc"]'), ["https://app.notion.com/p/abc"])
        self.assertEqual(rel_urls(["x"]), ["x"])
        self.assertEqual(rel_urls(None), [])


class RenderTest(unittest.TestCase):
    def test_callout_review_and_heading_dedupe(self):
        chapter_info = {1: {"title": "第一章", "level": 1, "chapterIdx": 1}}
        items = [
            {"kind": "bookmark", "id": "b1", "chapterUid": 1,
             "data": {"markText": "划线", "style": 1, "colorStyle": 5, "range": "10-20"}},
            {"kind": "review", "id": "r1", "chapterUid": 1,
             "data": {"content": "想法", "abstract": "原文", "range": "30-40"}},
        ]
        chunks = render_note_chunks(items, chapter_info, existing_content="")
        text = "\n".join(chunks)
        self.assertIn("# 第一章", text)
        self.assertIn('<callout icon="⭐" color="yellow">', text)
        self.assertIn("划线", text)
        self.assertIn('<callout icon="✍️">', text)
        self.assertIn("> 原文", text)
        # Existing heading is not duplicated.
        again = render_note_chunks(items, chapter_info, existing_content="# 第一章\n\nold")
        self.assertNotIn("# 第一章", "\n".join(again))
        # Chunk limit respected for many blocks.
        many = [{"kind": "bookmark", "id": str(i), "chapterUid": 1,
                 "data": {"markText": f"n{i}", "style": 0, "range": str(i)}} for i in range(25)]
        chunks = render_note_chunks(many, chapter_info, existing_content="# 第一章", max_blocks=5)
        self.assertTrue(all(len(c.split("<callout")) - 1 <= 5 for c in chunks))


if __name__ == "__main__":
    unittest.main()
