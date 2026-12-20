import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import backup_blog as bb  # noqa: E402

IMG = "https://blogger.googleusercontent.com/img/b/R29vZ2xl/AVvXsEabc/s400/%E5%9B%9B%E5%A4%A7%E5%96%9C.jpeg"
BIG = "https://blogger.googleusercontent.com/img/b/R29vZ2xl/AVvXsEabc/s1344/%E5%9B%9B%E5%A4%A7%E5%96%9C.jpeg"
ENTRY = {
    "id": {"$t": "tag:blogger.com,1999:blog-1.post-42"},
    "published": {"$t": "2026-12-13T08:30:00.000+08:00"},
    "updated": {"$t": "2026-12-14T23:37:39.545+08:00"},
    "category": [{"term": "homily"}, {"term": "sunday"}],
    "title": {"$t": "喜樂同行 Synodality in Joy"},
    "content": {"$t": (
        "<style>body{}</style><h2>主題</h2><p>第一段 &amp; 文字</p>"
        f'<a href="{BIG}"><img src="{IMG}" width="400"></a>'
        '<iframe src="https://www.youtube.com/embed/xyz"></iframe>'
        '<img src="http://x8a.xanga.com/old.gif">'
    )},
    "link": [{"rel": "alternate", "type": "text/html",
              "href": "https://alex-kwok.blogspot.com/2026/12/synodality-in-joy.html"}],
    "author": [{"name": {"$t": "Unknown"}}],
    "thr$total": {"$t": "3"},
    "georss$featurename": {"$t": "Hong Kong"},
}


class ParseTests(unittest.TestCase):
    def setUp(self):
        self.post = bb.parse_post(ENTRY)
        bb.assign_folders([self.post])

    def test_fields(self):
        p = self.post
        self.assertEqual(p["post_id"], "42")
        self.assertEqual(p["labels"], ["homily", "sunday"])
        self.assertEqual(p["comment_count"], 3)
        self.assertEqual(p["folder"], "2026-12-13_synodality-in-joy")
        self.assertEqual(p["embeds"], ["https://www.youtube.com/embed/xyz"])

    def test_original_image_url(self):
        self.assertTrue(self.post["images"][0]["original"].endswith("/s0/%E5%9B%9B%E5%A4%A7%E5%96%9C.jpeg"))
        self.assertEqual(self.post["images"][1]["original"], "http://x8a.xanga.com/old.gif")
        self.assertEqual(bb.original_image_url("https://lh3.googleusercontent.com/abc=w400-h300", None),
                         "https://lh3.googleusercontent.com/abc=s0")

    def test_ascii_url(self):
        self.assertEqual(bb.ascii_url("http://www.stc.edu.hk/2005/subjects/rs/20150613領職.jpg"),
                         "http://www.stc.edu.hk/2005/subjects/rs/20150613%E9%A0%98%E8%81%B7.jpg")
        self.assertEqual(bb.ascii_url(IMG), IMG)  # already escaped: unchanged
        self.assertEqual(bb.ascii_url("https://a.com/x?q=1&b=中"), "https://a.com/x?q=1&b=%E4%B8%AD")

    def test_text_drops_style(self):
        self.assertNotIn("body{}", self.post["_text"])
        self.assertIn("第一段 & 文字", self.post["_text"])

    def test_image_filename(self):
        self.assertEqual(bb.image_filename(1, IMG), "01_四大喜.jpeg")

    def test_duplicate_folder_names_get_post_id(self):
        a, b = bb.parse_post(ENTRY), bb.parse_post(ENTRY)
        bb.assign_folders([a, b])
        self.assertNotEqual(a["folder"], b["folder"])


class IndexTests(unittest.TestCase):
    def test_three_csv_files(self):
        import csv
        post = bb.parse_post(ENTRY)
        bb.assign_folders([post])
        with tempfile.TemporaryDirectory() as d:
            bb.write_indexes([post], Path(d))
            read = lambda n: list(csv.DictReader((Path(d) / n).open(encoding="utf-8-sig")))
            row = read("posts.csv")[0]
            self.assertEqual((row["編號"], row["日期"], row["時間"]), ("1", "2026-12-13", "08:30"))
            self.assertEqual(row["標籤"], "homily, sunday")
            self.assertEqual(row["圖片數"], "2")
            imgs = read("images.csv")
            self.assertEqual(len(imgs), 2)
            self.assertEqual(imgs[0]["備份檔案"], "articles/2026-12-13_synodality-in-joy/images/01_四大喜.jpeg")
            self.assertEqual(read("embeds.csv")[0]["嵌入地址"], "https://www.youtube.com/embed/xyz")


class BackupTests(unittest.TestCase):
    def test_backup_writes_files_and_survives_dead_image(self):
        post = bb.parse_post(ENTRY)
        bb.assign_folders([post])

        def fake_fetch(url, **_):
            if "xanga" in url:
                raise bb.urllib.error.HTTPError(url, 404, "gone", None, None)
            return b"JPEG"

        with tempfile.TemporaryDirectory() as d, mock.patch.object(bb, "fetch", fake_fetch):
            meta = bb.backup_post(post, Path(d), with_images=True, log=lambda *_: None)
            folder = Path(d) / post["folder"]
            for f in ("metadata.json", "content.html", "content.txt", "post.html", "images/01_四大喜.jpeg"):
                self.assertTrue((folder / f).exists(), f)
            self.assertIn('src="images/01_四大喜.jpeg"', (folder / "post.html").read_text(encoding="utf-8"))
            self.assertIn("error", meta["images"][1])
            saved = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["title"], "喜樂同行 Synodality in Joy")

    def test_unchanged_post_is_skipped(self):
        post = bb.parse_post({**ENTRY, "content": {"$t": "<p>hi</p>"}})
        bb.assign_folders([post])
        with tempfile.TemporaryDirectory() as d:
            bb.backup_post(post, Path(d), with_images=True)
            with mock.patch.object(bb, "fetch", side_effect=AssertionError("refetched")):
                bb.backup_post(post, Path(d), with_images=True)


if __name__ == "__main__":
    unittest.main()
