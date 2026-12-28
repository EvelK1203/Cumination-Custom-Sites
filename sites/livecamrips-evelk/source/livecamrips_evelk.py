# -*- coding: utf-8 -*-
"""LiveCamRips public catalogue for CuMination (Kodi 21 / Python 3)."""

import base64
import binascii
import html
import json
import os
import re
import sqlite3
import string
import sys
import tempfile
from html.parser import HTMLParser
from urllib import parse

from kodi_six import xbmc, xbmcgui
from resources.lib import basics, utils
from resources.lib.customsite import CustomSite


BASE = "https://livecamrips.to/index.php"
NAME = "LiveCamRips"
AUTHOR = "EvelK"
VERSION = "1.0.4"
FILTER_PROPERTY = "cumination.livecamrips.show_filters"
LOGO_FILE = "EvelK_livecamrips_evelk_logo_1_0_4.png"
# Keep the exact site favicon available even if an older installer omitted art.
_LOGO_PNG = (
    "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"
    "fYAAAQIECPRQQADo4dAtmQABAgQICADuAwQIECBAoIcCAkAPh27JBAgQIEBAAHAfIECAAAECPRQQ"
    "AHo4dEsmQIAAAQICgPsAAQIECBDooYAA0MOhWzIBAgQIEBAA3AcIECBAgEAPBQSAHg7dkgkQIECA"
    "gADgPkCAAAECBHooIAD0cOiWTIAAAQIEBAD3AQIECBAg0EMBAaCHQ7dkAgQIECAgALgPECBAgACB"
    "HgoIAD0cuiUTIECAAAEBwH2AAAECBAj0UEAA6OHQLZkAAQIECAgA7gMECBAgQKCHAgJAD4duyQQI"
    "ECBAQABwHyBAgAABAj0UEAB6OHRLJkCAAAECAoD7AAECBAgQ6KGAANDDoVsyAQIECBAQANwHCBAg"
    "QIBADwUEgB4O3ZIJECBAgIAA4D5AgAABAgR6KCAA9HDolkyAAAECBAQA9wECBAgQINBDgdkerrmX"
    "S77na39a2tm5Y1378K13ln/5mZ861h7GufHZtUvlnqf+bJxTQ86ZvbQWUldRAgT6JSAA9GTed7z8"
    "z8e+0o2TJ4+9h3EaGKyvl7f84z+Oc6pzCBAgkFbAUwBpR6MxAgQIECAQJyAAxNmqTIAAAQIE0goI"
    "AGlHozECBAgQIBAnIADE2apMgAABAgTSCggAaUejMQIECBAgECcgAMTZqkyAAAECBNIKCABpR6Mx"
    "AgQIECAQJyAAxNmqTIAAAQIE0goIAGlHozECBAgQIBAnIADE2apMgAABAgTSCggAaUejMQIECBAg"
    "ECcgAMTZqkyAAAECBNIKCABpR6MxAgQIECAQJyAAxNmqTIAAAQIE0goIAGlHozECBAgQIBAnIADE"
    "2apMgAABAgTSCggAaUejMQIECBAgECcgAMTZqkyAAAECBNIKCABpR6MxAgQIECAQJyAAxNmqTIAA"
    "AQIE0goIAGlHozECBAgQIBAnIADE2apMgAABAgTSCggAaUejMQIECBAgECcgAMTZqkyAAAECBNIK"
    "CABpR6MxAgQIECAQJyAAxNmqTIAAAQIE0goIAGlHozECBAgQIBAnIADE2apMgAABAgTSCggAaUej"
    "MQIECBAgECcgAMTZqkyAAAECBNIKCABpR6MxAgQIECAQJyAAxNmqTIAAAQIE0goIAGlHozECBAgQ"
    "IBAnIADE2apMgAABAgTSCggAaUejMQIECBAgECcgAMTZqkyAAAECBNIKCABpR6MxAgQIECAQJyAA"
    "xNmqTIAAAQIE0goIAGlHozECBAgQIBAnIADE2apMgAABAgTSCggAaUejMQIECBAgECcgAMTZqkyA"
    "AAECBNIKCABpR6MxAgQIECAQJyAAxNmqTIAAAQIE0goIAGlHozECBAgQIBAnIADE2apMgAABAgTS"
    "CggAaUejMQIECBAgECcgAMTZqkyAAAECBNIKCABpR6MxAgQIECAQJyAAxNmqTIAAAQIE0goIAGlH"
    "ozECBAgQIBAnIADE2apMgAABAgTSCggAaUejMQIECBAgECcgAMTZqkyAAAECBNIKCABpR6MxAgQI"
    "ECAQJyAAxNmqTIAAAQIE0goIAGlHozECBAgQIBAnIADE2apMgAABAgTSCggAaUejMQIECBAgECcg"
    "AMTZqkyAAAECBNIKCABpR6MxAgQIECAQJyAAxNmqTIAAAQIE0goIAGlHozECBAgQIBAnIADE2apM"
    "gAABAgTSCggAaUejMQIECBAgECcgAMTZqkyAAAECBNIKCABpR6MxAgQIECAQJyAAxNmqTIAAAQIE"
    "0goIAGlHozECBAgQIBAnIADE2apMgAABAgTSCggAaUejMQIECBAgECcgAMTZqkyAAAECBNIKCABp"
    "R6MxAgQIECAQJyAAxNmqTIAAAQIE0goIAGlHozECBAgQIBAnIADE2apMgAABAgTSCggAaUejMQIE"
    "CBAgECcgAMTZqkyAAAECBNIKCABpR6MxAgQIECAQJyAAxNmqTIAAAQIE0goIAGlHozECBAgQIBAn"
    "IADE2apMgAABAgTSCggAaUejMQIECBAgECcgAMTZqkyAAAECBNIKCABpR6MxAgQIECAQJyAAxNmq"
    "TIAAAQIE0goIAGlHozECBAgQIBAnIADE2apMgAABAgTSCggAaUejMQIECBAgECcgAMTZqkyAAAEC"
    "BNIKCABpR6MxAgQIECAQJyAAxNmqTIAAAQIE0goIAGlHozECBAgQIBAnIADE2apMgAABAgTSCggA"
    "aUejMQIECBAgECcgAMTZqkyAAAECBNIKCABpR6MxAgQIECAQJyAAxNmqTIAAAQIE0goIAGlHozEC"
    "BAgQIBAnIADE2apMgAABAgTSCggAaUejMQIECBAgECcgAMTZqkyAAAECBNIKCABpR6MxAgQIECAQ"
    "JyAAxNmqTIAAAQIE0goIAGlHozECBAgQIBAnIADE2apMgAABAgTSCggAaUejMQIECBAgECcgAMTZ"
    "qkyAAAECBNIKCABpR6MxAgQIECAQJyAAxNmqTIAAAQIE0goIAGlHozECBAgQIBAnIADE2apMgAAB"
    "AgTSCggAaUejMQIECBAgECcgAMTZqkyAAAECBNIKCABpR6MxAgQIECAQJyAAxNmqTIAAAQIE0goI"
    "AGlHozECBAgQIBAnIADE2apMgAABAgTSCggAaUejMQIECBAgECcgAMTZqkyAAAECBNIKCABpR6Mx"
    "AgQIECAQJyAAxNmqTIAAAQIE0goIAGlHozECBAgQIBAnIADE2apMgAABAgTSCggAaUejMQIECBAg"
    "ECcgAMTZqkyAAAECBNIKCABpR6MxAgQIECAQJyAAxNmqTIAAAQIE0goIAGlHozECBAgQIBAnIADE"
    "2apMgAABAgTSCggAaUejMQIECBAgECcgAMTZqkyAAAECBNIKCABpR6MxAgQIECAQJyAAxNmqTIAA"
    "AQIE0goIAGlHozECBAgQIBAnIADE2apMgAABAgTSCggAaUejMQIECBAgECcgAMTZqkyAAAECBNIK"
    "CABpR6MxAgQIECAQJyAAxNmqTIAAAQIE0goIAGlHozECBAgQIBAnIADE2apMgAABAgTSCggAaUej"
    "MQIECBAgECcgAMTZqkyAAAECBNIKCABpR6MxAgQIECAQJyAAxNmqTIAAAQIE0goIAGlHozECBAgQ"
    "IBAnIADE2apMgAABAgTSCggAaUejMQIECBAgECcgAMTZqkyAAAECBNIKCABpR6MxAgQIECAQJyAA"
    "xNmqTIAAAQIE0goIAGlHozECBAgQIBAnIADE2apMgAABAgTSCggAaUejMQIECBAgECcgAMTZqkyA"
    "AAECBNIKCABpR6MxAgQIECAQJyAAxNmqTIAAAQIE0goIAGlHozECBAgQIBAnIADE2apMgAABAgTS"
    "CggAaUejMQIECBAgECcgAMTZqkyAAAECBNIKCABpR6MxAgQIECAQJyAAxNmqTIAAAQIE0goIAGlH"
    "ozECBAgQIBAnIADE2apMgAABAgTSCggAaUejMQIECBAgECcgAMTZqkyAAAECBNIKCABpR6MxAgQI"
    "ECAQJyAAxNmqTIAAAQIE0goIAGlHozECBAgQIBAnIADE2apMgAABAgTSCggAaUejMQIECBAgECcg"
    "AMTZqkyAAAECBNIKCABpR6MxAgQIECAQJyAAxNmqTIAAAQIE0goIAGlHozECBAgQIBAnIADE2apM"
    "gAABAgTSCggAaUejMQIECBAgECcgAMTZqkyAAAECBNIKCABpR6MxAgQIECAQJyAAxNmqTIAAAQIE"
    "0goIAGlHozECBAgQIBAnIADE2apMgAABAgTSCggAaUejMQIECBAgECcgAMTZqkyAAAECBNIKCABp"
    "R6MxAgQIECAQJyAAxNmqTIAAAQIE0goIAGlHozECBAgQIBAnIADE2apMgAABAgTSCggAaUejMQIE"
    "CBAgECcgAMTZqkyAAAECBNIKCABpR6MxAgQIECAQJyAAxNmqTIAAAQIE0goIAGlHozECBAgQIBAn"
    "IADE2apMgAABAgTSCggAaUejMQIECBAgECcgAMTZqkyAAAECBNIKCABpR6MxAgQIECAQJyAAxNmq"
    "TIAAAQIE0goIAGlHozECBAgQIBAnIADE2apMgAABAgTSCggAaUejMQIECBAgECcgAMTZqkyAAAEC"
    "BNIKCABpR6MxAgQIECAQJyAAxNmqTIAAAQIE0goIAGlHozECBAgQIBAnMBtXWmUCBAgQ2Dh1qoz+"
    "dunPW156qZS27VLLeh1DQAAYA80pBAgQOKjAG+9/X1n76IcPeniK4x74jf9Xmo2NFL1oIk7AUwBx"
    "tioTIECAAIG0AgJA2tFojAABAgQIxAkIAHG2KhMgQIAAgbQCAkDa0WiMAAECBAjECQgAcbYqEyBA"
    "gACBtAICQNrRaIwAAQIECMQJCABxtioTIECAAIG0AgJA2tFojAABAgQIxAkIAHG2KhMgQIAAgbQC"
    "AkDa0WiMAAECBAjECQgAcbYqEyBAgACBtAICQNrRaIwAAQIECMQJCABxtioTIECAAIG0AgJA2tFo"
    "jAABAgQIxAkIAHG2KhMgQIAAgbQCAkDa0WiMAAECBAjECQgAcbYqEyBAgACBtAICQNrRaIwAAQIE"
    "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"
)


def _prepare_logo():
    translate = getattr(basics, "TRANSLATEPATH", lambda path: path)
    directory = os.path.dirname(os.path.abspath(translate(__file__)))
    logo = os.path.join(directory, LOGO_FILE)
    temporary = None
    try:
        data = base64.b64decode(_LOGO_PNG)
        if os.path.isfile(logo):
            with open(logo, "rb") as existing:
                if existing.read() == data:
                    return logo
        with tempfile.NamedTemporaryFile(dir=directory, prefix=".livecamrips-logo-",
                                         suffix=".tmp", delete=False) as output:
            temporary = output.name
            output.write(data)
        os.replace(temporary, logo)
        return logo
    except OSError as exc:
        utils.kodilog("LiveCamRips: artwork write failed ({})".format(type(exc).__name__))
        return os.path.join(directory, "EvelK_livecamrips_evelk_img.jpg")
    finally:
        if temporary and os.path.isfile(temporary):
            try:
                os.remove(temporary)
            except OSError:
                pass


def _repair_saved_logo(logo):
    # CuMination stores main-menu artwork separately from custom-site metadata.
    # Its list loader also needs 'custom_sites' in the stored image path.
    database = getattr(basics, "favoritesdb", "")
    if not database or not os.path.isfile(database) or not os.path.isfile(logo):
        return
    connection = None
    try:
        connection = sqlite3.connect(database, timeout=1)
        mode = site.get_full_mode("Main")
        arguments = (mode, logo)
        pending = connection.execute(
            "SELECT 1 FROM custom_listitems WHERE mode = ? "
            "AND (image IS NULL OR image <> ?) LIMIT 1", arguments).fetchone()
        if pending:
            changed = connection.execute(
                "UPDATE custom_listitems SET image = ? WHERE mode = ? "
                "AND (image IS NULL OR image <> ?)", (logo, mode, logo)).rowcount
            connection.commit()
            utils.kodilog("LiveCamRips: refreshed saved site artwork ({})".format(changed))
    except (OSError, sqlite3.Error) as exc:
        utils.kodilog("LiveCamRips: saved artwork refresh deferred ({})".format(type(exc).__name__))
    finally:
        if connection is not None:
            connection.close()


_LOGO_PATH = _prepare_logo()


class _LiveCamRipsSite(CustomSite):
    @property
    def image(self):
        return _LOGO_PATH


site = _LiveCamRipsSite(AUTHOR, "livecamrips_evelk")
# Run before CuMination renders its saved main-menu shortcuts.
_repair_saved_logo(_LOGO_PATH)
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input",
         "link", "meta", "param", "source", "track", "wbr"}


class _Node:
    def __init__(self, tag="", attrs=None, parent=None):
        self.tag = tag
        self.attrs = dict(attrs or [])
        self.parent = parent
        self.children = []

    def walk(self, tag=None):
        if tag is None or self.tag == tag:
            yield self
        for child in self.children:
            if isinstance(child, _Node):
                for node in child.walk(tag):
                    yield node

    def has_class(self, name):
        return name in (self.attrs.get("class") or "").split()

    def text(self):
        if self.tag in ("script", "style"):
            return ""
        return re.sub(r"\s+", " ", " ".join(
            child.text() if isinstance(child, _Node) else child
            for child in self.children)).strip()


class _Document(HTMLParser):
    def __init__(self):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.root = _Node()
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, attrs, self.stack[-1])
        self.stack[-1].children.append(node)
        if tag not in _VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def _document(page):
    parser = _Document()
    parser.feed(page or "")
    parser.close()
    return parser.root


def _find(root, tag=None, element_id=None, cls=None):
    if root is not None:
        for node in root.walk(tag):
            if element_id is not None and node.attrs.get("id") != element_id:
                continue
            if cls is not None and not node.has_class(cls):
                continue
            return node
    return None


def _absolute(value, base=BASE):
    return parse.urljoin(base, html.unescape(value or "").replace(r"\/", "/"))


def _onsite(url):
    parts = parse.urlsplit(url or "")
    return (parts.scheme in ("http", "https") and
            parts.hostname in ("livecamrips.to", "www.livecamrips.to") and
            parts.username is None and parts.password is None and
            parts.port in (None, 80, 443))


def _site_url(value, base=BASE):
    """The related feed omits index.php; keep all catalogue routes consistent."""
    url = _absolute(value, base)
    if not _onsite(url):
        return ""
    parts = parse.urlsplit(url)
    path = parts.path or "/"
    if path == "/":
        path = "/index.php"
    elif re.match(r"^/(?:video|model|models|category|website|tag|search)(?:/|$)", path):
        path = "/index.php" + path
    return parse.urlunsplit(("https", "livecamrips.to", path, parts.query, ""))


def _path(url):
    return re.sub(r"^/index\.php(?=/|$)", "", parse.urlsplit(url).path)


def _kind(url):
    match = re.match(r"^/(video|model)/\d+(?:/|$)", _path(url))
    return match.group(1) if match else ""


def _icon(name):
    return getattr(site, name, "") or getattr(site, "img_cat", "")


def _get(url, referer=BASE, fresh=False, data=None, ajax=False):
    url = _site_url(url)
    if not url:
        return ""
    headers = {"User-Agent": utils.USER_AGENT, "Referer": referer,
               "Accept-Language": "en-US,en;q=0.9"}
    if ajax:
        headers.update({"X-Requested-With": "XMLHttpRequest",
                        "Accept": "application/json"})
    try:
        getter = utils._getHtml if fresh or data is not None or ajax else utils.getHtml
        page = getter(url, referer, headers=headers, data=data) or ""
        if isinstance(page, bytes):
            page = page.decode("utf-8", errors="replace")
        if re.search(r"<h1[^>]*>\s*Site Unavailable\s*</h1>", page, re.I):
            return ""
        return page
    except Exception as exc:
        utils.kodilog("LiveCamRips: request failed ({})".format(type(exc).__name__))
        return ""


def _image(node, page_url):
    if node is None:
        return ""
    # This is the site's own stable thumbnail fallback, taken from ImageFallback.
    image_base = node.attrs.get("data-image-base", "")
    image_id = node.attrs.get("data-thumb-id", "")
    if image_base and image_id.isdigit():
        return "{}/{}/{}.png".format(image_base.rstrip("/"), int(image_id) // 10000, image_id)
    raw = (node.attrs.get("data-src") or node.attrs.get("data-original") or
           node.attrs.get("src") or "")
    if "_files/" in parse.unquote(raw):
        return node.attrs.get("data-default-thumb", "")
    return _absolute(raw, page_url) if raw else ""


def _cards(root, page_url):
    seen = set()
    for figure in root.walk("figure"):
        if not figure.has_class("tm-video-item"):
            continue
        container = figure.parent or figure
        links = list(container.walk("a"))
        target = ""
        for anchor in figure.walk("a"):
            candidate = _site_url(anchor.attrs.get("href", ""), page_url)
            if _kind(candidate):
                target = candidate
                break
        if not target or target in seen:
            continue
        seen.add(target)
        item = {"url": target, "kind": _kind(target), "model": "", "website": "",
                "category": "", "date": "", "duration": "", "model_url": "",
                "image": _image(_find(figure, "img"), page_url)}
        for anchor in links:
            destination = _site_url(anchor.attrs.get("href", ""), page_url)
            label = anchor.text() or anchor.attrs.get("title", "")
            if _kind(destination) == "model" and label:
                item["model"], item["model_url"] = label, destination
            for key in ("website", "category"):
                if _path(destination).startswith("/{}/".format(key)) and label:
                    item[key] = label
        caption = _find(figure, "figcaption")
        if caption:
            duration = re.search(r"(?<!\d)(?:\d{1,3}:)?\d{1,2}:\d{2}(?!\d)", caption.text())
            if duration:
                item["duration"] = duration.group()
        date = re.search(r"\b\d{4}-\d{2}-\d{2}\s+\d{1,2}:\d{2}(?:\s+[AP]M)?\b",
                         container.text())
        if date:
            item["date"] = date.group()
        if not item["model"]:
            item["model"] = (parse.unquote(_path(target).rstrip("/").split("/")[-1])
                             if item["kind"] == "model" else "Video " + figure.attrs.get("video-id", ""))
        yield item


def _next_page(root, page_url):
    for anchor in root.walk("a"):
        if anchor.has_class("disabled") or anchor.attrs.get("aria-disabled") == "true":
            continue
        if anchor.has_class("tm-btn-next") or "next" in (anchor.attrs.get("rel") or "").split():
            raw = anchor.attrs.get("href", "")
            if raw and not raw.startswith("#"):
                target = _site_url(raw, page_url)
                if target and target != _site_url(page_url):
                    return target
    return ""


def _route(mode, url, **extra):
    values = {"mode": site.get_full_mode(mode), "url": url}
    values.update({key: value for key, value in extra.items() if value})
    return sys.argv[0] + "?" + parse.urlencode(values)


def _filters_on():
    return xbmcgui.Window(10000).getProperty(FILTER_PROPERTY) != "false"


def _filter_menu(url):
    label = "Toggle Filters ({})".format("On" if _filters_on() else "Off")
    site.add_dir(label, url, "ToggleFilters", _icon("img_filters"), Folder=False)
    if _filters_on():
        site.add_dir("Categories", BASE + "#nav-categories", "Categories", _icon("img_cat"))
        site.add_dir("Websites", BASE + "#nav-camsites", "Websites", _icon("img_cat"))


def _show_items(root, url, paginate=True):
    count = 0
    for item in _cards(root, url):
        count += 1
        if item["kind"] == "model":
            site.add_dir(item["model"], item["url"], "List", item["image"] or _icon("img_models"))
            continue
        title = " - ".join(value for value in (item["model"], item["website"], item["date"]) if value)
        lookup = _route("LookupInfo", item["url"], channel=item["website"], section=item["category"])
        related = _route("Related", item["url"])
        context = [("[COLOR hotpink]Lookup Info[/COLOR]", "RunPlugin({})".format(lookup)),
                   ("[COLOR hotpink]Related Videos[/COLOR]", "RunPlugin({})".format(related))]
        description = "[CR]".join(value for value in (
            "Model: " + item["model"], "Website: " + item["website"] if item["website"] else "",
            "Category: " + item["category"] if item["category"] else "", item["date"]) if value)
        site.add_download_link(title, item["url"], "Playvid", item["image"] or _icon("img_player"),
                               description, duration=item["duration"], contextm=context)
    following = _next_page(root, url) if paginate else ""
    if following:
        number = re.search(r"/(\d+)$", parse.urlsplit(following).path)
        label = "Next Page..." + (" ({})".format(number.group(1)) if number else "")
        site.add_dir(label, following, "List", _icon("img_next"))
    return count


def _filter_links(root, element_id, url):
    panel = _find(root, element_id=element_id)
    seen = set()
    if panel is not None:
        for anchor in panel.walk("a"):
            target = _site_url(anchor.attrs.get("href", ""), url)
            name = anchor.text()
            if target and name and target not in seen:
                seen.add(target)
                yield name, target


def _directory(element_id):
    page = _get(BASE)
    if not page:
        utils.notify(NAME, "Unable to load filters")
    else:
        entries = list(_filter_links(_document(page), element_id, BASE))
        for name, target in entries:
            site.add_dir(name, target, "List", _icon("img_tags" if element_id == "nav-tags" else "img_cat"))
        if not entries:
            utils.notify(NAME, "No filters found")
    utils.eod()


def _lookup_links(root, url, category="", website=""):
    entries = []
    heading = _find(root, "h1")
    if heading is not None:
        for anchor in heading.walk("a"):
            target = _site_url(anchor.attrs.get("href", ""), url)
            if _kind(target) == "model":
                entries.append(("Model", anchor.text(), target))
        if not website:
            match = re.search(r"\s-\s(.+?)\s-\s\d{4}-\d{2}-\d{2}", heading.text())
            if match:
                website = match.group(1).strip()
    for kind, label in (("website", website), ("category", category)):
        if label:
            entries.append((kind.title(), label, BASE + "/{}/{}".format(kind, parse.quote(label, safe=""))))
    # Do not collect model/category/tag links from the related-video grid.
    caption = _find(root, cls="video-caption")
    if caption is not None:
        for anchor in caption.walk("a"):
            target = _site_url(anchor.attrs.get("href", ""), url)
            if _path(target).startswith("/tag/") and anchor.text():
                entries.append(("Tag", anchor.text(), target))
    unique = []
    seen = set()
    for kind, label, target in entries:
        if target not in seen and label:
            seen.add(target)
            unique.append((kind, label, target))
    return unique


def _related_endpoint(root, url):
    container = _find(root, element_id="related-videos")
    if container is None:
        return ""
    target = _site_url(container.attrs.get("data-related-url", ""), url)
    if not target:
        return ""
    parts = parse.urlsplit(target)
    query = parse.parse_qsl(parts.query, keep_blank_values=True)
    query = [(key, value) for key, value in query if key != "type"] + [("type", "all")]
    return parse.urlunsplit(parts._replace(query=parse.urlencode(query)))


def _related_payload(root, url):
    endpoint = _related_endpoint(root, url)
    if not endpoint:
        return {}
    # The site generates related recommendations asynchronously. Wait briefly,
    # with a bounded number of calls rather than leaving Kodi busy indefinitely.
    for attempt in range(3):
        raw = _get(endpoint, referer=url, ajax=True)
        try:
            payload = json.loads(raw)
        except (ValueError, TypeError):
            return {}
        if isinstance(payload, dict) and payload.get("ready"):
            return payload
        if not raw or xbmc.Monitor().abortRequested():
            break
        if attempt < 2:
            xbmc.sleep(500)
    return {}


def _web_url(raw, base):
    if not raw or "_files/" in parse.unquote(raw):
        return ""
    target = _absolute(raw, base)
    try:
        parts = parse.urlsplit(target)
        if (parts.scheme in ("http", "https") and parts.hostname and
                parts.username is None and parts.password is None and parts.port in (None, 80, 443)):
            return target
    except ValueError:
        pass
    return ""


def _is_media_url(target):
    # A signed path can contain a trailing slash after .mp4; preserve it.
    return bool(re.search(r"\.(?:mp4|m3u8)(?:/|\?|$)", target or "", re.I))


def _js_literal(value):
    value = html.unescape(value or "").replace(r"\/", "/")
    return re.sub(r"\\(?:u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2}))",
                  lambda match: chr(int(match.group(1) or match.group(2), 16)), value)


def _javascript(root):
    for node in root.walk("script"):
        raw = "".join(child for child in node.children if isinstance(child, str))
        if not raw:
            continue
        yield _js_literal(raw)
        if re.search(r"eval\(function\(p,a,c,k,e,", raw):
            try:
                from resources.lib import jsunpack
                yield _js_literal(jsunpack.unpack(raw))
            except Exception:
                pass


def _vidara_filecode(url):
    parts = parse.urlsplit(url)
    if parts.hostname not in ("vidara.to", "www.vidara.to", "vidara.so", "www.vidara.so"):
        return ""
    match = re.fullmatch(r"/(?:[ev]/)?([a-zA-Z0-9_-]{6,64})/?", parts.path)
    return match.group(1) if match else ""


def _upns_media_id(embed):
    try:
        parts = parse.urlsplit(embed)
        if (parts.scheme not in ("http", "https") or parts.hostname != "videosh.upns.live" or
                parts.username is not None or parts.password is not None or
                parts.port not in (None, 80, 443)):
            return ""
        # These embeds carry the file ID in the fragment, followed by player
        # options such as &ua=1. Options are not part of the API's file ID.
        media_id = parse.unquote(parts.fragment.split("&", 1)[0])
        return media_id if re.fullmatch(r"[A-Za-z0-9]{4,64}", media_id) else ""
    except ValueError:
        return ""


def _resolver_embed_url(embed):
    filecode = _vidara_filecode(embed)
    if filecode:
        parts = parse.urlsplit(embed)
        # LiveCamRips uses Vidara's bare /<id> route; StreamixResolver accepts
        # /e/<id> or /v/<id>. Both routes identify the same player filecode.
        return parse.urlunsplit(parts._replace(path="/e/" + filecode))
    return embed


def _embed_urls(root, url):
    primary = _find(root, "iframe", element_id="iframe-video")
    container = _find(root, element_id="video")
    scope = container if container is not None else root
    targets = []

    def add(raw, loose=False):
        target = _web_url(_js_literal(raw), url)
        if not target or _is_media_url(target) or _kind(target):
            return
        parts = parse.urlsplit(target)
        if re.search(r"(?:^|[./_-])(?:ads?|banner|tracking|analytics|promo)(?:[./_-]|$)",
                     parts.hostname + parts.path, re.I):
            return
        if loose and not (_vidara_filecode(target) or _upns_media_id(target) or
                          re.search(r"(?:embed[-/]|/e/|/player|uqload\.)", target, re.I)):
            return
        if target not in targets:
            targets.append(target)

    nodes = [primary] if primary is not None else []
    nodes += [node for node in scope.walk() if node.tag in ("iframe", "embed", "object") and node is not primary]
    for node in nodes:
        marker = " ".join(node.attrs.get(key, "") or "" for key in ("id", "class"))
        if re.search(r"(?:^|[ _-])(?:ads?|banner|tracking|promo)(?:[ _-]|$)", marker, re.I):
            continue
        for key in ("src", "data-src", "data-lazy-src", "data-original", "data-embed-src", "data"):
            add(node.attrs.get(key, ""), loose=container is None and node is not primary)
        inline = node.attrs.get("srcdoc", "")
        if inline:
            for inner in _document(inline).walk("iframe"):
                add(inner.attrs.get("src") or inner.attrs.get("data-src") or "", loose=True)
    for node in scope.walk():
        for key in ("data-embed", "data-embed-url", "data-player-url", "data-iframe-src"):
            add(node.attrs.get(key, ""), loose=True)
        if node.tag == "a":
            add(node.attrs.get("href", ""), loose=True)
    for script in _javascript(root):
        # Read embedded-player literals; never execute page or advertising code.
        script = script.replace(r'\"', '"').replace(r"\'", "'")
        patterns = [r'''<(?:iframe|embed)\b[^>]*\bsrc=["']([^"']+)''',
                    r'''\b(?:iframe|embed|player)(?:_url|_src|Url|Src)\s*[:=]\s*["']([^"']+)''']
        for pattern in patterns:
            for raw in re.findall(pattern, script, re.I):
                add(raw, loose=True)
    return targets


def _direct_sources(root, url):
    container = _find(root, element_id="video") or root
    seen = set()
    for node in container.walk():
        if node.tag not in ("source", "video", "iframe"):
            continue
        for key in ("src", "data-src"):
            target = _web_url(node.attrs.get(key, ""), url)
            if _is_media_url(target) and target not in seen:
                seen.add(target)
                yield target
        if node.tag == "iframe" and node.attrs.get("srcdoc"):
            for target in _direct_sources(_document(node.attrs["srcdoc"]), url):
                if target not in seen:
                    seen.add(target)
                    yield target


def _player_sources(root, url):
    sources = list(_direct_sources(root, url))
    container = _find(root, element_id="video") or root
    for script in _javascript(container):
        if not re.search(r"\b(?:jwplayer|videojs|playerjs|sources|video_url|videoUrl)\b", script, re.I):
            continue
        values = re.findall(r'''["']?(?:file|video_url|videoUrl)["']?\s*[:=]\s*["']([^"']+)["']''', script, re.I)
        for block in re.findall(r'''["']?sources["']?\s*[:=]\s*\[([^\]]{0,8000})\]''', script, re.I | re.S):
            values.extend(re.findall(r'''["']((?:https?:)?//[^"']+)["']''', block, re.I))
        for raw in values:
            target = _web_url(_js_literal(raw), url)
            if _is_media_url(target) and target not in sources:
                sources.append(target)
    return sources


def _play_log(url, stage, host=""):
    video_id = re.search(r"/video/(\d+)", _path(url))
    prefix = "LiveCamRips {}: video={}".format(VERSION, video_id.group(1) if video_id else "unknown")
    if host:
        prefix += " host=" + host
    # Log stages and host names, never signed media URLs, cookies, or tokens.
    utils.kodilog(prefix + " " + stage)


def _resolve_embed(player, embed, url):
    host = parse.urlsplit(embed).hostname or "unknown"
    addon = getattr(utils, "addon", None)
    universal = bool(addon and addon.getSetting("universal_resolvers") == "true")
    try:
        resolver_url = _resolver_embed_url(embed)
        if resolver_url != embed:
            _play_log(url, "resolver_path=normalized", host)
        media = player.resolveurl.HostedMediaFile(resolver_url, include_universal=universal)
        if not media:
            _play_log(url, "resolver=unsupported", host)
            return ""
        source = media.resolve() or ""
        _play_log(url, "resolver={}".format("resolved" if source else "empty"), host)
        return source
    except Exception as exc:
        _play_log(url, "resolver_error=" + type(exc).__name__, host)
        return ""


def _vidara_source(embed, url):
    filecode = _vidara_filecode(embed)
    if not filecode:
        return ""
    parts = parse.urlsplit(embed)
    origin = parse.urlunsplit((parts.scheme, parts.netloc, "", "", ""))
    # Match the player's API request, preserving its options and choosing the
    # baseline codec instead of assuming AV1/HEVC support on a Kodi device.
    query = [(key, value) for key, value in parse.parse_qsl(parts.query, keep_blank_values=True)
             if key != "filecode"]
    endpoint = origin + "/api/stream"
    if query:
        endpoint += "?" + parse.urlencode(query)
    headers = {"User-Agent": utils.USER_AGENT, "Referer": embed, "Origin": origin,
               "Content-Type": "application/json", "Accept": "application/json"}
    data = json.dumps({"filecode": filecode, "device": "web", "codecs": []})
    try:
        # _getHtml accepts a JSON string and uses CuMination's existing
        # transport/cookies. Its uncached route obtains a new signed stream.
        raw = utils._getHtml(endpoint, embed, headers=headers, data=data) or ""
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="replace")
        payload = json.loads(raw)
        source = payload.get("streaming_url", "") if isinstance(payload, dict) else ""
        if isinstance(source, str) and _is_media_url(source):
            # Validate without HTML-unescaping or rewriting the API's signed URL.
            stream = parse.urlsplit(source)
            if (stream.scheme in ("http", "https") and stream.hostname and
                    stream.username is None and stream.password is None and
                    stream.port in (None, 80, 443)):
                _play_log(url, "vidara_api=resolved", parts.hostname)
                return _with_headers(source, origin + "/", origin=origin)
        _play_log(url, "vidara_api=empty", parts.hostname)
    except Exception as exc:
        _play_log(url, "vidara_api_error=" + type(exc).__name__, parts.hostname)
    return ""


def _decode_upns(raw):
    # UPNS uses the encrypted-response format implemented by ResolveURL's
    # KinoGer resolver. Reuse its installed AES library; no new dependency.
    packet = raw.decode("utf-8") if isinstance(raw, bytes) else raw
    packet = packet.strip()
    if len(packet) > 131072:
        raise ValueError("UPNS response too large")
    # Missing files return a plain JSON error rather than encrypted metadata.
    if packet.startswith("{"):
        payload = json.loads(packet)
        return payload if isinstance(payload, dict) else {}
    if (len(packet) > 131072 or len(packet) % 32 or
            not re.fullmatch(r"[0-9a-fA-F]+", packet)):
        raise ValueError("Invalid UPNS response")
    from resolveurl.lib import pyaes
    ciphertext = binascii.unhexlify(packet)
    # Public player protocol constants, shared with the upstream resolver.
    cipher = pyaes.Decrypter(pyaes.AESModeOfOperationCBC(
        b"kiemtienmua911ca", b"1234567890oiuytr"))
    decoded = cipher.feed(ciphertext) + cipher.feed()
    payload = json.loads(decoded.decode("utf-8"))
    return payload if isinstance(payload, dict) else {}


def _upns_source(embed, url):
    media_id = _upns_media_id(embed)
    if not media_id:
        return ""
    parts = parse.urlsplit(embed)
    origin = parse.urlunsplit((parts.scheme, parts.netloc, "", "", ""))
    referer = origin + "/"
    endpoint = origin + "/api/v1/video?" + parse.urlencode({"id": media_id})
    headers = {"User-Agent": utils.USER_AGENT, "Referer": referer, "Origin": origin}
    try:
        # Fresh metadata and media URLs, using the same core transport and
        # cookies as the catalogue. Never execute the host's JavaScript.
        # Read HTTP error bodies too. This also avoids the older core's
        # uninitialized-response error on a Cloudflare-labelled HTTP 404.
        raw = utils._getHtml(endpoint, referer, headers=headers, error=True) or ""
        payload = _decode_upns(raw)
        source = payload.get("source", "")
        if isinstance(source, str) and _is_media_url(source) and not re.search(r"[\r\n]", source):
            stream = parse.urlsplit(source)
            if (stream.scheme in ("http", "https") and stream.hostname and
                    stream.username is None and stream.password is None and
                    stream.port in (None, 80, 443)):
                _play_log(url, "upns_api=resolved", parts.hostname)
                return _with_headers(source, referer, origin=origin)
        _play_log(url, "upns_api={}".format("unavailable" if payload.get("message") else "empty"), parts.hostname)
    except Exception as exc:
        status = getattr(exc, "code", None)
        stage = ("upns_api_http=" + str(status) if isinstance(status, int)
                 else "upns_api_error=" + type(exc).__name__)
        _play_log(url, stage, parts.hostname)
    return ""


def _host_page(embed, referer):
    headers = {"User-Agent": utils.USER_AGENT, "Referer": referer,
               "Accept-Language": "en-US,en;q=0.9"}
    try:
        # Use CuMination's default transport and its existing cookie handling.
        # This avoids adding the explicit SSL handler that failed on Fire TV.
        page = utils._getHtml(embed, referer, headers=headers) or ""
        return page.decode("utf-8", errors="replace") if isinstance(page, bytes) else page
    except Exception:
        return ""


def _with_headers(source, referer, origin=""):
    media, separator, existing = source.partition("|")
    headers = dict(parse.parse_qsl(existing, keep_blank_values=True)) if separator else {}
    keys = {key.lower() for key in headers}
    if "user-agent" not in keys:
        headers["User-Agent"] = utils.USER_AGENT
    if "referer" not in keys:
        headers["Referer"] = referer
    if origin and "origin" not in keys:
        headers["Origin"] = origin
    return media + "|" + parse.urlencode(headers)


@site.register(default_mode=True)
def Main():
    site.add_dir("Latest", BASE, "List", site.image)
    site.add_dir("Models", BASE + "/models", "Models", _icon("img_models"))
    site.add_dir("Search", BASE, "Search", _icon("img_search"))
    site.add_dir("Tags", BASE + "#nav-tags", "Tags", _icon("img_tags"))
    _filter_menu(BASE)
    page = _get(BASE)
    if page:
        _show_items(_document(page), BASE)
    else:
        utils.notify(NAME, "Unable to load front-page videos")
    utils.eod()


@site.register()
def List(url):
    page = _get(url)
    if page:
        root = _document(page)
        _filter_menu(url)
        if not _show_items(root, url):
            utils.notify(NAME, "No results found")
    else:
        utils.notify(NAME, "Unable to load page")
    utils.eod()


@site.register()
def Models(url):
    site.add_dir("Featured", BASE + "/models", "List", _icon("img_models"))
    site.add_dir("#", BASE + "/models/0", "List", _icon("img_models"))
    for letter in string.ascii_uppercase:
        site.add_dir(letter, BASE + "/models/" + letter, "List", _icon("img_models"))
    utils.eod()


@site.register()
def ToggleFilters(url):
    xbmcgui.Window(10000).setProperty(FILTER_PROPERTY, "false" if _filters_on() else "true")
    xbmc.executebuiltin("Container.Refresh")


@site.register()
def Categories(url):
    _directory("nav-categories")


@site.register()
def Websites(url):
    _directory("nav-camsites")


@site.register()
def Tags(url):
    _directory("nav-tags")


def _search_form(root):
    for form in root.walk("form"):
        inputs = list(form.walk("input"))
        field = next((node.attrs.get("name") for node in inputs
                      if node.attrs.get("type", "").lower() == "search" and node.attrs.get("name")), None)
        if not field:
            continue
        fields = {node.attrs["name"]: node.attrs.get("value", "") for node in inputs
                  if node.attrs.get("name") and node.attrs.get("type", "").lower() == "hidden"}
        return _site_url(form.attrs.get("action", "")), field, fields, form.attrs.get("method", "get").lower()
    return "", "", {}, ""


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(BASE, "Search")
        return
    term = str(keyword).strip()
    home = _get(BASE, fresh=True)
    if not term or not home:
        utils.notify(NAME, "Unable to load search form")
        utils.eod()
        return
    action, field, fields, method = _search_form(_document(home))
    if not action or not field:
        utils.notify(NAME, "Search form not found")
        utils.eod()
        return
    fields[field] = term
    if method == "post":
        page = _get(action, referer=BASE, fresh=True, data=fields)
    else:
        parts = parse.urlsplit(action)
        values = parse.parse_qsl(parts.query, keep_blank_values=True) + list(fields.items())
        action = parse.urlunsplit(parts._replace(query=parse.urlencode(values)))
        page = _get(action, referer=BASE, fresh=True)
    if page:
        if not _show_items(_document(page), action):
            utils.notify(NAME, "No results found")
    else:
        utils.notify(NAME, "Unable to load search results")
    utils.eod()


@site.register()
def LookupInfo(url, channel=None, section=None):
    page = _get(url)
    if not page:
        utils.notify(NAME, "Unable to load video information")
        return
    entries = _lookup_links(_document(page), url, section or "", channel or "")
    if not entries:
        xbmcgui.Dialog().ok(NAME + " - Lookup Info", "No information listed")
        return
    labels = ["[COLOR hotpink]{}[/COLOR]  {}".format(kind, label) for kind, label, _ in entries]
    choice = xbmcgui.Dialog().select(NAME + " - Lookup Info", labels)
    if 0 <= choice < len(entries):
        xbmc.executebuiltin("Container.Update({})".format(_route("List", entries[choice][2])))


def _related_listing(url, from_model=False):
    page = _get(url, fresh=True)
    if not page:
        utils.notify(NAME, "Unable to load related videos")
        utils.eod()
        return
    root = _document(page)
    if not from_model:
        models = [entry for entry in _lookup_links(root, url) if entry[0] == "Model"]
        if models:
            site.add_dir("From " + models[0][1], url, "RelatedModel", _icon("img_models"))
    listing = _find(root, element_id="related-list") if not from_model else None
    if listing is None or not list(_cards(listing, url)):
        payload = _related_payload(root, url)
        listing = _document(payload.get("model_html" if from_model else "recommended_html", ""))
    if not _show_items(listing, url, paginate=False):
        utils.notify(NAME, "No related videos found")
    utils.eod()


@site.register()
def Related(url):
    xbmc.executebuiltin("Container.Update({})".format(_route("RelatedList", url)))


@site.register()
def RelatedList(url):
    _related_listing(url)


@site.register()
def RelatedModel(url):
    _related_listing(url, from_model=True)


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    try:
        player.progress.update(30, "[CR]Loading video page[CR]")
        page = _get(url, fresh=True)
        if not page:
            _play_log(url, "video_page=empty")
            utils.notify(NAME, "Unable to load video page")
            return
        root = _document(page)
        sources = _player_sources(root, url)
        if sources:
            _play_log(url, "site_direct_sources={}".format(len(sources)))
            player.play_from_direct_link(_with_headers(sources[0], url))
            return
        embeds = player.bypass_hosters(_embed_urls(root, url))
        _play_log(url, "embed_candidates={}".format(len(embeds)))
        # Try alternatives without opening a chain of host pages or retry loops.
        attempted = []
        for embed in embeds[:2]:
            if player.progress.iscanceled():
                return
            player.progress.update(60, "[CR]Resolving video host[CR]")
            source = _resolve_embed(player, embed, url)
            attempted.append(embed)
            if not source and not player.progress.iscanceled():
                source = _vidara_source(embed, url)
            if not source and not player.progress.iscanceled():
                source = _upns_source(embed, url)
            if source:
                player.play_from_direct_link(source)
                return
        if attempted and not player.progress.iscanceled():
            embed = attempted[0]
            player.progress.update(75, "[CR]Checking fresh host player[CR]")
            host_page = _host_page(embed, url)
            sources = _player_sources(_document(host_page), embed) if host_page else []
            _play_log(url, "host_fallback_sources={}".format(len(sources)), parse.urlsplit(embed).hostname or "")
            if sources:
                player.play_from_direct_link(_with_headers(sources[0], embed))
                return
        if embeds:
            utils.notify(NAME, "No stream resolved; details recorded in the Kodi log")
        else:
            _play_log(url, "iframes={} player_container={}".format(
                len(list(root.walk("iframe"))), _find(root, element_id="video") is not None))
            utils.notify(NAME, "No video player found")
    except Exception as exc:
        _play_log(url, "playback_error=" + type(exc).__name__)
        utils.notify(NAME, "Unable to resolve video; check the Kodi log")
    finally:
        player.progress.close()
