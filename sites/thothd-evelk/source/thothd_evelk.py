# -*- coding: utf-8 -*-
"""CuMination custom site for the public ThotHD video catalogue."""

import html
import json
import os
import re
import sqlite3
import sys
import tempfile
from html.parser import HTMLParser
from urllib import parse

from kodi_six import xbmc, xbmcgui
from resources.lib import basics, utils
from resources.lib.customsite import CustomSite


BASE = "https://thothd.com/"
MOBILE = "https://m.thothd.com/"
NAME = "ThotHD"
AUTHOR = "EvelK"
SITE_ID = "thothd_evelk"
LOGO_URL = BASE + "contents/ojepqvrlngtq/theme/logo.png"
LOGO_FILE = "EvelK_thothd_evelk_official.png"
FALLBACK_LOGO = "thothd_evelk_logo.png"


def _site_directory():
    translate = getattr(basics, "TRANSLATEPATH", lambda value: value)
    return translate(getattr(basics, "customSitesDir", os.path.dirname(__file__)))


def _logo_path():
    return os.path.join(_site_directory(), LOGO_FILE)


def _valid_png(data):
    return (data.startswith(b"\x89PNG\r\n\x1a\n") and b"IDAT" in data and
            data.rfind(b"IEND") >= len(data) - 32)


def _local_logo():
    path = _logo_path()
    try:
        with open(path, "rb") as handle:
            if _valid_png(handle.read(4 * 1024 * 1024 + 1)):
                return path
    except OSError:
        pass
    return ""


def _fallback_logo():
    return os.path.join(_site_directory(), FALLBACK_LOGO)


class _ThotHDSite(CustomSite):
    @property
    def image(self):
        return _local_logo() or _fallback_logo()


site = _ThotHDSite(AUTHOR, SITE_ID)


def _cache_logo():
    if _local_logo():
        return
    temporary = None
    try:
        response = utils.urlopen(utils.Request(LOGO_URL, headers={
            "User-Agent": utils.USER_AGENT, "Referer": BASE,
        }), timeout=6)
        try:
            data = response.read(4 * 1024 * 1024 + 1)
        finally:
            response.close()
        if len(data) > 4 * 1024 * 1024 or not _valid_png(data):
            utils.kodilog("ThotHD: logo request returned non-PNG data")
            return
        path = _logo_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=os.path.dirname(path), suffix=".tmp",
                                         delete=False) as output:
            temporary = output.name
            output.write(data)
        os.replace(temporary, path)
        database = getattr(basics, "favoritesdb", "")
        if database and os.path.isfile(database):
            with sqlite3.connect(database, timeout=1) as connection:
                connection.execute("UPDATE custom_sites SET image = ? WHERE author = ? AND name = ?",
                                   (LOGO_FILE, AUTHOR, SITE_ID))
                connection.execute("UPDATE custom_listitems SET image = ? WHERE mode = ?",
                                   (path, site.get_full_mode("Main")))
    except Exception as exc:
        utils.kodilog("ThotHD: logo download deferred ({})".format(type(exc).__name__))
    finally:
        if temporary and os.path.isfile(temporary):
            try:
                os.remove(temporary)
            except OSError:
                pass


def _icon(*names):
    for name in names:
        value = getattr(site, name, "")
        if value:
            return value
    return ""


def _absolute(value, base=BASE):
    return parse.urljoin(base, html.unescape(value or "").replace(r"\/", "/"))


def _onsite(url):
    parts = parse.urlsplit(url or "")
    return parts.scheme in ("http", "https") and parts.hostname in (
        "thothd.com", "www.thothd.com", "m.thothd.com")


def _get(url, referer=BASE, fresh=False):
    if not _onsite(url):
        return ""
    getter = getattr(utils, "_getHtml", utils.getHtml) if fresh else utils.getHtml
    candidates = [url]
    if parse.urlsplit(url).hostname in ("thothd.com", "www.thothd.com"):
        parts = parse.urlsplit(url)
        candidates.append(parse.urlunsplit((parts.scheme, "m.thothd.com", parts.path,
                                             parts.query, parts.fragment)))
    for candidate in candidates:
        try:
            page = getter(candidate, referer, headers={
                "User-Agent": utils.USER_AGENT, "Referer": referer,
                "Accept-Language": "en-US,en;q=0.9",
            }) or ""
            if isinstance(page, bytes):
                page = page.decode("utf-8", "replace")
            if re.search(r"<h1[^>]*>\s*Site Unavailable\s*</h1>", page, re.I):
                reason = "site-unavailable"
            elif re.search(r"(?:Checking your browser|Just a moment|Verify you are human|cf-challenge)", page, re.I):
                reason = "challenge"
            elif not page.strip():
                reason = "empty"
            else:
                utils.kodilog("ThotHD: GET {} bytes={}".format(candidate, len(page)))
                return page
            utils.kodilog("ThotHD: GET {} reason={} bytes={}".format(candidate, reason, len(page)))
        except Exception as exc:
            utils.kodilog("ThotHD: GET {} failed ({})".format(candidate, type(exc).__name__))
    return ""


class _Links(HTMLParser):
    def __init__(self):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.stack = []
        self.items = []
        self.divs = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set((attrs.get("class") or "").lower().split())
        private = bool(classes & {"private", "line-private", "ico-private"})
        if tag == "div":
            related = ("related-videos" in classes or
                       attrs.get("id") in ("list_videos_related_videos", "list_videos_related_videos_items"))
            self.divs.append((private, related))
        if self.stack:
            if private:
                self.stack[-1]["private"] = True
            if "duration" in classes:
                self.stack[-1]["reading_time"] = True
        if tag == "a":
            self.stack.append({"href": attrs.get("href", ""),
                               "title": attrs.get("title", ""), "rel": attrs.get("rel", ""),
                               "class": attrs.get("class", ""), "text": [],
                               "private": private or any(d[0] for d in self.divs),
                               "related": any(d[1] for d in self.divs),
                               "duration": "", "image": "", "alt": ""})
        elif tag == "img" and self.stack:
            item = self.stack[-1]
            item["image"] = (attrs.get("data-original") or attrs.get("data-src") or
                             attrs.get("data-lazy-src") or attrs.get("src") or item["image"])
            item["alt"] = attrs.get("alt") or item["alt"]

    def handle_data(self, data):
        for item in self.stack:
            if item.get("reading_time") and data.strip():
                item["reading_time"] = False
                if re.fullmatch(r"(?:\d+:)?\d{1,2}:\d{2}", data.strip()):
                    item["duration"] = data.strip()
                    continue
            item["text"].append(data)

    def handle_endtag(self, tag):
        if tag == "div" and self.divs:
            self.divs.pop()
        if tag == "a" and self.stack:
            self.items.append(self.stack.pop())


def _links(page):
    parser = _Links()
    try:
        parser.feed(page or "")
    except Exception:
        pass
    return parser.items


def _label(item, url):
    title = item["title"] or " ".join(item["text"]) or item["alt"]
    title = re.sub(r"\s+", " ", html.unescape(title)).strip()
    if not title:
        title = parse.unquote(parse.urlsplit(url).path.strip("/").split("/")[-1])
        title = title.replace("-", " ").replace("_", " ").title()
    return title


def _items(page, page_url, kind, related=False):
    patterns = {
        "video": r"/videos/\d+/[^/]+/?",
        "category": r"/categories/[^/\d][^/]*/?",
        "model": r"/models/[^/\d][^/]*/?",
        "playlist": r"/playlists/\d+/[^/]+/?",
    }
    seen = set()
    links = _links(page)
    private_paths = {parse.urlsplit(_absolute(i["href"], page_url)).path.rstrip("/").lower()
                     for i in links if i["private"] and i["href"]} if kind == "video" else set()
    for item in links:
        if not item["href"] or (related and not item["related"]):
            continue
        url = _absolute(item["href"], page_url)
        if not _onsite(url) or not re.fullmatch(patterns[kind], parse.urlsplit(url).path, re.I):
            continue
        key = parse.urlsplit(url).path.rstrip("/").lower()
        if key in seen or key in private_paths:
            continue
        seen.add(key)
        image = _absolute(item["image"], page_url) if item["image"] else ""
        yield {"name": _label(item, url), "url": url, "image": image, "duration": item["duration"]}


def _route(mode, url):
    return sys.argv[0] + "?" + parse.urlencode({"mode": site.get_full_mode(mode), "url": url})


def _next(page, current):
    current_parts = parse.urlsplit(current)
    current_number = re.search(r"/(\d+)/?$", current_parts.path)
    number = int(current_number.group(1)) if current_number else 1
    candidates = []
    for link in _links(page):
        label = _label(link, current).strip().lower()
        target = _absolute(link["href"], current)
        if not _onsite(target) or target == current:
            continue
        if label in ("next", "next page", "next ›", "›", "»") or "next" in link["rel"].lower():
            return target
        if label.isdigit() and int(label) > number:
            candidates.append((int(label), target))
    return min(candidates)[1] if candidates else ""


def _show_videos(page, url, related=False):
    videos = list(_items(page, url, "video", related))
    for item in videos:
        site.add_download_link(
            item["name"], item["url"], "Playvid",
            item["image"] or _icon("img_video", "img_cat"), item["name"],
            duration=item["duration"],
            contextm=[("[COLOR white]Lookup Info[/COLOR]",
                       "RunPlugin({})".format(_route("LookupInfo", item["url"]))),
                      ("[COLOR white]Related Videos[/COLOR]",
                       "Container.Update({})".format(_route("Related", item["url"])))],
        )
    following = "" if related else _next(page, url)
    if following:
        site.add_dir("Next Page...", following, "List", _icon("img_next", "img_cat"))
    return len(videos)


def _metadata_links(page, page_url, kind):
    # A video's labelled metadata comes before the related-video grid. Limit
    # extraction to that row to avoid unrelated site-wide tag suggestions.
    region = (page or "").split("Related Videos", 1)[0]
    marker = re.search(r"\b{}\s*:".format(re.escape(kind)), region, re.I)
    if not marker:
        return []
    tail = region[marker.end():]
    stop = re.search(r"\b(?:Tags|Categories|Models|Comments|Related Videos)\s*:", tail, re.I)
    if stop:
        tail = tail[:stop.start()]
    found = []
    seen = set()
    for item in _links(tail[:12000]):
        target = _absolute(item["href"], page_url)
        path = parse.urlsplit(target).path.lower()
        if not _onsite(target) or not path.startswith("/{}/".format(kind)):
            continue
        name = _label(item, target)
        if name and target not in seen:
            seen.add(target)
            found.append((name, target))
    return found


def _headers(referer):
    return parse.urlencode({"User-Agent": utils.USER_AGENT, "Referer": referer})


def _sources(page, page_url):
    """Find public KVS / HTML5 media; encrypted KVS links need its decoder."""
    found = []
    for match in re.finditer(r'''\b(video(?:_alt)?_url\d?)\s*:\s*(["'])(.*?)\2''', page, re.I | re.S):
        key, raw = match.group(1), match.group(3)
        quality = re.search(re.escape(key) + r'''_text\s*:\s*(["'])(.*?)\1''', page, re.I | re.S)
        found.append((quality.group(2) if quality else "", raw))
    for match in re.finditer(r'''<(?:video|source)\b[^>]*\bsrc\s*=\s*(["'])(.*?)\1''', page, re.I | re.S):
        found.append(("", match.group(2)))
    for match in re.finditer(r'''(?:file|video_url)\s*[:=]\s*(["'])(https?[^"']+)\1''', page, re.I):
        found.append(("", match.group(2)))
    license_match = re.search(r'''license_code\s*:\s*(["'])(\$\d+)\1''', page, re.I)
    choices = []
    for quality, raw in found:
        try:
            raw = html.unescape(raw).replace(r"\/", "/")
            if raw.startswith("function/0/"):
                if not license_match:
                    continue
                from resources.lib.decrypters.kvsplayer import kvs_decode
                raw = kvs_decode(raw, license_match.group(2))
            if "\\" in raw:
                try:
                    raw = json.loads('"{}"'.format(raw.replace('"', r'\"')))
                except ValueError:
                    pass
            media = _absolute(raw, page_url)
            if media.startswith(("http://", "https://")) and not media.endswith("/"):
                rank = re.search(r"(2160|1440|1080|720|480|360)", quality + " " + media)
                choices.append((int(rank.group(1)) if rank else 0, media))
        except Exception:
            continue
    return sorted(set(choices), reverse=True)


@site.register(default_mode=True)
def Main():
    site.add_dir("Latest", BASE + "latest-updates/", "List", _icon("img_video", "img_cat"))
    site.add_dir("Top Rated", BASE + "top-rated/", "List", _icon("img_video", "img_cat"))
    site.add_dir("Most Viewed", BASE + "most-popular/", "List", _icon("img_video", "img_cat"))
    site.add_dir("Categories", BASE + "categories/", "Categories", _icon("img_cat"))
    site.add_dir("Models", BASE + "models/", "Models", _icon("img_models", "img_cat"))
    site.add_dir("Playlists", BASE + "playlists/", "Playlists", _icon("img_cat"))
    site.add_dir("Search", BASE, "Search", _icon("img_search", "img_cat"))
    page = _get(BASE)
    if page:
        count = _show_videos(page, BASE)
        utils.kodilog("ThotHD: main listing count={}".format(count))
        if count:
            _cache_logo()
        else:
            utils.notify(NAME, "No front-page videos found")
    else:
        utils.notify(NAME, "Unable to load ThotHD on either site host")
    utils.eod()


@site.register()
def List(url):
    page = _get(url)
    if not page:
        utils.notify(NAME, "Unable to load page")
    else:
        count = _show_videos(page, url)
        utils.kodilog("ThotHD: video listing count={} url={}".format(count, url))
        if not count:
            utils.notify(NAME, "No videos found")
    utils.eod()


def _directory(url, kind, destination):
    page = _get(url)
    if not page:
        utils.notify(NAME, "Unable to load {}".format(kind))
    else:
        items = list(_items(page, url, kind))
        utils.kodilog("ThotHD: {} listing count={} url={}".format(kind, len(items), url))
        for item in items:
            site.add_dir(item["name"], item["url"], destination,
                         item["image"] or _icon("img_models", "img_cat"))
        following = _next(page, url)
        if following:
            mode = {"category": "Categories", "model": "Models", "playlist": "Playlists"}[kind]
            site.add_dir("Next Page...", following, mode,
                         _icon("img_next", "img_cat"))
        if not items:
            utils.notify(NAME, "No {} found".format(kind))
    utils.eod()


@site.register()
def Categories(url):
    _directory(url, "category", "List")


@site.register()
def Models(url):
    _directory(url, "model", "List")


@site.register()
def Playlists(url):
    _directory(url, "playlist", "List")


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(url, "Search")
        return
    term = keyword.strip()
    if not term:
        utils.eod()
        return
    # The site uses KVS-style /search/<terms>/ pages; consult the public
    # search form if its action specifies a different route or query key.
    home = _get(BASE)
    form = re.search(r'<form\b[^>]*(?:search)[^>]*>(.*?)</form>', home, re.I | re.S)
    target = BASE + "search/{}/".format(parse.quote(term, safe=""))
    if form:
        action = re.search(r'\baction\s*=\s*(["\'])(.*?)\1', form.group(), re.I)
        field = re.search(r'<input\b[^>]*\bname\s*=\s*(["\'])(q|query|search)\1', form.group(), re.I)
        if action and field:
            target = _absolute(action.group(2), BASE)
            target += ("&" if "?" in target else "?") + parse.urlencode({field.group(2): term})
    List(target)


@site.register()
def LookupInfo(url):
    page = _get(url)
    if not page:
        utils.notify(NAME, "Unable to load video information")
        return
    labels, destinations = [], []
    for kind, heading in (("categories", "Categories"), ("tags", "Tags"), ("models", "Actresses")):
        labels.append("[B]{}[/B]".format(heading))
        destinations.append(None)
        for label, target in _metadata_links(page, url, kind) or [("None listed", None)]:
            labels.append("    " + label)
            destinations.append(target)
    while True:
        choice = xbmcgui.Dialog().select("ThotHD - Lookup Info", labels)
        if choice < 0:
            return
        if destinations[choice]:
            xbmc.executebuiltin("Container.Update({})".format(_route("List", destinations[choice])))
            return


@site.register()
def Related(url):
    try:
        page = _get(url)
        if not page:
            utils.notify(NAME, "Unable to load related videos")
        elif not _show_videos(page, url, related=True):
            utils.notify(NAME, "No public related videos found")
    finally:
        utils.eod(cache=False)


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    player.progress.update(30, "[CR]Loading video page[CR]")
    page = _get(url, fresh=True)
    sources = _sources(page, url)
    if not sources:
        utils.notify(NAME, "No public video source found")
        player.progress.close()
        return
    player.progress.update(90, "[CR]Playing video[CR]")
    player.play_from_direct_link("{}|{}".format(sources[0][1], _headers(url)))
