# -*- coding: utf-8 -*-
"""CuMination custom site for the public video catalogue at erothots.is."""

import html
import json
import re
import sys
from html.parser import HTMLParser
from urllib import parse

from kodi_six import xbmc, xbmcgui
from resources.lib import utils
from resources.lib.customsite import CustomSite


BASE = "https://erothots.is/"
NAME = "EroThots"
site = CustomSite("EvelK", "erothots_evelk")


def _icon(*names):
    for name in names:
        icon = getattr(site, name, "")
        if icon:
            return icon
    return ""


def _url(value, parent=BASE):
    return parse.urljoin(parent, html.unescape(value or "").replace(r"\/", "/"))


def _onsite(value):
    parts = parse.urlsplit(value or "")
    return parts.scheme in ("http", "https") and parts.hostname in ("erothots.is", "www.erothots.is")


def _get(url, referer=BASE):
    if not _onsite(url):
        return ""
    try:
        return utils.getHtml(url, referer, headers={
            "User-Agent": utils.USER_AGENT,
            "Referer": referer,
            "Accept-Language": "en-US,en;q=0.9",
        }) or ""
    except Exception as exc:
        utils.kodilog("EroThots: GET {} failed: {}".format(url, type(exc).__name__))
        return ""


class _Anchors(HTMLParser):
    def __init__(self):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.stack = []
        self.items = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a":
            self.stack.append({"href": attrs.get("href", ""), "title": attrs.get("title", ""),
                               "rel": attrs.get("rel", ""), "class": attrs.get("class", ""),
                               "text": [], "image": "", "alt": ""})
        elif tag == "img" and self.stack:
            anchor = self.stack[-1]
            anchor["image"] = (attrs.get("data-src") or attrs.get("data-original") or
                               attrs.get("data-lazy-src") or attrs.get("src") or anchor["image"])
            anchor["alt"] = attrs.get("alt") or anchor["alt"]

    def handle_data(self, data):
        for anchor in self.stack:
            anchor["text"].append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.stack:
            self.items.append(self.stack.pop())


class _Controls(HTMLParser):
    """Capture link/button attributes and their visible text."""

    def __init__(self):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.stack = []
        self.items = []

    def handle_starttag(self, tag, attrs):
        if tag in ("a", "button"):
            self.stack.append({"tag": tag, "attrs": dict(attrs), "text": []})

    def handle_data(self, data):
        for item in self.stack:
            item["text"].append(data)

    def handle_endtag(self, tag):
        if self.stack and tag == self.stack[-1]["tag"]:
            self.items.append(self.stack.pop())


def _controls(page):
    parser = _Controls()
    try:
        parser.feed(page or "")
    except Exception:
        pass
    return parser.items


def _links(page):
    parser = _Anchors()
    try:
        parser.feed(page or "")
    except Exception:
        pass
    return parser.items


def _title(anchor, url):
    value = anchor["title"] or " ".join(anchor["text"]) or anchor["alt"]
    value = re.sub(r"\s+", " ", html.unescape(value)).strip()
    if value:
        return value
    return parse.unquote(parse.urlsplit(url).path.rstrip("/").split("/")[-1]).replace("-", " ").title()


def _videos(page, page_url):
    seen = set()
    for anchor in _links(page):
        url = _url(anchor["href"], page_url)
        if not _onsite(url) or url in seen:
            continue
        if not re.fullmatch(r"/video/[^/]+/[^/]+/?", parse.urlsplit(url).path, re.I):
            continue
        seen.add(url)
        image = _url(anchor["image"], page_url) if anchor["image"] else ""
        yield {"url": url, "name": _title(anchor, url), "image": image}


def _category_links(page, page_url):
    seen = set()
    for anchor in _links(page):
        url = _url(anchor["href"], page_url)
        if not _onsite(url) or url in seen:
            continue
        path = parse.urlsplit(url).path.rstrip("/").lower()
        # Categories appear under /videos/category/<slug> or /videos/<slug>.
        # Exclude navigation and search links from the latter form.
        parts = path.strip("/").split("/")
        direct = len(parts) == 3 and parts[:2] in (["videos", "category"], ["videos", "categories"])
        short = (len(parts) == 2 and parts[0] == "videos" and
                 parts[1] not in ("hot", "new", "latest", "popular", "top", "category",
                                  "categories", "search", "search_phrase", "random"))
        if not (direct or short):
            continue
        seen.add(url)
        yield _title(anchor, url), url


def _page_number(url):
    parts = parse.urlsplit(url)
    query = parse.parse_qs(parts.query)
    for key in ("page", "p"):
        value = query.get(key, [""])[0]
        if value.isdigit():
            return int(value)
    match = re.search(r"/(?:page/)?(\d+)/?$", parts.path)
    return int(match.group(1)) if match else 1


def _page_url(url, number, style="query"):
    parts = parse.urlsplit(url)
    if style == "query":
        query = [(key, value) for key, value in parse.parse_qsl(parts.query)
                 if key.lower() not in ("page", "p")]
        query.append(("page", str(number)))
        return parse.urlunsplit((parts.scheme, parts.netloc, parts.path,
                                 parse.urlencode(query), ""))
    path = re.sub(r"/(?:page/)?\d+/?$", "", parts.path).rstrip("/")
    suffix = "/page/{}" if style == "path_page" else "/{}"
    return parse.urlunsplit((parts.scheme, parts.netloc, path + suffix.format(number),
                             parts.query, ""))


def _next(page, url, current_urls=None):
    """Follow a site's Load More URL, or verify its page-number endpoint."""
    candidates = []
    has_more = False
    number = _page_number(url) + 1
    for control in _controls(page):
        attrs = control["attrs"]
        label = " ".join(control["text"]).strip().lower()
        mark = "{} {} {}".format(attrs.get("rel", ""), attrs.get("class", ""),
                                  attrs.get("id", "")).lower()
        if not ("load more" in label or "show more" in label or "next" in label or
                label in ("›", "»") or "load-more" in mark or "loadmore" in mark or
                "next" in mark):
            continue
        has_more = True
        for key in ("data-next-url", "data-next", "data-url", "data-href",
                    "hx-get", "href"):
            value = attrs.get(key, "")
            candidate = _url(value, url) if value else ""
            if candidate and _onsite(candidate) and candidate != url:
                candidates.append(candidate)
        for key in ("data-next-page", "data-page"):
            value = attrs.get(key, "")
            if str(value).isdigit():
                button_page = int(value)
                if button_page > _page_number(url):
                    number = button_page
    if not has_more:
        return ""
    candidates.extend(_page_url(url, number, style) for style in
                      ("query", "path_page", "path"))
    seen_urls = set(current_urls or ())
    checked = set()
    for candidate in candidates:
        if candidate == url or candidate in checked or not _onsite(candidate):
            continue
        checked.add(candidate)
        candidate_page = _get(candidate, url)
        fresh = [item for item in _videos(candidate_page, candidate)
                 if item["url"] not in seen_urls]
        if fresh:
            return candidate
    return ""


def _route(mode, url):
    return sys.argv[0] + "?" + parse.urlencode({"mode": site.get_full_mode(mode), "url": url})


def _show_videos(page, url):
    count = 0
    items = list(_videos(page, url))
    for item in items:
        site.add_download_link(item["name"], item["url"], "Playvid",
                               item["image"] or _icon("img_video", "img_cat"), item["name"],
                               contextm=[("Lookup Info", "RunPlugin({})".format(
                                   _route("LookupInfo", item["url"])))])
        count += 1
    following = _next(page, url, [item["url"] for item in items])
    if following:
        site.add_dir("Next Page...", following, "List", _icon("img_next", "img_cat"))
    return count


def _tags(page, url):
    # Keep tag extraction close to a labelled metadata block when possible.
    match = re.search(r"\bTags\s*:?(?:\s*</[^>]+>)*", page or "", re.I)
    region = page[match.start():match.start() + 12000] if match else page
    seen = set()
    tags = []
    for anchor in _links(region):
        target = _url(anchor["href"], url)
        path = parse.urlsplit(target).path.lower()
        if not _onsite(target) or not re.search(r"/(?:tags?|videos/tags?)/[^/]+", path):
            continue
        label = _title(anchor, target)
        if label and label.lower() not in seen:
            seen.add(label.lower())
            tags.append((label, target))
    if tags:
        return tags
    # Some themes expose comma-separated tags only in metadata.
    for pattern in (r'<meta[^>]+name=["\']keywords["\'][^>]+content=["\']([^"\']+)',
                    r'"keywords"\s*:\s*(\[[^\]]+\]|"[^"]+")'):
        m = re.search(pattern, page or "", re.I)
        if not m:
            continue
        raw = m.group(1)
        try:
            raw = json.loads(raw) if raw.startswith(('"', '[')) else raw
        except ValueError:
            pass
        values = raw if isinstance(raw, list) else str(raw).split(",")
        for value in values:
            label = str(value).strip()
            if label and label.lower() not in seen:
                seen.add(label.lower())
                tags.append((label, ""))
        break
    return tags


def _media_sources(page, url):
    sources = []
    seen = set()

    def add(raw):
        raw = html.unescape(raw or "").replace(r"\/", "/")
        candidate = _url(raw, url)
        if not candidate.startswith(("http://", "https://")) or candidate in seen:
            return
        if not re.search(r"\.(?:mp4|webm|m3u8)(?:$|[?#])", candidate, re.I):
            return
        seen.add(candidate)
        sources.append(candidate)

    # Public HTML5 player markup (including .v-player <source>).
    for m in re.finditer(r"<(?:video|source)\b[^>]*>", page or "", re.I | re.S):
        for attr in ("src", "data-src"):
            value = re.search(r"\b{}\s*=\s*([\"'])(.*?)\1".format(attr), m.group(), re.I | re.S)
            if value:
                add(value.group(2))
    for m in re.finditer(r"(?:file|src|video_url)\s*[:=]\s*([\"'])(.*?)\1", page or "", re.I | re.S):
        add(m.group(2))
    for m in re.finditer(r"[\"'](https?:\\?/\\?/[^\"']+?\.(?:mp4|webm|m3u8)(?:\?[^\"']*)?)[\"']", page or "", re.I):
        add(m.group(1))
    return sources


@site.register(default_mode=True)
def Main():
    site.add_dir("Videos", BASE, "List", _icon("img_video", "img_cat"))
    site.add_dir("Categories", BASE + "videos/category", "Categories", _icon("img_cat"))
    site.add_dir("Search", BASE + "videos/", "Search", _icon("img_search", "img_cat"))
    page = _get(BASE)
    if page:
        _show_videos(page, BASE)
    else:
        utils.notify(NAME, "Unable to load front-page videos")
    utils.eod()


@site.register()
def List(url):
    page = _get(url)
    if not page:
        utils.notify(NAME, "Unable to load videos")
    elif not _show_videos(page, url):
        utils.notify(NAME, "No videos found on this page")
    utils.eod()


@site.register()
def Categories(url):
    home = _get(BASE)
    for anchor in _links(home):
        target = _url(anchor["href"], BASE)
        label = " ".join(anchor["text"]).strip().lower()
        path = parse.urlsplit(target).path.lower()
        if _onsite(target) and label in ("categories", "video categories") and "categor" in path:
            url = target
            break
    page = _get(url)
    # Some installations put category links in the video navigation instead
    # of the category landing page.
    categories = list(_category_links(page, url)) if page else []
    if not categories and page:
        categories = list(_category_links(_get(BASE + "videos/"), BASE + "videos/"))
    for label, target in categories:
        site.add_dir(label, target, "List", _icon("img_cat"))
    if not categories and page:
        _show_videos(page, url)
    if not page:
        utils.notify(NAME, "Unable to load categories")
    utils.eod()


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(url, "Search")
        return
    term = keyword.strip()
    if term:
        List(BASE + "videos/" + parse.quote(term, safe=""))


@site.register()
def LookupInfo(url):
    page = _get(url)
    if not page:
        utils.notify(NAME, "Unable to load video information")
        return
    tags = _tags(page, url)
    if not tags:
        xbmcgui.Dialog().ok("Lookup Info", "No tags listed for this video")
        return
    choice = xbmcgui.Dialog().select("Lookup Info - Tags", [label for label, _ in tags])
    if 0 <= choice < len(tags) and tags[choice][1]:
        xbmc.executebuiltin("Container.Update({})".format(_route("List", tags[choice][1])))


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    player.progress.update(30, "[CR]Loading video page[CR]")
    page = _get(url)
    sources = _media_sources(page, url)
    if not sources:
        utils.notify(NAME, "No public video source found")
        player.progress.close()
        return
    media = sources[0]
    headers = parse.urlencode({"User-Agent": utils.USER_AGENT, "Referer": url})
    player.play_from_direct_link("{}|{}".format(media, headers))
