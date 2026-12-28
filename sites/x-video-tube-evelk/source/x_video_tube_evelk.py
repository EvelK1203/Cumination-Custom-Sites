# -*- coding: utf-8 -*-
"""CuMination custom site for https://x-video.tube/

Target: CuMination 1.1.200+ / Kodi 19+ / Python 3
Author: EvelK
Version: 1.0.13

Public/free catalogue only. No Premium/Members bypass.
"""

import html as html_lib
import json
import re
import sys
from urllib import parse as urllib_parse

from kodi_six import xbmc, xbmcgui
from resources.lib import utils
from resources.lib.customsite import CustomSite

AUTHOR = "EvelK"
VERSION = "1.0.13"
CUSTOM_NAME = "x_video_tube_evelk"
BASE_URL = "https://x-video.tube/"

site = CustomSite(AUTHOR, CUSTOM_NAME)


def _site_icon(*names):
    """Return the first icon attribute supported by this CuMination build.

    CustomSite icon attributes vary between CuMination releases.  Using
    getattr prevents an otherwise harmless missing icon from crashing a
    custom site before its first page opens.
    """
    for name in names:
        value = getattr(site, name, "")
        if value:
            return value
    return ""


def _log(message):
    utils.kodilog("X-Video Tube EvelK: {}".format(message))


def _clean(value):
    value = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", html_lib.unescape(value)).strip()


_TITLE_PREFIX = re.compile(
    r"^.+?\s+aka\s+.+?\s*[-–—]\s*"
    r"\d{1,2}[-/.]\d{1,2}[-/.]\d{4}\s+Only\s*Fans\s+Videos?\s*[-–—]\s*",
    re.I,
)


def _video_title(title):
    """Remove the site's model/alias/date prefix when a real title follows."""
    title = re.sub(r"\s+", " ", html_lib.unescape(title or "")).strip()
    remaining = _TITLE_PREFIX.sub("", title, count=1).strip()
    return remaining or title


def _absolute(value, base=BASE_URL):
    value = html_lib.unescape(value or "").replace("\\/", "/").strip()
    return urllib_parse.urljoin(base, value)


def _trusted(url):
    try:
        parsed = urllib_parse.urlsplit(url)
        host = (parsed.hostname or "").lower()
        return parsed.scheme in ("http", "https") and (
            host == "x-video.tube" or host.endswith(".x-video.tube")
        )
    except Exception:
        return False


def _headers(referer=BASE_URL, ajax=False):
    headers = {
        "User-Agent": utils.USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": referer,
    }
    if ajax:
        headers["X-Requested-With"] = "XMLHttpRequest"
    return headers


def _fetch(url, referer=BASE_URL, ajax=False):
    if not _trusted(url):
        _log("rejected non-site page URL {}".format(url))
        return ""
    try:
        data = utils.getHtml(url, referer, headers=_headers(referer, ajax))
        _log("GET {} bytes={} ajax={}".format(url, len(data or ""), ajax))
        return data or ""
    except Exception as exc:
        _log("GET failed {} {}".format(type(exc).__name__, url))
        return ""


def _fetch_fresh(url, referer=BASE_URL, ajax=False):
    """Fetch without CuMination's page cache for short-lived KVS tokens."""
    if not _trusted(url):
        _log("rejected non-site fresh URL {}".format(url))
        return ""
    try:
        getter = getattr(utils, "_getHtml", utils.getHtml)
        data = getter(url, referer, headers=_headers(referer, ajax))
        _log("FRESH GET {} bytes={} ajax={}".format(url, len(data or ""), ajax))
        return data or ""
    except Exception as exc:
        _log("FRESH GET failed {} {}".format(type(exc).__name__, url))
        return ""


def _cookie_header():
    cookies = []
    try:
        for cookie in getattr(utils, "cj", []):
            domain = (getattr(cookie, "domain", "") or "").lstrip(".").lower()
            if domain == "x-video.tube" or domain.endswith(".x-video.tube"):
                cookies.append("{}={}".format(cookie.name, cookie.value))
    except Exception:
        pass
    return "; ".join(cookies)


def _media_headers(referer):
    headers = {
        "User-Agent": utils.USER_AGENT,
        "Referer": referer,
        "Origin": "https://x-video.tube",
    }
    cookie = _cookie_header()
    if cookie:
        headers["Cookie"] = cookie
    return urllib_parse.urlencode(headers)


def _attr(tag, name):
    m = re.search(r"\b{}\s*=\s*([\"'])(.*?)\1".format(re.escape(name)), tag or "", re.I | re.S)
    return html_lib.unescape(m.group(2)).strip() if m else ""


def _image_from(fragment, base):
    for attr in ("data-original", "data-src", "data-thumb", "src"):
        m = re.search(r"<img\b[^>]*\b{}\s*=\s*([\"'])(.*?)\1".format(attr), fragment or "", re.I | re.S)
        if m:
            image = _absolute(m.group(2), base)
            if image and not image.startswith("data:"):
                return "{}|{}".format(image, _media_headers(base))
    return ""


def _video_candidates(page_html, base):
    """Generic KVS-style video-card parser.

    It deliberately keys on same-site /video/<id>/ links so ads and external
    cam links do not become catalogue items.
    """
    results = []
    seen = set()
    anchor_re = re.compile(
        r"<a\b([^>]*\bhref\s*=\s*([\"'])([^\"']*/video/\d+/[^\"']*)\2[^>]*)>([\s\S]*?)</a>",
        re.I,
    )
    for match in anchor_re.finditer(page_html or ""):
        attrs, href, body = match.group(1), match.group(3), match.group(4)
        url = _absolute(href, base)
        if not _trusted(url) or url in seen:
            continue

        # Real video detail URLs are /video/<numeric-id>/<slug>/.
        # Pagination uses /video/<page-number>/ and must never become a
        # playable item (for example /video/2/).
        path = urllib_parse.urlsplit(url).path
        if not re.fullmatch(r"/video/\d+/[^/]+/?", path, re.I):
            continue

        # Each video anchor contains its own card metadata. Never read a
        # surrounding character window: it can include a neighbouring card.
        card = body

        title = _attr(attrs, "title")
        if not title:
            alt = re.search(r"<img\b[^>]*\balt\s*=\s*([\"'])(.*?)\1", body, re.I | re.S)
            title = html_lib.unescape(alt.group(2)).strip() if alt else ""
        if not title:
            title = _clean(body)
        if not title:
            slug = urllib_parse.urlsplit(url).path.rstrip("/").split("/")[-1]
            title = slug.replace("-", " ").strip().title()
        if not title:
            continue
        title = _video_title(title)

        duration = ""
        dm = re.search(r"\b(?:duration|time)\b[^>]*>\s*(?:</i>\s*)?(?:<span\b[^>]*>\s*)?(\d{1,3}:\d{2}(?::\d{2})?)\s*<", card, re.I)
        if not dm:
            dm = re.search(r">\s*(\d{1,3}:\d{2}(?::\d{2})?)\s*<", card)
        if dm:
            duration = dm.group(1)

        quality = ""
        qm = re.search(r">\s*((?:4K|2160p|1440p|1080p|720p|HD))\s*<", card, re.I)
        if qm:
            quality = qm.group(1).upper()

        label = title
        extras = []
        if quality:
            extras.append(quality)
        if duration:
            extras.append(duration)
        if extras:
            label += " [COLOR hotpink][{}][/COLOR]".format(" | ".join(extras))

        results.append({
            "url": url,
            "title": title,
            "label": label,
            "thumb": _image_from(card, base),
        })
        seen.add(url)
    return results


def _plugin_url(mode, url, section=None):
    """Build a route back into this custom site."""
    params = {
        "url": url,
        "mode": site.get_full_mode(mode),
    }
    if section:
        params["section"] = section
    return sys.argv[0] + "?" + urllib_parse.urlencode(params)


def _lookup_plugin_url(video_url):
    return _plugin_url("Lookup", video_url)


def _is_longest(url):
    try:
        query = urllib_parse.parse_qs(urllib_parse.urlsplit(url or "").query)
        return any(str(value).lower() == "duration" for value in query.get("by", []))
    except Exception:
        return False


def _sort_target(url, order):
    """Return page-1 URL for the requested server-side video order."""
    parsed = urllib_parse.urlsplit(url or BASE_URL + "free/")
    path = parsed.path or "/"
    if not path.endswith("/"):
        path += "/"

    # Sorting should restart at page 1.
    path = re.sub(r"/\d+/$", "/", path)

    # The site's public latest/longest switch canonicalizes the global video
    # listing to /free/ (Longest = /free/?by=duration).
    if path.rstrip("/") == "/video":
        path = "/free/"

    query_items = [
        (key, value) for key, value in urllib_parse.parse_qsl(parsed.query, keep_blank_values=True)
        if key.lower() != "by"
    ]
    if str(order).lower() == "longest":
        query_items.append(("by", "duration"))

    return urllib_parse.urlunsplit((
        parsed.scheme or "https",
        parsed.netloc or "x-video.tube",
        path,
        urllib_parse.urlencode(query_items),
        "",
    ))


def _preserve_sort(candidate, current_url):
    """Keep the current duration sort if a paginator omits its query string."""
    if not _is_longest(current_url) or _is_longest(candidate):
        return candidate
    parsed = urllib_parse.urlsplit(candidate)
    query_items = urllib_parse.parse_qsl(parsed.query, keep_blank_values=True)
    query_items = [(k, v) for k, v in query_items if k.lower() != "by"]
    query_items.append(("by", "duration"))
    return urllib_parse.urlunsplit((
        parsed.scheme, parsed.netloc, parsed.path, urllib_parse.urlencode(query_items), parsed.fragment
    ))


def _video_context(video_url, listing_url=None):
    context = [
        ("[COLOR white]Lookup Info[/COLOR]",
         "RunPlugin({})".format(_lookup_plugin_url(video_url))),
        ("[COLOR white]Related Videos[/COLOR]",
         "Container.Update({})".format(_plugin_url("LookupVideos", video_url))),
    ]
    if listing_url and _trusted(listing_url):
        path = urllib_parse.urlsplit(listing_url).path.lower()
        # Numbered listing URLs are sortable; individual detail pages are not.
        if not re.fullmatch(r"/video/\d+/[^/]+/?", path):
            if _is_longest(listing_url):
                label = "[COLOR hotpink]Sort: Latest[/COLOR]"
                target = _sort_target(listing_url, "latest")
            else:
                label = "[COLOR hotpink]Sort: Longest[/COLOR]"
                target = _sort_target(listing_url, "longest")
            context.append((label, "Container.Update({})".format(_plugin_url("List", target))))
    return context


def _add_video_item(item, listing_url=None):
    site.add_download_link(
        item["label"], item["url"], "Playvid",
        item["thumb"] or _site_icon("img_movies", "img_cat"), item["title"],
        contextm=_video_context(item["url"], listing_url),
    )


def _add_videos(page_html, base):
    videos = _video_candidates(page_html, base)
    for item in videos:
        _add_video_item(item, base)
    return len(videos)


def _same_page(left, right):
    def normalized(value):
        parsed = urllib_parse.urlsplit(value or "")
        return (parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/"))
    return normalized(left) == normalized(right)


def _lookup_videos(page_html, page_url):
    """Return related items, excluding the selected item and other modules."""
    source = _visible_html(page_html)
    heading = re.search(r"<h[1-6]\b[^>]*>\s*Related Videos\s*</h[1-6]\s*>", source, re.I)
    if not heading:
        heading = re.search(r">\s*Related Videos\s*<", source, re.I)
    if not heading:
        return []
    return [item for item in _video_candidates(source[heading.end():], page_url)
            if not _same_page(item["url"], page_url)]


def _visible_html(page_html):
    source = re.sub(r"<(script|style)\b[^>]*>[\s\S]*?</\1\s*>", "", page_html or "", flags=re.I)
    return re.sub(r"<!--[\s\S]*?-->", "", source)


def _lookup_metadata_section(page_html, kind):
    """Read the selected item's actual visible metadata label and row."""
    if kind not in ("models", "categories", "tags"):
        return ""
    source = _visible_html(page_html)
    source = re.split(r">\s*Related Videos\s*<", source, maxsplit=1, flags=re.I)[0]
    labels = [m for m in re.finditer(r"<span\b([^>]*)>([\s\S]*?)</span\s*>", source, re.I)
              if "media-info__label" in _attr(m.group(1), "class").split()]
    marker = next((m for m in labels if _clean(m.group(2)).rstrip(":").strip().lower() == kind), None)
    if marker:
        end = next((m.start() for m in labels if m.start() > marker.start()), len(source))
        return source[marker.end():end][:16000]

    # Legacy layouts may expose plain labels rather than the media-info class.
    expected_roots = {
        "models": ("/models/", "/model/"),
        "categories": ("/categories/", "/category/"),
        "tags": ("/tags/", "/tag/"),
    }[kind]
    for marker in re.finditer(r">\s*{}\s*:?(?=\s*<)".format(re.escape(kind)), source, re.I):
        tail = source[marker.end():marker.end() + 16000]
        stop = re.search(r">\s*(?:Models|Categories|Tags|Comments|Related Videos)\s*:?(?=\s*<)", tail, re.I)
        if stop:
            tail = tail[:stop.start()]
        if any(root in html_lib.unescape(tail).lower() for root in expected_roots):
            return tail
    # Some older templates have a text label followed directly by an anchor.
    for marker in re.finditer(r"\b{}\s*:".format(re.escape(kind)), source, re.I):
        tail = source[marker.end():marker.end() + 16000]
        stop = re.search(r"\b(?:Models|Categories|Tags|Comments|Related Videos)\s*:", tail, re.I)
        if stop:
            tail = tail[:stop.start()]
        if any(root in html_lib.unescape(tail).lower() for root in expected_roots):
            return tail
    return ""


def _lookup_links(page_html, page_url, kind):
    """Extract lookup links only from the selected video's metadata row."""
    roots = {
        "models": ("models", "model"),
        "categories": ("categories", "category"),
        "tags": ("tags", "tag"),
    }.get(kind, ())
    if not roots:
        return []

    section_html = _lookup_metadata_section(page_html, kind)
    if not section_html:
        _log("lookup metadata row not found kind={} url={}".format(kind, page_url))
        return []

    results = []
    seen = set()
    anchor_re = re.compile(
        r"""<a\b(?P<attrs>[^>]*\bhref\s*=\s*(?P<q>["'])(?P<href>[^"']+)(?P=q)[^>]*)>(?P<body>[\s\S]*?)</a>""",
        re.I,
    )
    for match in anchor_re.finditer(section_html):
        href = match.group("href").strip()
        if not href or href.startswith("#"):
            continue
        target = _absolute(href, page_url)
        if not _trusted(target):
            continue

        path = urllib_parse.urlsplit(target).path.strip("/")
        parts = [part for part in path.split("/") if part]
        if len(parts) < 2 or parts[0].lower() not in roots:
            continue
        if parts[1].lower() in ("filter", "page") or parts[1].isdigit():
            continue

        key = urllib_parse.urlsplit(target).path.rstrip("/").lower()
        if key in seen:
            continue

        attrs = match.group("attrs")
        body = match.group("body")
        label = _attr(attrs, "title") or _clean(body)
        if not label or re.fullmatch(r"\s*\d+\s*%?\s*", label):
            label = urllib_parse.unquote(parts[-1]).replace("-", " ").replace("_", " ").strip().title()
        if not label:
            continue

        results.append({
            "title": label,
            "url": target,
            "thumb": _image_from(body, page_url),
        })
        seen.add(key)

    return results


def _synthetic_next_url(current_url):
    """Build the next KVS path page while preserving the query string.

    X-Video Tube uses path pagination for its public listing pages, e.g.
    /video/2/, /categories/<slug>/2/, /tags/<slug>/2/, /models/<slug>/2/.
    The first page can hide its paginator behind the site's SHOW MORE button,
    so there is sometimes no page-2 anchor for CuMination to discover.
    """
    parsed = urllib_parse.urlsplit(current_url)
    path = parsed.path or "/"
    if not path.endswith("/"):
        path += "/"

    match = re.search(r"/(\d+)/$", path)
    if match:
        next_num = int(match.group(1)) + 1
        path = path[:match.start(1)] + str(next_num) + "/"
    else:
        path = path + "2/"

    return urllib_parse.urlunsplit((
        parsed.scheme,
        parsed.netloc,
        path,
        parsed.query,
        "",
    ))


def _page_number(url):
    parsed = urllib_parse.urlsplit(url)
    query = urllib_parse.parse_qs(parsed.query)
    for key in ("page", "from"):
        if query.get(key) and query[key][0].isdigit():
            return max(1, int(query[key][0]))
    match = re.search(r"/(\d+)/?$", parsed.path)
    return int(match.group(1)) if match else 1


def _listing_family(url):
    path = urllib_parse.urlsplit(url).path.rstrip("/")
    path = re.sub(r"/\d+$", "", path)
    return "/video" if path in ("", "/video", "/videos", "/free") else path


def _pagination_target(href, current_url):
    if not href or href.startswith("#"):
        return ""
    target = _preserve_sort(_absolute(href, current_url), current_url)
    if not _trusted(target) or _listing_family(target) != _listing_family(current_url):
        return ""
    # Preserve search and filter parameters if the paginator omits them.
    parsed = urllib_parse.urlsplit(target)
    query = urllib_parse.parse_qsl(parsed.query, keep_blank_values=True)
    keys = {key for key, _ in query}
    for key, value in urllib_parse.parse_qsl(urllib_parse.urlsplit(current_url).query, keep_blank_values=True):
        if key not in keys and key not in ("page", "from"):
            query.append((key, value))
    return urllib_parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path,
                                    urllib_parse.urlencode(query), ""))


def _numbered_pages(page_html, current_url):
    source = _visible_html(page_html)
    holders = re.findall(r'<div\b[^>]*\bclass\s*=\s*["\'][^"\']*\bpagination-holder\b[^"\']*["\'][^>]*>([\s\S]*?)</div>', source, re.I)
    region = "\n".join(holders) if holders else source
    current = _page_number(current_url)
    pages = {current: current_url}
    for anchor in re.finditer(r"<a\b([^>]*)>([\s\S]*?)</a>", region, re.I):
        label = _clean(anchor.group(2))
        if not label.isdigit() or int(label) < 1:
            continue
        target = _pagination_target(_attr(anchor.group(1), "href"), current_url)
        if target and _page_number(target) == int(label):
            pages.setdefault(int(label), target)
    return sorted(pages.items())


def _next_page(page_html, current_url):
    source = _visible_html(page_html)
    current = _page_number(current_url)
    for anchor in re.finditer(r"<a\b([^>]*)>([\s\S]*?)</a>", source, re.I):
        attrs = anchor.group(1)
        if "next" not in (_attr(attrs, "rel") + " " + _attr(attrs, "class")).lower().split():
            continue
        target = _pagination_target(_attr(attrs, "href"), current_url)
        if target and _page_number(target) > current:
            return target
    pages = _numbered_pages(source, current_url)
    larger = [(n, u) for n, u in pages if n > current]
    if larger:
        return larger[0][1]
    if len(pages) > 1:
        return ""  # The visible paginator identifies the final page.

    # Keep the existing Show More fallback for listings where the server
    # omits page links, but ignore the model sidebar's unrelated buttons.
    for anchor in re.finditer(r"<(a|button)\b([^>]*)>([\s\S]*?)</\1\s*>", source, re.I):
        if _clean(anchor.group(3)).lower() != "show more":
            continue
        href = _attr(anchor.group(2), "href")
        if href and not href.startswith("#") and not _pagination_target(href, current_url):
            continue
        if href and not href.startswith("#"):
            target = _pagination_target(href, current_url)
            if _page_number(target) > current:
                return target
        if not href or href.startswith("#") or _page_number(current_url) == 1:
            return _synthetic_next_url(current_url)
    return ""


def _add_page_selector(page_html, url, next_url):
    pages = dict(_numbered_pages(page_html, url))
    if next_url:
        pages.setdefault(_page_number(next_url), next_url)
    if len(pages) > 1:
        site.add_dir("[COLOR white]Select Page... (Page {})[/COLOR]".format(_page_number(url)),
                     url, "SelectPage", _site_icon("img_next", "img_cat"), Folder=False)


def _show_video_page(page_html, url):
    next_url = _next_page(page_html, url)
    _add_page_selector(page_html, url, next_url)
    count = _add_videos(page_html, url)
    if next_url:
        site.add_dir("[COLOR hotpink]Next Page...[/COLOR]", next_url, "List", _site_icon("img_next", "img_cat"))
    return count


def _full_video_listing(page_html, url):
    """Follow an actual Show More link to the full global listing if supplied."""
    if _listing_family(url) != "/video" or _page_number(url) != 1:
        return page_html, url
    if len(_numbered_pages(page_html, url)) > 1:
        return page_html, url
    for anchor in re.finditer(r"<a\b([^>]*)>([\s\S]*?)</a>", _visible_html(page_html), re.I):
        if _clean(anchor.group(2)).lower() != "show more":
            continue
        target = _pagination_target(_attr(anchor.group(1), "href"), url)
        if not target or _same_page(target, url) or _page_number(target) != 1:
            continue
        full_html = _fetch(target, url)
        if full_html and _video_candidates(full_html, target):
            return full_html, target
    return page_html, url


def _list(url, finish=True):
    page_html = _fetch(url, BASE_URL)
    if not page_html:
        utils.notify("X-Video Tube", "Unable to load page")
        if finish:
            utils.eod()
        return 0
    page_html, url = _full_video_listing(page_html, url)
    count = _show_video_page(page_html, url)
    _log("video listing parsed count={} url={}".format(count, url))
    if not count:
        utils.notify("X-Video Tube", "No public videos found")
    if finish:
        utils.eod()
    return count


def _decode_js(value):
    value = html_lib.unescape(value or "")
    value = value.replace(r"\/", "/").replace(r"\u0026", "&")
    try:
        # JSON decoding handles common \uXXXX / escaped slash sequences.
        if "\\" in value:
            value = json.loads('"{}"'.format(value.replace('"', r'\"')))
    except Exception:
        pass
    return value


def _source_rank(url, label=""):
    text = "{} {}".format(label, url).lower()
    if "2160" in text or "4k" in text:
        return 2160
    for value in (1440, 1080, 720, 480, 360, 240):
        if str(value) in text:
            return value
    return 0


def _extract_sources(page_html, page_url):
    """Resolve common KVS/HTML5 public player source patterns."""
    sources = []
    seen = set()

    def add(raw, label=""):
        raw = _decode_js(raw)
        url = _absolute(raw, page_url)
        if not url.startswith(("http://", "https://")):
            return
        if url in seen:
            return
        # Do not treat obvious thumbnails/assets as streams.
        low = urllib_parse.urlsplit(url).path.lower()
        if any(low.endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".gif", ".webp")):
            return
        seen.add(url)
        sources.append((_source_rank(url, label), url, label))

    # HTML5 source tags.
    for m in re.finditer(r"<source\b([^>]*)>", page_html or "", re.I | re.S):
        tag = m.group(1)
        src = _attr(tag, "src")
        label = _attr(tag, "label") or _attr(tag, "data-res") or _attr(tag, "size")
        if src:
            add(src, label)

    # KVS commonly stores public player URLs in flashvars.video_url,
    # video_alt_url, video_url_text and numbered variants.
    for m in re.finditer(
        r"[\"']?(video(?:_alt)?_url(?:_text)?(?:_\d+)?)[\"']?\s*[:=]\s*([\"'])(.*?)\2",
        page_html or "", re.I | re.S,
    ):
        add(m.group(3), m.group(1))

    # JSON/player source objects: {src: '...', label: '1080p'}.
    for m in re.finditer(
        r"(?:src|file)\s*[:=]\s*([\"'])(https?:\\?/\\?/.*?)\1",
        page_html or "", re.I | re.S,
    ):
        add(m.group(2), "")

    # Last-resort direct media literals, restricted to typical stream suffixes.
    for m in re.finditer(
        r"([\"'])(https?:\\?/\\?/[^\"']+?\.(?:m3u8|mp4|webm)(?:\?[^\"']*)?)\1",
        page_html or "", re.I | re.S,
    ):
        add(m.group(2), "")

    return sorted(sources, key=lambda item: item[0], reverse=True)


def _album_candidates(page_html, base):
    results = []
    seen = set()
    for m in re.finditer(
        r"<a\b([^>]*\bhref\s*=\s*([\"'])([^\"']*/albums?/[^\"']+)\2[^>]*)>([\s\S]*?)</a>",
        page_html or "", re.I,
    ):
        attrs, href, body = m.group(1), m.group(3), m.group(4)
        url = _absolute(href, base)
        path = urllib_parse.urlsplit(url).path.rstrip("/")
        if not _trusted(url) or path in ("/album", "/albums") or url in seen:
            continue
        title = _attr(attrs, "title")
        if not title:
            am = re.search(r"<img\b[^>]*\balt\s*=\s*([\"'])(.*?)\1", body, re.I | re.S)
            title = html_lib.unescape(am.group(2)).strip() if am else ""
        if not title:
            title = _clean(body)
        if not title:
            title = path.split("/")[-1].replace("-", " ").title()
        results.append({"title": title, "url": url, "thumb": _image_from(body, base)})
        seen.add(url)
    return results


def _album_images(page_html, base):
    images = []
    seen = set()
    patterns = (
        r"<a\b[^>]*\bdata-fancybox-type\s*=\s*([\"'])[^\"']*\1[^>]*\bhref\s*=\s*([\"'])(.*?)\2",
        r"<a\b[^>]*\bdata-fancybox[^>]*\bhref\s*=\s*([\"'])(.*?)\1",
    )
    for pattern in patterns:
        for m in re.finditer(pattern, page_html or "", re.I | re.S):
            raw = m.group(3) if len(m.groups()) >= 3 else m.group(2)
            url = _absolute(raw, base)
            if url.startswith(("http://", "https://")) and url not in seen:
                seen.add(url)
                images.append(url)
    return images


def _album_total(page_html):
    # Prefer media-data value near a photo/image count label.
    m = re.search(r"media-data__list-value[^>]*>\s*([\d,]+)\s*<", page_html or "", re.I)
    if m:
        try:
            return int(m.group(1).replace(",", ""))
        except ValueError:
            pass
    return 0


@site.register(default_mode=True)
def Main():
    site.add_dir("[COLOR hotpink]Latest Videos[/COLOR]", BASE_URL + "video/", "List", _site_icon("img_video", "img_cat"))
    site.add_dir("[COLOR hotpink]Search Videos[/COLOR]", BASE_URL, "SearchVideos", _site_icon("img_search", "img_cat"))
    site.add_dir("[COLOR hotpink]Models[/COLOR]", BASE_URL + "models/", "Models", _site_icon("img_models", "img_cat"))
    _list(BASE_URL + "video/", finish=False)
    utils.eod()


@site.register()
def List(url):
    _list(url)


@site.register()
def SelectPage(url):
    page_html = _fetch(url, BASE_URL)
    if not page_html:
        utils.notify("X-Video Tube", "Unable to load page selection")
        return
    current = _page_number(url)
    pages = dict(_numbered_pages(page_html, url))
    next_url = _next_page(page_html, url)
    if next_url:
        pages.setdefault(_page_number(next_url), next_url)
    pages = sorted(pages.items())
    labels = ["Page {}{}".format(n, " (Current)" if n == current else "") for n, _ in pages]
    selected = xbmcgui.Dialog().select("X-Video Tube - Select Page", labels)
    if 0 <= selected < len(pages) and pages[selected][0] != current:
        xbmc.executebuiltin("Container.Update({})".format(_plugin_url("List", pages[selected][1])))


@site.register()
def Lookup(url):
    """Open a single Eporner-style grouped selector for visible metadata."""
    page_html = _fetch(url, BASE_URL)
    if not page_html:
        utils.notify("X-Video Tube", "Unable to load lookup data")
        return

    labels, destinations = [], []
    for kind, heading in (("models", "Models"), ("categories", "Categories"), ("tags", "Tags")):
        labels.append("[B]" + heading + "[/B]")
        destinations.append(None)
        items = _lookup_links(page_html, url, kind)
        if items:
            for item in items:
                labels.append("    " + item["title"])
                destinations.append(item["url"])
        else:
            labels.append("    None listed")
            destinations.append(None)
    while True:
        selected = xbmcgui.Dialog().select("X-Video Tube - Lookup Info", labels)
        if selected < 0 or selected >= len(destinations):
            return
        if destinations[selected]:
            xbmc.executebuiltin("Container.Update({})".format(_plugin_url("List", destinations[selected])))
            return


@site.register()
def LookupVideos(url):
    page_html = _fetch(url, BASE_URL)
    if not page_html:
        utils.eod()
        return
    items = _lookup_videos(page_html, url)
    for item in items:
        _add_video_item(item, None)
    _log("lookup videos parsed count={} url={}".format(len(items), url))
    if not items:
        utils.notify("X-Video Tube", "No related videos found")
    utils.eod()


@site.register()
def LookupLinks(url, section=None):
    page_html = _fetch(url, BASE_URL)
    if not page_html:
        utils.eod()
        return

    section = (section or "").lower()
    items = _lookup_links(page_html, url, section)
    icon_names = {
        "models": ("img_models", "img_cat"),
        "categories": ("img_cat",),
        "tags": ("img_tags", "img_cat"),
    }.get(section, ("img_cat",))

    for item in items:
        site.add_dir(
            item["title"], item["url"], "List",
            item["thumb"] or _site_icon(*icon_names),
        )

    _log("lookup {} parsed count={} url={}".format(section, len(items), url))
    if not items:
        label = {
            "models": "models",
            "categories": "categories",
            "tags": "tags",
        }.get(section, "items")
        utils.notify("X-Video Tube", "No {} found".format(label))
    utils.eod()


@site.register()
def SearchVideos(url, keyword=None):
    if not keyword:
        site.search_dir(url, "SearchVideos")
        return
    term = keyword.strip()
    if not term:
        return

    # KVS installations commonly use /search/<query>/. Keep fallbacks because
    # individual skins can expose the same search through query parameters.
    candidates = [
        BASE_URL + "search/{}/".format(urllib_parse.quote(term)),
        BASE_URL + "video/?q={}".format(urllib_parse.quote_plus(term)),
        BASE_URL + "?q={}".format(urllib_parse.quote_plus(term)),
    ]
    for candidate in candidates:
        page_html = _fetch(candidate, BASE_URL)
        if _video_candidates(page_html, candidate):
            count = _show_video_page(page_html, candidate)
            _log("search succeeded candidate={} count={}".format(candidate, count))
            utils.eod()
            return
    utils.notify("X-Video Tube", "No video results found")
    utils.eod()


@site.register()
def Models(url):
    page_html = _fetch(url, BASE_URL)
    if not page_html:
        utils.eod()
        return

    seen = set()
    count = 0
    parsed_path = urllib_parse.urlsplit(url).path.rstrip("/")

    # The live site exposes a stable /models/filter/<LETTER>/?by=rating pattern.
    # Generate these links instead of depending on theme-specific A-Z markup.
    if parsed_path == "/models":
        for code in range(ord("A"), ord("Z") + 1):
            letter = chr(code)
            filter_url = BASE_URL + "models/filter/{}/?by=rating".format(letter)
            site.add_dir(
                "[COLOR hotpink]Models {}[/COLOR]".format(letter),
                filter_url,
                "Models",
                _site_icon("img_models", "img_cat"),
            )

    # Parse every anchor normally, then accept only exact /models/<slug>/
    # profile paths. Named backreferences avoid the control-character escape
    # corruption that affected the v1.0.2 numbered-backreference regex.
    anchor_re = re.compile(
        r'''<a\b(?P<attrs>[^>]*\bhref\s*=\s*(?P<q>["'])(?P<href>[^"']+)(?P=q)[^>]*)>(?P<body>[\s\S]*?)</a>''',
        re.I,
    )
    for m in anchor_re.finditer(page_html):
        attrs = m.group("attrs")
        href = m.group("href")
        body = m.group("body")
        model_url = _absolute(href, url)
        if not _trusted(model_url) or model_url in seen:
            continue

        path = urllib_parse.urlsplit(model_url).path.strip("/")
        parts = [part for part in path.split("/") if part]
        if len(parts) != 2 or parts[0].lower() != "models":
            continue

        slug = parts[1]
        if slug.lower() == "filter" or slug.isdigit():
            continue

        name = _attr(attrs, "title")
        if not name:
            am = re.search(
                r'''<img\b[^>]*\balt\s*=\s*(?P<q>["'])(?P<alt>.*?)(?P=q)''',
                body,
                re.I | re.S,
            )
            name = html_lib.unescape(am.group("alt")).strip() if am else ""

        # The visible card text starts with rating/statistics on this theme, so
        # a clean profile slug is a safer fallback than the whole card text.
        if not name or re.match(r'^\s*\d+\s*%?', name):
            name = urllib_parse.unquote(slug).replace("-", " ").replace("_", " ").strip().title()

        site.add_dir(
            name,
            model_url,
            "List",
            _image_from(body, url) or _site_icon("img_models", "img_cat"),
        )
        seen.add(model_url)
        count += 1

    next_url = _next_page(page_html, url)
    if next_url:
        site.add_dir(
            "[COLOR hotpink]Next Page...[/COLOR]",
            next_url,
            "Models",
            _site_icon("img_next", "img_cat"),
        )

    _log("models parsed count={} url={}".format(count, url))
    if not count:
        utils.notify("X-Video Tube", "No model profiles parsed")
    utils.eod()


@site.register()
def Albums(url):
    page_html = _fetch(url, BASE_URL)
    if not page_html:
        utils.eod()
        return
    albums = _album_candidates(page_html, url)
    for album in albums:
        site.add_dir(album["title"], album["url"], "Album", album["thumb"] or _site_icon("img_cat"))
    next_url = _next_page(page_html, url)
    if next_url:
        site.add_dir("[COLOR hotpink]Next Page...[/COLOR]", next_url, "Albums", _site_icon("img_next", "img_cat"))
    if not albums:
        utils.notify("X-Video Tube", "No albums parsed")
    utils.eod()


@site.register()
def Album(url):
    page_html = _fetch(url, BASE_URL)
    if not page_html:
        utils.eod()
        return

    images = _album_images(page_html, url)
    total = _album_total(page_html)

    # The site's album viewer currently exposes an async block endpoint. Load
    # additional chunks only when required; each block is roughly 100 images.
    blocks = 1
    if total > 12:
        blocks = max(1, ((total + 99) // 100) + 1)
    blocks = min(blocks, 100)  # defensive cap for malformed totals

    ajax_base = url + ("&" if "?" in url else "?") + "mode=async&function=get_block&block_id=album_view_album_view"
    for index in range(blocks):
        ajax_url = ajax_base if index == 0 else ajax_base + "&load=more&from={}".format(index)
        block_html = _fetch(ajax_url, url, ajax=True)
        for image in _album_images(block_html, url):
            if image not in images:
                images.append(image)

    if not images:
        utils.notify("X-Video Tube", "No album images parsed")
        utils.eod()
        return

    for index, image in enumerate(images, 1):
        thumb = "{}|{}".format(image, _media_headers(url))
        site.add_dir(
            "Image {:04d}".format(index), image, "ViewImage", thumb,
            Folder=False,
        )
    utils.eod()


@site.register()
def ViewImage(url):
    # Kodi's ShowPicture can display the full-size public album image.
    xbmc.executebuiltin('ShowPicture("{}")'.format(url.replace('"', '%22')))


def _play_kvs(player, page_html, page_url):
    license_match = re.search(r'''license_code\s*:\s*['"](\$\d+)''', page_html, re.I | re.S)

    # Parse KVS URL assignments independently from their *_text quality labels.
    # This tolerates commas, semicolons, and whitespace changes between fields.
    url_items = re.findall(
        r'''\b(video(?:_|_alt_)url\d?)\s*:\s*['"]([^'"]+)''',
        page_html, re.I | re.S,
    )
    if not url_items:
        return False

    sources = {}
    for key, video_url in url_items:
        q = re.search(
            re.escape(key) + r'''_text\s*:\s*['"]([^'"]+)''',
            page_html, re.I | re.S,
        )
        quality = q.group(1) if q else ""
        quality = _clean(quality) or str(_source_rank(video_url) or "unknown")
        sources[quality] = html_lib.unescape(video_url).replace(r"\/", "/")
    _log("KVS qualities={}".format(",".join(sources.keys())))

    try:
        selected = utils.prefquality(
            sources,
            sort_by=lambda x: 2160 if str(x).lower() == "4k" else int(re.search(r'''(\d+)''', str(x)).group(1)),
            reverse=True,
        )
    except Exception:
        selected = next(iter(sources.values())) if sources else None
    if not selected:
        return False

    if selected.startswith("function/0/"):
        if not license_match:
            _log("KVS function URL found but license_code missing")
            return False
        from resources.lib.decrypters.kvsplayer import kvs_decode
        selected = kvs_decode(selected, license_match.group(1))
        _log("KVS function URL decoded with fresh rnd token")

    selected = _decode_js(selected)
    selected = _absolute(selected, page_url)
    if not selected.startswith(("http://", "https://")):
        return False

    direct = "{}|{}".format(selected, _media_headers(page_url))
    player.progress.update(90, "[CR]Playing KVS stream[CR]")
    player.play_from_direct_link(direct)
    return True


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    player.progress.update(20, "[CR]Loading X-Video Tube page[CR]")
    page_html = _fetch_fresh(url, BASE_URL)
    if not page_html:
        utils.notify("X-Video Tube", "Unable to load video page")
        try:
            player.progress.close()
        except Exception:
            pass
        return

    player.progress.update(55, "[CR]Resolving KVS player[CR]")
    try:
        if _play_kvs(player, page_html, url):
            return
    except Exception as exc:
        _log("KVS playback resolver failed {}".format(type(exc).__name__))

    sources = _extract_sources(page_html, url)
    _log("fallback playback sources={}".format(
        ",".join(str(rank or "?") for rank, _, _ in sources) if sources else "<none>"
    ))
    if not sources:
        utils.notify("X-Video Tube", "No public stream source found - check kodi.log")
        try:
            player.progress.close()
        except Exception:
            pass
        return

    stream = sources[0][1]
    stream = "{}|{}".format(stream, _media_headers(url))
    player.progress.update(90, "[CR]Playing video[CR]")
    player.play_from_direct_link(stream)

