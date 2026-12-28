# -*- coding: utf-8 -*-
"""OnlyHaven creator catalogue for CuMination custom sites."""

import html
import json
import random
import re
from html.parser import HTMLParser
from urllib import parse

from kodi_six import xbmc, xbmcgui
from resources.lib import utils
from resources.lib.customsite import CustomSite


BASE = "https://cum.st/"
MEDIA_BASE = "https://cdn.cum.st/"
CREATORS = BASE + "creators"
NAME = "OnlyHaven"
site = CustomSite("EvelK", "onlyhaven_evelk")

CREATOR_PATH = re.compile(r"^/creators/(onlyfans|fansly|patreon)/([^/]+)/?$", re.I)
POST_PATH = re.compile(r"^/creators/(onlyfans|fansly|patreon)/([^/]+)/post/([^/]+)/?$", re.I)
TIME = re.compile(r"(?<!\d)(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?!\d)")
MEDIA_EXT = re.compile(r"\.(?:mp4|m4v|mov|webm|m3u8)(?:$|[?#])", re.I)
PAGE_SIZE = 50
PLATFORMS = {"onlyfans": "Onlyfans", "fansly": "Fansly", "patreon": "Patreon"}


def _icon(*names):
    for name in names:
        value = getattr(site, name, "")
        if value:
            return value
    return ""


def _absolute(value, parent=BASE):
    return parse.urljoin(parent, html.unescape(value or "").replace(r"\/", "/"))


def _allowed(value, media=False):
    parts = parse.urlsplit(value or "")
    hosts = ("cum.st", "www.cum.st", parse.urlsplit(MEDIA_BASE).hostname) if media else ("cum.st", "www.cum.st")
    return parts.scheme == "https" and parts.hostname in hosts


def _get(url, referer=CREATORS):
    if not _allowed(url):
        return ""
    try:
        result = utils.getHtml(url, referer, headers={
            "User-Agent": utils.USER_AGENT,
            "Referer": referer,
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
        })
        if isinstance(result, bytes):
            return result.decode("utf-8", "replace")
        return result or ""
    except Exception as exc:
        utils.kodilog("OnlyHaven GET failed ({}): {}".format(url, type(exc).__name__))
        return ""


def _clean(value):
    # Captions can contain mojibake and glyphs that Kodi fonts cannot render.
    value = html.unescape(str(value or ""))
    value = re.sub(r"[^\x20-\x7e]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def _creator_label(name, service, video_count=None):
    label = "{} - {}".format(_clean(name), PLATFORMS.get(service.lower(), service))
    try:
        count = int(video_count)
    except (TypeError, ValueError):
        return label
    if count >= 0:
        label += " ({} videos)".format("{:,}".format(count))
    return label


def _username(row, service, creator_id):
    """Use the account handle, never the creator's localized display name."""
    for key in ("name", "username", "userName", "handle"):
        value = row.get(key)
        if isinstance(value, str) and value.strip().lstrip("@").strip():
            cleaned = _clean(value.strip().lstrip("@"))
            if cleaned:
                return cleaned
    # Fetch a profile only when the directory row omits its handle.
    endpoint = _profile_endpoint(service, creator_id)
    profile = _api(endpoint) or {}
    if isinstance(profile.get("creator"), dict):
        profile = profile["creator"]
    for key in ("name", "username", "userName", "handle"):
        value = profile.get(key)
        if isinstance(value, str) and value.strip().lstrip("@").strip():
            cleaned = _clean(value.strip().lstrip("@"))
            if cleaned:
                return cleaned
    return creator_id


def _video_label(name, duration):
    return "{} - {}".format(duration, name) if duration else name


def _api(url, referer=CREATORS):
    raw = _get(url, referer)
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        utils.kodilog("OnlyHaven API returned no JSON: {} ({} bytes)".format(url, len(raw)))
        return None
    if not isinstance(data, dict):
        utils.kodilog("OnlyHaven API returned unexpected data: {}".format(url))
        return None
    return data


def _profile_endpoint(service, creator_id):
    return BASE + "api/v1/{}/user/{}/profile".format(
        parse.quote(service, safe=""), parse.quote(creator_id, safe=""))


def _add_creator(name, url, image):
    target = _creator_url(url)
    command = "RunPlugin({})".format(_plugin_url("Tags", target))
    site.add_dir(name, target, "Creator", image,
                 contextm=[("[COLOR white]Tags[/COLOR]", command)])


def _plugin_url(mode, url):
    return "{}?{}".format(utils.addon_sys, parse.urlencode({
        "mode": site.get_full_mode(mode), "url": url}))


def _community_tags(profile):
    """Read the complete profile tag array, including entries hidden by More."""
    if not isinstance(profile, dict):
        return None
    if isinstance(profile.get("data"), dict):
        profile = profile["data"]
    if "communityTags" not in profile and isinstance(profile.get("creator"), dict):
        profile = profile["creator"]
    tags = profile.get("communityTags")
    if not isinstance(tags, list):
        return None
    result, seen = [], set()
    for tag in tags:
        if not isinstance(tag, dict):
            continue
        slug = str(tag.get("slug") or "").strip()
        label = _clean(tag.get("label")) or _clean(slug.replace("-", " "))
        key = slug.casefold()
        if not slug or not label or key in seen:
            continue
        seen.add(key)
        score = tag.get("score")
        if isinstance(score, int) and not isinstance(score, bool):
            label += " ({:+d})".format(score)
        result.append((label, CREATORS + "?" + parse.urlencode({"ctag": slug})))
    return result


def _page_offset(url):
    value = (parse.parse_qs(parse.urlsplit(url).query).get("o") or ["0"])[0]
    return max(0, int(value)) if value.isdigit() else 0


def _with_offset(url, offset):
    parts = parse.urlsplit(url)
    values = parse.parse_qsl(parts.query, keep_blank_values=True)
    values = [(key, value) for key, value in values if key != "o"]
    values.append(("o", str(offset)))
    return parse.urlunsplit((parts.scheme, parts.netloc, parts.path,
                             parse.urlencode(values), ""))


def _tag_creator_page(tag, url):
    """Reuse the filtered web page's embedded API response and query if present."""
    page = _get(url, CREATORS)
    for match in re.finditer(r"<script\b([^>]*)>(.*?)</script\s*>", page or "", re.I | re.S):
        attrs, body = match.groups()
        if "data-sveltekit-fetched" not in attrs:
            continue
        source = re.search(r'\bdata-url=["\']([^"\']+)["\']', attrs, re.I)
        if not source:
            continue
        endpoint = _absolute(source.group(1), url)
        parts = parse.urlsplit(endpoint)
        if not _allowed(endpoint) or parts.path != "/api/v1/creators":
            continue
        parameters = dict(parse.parse_qsl(parts.query))
        if not any(tag in value.split(",") for value in parameters.values()):
            continue
        try:
            payload = json.loads(body)
            data = json.loads(payload["body"])
        except (ValueError, TypeError, KeyError):
            continue
        if isinstance(data, dict) and isinstance(data.get("creators"), list):
            return data, parameters, page
    return None, None, page


def _api_creators(url):
    parts = parse.urlsplit(url)
    query = parse.parse_qs(parts.query)
    offset = _page_offset(url)
    recent = parts.path.rstrip("/").endswith("/recent")
    random_page = parts.path.rstrip("/").endswith("/random")
    if random_page and not offset:
        probe = _api(BASE + "api/v1/creators?n=1", url)
        total = probe.get("total", 0) if probe else 0
        if isinstance(total, int) and total > PAGE_SIZE:
            offset = random.randrange(0, (total - 1) // PAGE_SIZE + 1) * PAGE_SIZE
    parameters = {"n": PAGE_SIZE, "o": offset}
    if query.get("q"):
        parameters["q"] = query["q"][0]
    tag = (query.get("ctag") or [""])[0]
    data = None
    if tag:
        parameters["ctag"] = tag
        # On first entry, discover the exact filter query from the site's own
        # fetched JSON when available. Later pages reuse that query.
        saved = (query.get("_tagquery") or [""])[0]
        if saved:
            original = dict(parse.parse_qsl(saved))
            if any(tag in value.split(",") for value in original.values()):
                parameters = original
        else:
            embedded, original, page = _tag_creator_page(tag, url)
            if original is not None:
                parameters = original
                if "o" not in query and str(original.get("o", "0")).isdigit():
                    offset = int(original.get("o", "0"))
                if str(original.get("o", "0")) == str(offset):
                    data = embedded
            elif _creators(page, url):
                return _show_creators(page, url)
        parameters["o"] = offset
        parameters.setdefault("n", PAGE_SIZE)
    if recent:
        parameters["sort"] = "updated"
    endpoint = BASE + "api/v1/creators?" + parse.urlencode(parameters)
    if data is None:
        data = _api(endpoint, url)
    if data is None:
        return None
    rows = data.get("creators", [])
    if not isinstance(rows, list):
        return None
    count = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        service = str(row.get("service") or "").lower()
        creator_id = str(row.get("id") or "")
        if service not in ("onlyfans", "fansly", "patreon") or not creator_id:
            continue
        target = BASE + "creators/{}/{}".format(parse.quote(service, safe=""),
                                                parse.quote(creator_id, safe=""))
        label = _creator_label(
            _username(row, service, creator_id),
            service, row.get("videoCount", row.get("video_count")))
        image = "https://img.cum.st/creator/{}/{}/avatar.webp".format(
            parse.quote(service, safe=""), parse.quote(creator_id, safe=""))
        _add_creator(label, target, image)
        count += 1
    total = data.get("total")
    page_size = int(parameters["n"]) if str(parameters["n"]).isdigit() else PAGE_SIZE
    if (not random_page and rows and
            (offset + len(rows) < total if isinstance(total, int) else len(rows) == page_size)):
        next_url = _with_offset(url, offset + len(rows))
        if tag:
            parts = parse.urlsplit(next_url)
            values = [(key, value) for key, value in parse.parse_qsl(parts.query)
                      if key != "_tagquery"]
            values.append(("_tagquery", parse.urlencode(parameters)))
            next_url = parse.urlunsplit((parts.scheme, parts.netloc, parts.path,
                                       parse.urlencode(values), ""))
        site.add_dir("Next Page...", next_url,
                     "Creators", _icon("img_next", "img_cat"))
    utils.kodilog("OnlyHaven creators: {} rows, {} shown, offset {}, total {}".format(
        len(rows), count, offset, total))
    return count


def _seconds(value):
    if isinstance(value, (int, float)) and value > 0:
        value = int(value)
        hours, remainder = divmod(value, 3600)
        minutes, seconds = divmod(remainder, 60)
        return "{}:{:02d}:{:02d}".format(hours, minutes, seconds) if hours else "{}:{:02d}".format(minutes, seconds)
    return _duration(str(value)) if value else ""


def _video_duration(data):
    """Find video runtime in post, attachment or variant metadata."""
    keys = ("duration", "durationSeconds", "duration_seconds", "videoDuration",
            "videoDurationSeconds", "runtime", "runtimeSeconds", "lengthSeconds",
            "durationMs", "duration_ms", "videoDurationMs", "lengthMs")
    containers = ("data", "post", "video", "media", "metadata", "meta", "info",
                  "attachments", "variants", "files", "sources")

    def visit(value, depth):
        if depth > 5:
            return ""
        if isinstance(value, list):
            for entry in value:
                result = visit(entry, depth + 1)
                if result:
                    return result
        elif isinstance(value, dict):
            for key in keys:
                item = value.get(key)
                if item is None or isinstance(item, bool):
                    continue
                if isinstance(item, str):
                    item = item.strip()
                    if re.match(r"^\d+(?:\.\d+)?$", item):
                        item = float(item)
                if isinstance(item, (int, float)) and (key.endswith("Ms") or
                        key.endswith("_ms")):
                    item /= 1000.0
                result = _seconds(item)
                if result:
                    return result
            for key in containers:
                result = visit(value.get(key), depth + 1)
                if result:
                    return result
        return ""

    return visit(data, 0)


def _video_attachment(attachment):
    if not isinstance(attachment, dict) or attachment.get("locked"):
        return False
    mime = str(attachment.get("mimeType") or attachment.get("mime_type") or "")
    kind = str(attachment.get("kind") or attachment.get("type") or "")
    variants = attachment.get("variants") or []
    return (mime.startswith("video/") or kind.lower() == "video" or
            any(isinstance(v, dict) and MEDIA_EXT.search(str(v.get("name") or ""))
                for v in variants))


def _api_posts(url):
    parts = parse.urlsplit(url)
    match = CREATOR_PATH.match(parts.path)
    if not match:
        return None
    service, creator_id = match.groups()
    offset = _page_offset(url)
    endpoint = BASE + "api/v1/{}/user/{}/posts?".format(
        parse.quote(service, safe=""), parse.quote(creator_id, safe=""))
    count = 0
    start = offset
    next_video = None
    total = None
    scanned = 0
    while True:
        data = _api(endpoint + parse.urlencode({"n": PAGE_SIZE, "o": offset}), url)
        if data is None:
            return None if scanned == 0 else count
        rows = data.get("posts", [])
        if not isinstance(rows, list):
            return None if scanned == 0 else count
        total = data.get("total")
        if not rows:
            break
        scanned += len(rows)
        for index, row in enumerate(rows):
            if not isinstance(row, dict) or not row.get("id"):
                continue
            attachments = row.get("attachments") or []
            video = next((a for a in attachments if _video_attachment(a)), None)
            if not video and not (row.get("videoCount") or row.get("hasVideo")):
                continue
            if count == PAGE_SIZE:
                next_video = offset + index
                break
            post_id = str(row["id"])
            target = BASE + "creators/{}/{}/post/{}".format(
                parse.quote(service, safe=""), parse.quote(creator_id, safe=""),
                parse.quote(post_id, safe=""))
            label = _clean(re.sub(r"<[^>]+>", " ", str(
                row.get("title") or row.get("captionHtml") or row.get("caption") or "")))
            label = (label[:100] + "...") if len(label) > 103 else label
            label = label or "Video " + post_id
            duration = _video_duration(row)
            if not duration:
                # The list endpoint can omit metadata present on the post.
                detail = BASE + "api/v1/{}/user/{}/post/{}".format(
                    parse.quote(service, safe=""), parse.quote(creator_id, safe=""),
                    parse.quote(post_id, safe=""))
                duration = _video_duration(_api(detail, target))
            if not duration:
                duration = _duration(str(row.get("title") or ""))
            digest = str((video or {}).get("storageKey") or
                         (video or {}).get("sha256") or "")
            thumb = ("https://img.cum.st/thumbnail/{}/preview.webp".format(digest)
                     if re.match(r"^[0-9a-f]{12,64}$", digest, re.I)
                     else _icon("img_video", "img_cat"))
            display = _video_label(label, duration)
            site.add_download_link(display, target, "Playvid", thumb, display)
            count += 1
        if next_video is not None:
            break
        offset += len(rows)
        if (len(rows) < PAGE_SIZE or
                (isinstance(total, int) and offset >= total)):
            break
    if next_video is not None:
        site.add_dir("Next Page...", _with_offset(url, next_video),
                     "Creator", _icon("img_next", "img_cat"))
    utils.kodilog("OnlyHaven posts: {} raw rows scanned, {} videos, offset {}, total {}".format(
        scanned, count, start, total))
    return count


class _Anchors(HTMLParser):
    """Read anchors and their card text/images without depending on CSS order."""

    def __init__(self):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.items = []
        self.stack = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a":
            self.stack.append({"attrs": attrs, "text": [], "image": "", "alt": ""})
        elif self.stack and tag in ("img", "source"):
            item = self.stack[-1]
            item["image"] = (attrs.get("data-src") or attrs.get("src") or
                             attrs.get("data-original") or item["image"])
            item["alt"] = attrs.get("alt") or item["alt"]

    def handle_data(self, data):
        for item in self.stack:
            item["text"].append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.stack:
            self.items.append(self.stack.pop())


def _anchors(page):
    parser = _Anchors()
    try:
        parser.feed(page or "")
    except Exception:
        pass
    return parser.items


def _creator_url(url):
    """Select the site's separate layout and video-only filter on every page."""
    if not CREATOR_PATH.match(parse.urlsplit(url).path):
        return url
    parts = parse.urlsplit(url)
    query = parse.parse_qsl(parts.query, keep_blank_values=True)
    query = [(key, value) for key, value in query if key not in ("display", "pptype")]
    query.extend((("display", "separate"), ("pptype", "videos")))
    return parse.urlunsplit((parts.scheme, parts.netloc, parts.path,
                             parse.urlencode(query), ""))


def _creators(page, url):
    result, seen = [], set()
    for anchor in _anchors(page):
        target = _absolute(anchor["attrs"].get("href"), url)
        match = CREATOR_PATH.match(parse.urlsplit(target).path)
        if not _allowed(target) or not match or target in seen:
            continue
        seen.add(target)
        card_text = _clean(" ".join(anchor["text"]))
        handle = re.search(r"(?:^|\s)@([A-Za-z0-9_.-]+)", card_text)
        label = _creator_label(handle.group(1) if handle else
                               parse.unquote(match.group(2)), match.group(1))
        image = _absolute(anchor["image"], url) if anchor["image"] else ""
        result.append((label, _creator_url(target), image))
    return result


def _duration(value):
    m = TIME.search(value or "")
    if m:
        return (m.group(1) + ":" if m.group(1) else "") + m.group(2) + ":" + m.group(3)
    return ""


def _posts(page, url):
    result, seen = [], set()
    for anchor in _anchors(page):
        target = _absolute(anchor["attrs"].get("href"), url)
        if not _allowed(target) or not POST_PATH.match(parse.urlsplit(target).path) or target in seen:
            continue
        # OnlyHaven uses cv-cell for post attachment cards. Other post links
        # include menus and navigation and must not become duplicate videos.
        klass = anchor["attrs"].get("class", "")
        if "cv-cell" not in klass.split():
            continue
        seen.add(target)
        raw = _clean(" ".join(anchor["text"]))
        length = _duration(raw) or _duration(anchor["attrs"].get("data-duration", ""))
        label = _clean(anchor["attrs"].get("title", "")) or _clean(TIME.sub("", raw))
        label = label or "Video " + POST_PATH.match(parse.urlsplit(target).path).group(3)
        image = _absolute(anchor["image"], url) if anchor["image"] else ""
        display = _video_label(label, length)
        result.append({"url": target, "name": display, "image": image,
                       "description": display})
    return result


def _next(page, url, count):
    """Prefer real pagination links; use the visible count for button pagination."""
    current = parse.urlsplit(url)
    for anchor in _anchors(page):
        attrs = anchor["attrs"]
        label = _clean(" ".join(anchor["text"]))
        if (attrs.get("rel") == "next" or label.lower() in ("next", "next page", "›", "»")):
            candidate = _absolute(attrs.get("href"), url)
            if (_allowed(candidate) and candidate != url and
                    parse.urlsplit(candidate).path == current.path):
                if parse.parse_qs(current.query).get("ctag"):
                    parts = parse.urlsplit(candidate)
                    params = dict(parse.parse_qsl(parts.query))
                    params["ctag"] = parse.parse_qs(current.query)["ctag"][0]
                    candidate = parse.urlunsplit((parts.scheme, parts.netloc, parts.path,
                                                 parse.urlencode(params), ""))
                    if candidate == url:
                        continue
                return candidate
    shown = re.search(r"Showing\s+[\d,]+\s*[-–]\s*([\d,]+)\s+of\s+([\d,]+)",
                      _clean(re.sub(r"<[^>]+>", " ", page)), re.I)
    if shown and int(shown.group(1).replace(",", "")) < int(shown.group(2).replace(",", "")):
        query = parse.parse_qs(current.query, keep_blank_values=True)
        page_no = int((query.get("page") or ["1"])[0]) if (query.get("page") or ["1"])[0].isdigit() else 1
        query["page"] = [str(page_no + 1)]
        return parse.urlunsplit((current.scheme, current.netloc, current.path,
                                 parse.urlencode(query, doseq=True), ""))
    return ""


def _show_creators(page, url):
    items = _creators(page, url)
    for name, target, image in items:
        _add_creator(name, target, image or _icon("img_models", "img_cat"))
    following = _next(page, url, len(items))
    if following:
        site.add_dir("Next Page...", following, "Creators", _icon("img_next", "img_cat"))
    return len(items)


def _show_posts(page, url):
    items = _posts(page, url)
    for item in items:
        site.add_download_link(item["name"], item["url"], "Playvid",
                               item["image"] or _icon("img_video", "img_cat"),
                               item["description"])
    following = _next(page, url, len(items))
    if following:
        site.add_dir("Next Page...", following, "Creator", _icon("img_next", "img_cat"))
    return len(items)


def _media(post):
    """Resolve actual video attachments from OnlyHaven's post JSON."""
    if isinstance(post, dict):
        if isinstance(post.get("data"), dict):
            post = post["data"]
        if isinstance(post.get("post"), dict):
            wrapper = post
            post = dict(wrapper["post"])
            if not post.get("attachments"):
                post["attachments"] = wrapper.get("attachments", [])
    attachments = post.get("attachments", []) if isinstance(post, dict) else []
    result = []
    for attachment in sorted((a for a in attachments if isinstance(a, dict)),
                             key=lambda a: int(a.get("position") or 0)):
        if attachment.get("locked"):
            continue
        variants = attachment.get("variants") or []
        if not isinstance(variants, list):
            continue
        video = _video_attachment(attachment)
        variants = [v for v in variants if isinstance(v, dict) and v.get("name")]
        if not video:
            continue
        variant = next((v for v in variants if str(v["name"]).lower().startswith("original.")),
                       variants[0] if variants else None)
        digest = str(attachment.get("storageKey") or attachment.get("sha256") or "")
        if not re.match(r"^[0-9a-f]{12,64}$", digest, re.I):
            continue
        path = parse.quote(str(variant["name"] if variant else "original.mp4"), safe="")
        media_url = MEDIA_BASE + "media/{}/{}".format(digest, path)
        if _allowed(media_url, media=True):
            result.append((media_url, str(attachment.get("position") or "0")))
    return result


@site.register(default_mode=True)
def Main():
    site.add_dir("Creators", CREATORS, "Creators", _icon("img_models", "img_cat"))
    site.add_dir("Search", CREATORS, "Search", _icon("img_search", "img_cat"))
    site.add_dir("Recent", CREATORS + "/recent", "Creators", _icon("img_cat"))
    site.add_dir("Random", CREATORS + "/random", "Creators", _icon("img_cat"))
    count = _api_creators(CREATORS)
    if count is None:
        count = _show_creators(_get(CREATORS), CREATORS)
    if not count:
        utils.notify(NAME, "Unable to list creators")
    utils.eod()


@site.register()
def Creators(url):
    if not _allowed(url):
        utils.eod()
        return
    count = _api_creators(url)
    if count is not None:
        if not count:
            utils.notify(NAME, "No creators found")
        utils.eod()
        return
    page = _get(url)
    if not page:
        utils.notify(NAME, "Unable to load creators")
    elif not _show_creators(page, url):
        # A random route can return a creator profile instead of a directory.
        canonical = re.search(r'<link[^>]+rel=["\']canonical["\'][^>]+href=["\']([^"\']+)', page, re.I)
        destination = _absolute(canonical.group(1), url) if canonical else ""
        if not destination:
            post = next((item for item in _posts(page, url)), None)
            if post:
                parts = parse.urlsplit(post["url"])
                destination = parse.urlunsplit((parts.scheme, parts.netloc,
                    parts.path.rsplit("/post/", 1)[0], "", ""))
        if CREATOR_PATH.match(parse.urlsplit(destination).path):
            _show_posts(_get(_creator_url(destination), url), _creator_url(destination))
        else:
            utils.notify(NAME, "No creators found")
    utils.eod()


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(CREATORS, "Search")
        return
    term = keyword.strip()
    if term:
        Creators(CREATORS + "?" + parse.urlencode({"q": term}))


@site.register()
def Tags(url):
    match = CREATOR_PATH.match(parse.urlsplit(url).path)
    if not _allowed(url) or not match:
        utils.notify(NAME, "Invalid creator link")
        return
    service, creator_id = match.groups()
    profile = _api(_profile_endpoint(service, creator_id), url)
    tags = _community_tags(profile)
    if tags is None:
        utils.notify(NAME, "Unable to load creator tags")
        return
    if not tags:
        utils.notify(NAME, "No tags listed for this creator")
        return
    selected = xbmcgui.Dialog().select("{} - Tags ({})".format(NAME, len(tags)),
                                     [label for label, _ in tags])
    if 0 <= selected < len(tags):
        xbmc.executebuiltin("Container.Update({})".format(
            _plugin_url("Creators", tags[selected][1])))


@site.register()
def Creator(url):
    url = _creator_url(url)
    if not _allowed(url) or not CREATOR_PATH.match(parse.urlsplit(url).path):
        utils.eod()
        return
    count = _api_posts(url)
    if count is not None:
        if not count:
            utils.notify(NAME, "No videos on this page")
        utils.eod()
        return
    page = _get(url)
    if not page:
        utils.notify(NAME, "Unable to load creator videos")
    elif not _show_posts(page, url):
        utils.notify(NAME, "No videos found")
    utils.eod()


@site.register()
def Playvid(url, name, download=None):
    match = POST_PATH.match(parse.urlsplit(url).path)
    if not _allowed(url) or not match:
        utils.notify(NAME, "Invalid video link")
        return
    service, creator_id, post_id = match.groups()
    api = BASE + "api/v1/{}/user/{}/post/{}".format(
        parse.quote(service, safe=""), parse.quote(creator_id, safe=""), parse.quote(post_id, safe=""))
    raw = _get(api, url)
    try:
        media = _media(json.loads(raw))
    except (ValueError, TypeError):
        media = []
    if not media:
        utils.notify(NAME, "No playable video in this post")
        return
    selected_position = (parse.parse_qs(parse.urlsplit(url).query).get("i") or [""])[0]
    selected = next((entry[0] for entry in media if selected_position and
                     entry[1] == selected_position), "")
    if selected:
        media_url = selected
    elif len(media) > 1:
        selection = xbmcgui.Dialog().select("Choose video", ["Video {}".format(i + 1)
                                                         for i in range(len(media))])
        if selection < 0:
            return
        media_url = media[selection][0]
    else:
        media_url = media[0][0]
    player = utils.VideoPlayer(name, download)
    player.play_from_direct_link("{}|{}".format(media_url, parse.urlencode({
        "User-Agent": utils.USER_AGENT, "Referer": url})))
