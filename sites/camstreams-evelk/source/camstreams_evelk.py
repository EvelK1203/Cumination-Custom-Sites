# -*- coding: utf-8 -*-
"""CamStreams public catalogue for CuMination / Kodi 19 and newer."""

import binascii
import html
import os
import re
import sqlite3
import struct
import sys
import tempfile
import time
from html.parser import HTMLParser
from urllib import parse

from kodi_six import xbmc, xbmcgui
from resources.lib import basics, utils
from resources.lib.customsite import CustomSite


BASE = "https://camstreams.tv/"
NAME = "CamStreams"
AUTHOR = "EvelK"
VERSION = "1.0.1"
LOGO_URL = BASE + "static/images/logo.png"
LOGO_FILE = "EvelK_camstreams_evelk_logo_1_0_0.png"
_VOID = set("area base br col embed hr img input link meta param source track wbr".split())
_VIDEO_PATH = re.compile(r"/(?:videos?|watch)/\d+/[^/?]+/?$", re.I)
_MEDIA_PATH = re.compile(r"\.(?:mp4|m4v|webm|m3u8|mpd)(?:$|[/?])|/get_file/", re.I)


def _absolute(value, base=BASE):
    return parse.urljoin(base, html.unescape(value or "").replace(r"\/", "/").strip())


def _onsite(url):
    parts = parse.urlsplit(url or "")
    return parts.scheme in ("http", "https") and parts.hostname in (
        "camstreams.tv", "www.camstreams.tv")


def _clean(value):
    value = html.unescape(value or "")
    # Strip site-supplied Kodi formatting so titles remain plain catalogue text.
    value = re.sub(r"\[/?(?:COLOR|B|I|CR)[^\]]*\]", "", value, flags=re.I)
    return re.sub(r"\s+", " ", value).strip()


def _headers(referer=BASE):
    return {"User-Agent": utils.USER_AGENT, "Referer": referer,
            "Accept-Language": "en-US,en;q=0.9"}


def _get(url, referer=BASE, fresh=False, data=None):
    if not _onsite(url):
        return ""
    try:
        getter = utils._getHtml if fresh or data is not None else utils.getHtml
        page = getter(url, referer, headers=_headers(referer), data=data) or ""
        if isinstance(page, bytes):
            page = page.decode("utf-8", "replace")
        if re.search(r"<h1[^>]*>\s*Site Unavailable\s*</h1>", page, re.I):
            return ""
        return page
    except Exception as exc:
        utils.kodilog("CamStreams: page request failed ({})".format(type(exc).__name__))
        return ""


def _png(data):
    """Validate the actual PNG bytes, never cache an HTML error as artwork."""
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    offset, image, ending = 8, False, False
    while offset + 12 <= len(data):
        size = struct.unpack(">I", data[offset:offset + 4])[0]
        end = offset + size + 12
        if end > len(data):
            return False
        kind = data[offset + 4:offset + 8]
        payload = data[offset + 8:offset + 8 + size]
        checksum = struct.unpack(">I", data[offset + 8 + size:end])[0]
        if binascii.crc32(kind + payload) & 0xffffffff != checksum:
            return False
        if offset == 8:
            if kind != b"IHDR" or size != 13:
                return False
            width, height = struct.unpack(">II", payload[:8])
            if not (0 < width <= 8192 and 0 < height <= 8192):
                return False
        image = image or kind == b"IDAT"
        if kind == b"IEND":
            ending = size == 0
            break
        offset = end
    return image and ending


def _logo_path():
    directory = getattr(basics, "customSitesDir", os.path.dirname(__file__))
    translate = getattr(basics, "TRANSLATEPATH", lambda value: value)
    return os.path.join(translate(directory), LOGO_FILE)


def _local_logo():
    path = _logo_path()
    try:
        with open(path, "rb") as handle:
            if _png(handle.read(4 * 1024 * 1024 + 1)):
                return path
    except OSError:
        pass
    return ""


def _save_logo_reference(path):
    """Refresh only this site's artwork, including its main-menu shortcuts."""
    database = getattr(basics, "favoritesdb", "")
    if not database or not os.path.isfile(database):
        return
    connection = None
    try:
        connection = sqlite3.connect(database, timeout=1)
        connection.execute("UPDATE custom_sites SET image = ? WHERE author = ? AND name = ?",
                           (LOGO_FILE, AUTHOR, "camstreams_evelk"))
        connection.execute("UPDATE custom_listitems SET image = ? WHERE mode = ? "
                           "AND (image IS NULL OR image <> ?)",
                           (path, site.get_full_mode("Main"), path))
        connection.commit()
    except (OSError, sqlite3.Error) as exc:
        utils.kodilog("CamStreams: artwork reference deferred ({})".format(type(exc).__name__))
    finally:
        if connection is not None:
            connection.close()


def _cache_logo():
    existing = _local_logo()
    if existing:
        _save_logo_reference(existing)
        return existing
    temporary = None
    try:
        # Use CuMination's installed urllib transport, cookies, and TLS fixes.
        # Keep PNG bytes and their extension intact on Windows and Fire TV.
        request = utils.Request(LOGO_URL, headers=_headers())
        response = utils.urlopen(request, timeout=8)
        try:
            data = response.read(4 * 1024 * 1024 + 1)
        finally:
            response.close()
        if len(data) > 4 * 1024 * 1024 or not _png(data):
            utils.kodilog("CamStreams: original logo response was not a valid PNG")
            return ""
        path = _logo_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=os.path.dirname(path), prefix=".camstreams-art-",
                                         suffix=".tmp", delete=False) as output:
            temporary = output.name
            output.write(data)
        os.replace(temporary, path)
        _save_logo_reference(path)
        return path
    except Exception as exc:
        utils.kodilog("CamStreams: original logo download deferred ({})".format(type(exc).__name__))
        return ""
    finally:
        if temporary and os.path.isfile(temporary):
            try:
                os.remove(temporary)
            except OSError:
                pass


class _CamStreamsSite(CustomSite):
    @property
    def image(self):
        # Native Kodi can use the original URL until the first site opening
        # caches its bytes. No network request runs when importing this module.
        return _local_logo() or LOGO_URL


site = _CamStreamsSite(AUTHOR, "camstreams_evelk")


class _Node:
    def __init__(self, tag="", attrs=None, parent=None):
        self.tag, self.attrs, self.parent = tag, dict(attrs or []), parent
        self.content = []

    def nodes(self):
        for child in self.content:
            if isinstance(child, _Node):
                yield child
                for descendant in child.nodes():
                    yield descendant

    def text(self):
        return _clean(" ".join(child.text() if isinstance(child, _Node) else child
                               for child in self.content))

    def classes(self):
        return set(self.attrs.get("class", "").lower().split())


class _Document(HTMLParser):
    def __init__(self):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.root = _Node("document")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        # A new anchor implicitly closes an unclosed anchor in malformed HTML.
        if tag == "a":
            for index in range(len(self.stack) - 1, 0, -1):
                if self.stack[index].tag == "a":
                    self.stack = self.stack[:index]
                    break
        node = _Node(tag, attrs, self.stack[-1])
        self.stack[-1].content.append(node)
        if tag not in _VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                self.stack = self.stack[:index]
                break

    def handle_data(self, value):
        self.stack[-1].content.append(value)


def _document(page):
    parser = _Document()
    parser.feed(page or "")
    return parser.root


def _icon(*names):
    for name in names:
        value = getattr(site, name, "")
        if value:
            return value
    return site.image


def _image(node, page_url):
    images = [node] if node.tag == "img" else [item for item in node.nodes() if item.tag == "img"]
    for item in images:
        for attribute in ("data-original", "data-src", "data-lazy-src", "data-srcset", "srcset", "src"):
            raw = item.attrs.get(attribute, "")
            if attribute.endswith("srcset"):
                raw = raw.split(",")[0].strip().split(" ")[0]
            target = _absolute(raw, page_url)
            if raw and parse.urlsplit(target).scheme in ("http", "https"):
                return target
    return ""


def _title(node, page_url):
    title_nodes = [item for item in node.nodes() if item.classes() & {"title", "name", "model-name"}]
    value = node.attrs.get("title") or (title_nodes[0].text() if title_nodes else "")
    if not value:
        images = [item for item in node.nodes() if item.tag == "img"]
        value = images[0].attrs.get("alt") if images else ""
    if not value:
        value = node.text()
    if not value:
        value = parse.unquote(parse.urlsplit(page_url).path.strip("/").split("/")[-1]).replace("-", " ")
    return _clean(value)


def _field(node, classes):
    for item in node.nodes():
        if item.classes() & classes:
            return item.text()
    return ""


def _video_items(root, page_url):
    seen = set()
    for anchor in root.nodes():
        if anchor.tag != "a":
            continue
        target = _absolute(anchor.attrs.get("href"), page_url)
        path = parse.urlsplit(target).path
        if not _onsite(target) or not _VIDEO_PATH.fullmatch(path):
            continue
        key = path.rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        # Some skins put the duration alongside the link inside its card.
        card = anchor
        if not _image(card, page_url) and anchor.parent is not None:
            card = anchor.parent
        duration = _field(card, {"duration", "time", "video-duration"})
        if not duration:
            match = re.search(r"(?<!\d)\d{1,3}:\d{2}(?::\d{2})?(?!\d)", card.text())
            duration = match.group() if match else ""
        yield {"url": target, "name": _title(anchor, target), "image": _image(card, page_url),
               "duration": duration, "quality": _field(card, {"is-hd", "quality", "hd"})}


def _directory_items(root, page_url, kind):
    plural = "categories" if kind == "category" else "models"
    scopes = [node for node in root.nodes()
              if node.attrs.get("id", "").startswith("list_" + plural) or
              node.classes() & {"list-" + plural, plural + "-list"}]
    scope = scopes[0] if scopes else root
    candidates = []
    for anchor in scope.nodes():
        if anchor.tag != "a":
            continue
        target = _absolute(anchor.attrs.get("href"), page_url)
        if not _onsite(target) or not re.fullmatch(r"/{}/[^/]+/?".format(plural), parse.urlsplit(target).path):
            continue
        if anchor.classes() & {"next", "prev", "previous", "sort", "letter"}:
            continue
        image = _image(anchor, page_url)
        card = bool(image or anchor.classes() & {"item", "thumb", "model-item", "category-item"})
        candidates.append((anchor, target, image, card))
    has_cards = any(item[3] for item in candidates)
    seen = set()
    for anchor, target, image, card in candidates:
        if has_cards and not card:
            continue
        key = parse.urlsplit(target).path.rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        yield {"name": _title(anchor, target), "url": target, "image": image}


def _parents(node):
    while node is not None:
        yield node
        node = node.parent


def _async_page(node, current):
    block = parameters = ""
    for parent in _parents(node):
        block = block or parent.attrs.get("data-block-id", "")
        parameters = parameters or parent.attrs.get("data-parameters", "")
        if block and parameters:
            break
    if not block or not parameters:
        return ""
    parts = parse.urlsplit(current)
    query = dict(parse.parse_qsl(parts.query, keep_blank_values=True))
    query.update({"mode": "async", "function": "get_block", "block_id": block})
    for parameter in html.unescape(parameters).split(";"):
        if ":" not in parameter:
            continue
        key, value = parameter.split(":", 1)
        for field in key.strip().split("+"):
            if field:
                query[field] = value.strip()
    query["_"] = str(int(time.time() * 1000))
    return parse.urlunsplit((parts.scheme, parts.netloc, parts.path, parse.urlencode(query), ""))


def _page_control_disabled(node):
    for parent in _parents(node):
        if (parent.classes() & {"disabled", "inactive"} or "disabled" in parent.attrs or
                "hidden" in parent.attrs or parent.attrs.get("aria-disabled") == "true" or
                parent.attrs.get("aria-hidden") == "true" or
                re.search(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)",
                          parent.attrs.get("style", ""), re.I)):
            return True
    return False


def _listing_control(node, kind):
    """Do not use a comments/recommendations button as catalogue pagination."""
    prefix = "list_" + kind
    excluded = re.compile(r"(?:^|[-_ ])(?:comments?|related|recommended|recommendations|suggested)(?:$|[-_ ])", re.I)
    for parent in _parents(node):
        block = parent.attrs.get("data-block-id", "")
        identity = parent.attrs.get("id", "") + " " + parent.attrs.get("class", "") + " " + block
        if excluded.search(identity):
            return False
        if block.startswith("list_") and not (block == prefix or block.startswith(prefix + "_")):
            return False
    return True


def _page_target(node, current, more=False):
    target = _async_page(node, current)
    if target:
        previous = dict(parse.parse_qsl(parse.urlsplit(current).query))
        following = dict(parse.parse_qsl(parse.urlsplit(target).query))
        steps = [(key, value) for key, value in following.items()
                 if key.startswith("from") and value.isdigit()]
        if steps:
            # KVS's control already carries the next page number. Preserve it;
            # incrementing it again would skip a batch. Ignore a stale control.
            suffix = re.search(r"/(\d+)/?$", parse.urlsplit(current).path)
            number = int(suffix.group(1)) if suffix else 1
            prior = {key: int(previous[key]) if previous.get(key, "").isdigit() else number
                     for key, value in steps}
            if not any(int(value) > prior[key] for key, value in steps):
                return ""
        elif more:
            return ""
        return target
    for attribute in ("href", "data-next-url", "data-url", "data-href"):
        raw = node.attrs.get(attribute, "")
        target = _absolute(raw, current)
        if (raw and not raw.lower().startswith(("#", "javascript:")) and
                _onsite(target) and target != current):
            return target
    return ""


def _is_more(node):
    if node.tag not in ("a", "button", "input", "div", "span"):
        return False
    # Wrapper-only controls need their own parameters; ordinary wrappers are
    # handled through their child link/button, which inherits the block ID.
    if node.tag in ("div", "span") and not any(key in node.attrs for key in (
            "data-parameters", "data-next-url", "data-url", "data-href")):
        return False
    labels = (node.text(), node.attrs.get("value", ""), node.attrs.get("title", ""),
              node.attrs.get("aria-label", ""))
    if any(re.match(r"^(?:show|load|view)\s+more(?:\b|[.!…])", label.strip(), re.I)
           for label in labels):
        return True
    markers = {"load-more", "load_more", "loadmore", "show-more", "show_more", "showmore"}
    return any(parent.classes() & markers for parent in (node, node.parent) if parent is not None)


def _next(root, current, kind="videos"):
    scopes = [node for node in root.nodes() if node.classes() & {"pagination", "pager", "paging"}]
    candidates = []
    for scope in scopes or [root]:
        for node in scope.nodes():
            if node.tag != "a":
                continue
            if _page_control_disabled(node) or not _listing_control(node, kind):
                continue
            words = node.text().lower().strip()
            is_next = ("next" in node.attrs.get("rel", "").lower().split() or
                       any("next" in parent.classes() for parent in [node, node.parent] if parent is not None) or
                       words in ("next", "next page", "next page...", "›", "»", ">", "→") or
                       node.attrs.get("title", "").lower() in ("next", "next page"))
            if is_next:
                target = _page_target(node, current)
                if target:
                    return target
            if scopes and words.isdigit():
                raw = node.attrs.get("href", "")
                target = _page_target(node, current)
                if _onsite(target) and target != current and (raw or "data-parameters" in node.attrs):
                    candidates.append((int(words), target))
    # Load-more controls usually live outside the numbered pagination and may
    # use a <button> instead of an anchor. Fetch one advertised batch per click.
    for node in root.nodes():
        if _is_more(node) and not _page_control_disabled(node) and _listing_control(node, kind):
            target = _page_target(node, current, more=True)
            if target:
                return target
    if not candidates:
        return ""
    number = 1
    query = dict(parse.parse_qsl(parse.urlsplit(current).query))
    for key, value in query.items():
        if key.startswith("from") and value.isdigit():
            number = max(number, int(value))
    suffix = re.search(r"/(\d+)/?$", parse.urlsplit(current).path)
    if suffix:
        number = int(suffix.group(1))
    for scope in scopes:
        for node in scope.nodes():
            if node.classes() & {"current", "active"} and node.text().isdigit():
                number = max(number, int(node.text()))
    following = [item for item in candidates if item[0] > number]
    return min(following)[1] if following else ""


def _route(mode, url):
    return getattr(utils, "addon_sys", sys.argv[0]) + "?" + parse.urlencode(
        {"mode": site.get_full_mode(mode), "url": url})


def _show_videos(root, url):
    count = 0
    for item in _video_items(root, url):
        site.add_download_link(item["name"], item["url"], "Playvid",
                               item["image"] or _icon("img_video", "img_cat"), item["name"],
                               duration=item["duration"], quality=item["quality"],
                               contextm=[("[COLOR hotpink]Lookup Info[/COLOR]",
                                          "RunPlugin({})".format(_route("LookupInfo", item["url"])))])
        count += 1
    following = _next(root, url)
    if following:
        site.add_dir("Next Page...", following, "List", _icon("img_next"))
    return count


def _metadata(root, page_url):
    markers = {"video-info", "video-info-holder", "video-details", "video_info", "video_details", "info-holder"}
    scopes = [node for node in root.nodes() if node.classes() & markers or
              node.attrs.get("id", "").lower() in markers]
    # Prefer a container with metadata; a same-named statistics-only box must
    # not hide the real tag/model rows elsewhere in the video view.
    useful = [scope for scope in scopes if any(node.tag == "a" and
              re.search(r"/(?:tags?|models?)/[^/]+", node.attrs.get("href", ""))
              for node in scope.nodes())]
    selected = useful or [root]
    seen, entries = set(), []
    excluded = re.compile(r"(?:^|[-_ ])(?:related|recommended|recommendations|suggested|footer|header|menu|navigation)(?:$|[-_ ])")
    for scope in selected:
        for node in scope.nodes():
            if node.tag != "a":
                continue
            if any(parent.tag in ("header", "footer", "nav") or excluded.search(
                    parent.attrs.get("class", "") + " " + parent.attrs.get("id", ""))
                   for parent in _parents(node)):
                continue
            target = _absolute(node.attrs.get("href"), page_url)
            match = re.fullmatch(r"/(tags?|models?)/[^/]+/?", parse.urlsplit(target).path, re.I)
            if not _onsite(target) or not match:
                continue
            prefix = "Tag" if match.group(1).lower().startswith("tag") else "Model"
            key = (prefix, parse.urlsplit(target).path.rstrip("/"))
            if key in seen:
                continue
            seen.add(key)
            entries.append((prefix, _title(node, target), target))
    return sorted(entries, key=lambda item: (0 if item[0] == "Tag" else 1, item[1].lower()))


def _js_string(value):
    value = html.unescape(value)
    value = re.sub(r"\\u([0-9a-fA-F]{4})", lambda match: chr(int(match.group(1), 16)), value)
    value = re.sub(r"\\x([0-9a-fA-F]{2})", lambda match: chr(int(match.group(1), 16)), value)
    return value.replace(r"\/", "/").replace(r"\'", "'").replace(r'\"', '"').replace(r"\\", "\\")


def _quality(value):
    if re.search(r"(?:\b4k\b|2160)", value, re.I):
        return 2160
    match = re.search(r"(4320|1440|1080|720|576|540|480|360|240|144)(?:p|\b|_)", value, re.I)
    return int(match.group(1)) if match else 0


def _sources(page, root, page_url):
    literal = r'''(?P<quote>["'])(?P<value>(?:\\.|(?!(?P=quote)).)*?)(?P=quote)'''
    license_match = re.search(r'''["']?license_code["']?\s*[:=]\s*["'](\$\d+)["']''', page, re.I)
    found = []
    pattern = r'''["']?(video_(?:alt_)?url\d*)["']?\s*[:=]\s*''' + literal
    for match in re.finditer(pattern, page, re.I | re.S):
        key, raw = match.group(1), match.group(3)
        label = re.search(r'''["']?''' + re.escape(key) + r'''_text["']?\s*:\s*["']([^"']*)''', page, re.I)
        found.append((label.group(1) if label else "", raw))
    for node in root.nodes():
        if node.tag in ("video", "source"):
            raw = node.attrs.get("src") or node.attrs.get("data-src")
            if raw:
                found.append((node.attrs.get("label") or node.attrs.get("data-quality", ""), raw))
    for match in re.finditer(r'''["']?(?:file|source)["']?\s*:\s*["']((?:https?:|/)[^"']+)["']''', page, re.I):
        found.append(("", match.group(1)))
    choices, seen = [], set()
    for label, raw in found:
        raw = _js_string(raw)
        if raw.startswith("function/0/"):
            if not license_match:
                continue
            try:
                from resources.lib.decrypters.kvsplayer import kvs_decode
                raw = kvs_decode(raw, license_match.group(1))
            except Exception as exc:
                utils.kodilog("CamStreams: KVS source decode failed ({})".format(type(exc).__name__))
                continue
        if "?login" in raw.lower() or not _MEDIA_PATH.search(raw):
            continue
        target = _absolute(raw, page_url)
        if parse.urlsplit(target).scheme not in ("http", "https") or target in seen:
            continue
        seen.add(target)
        resolution = _quality(label + " " + target)
        label = "{}p".format(resolution) if resolution else (_clean(label) or "Source {}".format(len(choices) + 1))
        choices.append((label, target))
    return choices


def _embeds(root, page_url):
    result = []
    for node in root.nodes():
        if node.tag != "iframe":
            continue
        if any(parent.classes() & {"ad", "ads", "advert", "advertisement", "banner"}
               for parent in _parents(node)):
            continue
        raw = node.attrs.get("data-src") or node.attrs.get("src") or node.attrs.get("data-original")
        if not raw:
            continue
        target = _absolute(raw, page_url)
        if parse.urlsplit(target).scheme in ("http", "https") and target not in result:
            result.append(target)
    return result


@site.register(default_mode=True)
def Main():
    _cache_logo()
    site.add_dir("Latest", BASE + "latest-updates/", "List", site.image)
    site.add_dir("Top Rated", BASE + "top-rated/", "List", _icon("img_video", "img_cat"))
    site.add_dir("Most Viewed", BASE + "most-popular/", "List", _icon("img_video", "img_cat"))
    site.add_dir("Categories", BASE + "categories/", "Categories", _icon("img_cat"))
    site.add_dir("Models", BASE + "models/", "Models", _icon("img_models", "img_cat"))
    site.add_dir("Search", BASE, "Search", _icon("img_search"))
    page = _get(BASE)
    if page:
        count = _show_videos(_document(page), BASE)
        if not count:
            utils.notify(NAME, "No front-page videos found")
    else:
        utils.notify(NAME, "Unable to load front-page videos")
    utils.eod()


@site.register()
def List(url):
    page = _get(url)
    if not page:
        utils.notify(NAME, "Unable to load page")
    elif not _show_videos(_document(page), url):
        utils.notify(NAME, "No videos found")
    utils.eod()


def _directory(url, kind, mode):
    page = _get(url)
    if not page:
        utils.notify(NAME, "Unable to load {}".format("categories" if kind == "category" else "models"))
    else:
        root = _document(page)
        items = list(_directory_items(root, url, kind))
        for item in items:
            site.add_dir(item["name"], item["url"], "List", item["image"] or _icon("img_cat"))
        following = _next(root, url, "categories" if kind == "category" else "models")
        if following:
            site.add_dir("Next Page...", following, mode, _icon("img_next"))
        if not items:
            utils.notify(NAME, "No {} found".format("categories" if kind == "category" else "models"))
    utils.eod()


@site.register()
def Categories(url):
    _directory(url, "category", "Categories")


@site.register()
def Models(url):
    _directory(url, "model", "Models")


def _search_request(root, keyword):
    default = (BASE + "search/{}/".format(parse.quote(keyword.replace(" ", "-"), safe="")), None)
    for form in root.nodes():
        if form.tag != "form":
            continue
        inputs = [node for node in form.nodes() if node.tag == "input"]
        fields = [node for node in inputs if node.attrs.get("name", "").lower() in ("q", "query", "search", "s", "search_query")]
        if not fields:
            continue
        action = form.attrs.get("action", "")
        if not action:
            return default
        target = _absolute(action)
        if not _onsite(target):
            continue
        values = {node.attrs["name"]: node.attrs.get("value", "") for node in inputs
                  if node.attrs.get("type", "").lower() == "hidden" and node.attrs.get("name")}
        values[fields[0].attrs["name"]] = keyword
        if form.attrs.get("method", "get").lower() == "post":
            return target, values
        parts = parse.urlsplit(target)
        values = dict(parse.parse_qsl(parts.query, keep_blank_values=True), **values)
        return parse.urlunsplit((parts.scheme, parts.netloc, parts.path, parse.urlencode(values), "")), None
    return default


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(url, "Search")
        return
    term = keyword.strip()
    if not term:
        utils.eod()
        return
    target, data = _search_request(_document(_get(BASE)), term)
    if data is None:
        List(target)
    else:
        page = _get(target, fresh=True, data=data)
        if not page:
            utils.notify(NAME, "Unable to load search results")
        elif not _show_videos(_document(page), target):
            utils.notify(NAME, "No videos found")
        utils.eod()


@site.register()
def LookupInfo(url):
    page = _get(url)
    if not page:
        utils.notify(NAME, "Unable to load video information")
        return
    entries = _metadata(_document(page), url)
    if not entries:
        xbmcgui.Dialog().ok(NAME + " - Lookup Info", "No tags or models are listed for this video")
        return
    labels = ["[COLOR hotpink]{}[/COLOR]  {}".format(kind, label) for kind, label, target in entries]
    choice = xbmcgui.Dialog().select(NAME + " - Lookup Info", labels)
    if 0 <= choice < len(entries):
        xbmc.executebuiltin("Container.Update({})".format(_route("List", entries[choice][2])))


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    try:
        player.progress.update(25, "[CR]Loading video page[CR]")
        page = _get(url, fresh=True)
        if not page:
            utils.notify(NAME, "Unable to load video page")
            return
        root = _document(page)
        sources = _sources(page, root, url)
        embeds = _embeds(root, url)
        # An internal embedded player may expose the stream separately.
        if not sources:
            for embed in embeds:
                if not _onsite(embed):
                    continue
                embedded = _get(embed, referer=url, fresh=True)
                sources = _sources(embedded, _document(embedded), embed)
                if sources:
                    url = embed
                    break
        utils.kodilog("CamStreams: playback sources={}, external_players={}".format(
            len(sources), len([embed for embed in embeds if not _onsite(embed)])))
        if sources:
            if len(sources) == 1:
                media = sources[0][1]
            else:
                choices = {}
                for label, target in sources:
                    unique = label if label not in choices else "{} ({})".format(label, len(choices) + 1)
                    choices[unique] = target
                media = utils.prefquality(choices, sort_by=_quality, reverse=True)
            if media:
                player.progress.update(90, "[CR]Playing video[CR]")
                player.play_from_direct_link(media + "|" + parse.urlencode(_headers(url)))
        else:
            external = [embed for embed in embeds if not _onsite(embed)]
            if external:
                player.play_from_link_list(external)
            else:
                utils.notify(NAME, "No playable video source found")
    except Exception as exc:
        utils.kodilog("CamStreams: playback failed ({})".format(type(exc).__name__))
        utils.notify(NAME, "Unable to resolve this video")
    finally:
        player.progress.close()
