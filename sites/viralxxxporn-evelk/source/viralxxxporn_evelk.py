# -*- coding: utf-8 -*-
"""ViralXXXPorn custom site for CuMination / Kodi 19+. GPL-3.0-or-later."""

import binascii
import hashlib
import html
import os
import re
import struct
import sys
import tempfile
import time
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser
from urllib import parse

from kodi_six import xbmc, xbmcgui
from resources.lib import basics, utils
from resources.lib.customsite import CustomSite


BASE = "https://viralxxxporn.com/"
NAME = "ViralXXXPorn"
AUTHOR = "EvelK"
VERSION = "1.0.3"
LOGO_FILE = "EvelK_viralxxxporn_evelk_img.png"
_VOID = set("area base br col embed hr img input link meta param source track wbr".split())
_VIDEO_PATH = re.compile(r"/(?:videos?|watch)/\d+/[^/?]+/?$", re.I)
_MEDIA_PATH = re.compile(r"\.(?:mp4|m4v|webm|m3u8|mpd)(?:$|[/?])|/get_file/", re.I)


def _absolute(value, base=BASE):
    return parse.urljoin(base, html.unescape(value or "").replace(r"\/", "/").strip())


def _onsite(url):
    try:
        parts = parse.urlsplit(url or "")
        return parts.scheme in ("http", "https") and not parts.username and parts.hostname in (
            "viralxxxporn.com", "www.viralxxxporn.com")
    except ValueError:
        return False


def _clean(value):
    value = html.unescape(value or "")
    # Strip site-supplied Kodi formatting so titles remain plain catalogue text.
    value = re.sub(r"\[/?(?:COLOR|B|I|CR)[^\]]*\]", "", value, flags=re.I)
    return re.sub(r"\s+", " ", value).strip()


def _headers(referer=BASE):
    agent = utils.USER_AGENT
    identity_getter = getattr(utils, "_cf_get_identity", None)
    if identity_getter:
        try:
            identity = identity_getter(parse.urlsplit(referer).hostname)
            agent = identity.get("user_agent") or agent if isinstance(identity, dict) else agent
        except Exception:
            pass
    return {"User-Agent": agent, "Referer": referer,
            "Accept-Language": "en-US,en;q=0.9"}


def _usable_page(page):
    if isinstance(page, bytes):
        page = page.decode("utf-8", "replace")
    if not page or re.search(r"<h1[^>]*>\s*Site Unavailable\s*</h1>", page, re.I):
        return ""
    return page


def _request_fallback(url, referer, data):
    """Recover from a failed native loader using CuMination's requests dependency."""
    import requests
    with requests.Session() as session:
        jar = getattr(utils, "cj", None)
        if jar is not None:
            session.cookies.update(jar)
        headers = _headers(referer)
        headers["Accept"] = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8"
        if data is None:
            response = session.get(url, headers=headers, timeout=(10, 25))
        else:
            response = session.post(url, headers=headers, data=data, timeout=(10, 25))
        try:
            response.raise_for_status()
            if not _onsite(response.url):
                return ""
            page = _usable_page(response.content)
            if jar is not None:
                for cookie in session.cookies:
                    jar.set_cookie(cookie)
            utils.kodilog("ViralXXXPorn: request fallback status={} bytes={}".format(
                response.status_code, len(response.content)))
            return page
        finally:
            response.close()


def _get(url, referer=BASE, fresh=False, data=None):
    if not _onsite(url):
        return ""
    try:
        getter = utils._getHtml if fresh or data is not None else utils.getHtml
        page = _usable_page(getter(url, referer, headers=_headers(referer), data=data))
        if page:
            return page
    except Exception as exc:
        utils.kodilog("ViralXXXPorn: native page loader failed ({}); trying requests".format(type(exc).__name__))
    try:
        return _request_fallback(url, referer, data)
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", "unknown")
        utils.kodilog("ViralXXXPorn: request fallback failed ({}, status={})".format(type(exc).__name__, status))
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


def _portable_png(data):
    """Normalize ordinary site PNGs to noninterlaced 8-bit RGBA, using stdlib."""
    if not _png(data):
        raise ValueError("Invalid PNG")
    offset, chunks = 8, {}
    while offset + 12 <= len(data):
        size = struct.unpack(">I", data[offset:offset + 4])[0]
        kind = data[offset + 4:offset + 8]
        chunks.setdefault(kind, []).append(data[offset + 8:offset + 8 + size])
        offset += size + 12
        if kind == b"IEND":
            break
    width, height, depth, colour, comp, filtering, interlace = struct.unpack(">IIBBBBB", chunks[b"IHDR"][0])
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(colour)
    if (not channels or depth not in (1, 2, 4, 8, 16) or comp or filtering or interlace or
            width * height > 4 * 1024 * 1024 or
            (colour in (2, 4, 6) and depth not in (8, 16))):
        raise ValueError("Unsupported logo PNG")
    stride = (width * channels * depth + 7) // 8
    pixel_bytes = max(1, (channels * depth + 7) // 8)
    expected = height * (stride + 1)
    inflater = zlib.decompressobj()
    decoded = inflater.decompress(b"".join(chunks[b"IDAT"]), expected + 1)
    if len(decoded) != expected or not inflater.eof:
        raise ValueError("Invalid logo pixels")
    palette = chunks.get(b"PLTE", [b""])[0]
    transparency = chunks.get(b"tRNS", [b""])[0]
    transparent = (struct.unpack(">H", transparency)[0] if colour == 0 and len(transparency) == 2 else
                   struct.unpack(">HHH", transparency) if colour == 2 and len(transparency) == 6 else None)
    previous = bytearray(stride)
    rows = []
    for y in range(height):
        start = y * (stride + 1)
        method = decoded[start]
        row = bytearray(decoded[start + 1:start + 1 + stride])
        if method not in range(5):
            raise ValueError("Invalid PNG filter")
        for x in range(stride):
            left = row[x - pixel_bytes] if x >= pixel_bytes else 0
            up = previous[x]
            corner = previous[x - pixel_bytes] if x >= pixel_bytes else 0
            if method == 1:
                prediction = left
            elif method == 2:
                prediction = up
            elif method == 3:
                prediction = (left + up) // 2
            elif method == 4:
                p = left + up - corner
                dl, du, dc = abs(p - left), abs(p - up), abs(p - corner)
                prediction = left if dl <= du and dl <= dc else up if du <= dc else corner
            else:
                prediction = 0
            row[x] = (row[x] + prediction) & 255
        if depth == 16:
            values = [row[x] * 256 + row[x + 1] for x in range(0, stride, 2)]
        elif depth == 8:
            values = list(row)
        else:
            mask = (1 << depth) - 1
            values = [(row[(x * depth) // 8] >> (8 - depth - (x * depth) % 8)) & mask
                      for x in range(width)]
        rgba = bytearray()
        maximum = (1 << depth) - 1
        for x in range(width):
            components = values[x * channels:(x + 1) * channels]
            scaled = [value * 255 // maximum for value in components]
            if colour == 3:
                index = components[0]
                rgb = palette[index * 3:index * 3 + 3]
                if len(rgb) != 3:
                    raise ValueError("Invalid PNG palette")
                rgba.extend(rgb)
                rgba.append(transparency[index] if index < len(transparency) else 255)
            elif colour == 0:
                rgba.extend((scaled[0], scaled[0], scaled[0], 0 if components[0] == transparent else 255))
            elif colour == 2:
                rgba.extend(scaled + [0 if tuple(components) == transparent else 255])
            elif colour == 4:
                rgba.extend((scaled[0], scaled[0], scaled[0], scaled[1]))
            else:
                rgba.extend(scaled)
        rows.append(b"\0" + rgba)
        previous = row
    def chunk(kind, value):
        return struct.pack(">I", len(value)) + kind + value + struct.pack(">I", binascii.crc32(kind + value) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(b"".join(rows), 6)) + chunk(b"IEND", b""))


def _cache_logo(root):
    """Keep the user-supplied bundled PNG; do not replace it from the website."""
    return _local_logo()


site = CustomSite(AUTHOR, "viralxxxporn_evelk")


class _Node:
    def __init__(self, tag="", attrs=None, parent=None, position=0):
        self.tag, self.attrs, self.parent = tag, dict(attrs or []), parent
        self.position = position
        self.content = []

    def nodes(self):
        for child in self.content:
            if isinstance(child, _Node):
                yield child
                for descendant in child.nodes():
                    yield descendant

    def text(self):
        if self.tag in ("script", "style"):
            return ""
        return _clean(" ".join(child.text() if isinstance(child, _Node) else child
                               for child in self.content))

    def classes(self):
        return set(self.attrs.get("class", "").lower().split())


class _Document(HTMLParser):
    def __init__(self):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.root = _Node("document")
        self.stack = [self.root]
        self.position = 0

    def handle_starttag(self, tag, attrs):
        self.position += 1
        # A new anchor implicitly closes an unclosed anchor in malformed HTML.
        if tag == "a":
            for index in range(len(self.stack) - 1, 0, -1):
                if self.stack[index].tag == "a":
                    self.stack = self.stack[:index]
                    break
        node = _Node(tag, attrs, self.stack[-1], self.position)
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
    parser.root.source_size = len(page or "")
    return parser.root


def _icon(*names):
    for name in names:
        value = getattr(site, name, "")
        if value:
            return value
    return site.image


def _image_url(raw, page_url):
    raw = html.unescape(raw or "").strip()
    if not raw or raw.lower().startswith(("data:", "javascript:", "blob:")):
        return ""
    target = _absolute(raw, page_url)
    parts = parse.urlsplit(target)
    filename = parts.path.rsplit("/", 1)[-1]
    if (parts.scheme not in ("http", "https") or
            re.match(r"(?:blank|transparent|spacer|pixel|placeholder|loading)(?:[._-]|$)", filename, re.I)):
        return ""
    return target


def _srcset(raw, page_url):
    candidates = []
    for value in (raw or "").split(","):
        fields = value.strip().split()
        if not fields:
            continue
        target = _image_url(fields[0], page_url)
        if target:
            match = re.search(r"([\d.]+)([wx])$", fields[-1])
            size = float(match.group(1)) * (320 if match.group(2) == "x" else 1) if match else 0
            candidates.append((size, target))
    ordinary = [candidate for candidate in candidates if candidate[0] <= 1024]
    return max(ordinary or candidates)[1] if candidates else ""


def _image(node, page_url):
    descendants = [node] + list(node.nodes())
    images = [item for item in descendants if item.tag == "img"]
    for item in images:
        for attribute in ("data-webp", "data-original", "data-src", "data-lazy-src", "data-lazy", "data-thumb",
                          "data-image", "data-poster", "data-srcset", "srcset", "src"):
            raw = item.attrs.get(attribute, "")
            target = _srcset(raw, page_url) if attribute.endswith("srcset") else _image_url(raw, page_url)
            if target:
                return target
    for item in descendants:
        if item.tag == "source" and (item.attrs.get("type", "").startswith("image/") or
                                     item.parent is not None and item.parent.tag == "picture"):
            target = _srcset(item.attrs.get("data-srcset") or item.attrs.get("srcset"), page_url)
            if target:
                return target
        for attribute in ("data-original", "data-thumb", "data-image", "data-poster", "poster", "data-background"):
            target = _image_url(item.attrs.get(attribute), page_url)
            if target:
                return target
        match = re.search(r"background(?:-image)?\s*:[^;]*?url\(\s*(['\"]?)(.*?)\1\s*\)",
                          item.attrs.get("style", ""), re.I)
        if match:
            target = _image_url(match.group(2), page_url)
            if target:
                return target
    return ""


def _title(node, page_url):
    title_nodes = [item for item in node.nodes() if item.classes() & {
        "title", "name", "model-name", "video-title", "playlist-title", "category-name"}
        or item.tag in ("h2", "h3", "h4")]
    value = node.attrs.get("title") or (title_nodes[0].text() if title_nodes else "")
    if not value:
        value = next((item.attrs["title"] for item in node.nodes()
                      if item.tag == "a" and item.attrs.get("title")), "")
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


_EXCLUDED = re.compile(r"(?:^|[-_ ])(?:related|recommended|recommendations|suggested|sidebar|"
                       r"footer|header|menu|navigation|advertisement|advert|ads|banner|"
                       r"most.viewed|most.popular|up.next|don.t.miss)(?:$|[-_ ])", re.I)


def _excluded(node):
    return any(parent.tag in ("header", "footer", "nav", "aside") or _EXCLUDED.search(
        parent.attrs.get("class", "") + " " + parent.attrs.get("id", "") + " " +
        parent.attrs.get("data-block-id", "")) for parent in _parents(node))


def _content_url(node, page_url, kind):
    if node.tag == "a":
        raw = node.attrs.get("href", "")
    elif kind == "videos":
        raw = next((node.attrs[key] for key in ("data-video-url", "data-playlist-item", "data-item",
                   "data-href", "data-url") if node.attrs.get(key)), "")
    else:
        return ""
    if not raw:
        return ""
    target = _absolute(raw, page_url)
    if not _onsite(target):
        return ""
    path = parse.urlsplit(target).path
    pattern = _VIDEO_PATH if kind == "videos" else re.compile(
        r"/playlists/\d+/[^/]+/?" if kind == "playlists" else r"/{}/[^/]+/?".format(kind), re.I)
    if (not pattern.fullmatch(path) or (kind in ("models", "categories") and
                                      path.rstrip("/").rsplit("/", 1)[-1].isdigit())):
        return ""
    return target


def _content_count(node, page_url, kind):
    return len({_content_url(item, page_url, kind) for item in node.nodes()
                if not _excluded(item)} - {""})


def _scope(root, page_url, kind):
    block = dict(parse.parse_qsl(parse.urlsplit(page_url).query)).get("block_id", "")
    nodes = list(root.nodes())
    if block:
        precise = [node for node in nodes if node.attrs.get("id", "") in (block, block + "_list")]
        precise = [node for node in precise if _content_count(node, page_url, kind)]
        if precise:
            return max(precise, key=lambda node: _content_count(node, page_url, kind))
    headings = [node for node in nodes if node.tag == "h1" and not _excluded(node)]
    boundary = headings[0].position if headings else 0
    prefix = "list_" + kind
    matches = [node for node in nodes if not _excluded(node) and (
        node.attrs.get("id", "").startswith(prefix) or node.classes() & {
            "list-" + kind, kind + "-list", kind + "-grid"})]
    scored = [(node, _content_count(node, page_url, kind)) for node in matches]
    scored = [(node, count) for node, count in scored if count]
    if scored:
        # Sorting panels and empty companion/album blocks are not content.
        return max(scored, key=lambda value: (value[1], value[0].position > boundary))[0]
    return root


def _card(anchor, page_url=BASE):
    markers = {"item", "card", "tile", "grid-item", "video-card", "video-item", "model-card", "model-item",
               "category-card", "category-item", "playlist-card", "playlist-item"}
    fallback = anchor
    target = _absolute(anchor.attrs.get("href"), page_url)
    kind = parse.urlsplit(target).path.strip("/").split("/")[0]
    kind = "videos" if kind in ("video", "videos", "watch") else kind
    for node in _parents(anchor.parent):
        if (node.tag in ("body", "main") or node.attrs.get("id", "").startswith("list_") or
                node.classes() & {"list-videos", "videos-grid", "list-models", "list-categories", "list-playlists"}):
            break
        if node.classes() & (markers | {"thumb", "box"}) or node.tag in ("article", "li"):
            if _content_count(node, page_url, kind) > 1:
                break
            fallback = node
            if node.classes() & markers or node.tag in ("article", "li"):
                return node
    return fallback


def _artwork(url, referer):
    if not url:
        return ""
    headers = _headers(BASE)
    jar = getattr(utils, "cj", None)
    if jar is not None:
        try:
            req = utils.Request(url)
            jar.add_cookie_header(req)
            cookie = req.get_header("Cookie")
            if cookie:
                headers["Cookie"] = cookie
        except Exception:
            pass
    return url + "|" + parse.urlencode(headers, quote_via=parse.quote)


_IMAGE_LIMIT = 4 * 1024 * 1024
_IMAGE_EXTENSIONS = (".webp", ".jpg", ".png", ".gif")
_IMAGE_AGE = 7 * 24 * 3600


def _image_extension(data):
    """The CDN serves WebP bytes at .jpg URLs; Kodi needs the real suffix."""
    if (len(data) >= 20 and data[:4] == b"RIFF" and data[8:12] == b"WEBP" and
            data[12:16] in (b"VP8 ", b"VP8L", b"VP8X") and
            struct.unpack("<I", data[4:8])[0] + 8 == len(data)):
        return ".webp"
    if data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9"):
        return ".jpg"
    if _png(data):
        return ".png"
    if data.startswith((b"GIF87a", b"GIF89a")) and len(data) > 13 and data.endswith(b";"):
        return ".gif"
    return ""


def _thumbnail_directory():
    profile = getattr(basics, "profileDir", os.path.dirname(basics.customSitesDir))
    translate = getattr(basics, "TRANSLATEPATH", lambda value: value)
    directory = os.path.join(translate(profile), "thumbnails", "viralxxxporn_evelk_v2")
    os.makedirs(directory, exist_ok=True)
    # Maintain only files owned by this image cache. Never touch Kodi's texture DB.
    cleaned = os.path.join(directory, ".cleaned")
    if not os.path.isfile(cleaned) or time.time() - os.path.getmtime(cleaned) > 24 * 3600:
        for name in os.listdir(directory):
            if not re.fullmatch(r"[0-9a-f]{40}\.(?:webp|jpg|png|gif)", name):
                continue
            path = os.path.join(directory, name)
            try:
                if time.time() - os.path.getmtime(path) > _IMAGE_AGE:
                    os.remove(path)
            except OSError:
                pass
        with open(cleaned, "w") as marker:
            marker.write(str(int(time.time())))
    return directory


def _image_key(url):
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:40]


def _cached_thumbnail(url, directory):
    prefix = os.path.join(directory, _image_key(url))
    for extension in _IMAGE_EXTENSIONS:
        path = prefix + extension
        try:
            if time.time() - os.path.getmtime(path) > _IMAGE_AGE:
                continue
            with open(path, "rb") as cached:
                data = cached.read(_IMAGE_LIMIT + 1)
            if len(data) <= _IMAGE_LIMIT and _image_extension(data) == extension:
                return path
        except OSError:
            continue
    return ""


def _download_thumbnail(url, directory):
    import requests
    temporary = None
    try:
        parts = parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username:
            return ""
        with requests.Session() as session:
            jar = getattr(utils, "cj", None)
            if jar is not None:
                session.cookies.update(jar)
            headers = _headers(BASE)
            headers["Accept"] = "image/webp,image/jpeg,image/png,image/*;q=0.8,*/*;q=0.1"
            response = session.get(url, headers=headers, timeout=(3, 6), stream=True)
            try:
                response.raise_for_status()
                start, size, chunks = time.monotonic(), 0, []
                for chunk in response.iter_content(64 * 1024):
                    size += len(chunk)
                    if size > _IMAGE_LIMIT or time.monotonic() - start > 10:
                        raise ValueError("Thumbnail exceeded download limit")
                    chunks.append(chunk)
                data = b"".join(chunks)
            finally:
                response.close()
        extension = _image_extension(data)
        if not extension:
            utils.kodilog("ViralXXXPorn: rejected thumbnail response bytes={}".format(len(data)))
            return ""
        path = os.path.join(directory, _image_key(url) + extension)
        with tempfile.NamedTemporaryFile(dir=directory, prefix=".image-", suffix=".tmp", delete=False) as image:
            temporary = image.name
            image.write(data)
        os.replace(temporary, path)
        temporary = None
        return path
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", "unknown")
        utils.kodilog("ViralXXXPorn: thumbnail download failed ({}, status={})".format(type(exc).__name__, status))
        return ""
    finally:
        if temporary:
            try:
                os.remove(temporary)
            except OSError:
                pass


def _prepare_artwork(items, referer):
    urls = sorted({item["image"] for item in items if item.get("image")})
    images = {url: _artwork(url, referer) for url in urls}
    if not urls:
        return images
    try:
        directory = _thumbnail_directory()
        missing, cached = [], 0
        for url in urls:
            path = _cached_thumbnail(url, directory)
            if path:
                images[url], cached = path, cached + 1
            else:
                missing.append(url)
        downloaded = 0
        if missing:
            # Publish only completed local files, avoiding failed first-load textures.
            with ThreadPoolExecutor(max_workers=min(6, len(missing))) as workers:
                pending = {workers.submit(_download_thumbnail, url, directory): url for url in missing}
                for future in as_completed(pending):
                    path = future.result()
                    if path:
                        images[pending[future]] = path
                        downloaded += 1
        utils.kodilog("ViralXXXPorn: artwork cached={} downloaded={} failed={}".format(
            cached, downloaded, len(missing) - downloaded))
    except Exception as exc:
        utils.kodilog("ViralXXXPorn: image cache unavailable ({})".format(type(exc).__name__))
    return images


def _video_items(root, page_url):
    found = {}
    scope = _scope(root, page_url, "videos")
    headings = [node.position for node in root.nodes() if node.tag == "h1" and not _excluded(node)]
    boundary = headings[0] if scope is root and headings else 0
    if boundary and not any(node.position > boundary and _content_url(node, page_url, "videos")
                            for node in scope.nodes() if not _excluded(node)):
        boundary = 0
    for anchor in scope.nodes():
        if _excluded(anchor) or anchor.position <= boundary:
            continue
        raw = anchor.attrs.get("href") if anchor.tag == "a" else ""
        if not raw:
            raw = next((anchor.attrs[key] for key in ("data-video-url", "data-playlist-item",
                "data-item", "data-href", "data-url") if anchor.attrs.get(key) and
                _VIDEO_PATH.fullmatch(parse.urlsplit(_absolute(anchor.attrs[key], page_url)).path)), "")
        if not raw:
            continue
        target = _absolute(raw, page_url)
        path = parse.urlsplit(target).path
        if not _onsite(target) or not _VIDEO_PATH.fullmatch(path):
            continue
        key = path.rstrip("/")
        card = _card(anchor, page_url) if anchor.tag == "a" else anchor
        duration = _field(card, {"duration", "time", "video-duration"})
        if not duration:
            match = re.search(r"(?<!\d)\d{1,3}:\d{2}(?::\d{2})?(?!\d)", card.text())
            duration = match.group() if match else ""
        title = _title(card, target) if card is not anchor else _title(anchor, target)
        title = re.sub(r"^(?:(?:HD|UHD|4K|\d{3,4}p)|\d{1,3}:\d{2}(?::\d{2})?)\s+", "", title, flags=re.I)
        values = {"url": target, "name": title, "image": _image(card, page_url),
                  "duration": duration, "quality": _field(card, {"is-hd", "quality", "hd", "video-quality"})}
        if key not in found:
            found[key] = values
        else:
            for field in ("image", "duration", "quality"):
                found[key][field] = found[key][field] or values[field]
            if anchor.attrs.get("title") or anchor.tag in ("h2", "h3"):
                found[key]["name"] = _title(anchor, target)
    return list(found.values())


def _directory_items(root, page_url, kind):
    plural = {"category": "categories", "model": "models", "playlist": "playlists"}[kind]
    scope = _scope(root, page_url, plural)
    pattern = r"/playlists/\d+/[^/]+/?" if kind == "playlist" else r"/{}/[^/]+/?".format(plural)
    headings = [node.position for node in root.nodes() if node.tag == "h1" and not _excluded(node)]
    boundary = headings[0] if scope is root and headings else 0
    candidates = []
    for anchor in scope.nodes():
        if anchor.tag != "a" or _excluded(anchor) or anchor.position <= boundary:
            continue
        target = _absolute(anchor.attrs.get("href"), page_url)
        if (not _onsite(target) or not re.fullmatch(pattern, parse.urlsplit(target).path) or
                (kind != "playlist" and parse.urlsplit(target).path.rstrip("/").split("/")[-1].isdigit())):
            continue
        if anchor.classes() & {"next", "prev", "previous", "sort", "letter"}:
            continue
        container = _card(anchor, page_url)
        image = _image(container, page_url)
        card = bool(image or anchor.classes() & {"item", "thumb", "model-item", "category-item", "playlist-item"}
                    or container is not anchor)
        candidates.append((container, target, image, card))
    has_cards = any(item[3] for item in candidates)
    seen = set()
    for anchor, target, image, card in candidates:
        if has_cards and not card:
            continue
        key = parse.urlsplit(target).path.rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        label = _title(anchor, target)
        if kind == "model":
            label = re.sub(r"^#\d+\s*", "", label)
        yield {"name": label, "url": target, "image": image}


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
            if field and field != "from_albums":
                query[field] = value.strip()
    query.pop("from_albums", None)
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
    excluded = re.compile(r"(?:^|[-_ ])(?:comments?|related|recommended|recommendations|suggested|most.viewed|most.popular)(?:$|[-_ ])", re.I)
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
                _onsite(target) and target != current and _same_listing(target, current)):
            return target
    return ""


def _same_listing(left, right):
    def path(url):
        return re.sub(r"/\d+/?$", "/", parse.urlsplit(url).path).rstrip("/")
    return path(left) == path(right)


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
    for node in root.nodes():
        if node.tag == "link" and "next" in node.attrs.get("rel", "").lower().split():
            target = _absolute(node.attrs.get("href", ""), current)
            if _onsite(target) and _same_listing(target, current) and target != current:
                return target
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
    items = _video_items(root, url)
    utils.kodilog("ViralXXXPorn: video listing bytes={} videos={} thumbnails={}".format(
        getattr(root, "source_size", 0), len(items), sum(bool(item["image"]) for item in items)))
    artwork = _prepare_artwork(items, url)
    for item in items:
        site.add_download_link(item["name"], item["url"], "Playvid",
                               artwork.get(item["image"]) or _icon("img_video", "img_cat"), item["name"],
                               duration=item["duration"], quality=item["quality"],
                               contextm=[("Lookup Info",
                                          "RunPlugin({})".format(_route("LookupInfo", item["url"])))])
        count += 1
    following = _next(root, url)
    if following:
        site.add_dir("Next Page...", following, "List", _icon("img_next"))
    return count


def _metadata(root, page_url):
    markers = {"video-info", "video-info-holder", "video-details", "video_info", "video_details", "info-holder"}
    seen, entries = set(), []
    active = ""
    for node in root.nodes():
        if _excluded(node):
            continue
        caption = node.text().strip().rstrip(":").strip().lower()
        label = {"model": "Model", "models": "Model", "pornstars": "Model", "pornstar": "Model",
                 "category": "Category", "categories": "Category", "tag": "Tag", "tags": "Tag"}.get(caption)
        if label and node.tag in ("h1", "h2", "h3", "h4", "dt", "strong", "b", "label", "span", "div"):
            active = label
        elif node.tag in ("h1", "h2", "h3", "h4"):
            active = ""
        if node.tag != "a":
            continue
        target = _absolute(node.attrs.get("href"), page_url)
        match = re.fullmatch(r"/(tags?|models?|categories)/[^/]+/?", parse.urlsplit(target).path, re.I)
        if not _onsite(target) or not match:
            continue
        kind = match.group(1).lower()
        prefix = "Tag" if kind.startswith("tag") else "Model" if kind.startswith("model") else "Category"
        in_info = any(parent.classes() & markers or parent.attrs.get("id", "").lower() in markers
                      for parent in _parents(node))
        if not in_info and active != prefix:
            continue
        key = (prefix, parse.urlsplit(target).path.rstrip("/"))
        if key not in seen:
            seen.add(key)
            entries.append((prefix, _title(node, target), target))
    ordering = {"Model": 0, "Category": 1, "Tag": 2}
    return sorted(entries, key=lambda item: (ordering[item[0]], item[1].lower()))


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
                utils.kodilog("ViralXXXPorn: KVS source decode failed ({})".format(type(exc).__name__))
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
    site.add_dir("Categories", BASE + "categories/", "Categories", _icon("img_cat"))
    site.add_dir("Pornstars", BASE + "models/", "Models", _icon("img_models", "img_cat"))
    site.add_dir("Playlists", BASE + "playlists/", "Playlists", _icon("img_movies", "img_cat"))
    site.add_dir("Search", BASE, "Search", _icon("img_search"))
    target = BASE + "latest-updates/"
    page = _get(target)
    if page:
        root = _document(page)
        _cache_logo(root)
        count = _show_videos(root, target)
        if not count:
            utils.notify(NAME, "No latest videos found")
    else:
        utils.notify(NAME, "Unable to load latest videos")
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
    plural = {"category": "categories", "model": "pornstars", "playlist": "playlists"}[kind]
    page = _get(url)
    if not page:
        utils.notify(NAME, "Unable to load {}".format(plural))
    else:
        root = _document(page)
        items = list(_directory_items(root, url, kind))
        utils.kodilog("ViralXXXPorn: {} listing bytes={} entries={} thumbnails={}".format(
            plural, len(page), len(items), sum(bool(item["image"]) for item in items)))
        artwork = _prepare_artwork(items, url)
        for item in items:
            site.add_dir(item["name"], item["url"], "List", artwork.get(item["image"]) or _icon("img_cat"))
        following = _next(root, url, {"category": "categories", "model": "models", "playlist": "playlists"}[kind])
        if following:
            site.add_dir("Next Page...", following, mode, _icon("img_next"))
        if not items:
            utils.notify(NAME, "No {} found".format(plural))
    utils.eod()


@site.register()
def Categories(url):
    _directory(url, "category", "Categories")


@site.register()
def Models(url):
    _directory(url, "model", "Models")


@site.register()
def Playlists(url):
    _directory(url, "playlist", "Playlists")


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
        xbmcgui.Dialog().ok(NAME + " - Lookup Info", "No models, categories or tags are listed for this video")
        return
    labels = ["{}: {}".format(kind, label) for kind, label, target in entries]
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
        utils.kodilog("ViralXXXPorn: playback sources={}, external_players={}".format(
            len(sources), len([embed for embed in embeds if not _onsite(embed)])))
        if sources:
            if len(sources) == 1:
                media = sources[0][1]
            else:
                choices = {}
                for label, target in sources:
                    unique = label if label not in choices else "{} ({})".format(label, len(choices) + 1)
                    choices[unique] = target
                try:
                    media = utils.prefquality(choices, sort_by=_quality, reverse=True)
                except (ValueError, TypeError):
                    media = utils.selector(NAME + " - Quality", choices, sort_by=_quality, reverse=True)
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
        utils.kodilog("ViralXXXPorn: playback failed ({})".format(type(exc).__name__))
        utils.notify(NAME, "Unable to resolve this video")
    finally:
        player.progress.close()
