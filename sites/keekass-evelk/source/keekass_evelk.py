# -*- coding: utf-8 -*-
"""Keekass custom site for CuMination / Kodi 19+. GPL-3.0-or-later."""

import html
import re
import sys
from html.parser import HTMLParser
from urllib import parse

from kodi_six import xbmc, xbmcgui
from resources.lib import basics, utils
from resources.lib.customsite import CustomSite


BASE = "https://www.keekass.com/"
NAME = "Keekass"
AUTHOR = "EvelK"
VERSION = "1.0.1"
site = CustomSite(AUTHOR, "keekass_evelk")

_VOID = set("area base br col embed hr img input link meta param source track wbr".split())
_VIDEO = re.compile(r"/videos/\d+/[^/]+/?$", re.I)
_MEDIA = re.compile(r"\.(?:mp4|m4v|webm|m3u8|mpd)(?:$|[/?])|/get_file/", re.I)
_BLOCKS = {
    "models": "list_models_models_list",
    "categories": "list_categories_categories_list",
    "playlists": "list_playlists_common_playlists_list",
    "channels": "list_dvds_channels_list",
    "related": "list_videos_related_videos",
    "playlist_videos": "playlist_view_playlist_view",
}


def _clean(value):
    value = html.unescape(value or "")
    value = re.sub(r"\[/?(?:COLOR|B|I|CR)[^\]]*\]", "", value, flags=re.I)
    return re.sub(r"\s+", " ", value).strip()


def _absolute(value, base=BASE):
    return parse.urljoin(base, html.unescape(value or "").replace(r"\/", "/").strip())


def _onsite(url):
    try:
        parts = parse.urlsplit(url or "")
        return (parts.scheme in ("http", "https") and not parts.username and
                parts.hostname in ("keekass.com", "www.keekass.com"))
    except ValueError:
        return False


def _headers(referer=BASE, media_url=None):
    agent = utils.USER_AGENT
    identity_getter = getattr(utils, "_cf_get_identity", None)
    if identity_getter:
        try:
            identity = identity_getter(parse.urlsplit(referer).hostname)
            if isinstance(identity, dict):
                agent = identity.get("user_agent") or agent
        except Exception:
            pass
    result = {"User-Agent": agent, "Referer": referer,
              "Accept-Language": "en-US,en;q=0.9"}
    jar = getattr(utils, "cj", None)
    if media_url and jar is not None:
        try:
            request = utils.Request(media_url)
            jar.add_cookie_header(request)
            if request.get_header("Cookie"):
                result["Cookie"] = request.get_header("Cookie")
        except Exception:
            pass
    return result


def _usable(page):
    if isinstance(page, bytes):
        page = page.decode("utf-8", "replace")
    if not page or re.search(r"<h1[^>]*>\s*Site Unavailable\s*</h1>", page, re.I):
        return ""
    return page


def _get(url, referer=BASE, fresh=False):
    if not _onsite(url):
        return ""
    try:
        getter = utils._getHtml if fresh else utils.getHtml
        page = _usable(getter(url, referer, headers=_headers(referer)))
        if page:
            return page
    except Exception as exc:
        utils.kodilog("Keekass: page loader failed ({})".format(type(exc).__name__))
    # Requests is supplied by CuMination. Keep its cookie jar in sync with Kodi.
    try:
        import requests
        with requests.Session() as session:
            jar = getattr(utils, "cj", None)
            if jar is not None:
                session.cookies.update(jar)
            with session.get(url, headers=_headers(referer), timeout=(10, 25)) as response:
                response.raise_for_status()
                if not _onsite(response.url):
                    return ""
                page = _usable(response.content)
                if jar is not None:
                    for cookie in session.cookies:
                        jar.set_cookie(cookie)
                return page
    except Exception as exc:
        utils.kodilog("Keekass: page unavailable ({})".format(type(exc).__name__))
        return ""


class _Node:
    def __init__(self, tag="", attrs=None, parent=None):
        self.tag = tag
        self.attrs = dict(attrs or [])
        self.parent = parent
        self.content = []

    def nodes(self):
        for child in self.content:
            if isinstance(child, _Node):
                yield child
                for descendant in child.nodes():
                    yield descendant

    def classes(self):
        return set(self.attrs.get("class", "").lower().split())

    def text(self):
        if self.tag in ("script", "style"):
            return ""
        return _clean(" ".join(child.text() if isinstance(child, _Node) else child
                               for child in self.content))


class _Document(HTMLParser):
    def __init__(self):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.root = _Node("document")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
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
    document = _Document()
    document.feed(page or "")
    return document.root


def _all(node):
    yield node
    for child in node.nodes():
        yield child


def _parents(node):
    while node is not None:
        yield node
        node = node.parent


def _excluded(node, related=False):
    for parent in _parents(node):
        if parent.tag in ("header", "footer", "nav", "aside"):
            return True
        identity = parent.attrs.get("id", "") + " " + parent.attrs.get("class", "")
        if re.search(r"(?:^|[\s_-])(?:sidebar|advertisement|advert|ads|banner|comments?)(?:$|[\s_-])",
                     identity, re.I):
            return True
        if not related and re.search(r"(?:related|recommended|suggested)", identity, re.I):
            return True
    return False


def _listing_block(kind, page_url, related=False):
    query = dict(parse.parse_qsl(parse.urlsplit(page_url).query))
    if query.get("block_id"):
        return query["block_id"]
    if related:
        return _BLOCKS["related"]
    if kind == "videos" and re.fullmatch(r"/playlists/\d+/[^/]+(?:/\d+)?/?", parse.urlsplit(page_url).path):
        return _BLOCKS["playlist_videos"]
    return _BLOCKS.get(kind)


def _scopes(root, kind, page_url, related=False):
    query = dict(parse.parse_qsl(parse.urlsplit(page_url).query))
    block = _listing_block(kind, page_url, related)
    nodes = list(_all(root))
    if block:
        for identity in (block + "_items", block):
            matches = [node for node in nodes if node.attrs.get("id") == identity]
            if matches:
                return matches
        # An async response can contain only the contents of the requested block.
        if query.get("mode") == "async" and not any(node.tag == "body" for node in nodes):
            return [root]
        return []
    matches = [node for node in nodes if node.attrs.get("id", "").startswith("list_videos_")
               and node.attrs.get("id", "").endswith("_items") and not _excluded(node)]
    if matches:
        return matches
    return [node for node in nodes if "list-videos" in node.classes() and not _excluded(node)]


def _field(node, classes):
    return next((item.text() for item in node.nodes() if item.classes() & classes), "")


def _image(node, page_url):
    for image in _all(node):
        if image.tag != "img":
            continue
        for attribute in ("data-original", "data-src", "data-lazy-src", "data-thumb", "src"):
            raw = html.unescape(image.attrs.get(attribute, "")).strip()
            if not raw or raw.lower().startswith(("data:", "javascript:", "blob:")):
                continue
            target = _absolute(raw, page_url)
            if (parse.urlsplit(target).scheme in ("http", "https") and
                    not re.search(r"/(?:blank|spacer|pixel|placeholder|loading)\.", target, re.I)):
                return target
    return ""


def _card(anchor, scope):
    for node in _parents(anchor):
        if node is scope:
            break
        if "item" in node.classes() or node.tag == "article":
            return node
    return anchor


def _title(anchor, card, target):
    value = anchor.attrs.get("title") or _field(card, {"title", "name"})
    if not value:
        value = next((node.attrs.get("alt") for node in card.nodes()
                      if node.tag == "img" and node.attrs.get("alt")), "")
    return _clean(value or parse.unquote(parse.urlsplit(target).path.strip("/").split("/")[-1]).replace("-", " "))


def _video_items(root, page_url, related=False):
    found = {}
    for scope in _scopes(root, "videos", page_url, related):
        for anchor in scope.nodes():
            raw = anchor.attrs.get("data-playlist-item") or anchor.attrs.get("href")
            if anchor.tag != "a" or not raw or _excluded(anchor, related):
                continue
            target = _absolute(raw, page_url)
            if not _onsite(target) or not _VIDEO.fullmatch(parse.urlsplit(target).path):
                continue
            key = parse.urlsplit(target).path.rstrip("/")
            card = _card(anchor, scope)
            if key not in found:
                found[key] = {"name": _title(anchor, card, target), "url": target,
                              "image": _image(card, page_url),
                              "duration": _field(card, {"duration", "time"}),
                              "quality": _field(card, {"is-hd", "quality"})}
    return list(found.values())


def _directory_items(root, page_url, kind):
    pattern = (r"/playlists/\d+/[^/]+/?" if kind == "playlists" else
               r"/{}/[^/]+/?".format(kind))
    found = {}
    for scope in _scopes(root, kind, page_url):
        for anchor in scope.nodes():
            if anchor.tag != "a" or not anchor.attrs.get("href"):
                continue
            target = _absolute(anchor.attrs["href"], page_url)
            path = parse.urlsplit(target).path
            if not _onsite(target) or not re.fullmatch(pattern, path):
                continue
            if kind != "playlists" and path.rstrip("/").rsplit("/", 1)[-1].isdigit():
                continue
            card = _card(anchor, scope)
            if card is anchor and "item" not in anchor.classes():
                continue
            key = path.rstrip("/")
            if key not in found:
                found[key] = {"name": _title(anchor, card, target), "url": target,
                              "image": _image(card, page_url),
                              "video_count": int(re.sub(r"\D", "", _field(card, {"videos"})) or "0")}
    items = list(found.values())
    return sorted(items, key=lambda item: (-item["video_count"], item["name"].casefold())) if kind == "models" else items


def _parameters(value):
    result = {}
    for field in html.unescape(value or "").split(";"):
        if ":" in field:
            names, content = field.split(":", 1)
            for name in names.strip().split("+"):
                if name:
                    result[name] = content.strip()
    return result


def _async_url(current, block, parameters, preserve_filters=False):
    parts = parse.urlsplit(current)
    previous = dict(parse.parse_qsl(parts.query, keep_blank_values=True))
    query = dict(previous)
    query.update(parameters)
    if preserve_filters:
        for name in ("section", "sort_by", "q", "query", "mode_related"):
            if name in previous:
                query[name] = previous[name]
    query.update({"mode": "async", "function": "get_block", "block_id": block})
    query.pop("_", None)
    return parse.urlunsplit((parts.scheme, parts.netloc, parts.path, parse.urlencode(query), ""))


def _disabled(node):
    return any(parent.classes() & {"disabled", "inactive"} or
               parent.attrs.get("aria-disabled") == "true" or "hidden" in parent.attrs or
               re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", parent.attrs.get("style", ""), re.I)
               for parent in _parents(node))


def _next(root, current, kind="videos", related=False):
    query = dict(parse.parse_qsl(parse.urlsplit(current).query, keep_blank_values=True))
    block = _listing_block(kind, current, related)
    nodes = list(root.nodes())
    scopes = []
    for node in nodes:
        identity = node.attrs.get("id", "")
        if block:
            matches = identity == block + "_pagination"
        else:
            matches = identity.startswith("list_videos_") and identity.endswith("_pagination")
        if matches and not _excluded(node, related):
            scopes.append(node)
    if not scopes and not block:
        scopes = [node for node in nodes if "pagination" in node.classes() and not _excluded(node)]
    for scope in scopes:
        number = max([int(value) for key, value in query.items()
                      if key.startswith("from") and value.isdigit()] or [1])
        for node in scope.nodes():
            if node.classes() & {"current", "active", "page-current"} and node.text().isdigit():
                number = max(number, int(node.text()))
        candidates = []
        for anchor in scope.nodes():
            if anchor.tag not in ("a", "button") or _disabled(anchor):
                continue
            words = anchor.text().lower()
            next_control = ("next" in anchor.attrs.get("rel", "").split() or
                            any("next" in node.classes() for node in (anchor, anchor.parent) if node) or
                            words in ("next", "next page", "next page...", "›", "»", ">", "→") or
                            re.match(r"^(?:load|show)\s+more\b", words))
            if not next_control and not words.isdigit():
                continue
            selected_block = next((node.attrs["data-block-id"] for node in _parents(anchor)
                                   if node.attrs.get("data-block-id")), block or "")
            values = _parameters(anchor.attrs.get("data-parameters"))
            steps = [int(value) for key, value in values.items()
                     if key.startswith("from") and value.isdigit()]
            if steps and max(steps) <= number:
                continue
            if selected_block and values:
                target = _async_url(current, selected_block, values, preserve_filters=True)
            else:
                raw = anchor.attrs.get("href", "")
                if not raw or raw.startswith(("#", "javascript:")):
                    continue
                target = _absolute(raw, current)
            if not _onsite(target) or target == current:
                continue
            if next_control:
                return target
            if int(words) > number:
                candidates.append((int(words), target))
        if candidates:
            return min(candidates)[1]
    return ""


def _icon(*names):
    for name in names:
        value = getattr(site, name, "")
        if value:
            return value
    return site.image


def _artwork(url, referer=BASE):
    if not url:
        return ""
    return url + "|" + parse.urlencode(_headers(referer, media_url=url))


def _route(mode, url):
    return getattr(utils, "addon_sys", sys.argv[0]) + "?" + parse.urlencode(
        {"mode": site.get_full_mode(mode), "url": url})


def _show_videos(root, url, related=False):
    items = _video_items(root, url, related)
    utils.kodilog("Keekass: {} videos, {} thumbnails, related={}".format(
        len(items), sum(bool(item["image"]) for item in items), related))
    for item in items:
        menu = [("Lookup Info", "RunPlugin({})".format(_route("LookupInfo", item["url"]))),
                ("Related Porn Videos", "Container.Update({})".format(_route("Related", item["url"])))]
        site.add_download_link(item["name"], item["url"], "Playvid",
                               _artwork(item["image"]) or _icon("img_video", "img_cat"), item["name"],
                               duration=item["duration"], quality=item["quality"], contextm=menu)
    following = _next(root, url, related=related)
    if following:
        site.add_dir("Next Page...", following, "Related" if related else "List", _icon("img_next"))
    return len(items)


def _metadata(root, page_url):
    nodes = list(root.nodes())
    scope = next((node for node in nodes if node.attrs.get("id") == "tab_video_info"), None)
    if scope is None:
        scope = next((node for node in nodes if "block-details" in node.classes()), None)
    if scope is None:
        return []
    groups = {"categories": (0, "Category"), "tags": (1, "Tag"), "models": (2, "Model")}
    entries = {}
    for anchor in scope.nodes():
        if anchor.tag != "a" or not anchor.attrs.get("href"):
            continue
        target = _absolute(anchor.attrs["href"], page_url)
        match = re.fullmatch(r"/(categories|tags|models)/[^/]+/?", parse.urlsplit(target).path)
        if _onsite(target) and match:
            order, label = groups[match.group(1)]
            entries[(label, parse.urlsplit(target).path.rstrip("/"))] = (
                order, label, _clean(anchor.text()), target)
    return [(label, title, target) for order, label, title, target in
            sorted(entries.values(), key=lambda entry: (entry[0], entry[2].casefold()))]


def _model_url(url, letter=None):
    parameters = {"sort_by": "total_videos"}
    if letter is not None:
        parameters.update({"section": letter, "from": "1"})
    return _async_url(url, _BLOCKS["models"], parameters)


def _search_url(term):
    # Match the search form's JavaScript, including its path-safe escaping.
    query = re.sub(r" +", "-", term).replace("?", "").replace("&", "%26").replace("/", "%2F")
    return BASE + "search/" + parse.quote(query, safe="") + "/"


def _js_string(value):
    value = html.unescape(value)
    value = re.sub(r"\\u([0-9a-fA-F]{4})", lambda match: chr(int(match.group(1), 16)), value)
    value = re.sub(r"\\x([0-9a-fA-F]{2})", lambda match: chr(int(match.group(1), 16)), value)
    return value.replace(r"\/", "/").replace(r"\'", "'").replace(r'\"', '"').replace(r"\\", "\\")


def _quality(value):
    if re.search(r"\b4k\b", value, re.I):
        return 2160
    match = re.search(r"(4320|2160|1440|1080|720|576|540|480|360|240|144)(?:p|\b|_)", value, re.I)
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
        if node.tag in ("source", "video") and not _excluded(node, related=True):
            raw = node.attrs.get("src") or node.attrs.get("data-src")
            if raw:
                found.append((node.attrs.get("label") or node.attrs.get("data-quality", ""), raw))
    choices, seen = [], set()
    for label, raw in found:
        raw = _js_string(raw)
        if raw.startswith("function/"):
            if not license_match:
                continue
            try:
                from resources.lib.decrypters.kvsplayer import kvs_decode
                raw = kvs_decode(raw, license_match.group(1))
            except Exception as exc:
                utils.kodilog("Keekass: KVS decode failed ({})".format(type(exc).__name__))
                continue
        if "?login" in raw.lower() or not _MEDIA.search(raw):
            continue
        target = _absolute(raw, page_url)
        if parse.urlsplit(target).scheme not in ("http", "https") or target in seen:
            continue
        seen.add(target)
        quality = _quality(label)
        label = "{}p".format(quality) if quality else (_clean(label) or "Source {}".format(len(choices) + 1))
        choices.append((label, target))
    return choices


@site.register(default_mode=True)
def Main():
    for label, path, mode, icon in (
            ("Playlists", "playlists/", "Playlists", "img_movies"),
            ("Categories", "categories/", "Categories", "img_cat"),
            ("Models", "models/", "Models", "img_models"),
            ("Channels", "channels/", "Channels", "img_studios"),
            ("Search", "", "Search", "img_search")):
        site.add_dir(label, BASE + path, mode, _icon(icon, "img_cat"))
    page = _get(BASE)
    if not page:
        utils.notify(NAME, "Unable to load front-page videos")
    elif not _show_videos(_document(page), BASE):
        utils.notify(NAME, "No front-page videos found")
    utils.eod()


def _list(url, related=False):
    page = _get(url)
    if not page:
        utils.notify(NAME, "Unable to load videos")
    elif not _show_videos(_document(page), url, related):
        utils.notify(NAME, "No related videos found" if related else "No videos found")
    utils.eod()


@site.register()
def List(url):
    _list(url)


@site.register()
def Related(url):
    _list(url, related=True)


def _directory(url, kind, mode):
    page = _get(url)
    if kind == "models":
        query = dict(parse.parse_qsl(parse.urlsplit(url).query))
        section = query.get("section", "") or "All"
        site.add_dir("Browse A-Z (current: {})".format(section), BASE + "models/",
                     "ModelAlphabet", _icon("img_models", "img_cat"))
    if not page:
        utils.notify(NAME, "Unable to load {}".format(kind))
    else:
        root = _document(page)
        items = _directory_items(root, url, kind)
        utils.kodilog("Keekass: {} directory entries={}".format(kind, len(items)))
        for item in items:
            site.add_dir(item["name"], item["url"], "List", _artwork(item["image"]) or _icon("img_cat"))
        following = _next(root, url, kind)
        if following:
            site.add_dir("Next Page...", following, mode, _icon("img_next"))
        if not items:
            utils.notify(NAME, "No {} found".format(kind))
    utils.eod()


@site.register()
def Playlists(url):
    _directory(url, "playlists", "Playlists")


@site.register()
def Categories(url):
    _directory(url, "categories", "Categories")


@site.register()
def Channels(url):
    _directory(url, "channels", "Channels")


@site.register()
def Models(url):
    _directory(_model_url(url), "models", "Models")


@site.register()
def ModelAlphabet(url):
    site.add_dir("All Models (most videos)", _model_url(BASE + "models/", ""), "Models", _icon("img_models", "img_cat"))
    for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        site.add_dir(letter, _model_url(BASE + "models/", letter), "Models", _icon("img_models", "img_cat"))
    utils.eod()


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(BASE, "Search")
        return
    term = keyword.strip()
    if not term:
        utils.eod()
        return
    List(_search_url(term))


@site.register()
def LookupInfo(url):
    page = _get(url)
    if not page:
        utils.notify(NAME, "Unable to load video information")
        return
    entries = _metadata(_document(page), url)
    if not entries:
        xbmcgui.Dialog().ok(NAME + " - Lookup Info", "No categories, tags or models are listed for this video")
        return
    selected = xbmcgui.Dialog().select(NAME + " - Lookup Info", ["{}: {}".format(kind, title)
                                                                           for kind, title, target in entries])
    if 0 <= selected < len(entries):
        xbmc.executebuiltin("Container.Update({})".format(_route("List", entries[selected][2])))


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    try:
        player.progress.update(20, "[CR]Loading video page[CR]")
        # Obtain a fresh expiring media token for each play; never reuse cached HTML.
        page = _get(url, fresh=True)
        if not page:
            utils.notify(NAME, "Unable to load video page")
            return
        root = _document(page)
        sources = _sources(page, root, url)
        if not sources:
            embeds = []
            for node in root.nodes():
                if node.tag == "iframe" and not _excluded(node, related=True):
                    target = _absolute(node.attrs.get("data-src") or node.attrs.get("src"), url)
                    if _onsite(target) and "/embed/" in parse.urlsplit(target).path:
                        embeds.append(target)
            for embed in embeds:
                embedded = _get(embed, referer=url, fresh=True)
                sources = _sources(embedded, _document(embedded), embed)
                if sources:
                    break
        utils.kodilog("Keekass: playback sources={}".format(len(sources)))
        if not sources:
            utils.notify(NAME, "No playable video source found")
            return
        if len(sources) == 1:
            media = sources[0][1]
        else:
            choices = {}
            for label, target in sources:
                if label in choices:
                    label += " ({})".format(len(choices) + 1)
                choices[label] = target
            if all(_quality(label) for label in choices):
                media = utils.prefquality(choices, sort_by=_quality, reverse=True)
            else:
                media = utils.selector(NAME + " - Quality", choices, sort_by=_quality, reverse=True)
        if media:
            player.progress.update(90, "[CR]Playing video[CR]")
            player.play_from_direct_link(media + "|" + parse.urlencode(_headers(url, media_url=media)))
    except Exception as exc:
        utils.kodilog("Keekass: playback failed ({})".format(type(exc).__name__))
        utils.notify(NAME, "Unable to resolve this video")
    finally:
        player.progress.close()
