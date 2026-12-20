#!/usr/bin/env python3
"""Back up a Blogger blog: a CSV index of every post, plus one folder per post.

Reads the blog's public JSON feed (/feeds/posts/default), so no API key is needed.
Standard library only.

    python3 backup_blog.py --blog https://alex-kwok.blogspot.com --out backup

writes
    backup/posts.csv                    one row per post: date, time, title, labels, counts, url
    backup/images.csv                   one row per embedded picture
    backup/embeds.csv                   one row per embed (YouTube, Blogger video, iframes)
    backup/articles/<date>_<name>/
        metadata.json                   title, dates, url, labels, images, embeds, ...
        content.html                    the post body exactly as the feed serves it
        post.html                       a standalone page with images pointing at images/
        content.txt                     the body as plain text
        images/                         every embedded picture, original size where Blogger has it

A post folder whose metadata.json already has the same `updated` stamp and no failed
image is left alone, so a rerun only fetches new or edited posts.
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

PAGE_SIZE = 150  # Blogger's feed returns at most 150 entries a page
USER_AGENT = "Mozilla/5.0 (compatible; blog-backup/1.0)"
# Column headers of the three index files. posts.csv stays small enough for GitHub to show
# it as a table (under 512 KB): the long picture and embed addresses go in their own files,
# one address per row.
POST_FIELDS = ["編號", "日期", "時間", "標題", "標籤", "圖片數", "嵌入數", "留言數", "地點", "網址"]
IMAGE_FIELDS = ["編號", "日期", "標題", "圖片序號", "圖片地址", "備份檔案", "網址"]
EMBED_FIELDS = ["編號", "日期", "標題", "嵌入地址", "網址"]


# ── network ─────────────────────────────────────────────────────────────────────

def ascii_url(url: str) -> str:
    """Percent-encode non-ASCII characters (e.g. 20150613領職.jpg); urllib refuses them raw.

    Characters already escaped (%E5…) and URL punctuation are left as they are.
    """
    parts = urllib.parse.urlsplit(url)
    try:
        host = parts.netloc.encode("idna").decode("ascii")
    except UnicodeError:
        host = parts.netloc
    safe = "/%:@!$&'()*+,;=-._~"
    return urllib.parse.urlunsplit((
        parts.scheme, host,
        urllib.parse.quote(parts.path, safe=safe),
        urllib.parse.quote(parts.query, safe=safe + "?"),
        urllib.parse.quote(parts.fragment, safe=safe + "?"),
    ))


def fetch(url: str, tries: int = 4, timeout: int = 60) -> bytes:
    url = ascii_url(url)
    last: Exception | None = None
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (404, 410, 403):
                raise
            last = e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = e
        time.sleep(2 ** attempt)
    raise last  # type: ignore[misc]


def fetch_entries(blog: str) -> tuple[int, list[dict]]:
    """Return (total the feed reports, every entry)."""
    blog = blog.rstrip("/")
    entries: list[dict] = []
    total = None
    start = 1
    while True:
        url = f"{blog}/feeds/posts/default?alt=json&max-results={PAGE_SIZE}&start-index={start}"
        feed = json.loads(fetch(url))["feed"]
        if total is None:
            total = int(feed["openSearch$totalResults"]["$t"])
        page = feed.get("entry", [])
        entries += page
        if not page or len(entries) >= total:
            break
        start += len(page)
    return total or 0, entries


# ── parsing ─────────────────────────────────────────────────────────────────────

def _t(obj, *keys, default=""):
    for k in keys:
        if not isinstance(obj, dict) or k not in obj:
            return default
        obj = obj[k]
    return obj


class _Scanner(HTMLParser):
    """Collects images, embeds and plain text from a post body."""

    BLOCK = {"p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr",
             "blockquote", "pre", "table", "ul", "ol", "hr"}
    EMBED_TAGS = {"iframe": "src", "embed": "src", "object": "data", "video": "src",
                  "audio": "src", "source": "src"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.images: list[dict] = []  # {"src", "href"}
        self.embeds: list[str] = []
        self.links: list[str] = []
        self.text: list[str] = []
        self._skip = 0
        self._href: str | None = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("style", "script"):
            self._skip += 1
        if tag in self.BLOCK:
            self.text.append("\n")
        if tag == "a":
            self._href = a.get("href")
            if self._href and self._href.startswith("http"):
                self.links.append(self._href)
        elif tag == "img" and a.get("src"):
            self.images.append({"src": a["src"], "href": self._href})
        elif tag in self.EMBED_TAGS and a.get(self.EMBED_TAGS[tag]):
            self.embeds.append(a[self.EMBED_TAGS[tag]])
        elif tag == "param" and (a.get("name") or "").lower() in ("movie", "src") and a.get("value"):
            self.embeds.append(a["value"])

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in ("style", "script") and self._skip:
            self._skip -= 1
        if tag == "a":
            self._href = None
        if tag in self.BLOCK:
            self.text.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.text.append(data)

    def plain_text(self) -> str:
        t = "".join(self.text)
        t = re.sub(r"[ \t\r\f\v]+\n", "\n", t)
        return re.sub(r"\n{3,}", "\n\n", t).strip() + "\n"


_IMG_EXT = re.compile(r"\.(jpe?g|png|gif|webp|bmp|tiff?|heic)$", re.I)
_BLOGGER_HOST = re.compile(r"(blogger\.googleusercontent\.com|bp\.blogspot\.com|googleusercontent\.com)$")


def original_image_url(src: str, href: str | None) -> str:
    """The largest version of an embedded picture we can name.

    Blogger shows a resized copy (…/s400/name.jpg or …=w400-h300) and usually links
    it to a bigger one; asking for size s0 gets the uploaded original.
    """
    url = src
    if href and (_IMG_EXT.search(urllib.parse.urlsplit(href).path) or
                 _BLOGGER_HOST.search(urllib.parse.urlsplit(href).netloc)):
        url = href
    if url.startswith("//"):
        url = "https:" + url
    host = urllib.parse.urlsplit(url).netloc
    if _BLOGGER_HOST.search(host):
        url = re.sub(r"/(?:s|w|h)\d+(?:-[a-z0-9-]+)?/(?=[^/]+$)", "/s0/", url)
        url = re.sub(r"=[swh]\d+[^/]*$", "=s0", url)
    return url


def parse_post(entry: dict) -> dict:
    links = {l.get("rel"): l for l in entry.get("link", []) if l.get("type") == "text/html"}
    url = _t(links.get("alternate", {}), "href")
    body = _t(entry, "content", "$t") or _t(entry, "summary", "$t")
    sc = _Scanner()
    sc.feed(body)
    sc.close()
    seen: set[str] = set()
    images = []
    for im in sc.images:
        src = html.unescape(im["src"])
        if src in seen or src.startswith("data:"):
            continue
        seen.add(src)
        images.append({"src": src, "original": original_image_url(src, im["href"])})
    pid = _t(entry, "id", "$t").rsplit("post-", 1)[-1]
    return {
        "post_id": pid,
        "title": _t(entry, "title", "$t"),
        "published": _t(entry, "published", "$t"),
        "updated": _t(entry, "updated", "$t"),
        "url": url,
        "labels": [c["term"] for c in entry.get("category", [])],
        "author": _t((entry.get("author") or [{}])[0], "name", "$t"),
        "location": _t(entry, "georss$featurename", "$t"),
        "location_point": _t(entry, "georss$point", "$t"),
        "comment_count": int(_t(entry, "thr$total", "$t") or 0),
        "thumbnail": _t(entry, "media$thumbnail", "url"),
        "images": images,
        "embeds": list(dict.fromkeys(sc.embeds)),
        "links": list(dict.fromkeys(sc.links)),
        "_body": body,
        "_text": sc.plain_text(),
    }


def folder_name(post: dict) -> str:
    date = post["published"][:10] or "undated"
    path = urllib.parse.urlsplit(post["url"]).path
    stem = Path(path).stem if path else ""
    stem = re.sub(r"[^A-Za-z0-9_-]+", "-", urllib.parse.unquote(stem)).strip("-")[:80]
    return f"{date}_{stem or post['post_id']}"


def image_filename(n: int, url: str) -> str:
    name = urllib.parse.unquote(Path(urllib.parse.urlsplit(url).path).name)
    name = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", "_", name).strip(". ") or "image"
    if not Path(name).suffix:
        name += ".jpg"
    stem, ext = Path(name).stem[:60], Path(name).suffix[:6]
    return f"{n:02d}_{stem}{ext}"


# ── writing ─────────────────────────────────────────────────────────────────────

def standalone_page(post: dict, body: str) -> str:
    labels = ", ".join(post["labels"])
    return (
        "<!DOCTYPE html>\n<html lang=\"zh-Hant\">\n<head>\n<meta charset=\"utf-8\">\n"
        f"<title>{html.escape(post['title'])}</title>\n"
        f"<link rel=\"canonical\" href=\"{html.escape(post['url'])}\">\n"
        "<style>body{max-width:46em;margin:2em auto;padding:0 1em;line-height:1.7}"
        "img{max-width:100%;height:auto}</style>\n</head>\n<body>\n"
        f"<h1>{html.escape(post['title'])}</h1>\n"
        f"<p><small>{html.escape(post['published'])} · "
        f"<a href=\"{html.escape(post['url'])}\">{html.escape(post['url'])}</a>"
        f"{' · ' + html.escape(labels) if labels else ''}</small></p>\n<hr>\n"
        f"{body}\n</body>\n</html>\n"
    )


def backup_post(post: dict, articles: Path, with_images: bool, log=print) -> dict:
    folder = articles / post["folder"]
    meta_path = folder / "metadata.json"
    if meta_path.exists():
        old = json.loads(meta_path.read_text(encoding="utf-8"))
        if old.get("updated") == post["updated"] and not any(
            i.get("error") for i in old.get("images", [])
        ) and (old.get("images_downloaded") or not with_images):
            return old
    folder.mkdir(parents=True, exist_ok=True)
    body = post["_body"]
    local_body = body
    images = []
    if with_images:
        (folder / "images").mkdir(exist_ok=True)
    for n, im in enumerate(post["images"], 1):
        rec = dict(im)
        if with_images:
            fname = image_filename(n, im["original"])
            target = folder / "images" / fname
            data = None
            for url in dict.fromkeys([im["original"], im["src"]]):
                try:
                    data = fetch(url if not url.startswith("//") else "https:" + url)
                    rec["downloaded_from"] = url
                    break
                except Exception as e:  # noqa: BLE001 — a dead image must not stop the backup
                    rec["error"] = f"{type(e).__name__}: {e}"
            if data is not None:
                rec.pop("error", None)
                target.write_bytes(data)
                rec["file"] = f"images/{fname}"
                rec["bytes"] = len(data)
                for u in {im["src"], html.escape(im["src"], quote=True), im["original"]}:
                    local_body = local_body.replace(f'"{u}"', f'"{rec["file"]}"')
            else:
                log(f"  ! image failed: {post['folder']} {im['src']} ({rec['error']})")
        images.append(rec)
    meta = {k: v for k, v in post.items() if not k.startswith("_")}
    meta["images"] = images
    meta["images_downloaded"] = with_images
    (folder / "content.html").write_text(body, encoding="utf-8")
    (folder / "content.txt").write_text(post["_text"], encoding="utf-8")
    (folder / "post.html").write_text(standalone_page(post, local_body), encoding="utf-8")
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return meta


def _when(stamp: str) -> tuple[str, str]:
    """'2026-12-13T08:30:00.000+08:00' -> ('2026-12-13', '08:30'), in the post's own time zone."""
    return stamp[:10], stamp[11:16]


def write_indexes(posts: list[dict], out: Path) -> None:
    """posts.csv, images.csv and embeds.csv; posts are numbered oldest first."""
    out.mkdir(parents=True, exist_ok=True)

    def writer(name, fields):
        f = (out / name).open("w", encoding="utf-8-sig", newline="")  # BOM so Excel reads 中文
        w = csv.writer(f)
        w.writerow(fields)
        return f, w

    files = []
    try:
        fp, wp = writer("posts.csv", POST_FIELDS)
        fi, wi = writer("images.csv", IMAGE_FIELDS)
        fe, we = writer("embeds.csv", EMBED_FIELDS)
        files = [fp, fi, fe]
        for no, p in enumerate(posts, 1):
            date, time_ = _when(p["published"])
            wp.writerow([no, date, time_, p["title"], ", ".join(p["labels"]), len(p["images"]),
                         len(p["embeds"]), p["comment_count"], p["location"], p["url"]])
            for n, im in enumerate(p["images"], 1):
                local = f"articles/{p['folder']}/images/{image_filename(n, im['original'])}"
                wi.writerow([no, date, p["title"], n, im["original"], local, p["url"]])
            for e in p["embeds"]:
                we.writerow([no, date, p["title"], e, p["url"]])
    finally:
        for f in files:
            f.close()


def assign_folders(posts: list[dict]) -> None:
    used: set[str] = set()
    for p in posts:
        name = folder_name(p)
        if name in used:
            name = f"{name}_{p['post_id']}"
        used.add(name)
        p["folder"] = name


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--blog", default="https://alex-kwok.blogspot.com")
    ap.add_argument("--out", default="backup", help="output folder (default: backup)")
    ap.add_argument("--csv-only", action="store_true", help="write the CSV files and stop")
    ap.add_argument("--no-images", action="store_true", help="back up text and metadata only")
    ap.add_argument("--limit", type=int, default=0, help="only the newest N posts (for testing)")
    args = ap.parse_args(argv)

    out = Path(args.out)
    total, entries = fetch_entries(args.blog)
    posts = [parse_post(e) for e in entries]
    posts.sort(key=lambda p: p["published"])
    assign_folders(posts)
    write_indexes(posts, out)
    n_img = sum(len(p["images"]) for p in posts)
    n_emb = sum(len(p["embeds"]) for p in posts)
    print(f"Blog: {args.blog}")
    print(f"Posts in feed: {total} (fetched {len(posts)}); images: {n_img}; embeds: {n_emb}")
    if len(posts) != total:
        print(f"WARNING: feed reported {total} posts but returned {len(posts)}")
    if args.csv_only:
        return 0

    articles = out / "articles"
    todo = posts[-args.limit:] if args.limit else posts
    failed = 0
    for i, p in enumerate(todo, 1):
        meta = backup_post(p, articles, with_images=not args.no_images)
        failed += sum(1 for im in meta.get("images", []) if im.get("error"))
        if i % 100 == 0:
            print(f"  {i}/{len(todo)} posts done")
    # Folders of posts that were deleted from the blog are kept: this is a backup.
    print(f"Backed up {len(todo)} posts into {articles}; images that could not be fetched: {failed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
