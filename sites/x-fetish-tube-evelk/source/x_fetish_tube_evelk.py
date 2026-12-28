# -*- coding: utf-8 -*-
"""CuMination custom site for https://x-fetish.tube/

Target: CuMination 1.1.200+ / Kodi 19+ / Python 3
Author: EvelK
Version: 1.0.9

Public/free catalogue only. No Premium/Members bypass.
"""

import html as html_lib
import json
import re
import sys
import time
from urllib import parse as urllib_parse
from urllib import request as urllib_request

from kodi_six import xbmc, xbmcgui
from resources.lib import utils
from resources.lib.customsite import CustomSite
from resources.lib.decrypters.kvsplayer import kvs_decode

AUTHOR = "EvelK"
VERSION = "1.0.9"
CUSTOM_NAME = "x_fetish_tube_evelk"
BASE_URL = "https://x-fetish.tube/"
VIDEOS_URL = BASE_URL + "video/"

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
    utils.kodilog("X-Fetish Tube EvelK: {}".format(message))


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
            host == "x-fetish.tube" or host.endswith(".x-fetish.tube")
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


def _fetch(url, referer=BASE_URL, ajax=False, fresh=False):
    if not _trusted(url):
        _log("rejected non-site page URL {}".format(url))
        return ""
    try:
        getter = getattr(utils, "_getHtml", utils.getHtml) if fresh else utils.getHtml
        data = getter(url, referer, headers=_headers(referer, ajax))
        _log("GET {} bytes={} ajax={}".format(url, len(data or ""), ajax))
        return data or ""
    except Exception as exc:
        _log("GET failed {} {}".format(type(exc).__name__, url))
        return ""


def _media_headers(referer):
    return urllib_parse.urlencode({
        "User-Agent": utils.USER_AGENT,
        "Referer": referer,
    })


def _play_headers(media_url, referer):
    headers = {"User-Agent": utils.USER_AGENT, "Referer": referer}
    jar = getattr(utils, "cj", None)
    if jar is not None:
        try:
            request = urllib_request.Request(media_url)
            jar.add_cookie_header(request)
            cookie = request.get_header("Cookie")
            if cookie:
                headers["Cookie"] = cookie
        except Exception:
            pass
    return urllib_parse.urlencode(headers)


def _route(mode, url):
    return sys.argv[0] + "?" + urllib_parse.urlencode({
        "mode": site.get_full_mode(mode), "url": url,
    })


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
        r"<a\b([^>]*\bhref\s*=\s*([\"'])([^\"']*/video/\d+/[^/\"']+[^\"']*)\2[^>]*)>([\s\S]*?)</a>",
        re.I,
    )
    for match in anchor_re.finditer(page_html or ""):
        attrs, href, body = match.group(1), match.group(3), match.group(4)
        url = _absolute(href, base)
        if not _trusted(url) or url in seen:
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


def _add_videos(page_html, base):
    videos = _video_candidates(page_html, base)
    for item in videos:
        site.add_download_link(
            item["label"], item["url"], "Playvid",
            item["thumb"] or _site_icon("img_video", "img_cat"), item["title"],
            contextm=[
                ("[COLOR white]Lookup Info[/COLOR]",
                 "RunPlugin({})".format(_route("LookupInfo", item["url"]))),
                ("[COLOR white]Related Videos[/COLOR]",
                 "Container.Update({})".format(_route("RelatedVideos", item["url"]))),
            ],
        )
    return len(videos)


def _metadata_links(page_html, page_url, kind):
    """Read the labelled fields on this video, excluding related cards."""
    # CSS selectors such as .thumb--categories:hover contain the same
    # word and colon as the real label. Ignore non-visible source content.
    region = re.sub(r"<(script|style)\b[^>]*>[\s\S]*?</\1\s*>",
                    "", page_html or "", flags=re.I)
    region = re.sub(r"<!--[\s\S]*?-->", "", region)
    region = re.split(r"\bRelated Videos\b", region, maxsplit=1, flags=re.I)[0]
    # Prefer the site's actual media-info labels and delimit each metadata
    # row by the next label, rather than matching incidental text elsewhere.
    labels = [m for m in re.finditer(
        r"<span\b([^>]*)>([\s\S]*?)</span\s*>", region, re.I
    ) if "media-info__label" in _attr(m.group(1), "class").split()]
    marker = next((m for m in labels if _clean(m.group(2)).rstrip(":").strip().lower() == kind.lower()), None)
    if marker:
        end = next((m.start() for m in labels if m.start() > marker.start()), len(region))
        tail = region[marker.end():end]
    else:
        marker = re.search(r"\b{}\s*:".format(re.escape(kind)), region, re.I)
        if not marker:
            return []
        tail = region[marker.end():]
        stop = re.search(r"\b(?:Models|Categories|Tags|Comments|Related Videos)\s*:", tail, re.I)
        if stop:
            tail = tail[:stop.start()]
    found = []
    seen = set()
    for m in re.finditer(r"<a\b([^>]*)>([\s\S]*?)</a>", tail[:16000], re.I):
        href = _attr(m.group(1), "href")
        if not href or href.startswith("#"):
            continue
        target = _absolute(href, page_url)
        path = urllib_parse.urlsplit(target).path.lower()
        if not _trusted(target) or not path.startswith("/{}/".format(kind.lower())):
            continue
        name = _attr(m.group(1), "title") or _clean(m.group(2))
        if name and target not in seen:
            seen.add(target)
            found.append((name, target))
    return found


def _related_html(page_html):
    heading = re.search(r"\bRelated Videos\b", page_html or "", re.I)
    return page_html[heading.end():] if heading else ""


def _page_number(url):
    parsed = urllib_parse.urlsplit(url)
    query = urllib_parse.parse_qs(parsed.query)
    for key in ("page", "from"):
        if query.get(key) and query[key][0].isdigit():
            return int(query[key][0])
    match = re.search(r"/(\d+)/?$", parsed.path)
    return int(match.group(1)) if match else 1


def _numbered_pages(page_html, current_url):
    """Read real page links, including numeric links inside nested spans."""
    page_html = page_html or ""
    # The video grid has a pagination-holder; the sidebars have unrelated
    # Show More links. Prefer the holder when the site's template supplies it.
    holders = re.findall(
        r'<div\b[^>]*\bclass\s*=\s*["\'][^"\']*\bpagination-holder\b[^"\']*["\'][^>]*>([\s\S]*?)</div>',
        page_html, re.I,
    )
    region = "\n".join(holders) if holders else page_html
    pages = {}
    for anchor in re.finditer(r"<a\b([^>]*)>([\s\S]*?)</a>", region, re.I):
        label = _clean(anchor.group(2))
        href = _attr(anchor.group(1), "href")
        if not href or not label.isdigit():
            continue
        target = _absolute(href, current_url)
        if _trusted(target) and int(label) > 0:
            pages.setdefault(int(label), target)
    pages.setdefault(_page_number(current_url), current_url)
    return sorted(pages.items())


def _next_page(page_html, current_url):

    # Prefer rel=next / next-class links.
    patterns = (
        r"<a\b[^>]*\brel\s*=\s*([\"'])next\1[^>]*\bhref\s*=\s*([\"'])(.*?)\2",
        r"<a\b[^>]*\bclass\s*=\s*([\"'])[^\"']*\bnext\b[^\"']*\1[^>]*\bhref\s*=\s*([\"'])(.*?)\2",
    )
    for pattern in patterns:
        m = re.search(pattern, page_html or "", re.I | re.S)
        if m:
            candidate = _absolute(m.group(3), current_url)
            if _trusted(candidate):
                return candidate

    # X-fetish exposes numbered path pagination such as /video/2/.
    current_num = _page_number(current_url)
    larger = [(n, u) for n, u in _numbered_pages(page_html, current_url) if n > current_num]
    return larger[0][1] if larger else ""


def _add_page_selector(page_html, url):
    if len(_numbered_pages(page_html, url)) > 1:
        site.add_dir("[COLOR white]Select Page... (Page {})[/COLOR]".format(_page_number(url)),
                     url, "SelectPage", _site_icon("img_next", "img_cat"), Folder=False)


def _show_video_page(page_html, url):
    _add_page_selector(page_html, url)
    count = _add_videos(page_html, url)
    next_url = _next_page(page_html, url)
    if next_url and next_url != url:
        site.add_dir("[COLOR hotpink]Next Page...[/COLOR]", next_url, "List", _site_icon("img_next", "img_cat"))
    return count


def _list(url):
    page_html = _fetch(url, BASE_URL)
    if not page_html:
        utils.notify("X-Fetish Tube", "Unable to load page")
        utils.eod()
        return
    count = _show_video_page(page_html, url)
    if not count:
        utils.notify("X-Fetish Tube", "No public videos found")
    utils.eod()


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


def _kvs_real_url(value, license_code):
    """Use the same KVS URL decoder as CuMination's existing sites."""
    if not value.startswith("function/0/"):
        return value
    if not license_code:
        return ""
    try:
        return kvs_decode(value, license_code)
    except (IndexError, ValueError, TypeError):
        return ""


def _extract_sources(page_html, page_url):
    """Resolve common KVS/HTML5 public player source patterns."""
    sources = []
    seen = set()

    def add(raw, label="", license_code=""):
        raw = _decode_js(raw)
        if raw.startswith("function/0/"):
            raw = _kvs_real_url(raw, license_code)
        if not raw:
            return
        url = _absolute(raw, page_url)
        if not url.startswith(("http://", "https://")):
            return
        if url in seen:
            return
        # Do not treat obvious thumbnails/assets as streams.
        low = urllib_parse.urlsplit(url).path.lower()
        if any(low.endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".gif", ".webp")):
            return
        if "/get_file/" in low and "v-acctoken=" in url and "rnd=" not in url:
            url += ("&" if "?" in url else "?") + "rnd={}".format(int(time.time() * 1000))
        seen.add(url)
        sources.append((_source_rank(url, label), url, label))

    # KVS stores its playable URLs in flashvars. The function/0/ form has a
    # deliberately scrambled path; a plain URL regex finds its scrambled
    # inner URL, which the media server rejects with 403.
    fields = {}
    for m in re.finditer(
        r"[\"']?(license_code|video_(?:alt_)?url\d*(?:_text)?)[\"']?\s*[:=]\s*([\"'])(.*?)\2",
        page_html or "", re.I | re.S,
    ):
        fields[m.group(1).lower()] = m.group(3)
    license_code = _decode_js(fields.get("license_code", ""))
    for key, value in fields.items():
        if not re.fullmatch(r"video_(?:alt_)?url\d*", key):
            continue
        if "/get_file/" in value or value.startswith(("http://", "https://")):
            add(value, _decode_js(fields.get(key + "_text", "")), license_code)
    if sources:
        return sorted(sources, key=lambda item: item[0], reverse=True)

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
        r"[\"']?(video(?:_alt)?_url(?:_\d+)?)[\"']?\s*[:=]\s*([\"'])(.*?)\2",
        page_html or "", re.I | re.S,
    ):
        if not m.group(3).startswith("function/0/"):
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
        # This literal can be embedded inside an obfuscated KVS value.
        if "function/0/" not in page_html[max(0, m.start() - 14):m.start()]:
            add(m.group(2), "")

    return sorted(sources, key=lambda item: item[0], reverse=True)


def _working_stream(sources, page_url):
    """Use a one-byte media request to avoid handing Kodi a rejected URL."""
    for rank, media_url, _ in sources[:6]:
        try:
            request = urllib_request.Request(media_url, headers={
                "User-Agent": utils.USER_AGENT,
                "Referer": page_url,
                "Range": "bytes=0-0",
            })
            with utils.urlopen(request, timeout=10) as response:
                if response.getcode() in (200, 206):
                    response.read(1)
                    _log("stream check succeeded quality={}".format(rank or "unknown"))
                    return media_url
        except Exception as exc:
            code = getattr(exc, "code", type(exc).__name__)
            _log("stream check failed quality={} status={}".format(rank or "unknown", code))
    return ""


@site.register(default_mode=True)
def Main():
    site.add_dir("[COLOR hotpink]Latest Videos[/COLOR]", VIDEOS_URL, "List", _site_icon("img_video", "img_cat"))
    site.add_dir("[COLOR hotpink]Search Videos[/COLOR]", BASE_URL, "SearchVideos", _site_icon("img_search", "img_cat"))
    site.add_dir("[COLOR hotpink]Models[/COLOR]", BASE_URL + "models/", "Models", _site_icon("img_models", "img_cat"))
    # The website's front page only previews its video grid. Enter the full
    # video listing directly, where all cards and numbered pages are supplied.
    page_html = _fetch(VIDEOS_URL)
    if page_html:
        _show_video_page(page_html, VIDEOS_URL)
    else:
        utils.notify("X-Fetish Tube", "Unable to load latest videos")
    utils.eod()


@site.register()
def List(url):
    _list(url)


@site.register()
def SelectPage(url):
    page_html = _fetch(url, BASE_URL)
    if not page_html:
        utils.notify("X-Fetish Tube", "Unable to load page selection")
        return
    current = _page_number(url)
    pages = _numbered_pages(page_html, url)
    labels = ["Page {}{}".format(number, " (Current)" if number == current else "")
              for number, _ in pages]
    index = xbmcgui.Dialog().select("X-Fetish Tube - Select Page", labels)
    if 0 <= index < len(pages) and pages[index][0] != current:
        xbmc.executebuiltin("Container.Update({})".format(_route("List", pages[index][1])))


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
    utils.notify("X-Fetish Tube", "No video results found")
    utils.eod()


@site.register()
def LookupInfo(url):
    page_html = _fetch(url, BASE_URL)
    if not page_html:
        utils.notify("X-Fetish Tube", "Unable to load video information")
        return

    labels, destinations = [], []
    for kind, heading in (("models", "Models"), ("categories", "Categories"), ("tags", "Tags")):
        labels.append("[B]" + heading + "[/B]")
        destinations.append(None)
        links = _metadata_links(page_html, url, kind)
        if links:
            for name, target in links:
                labels.append("    " + name)
                destinations.append(target)
        else:
            labels.append("    None listed")
            destinations.append(None)

    while True:
        index = xbmcgui.Dialog().select("X-Fetish Tube - Lookup Info", labels)
        if index < 0 or index >= len(destinations):
            return
        if destinations[index]:
            xbmc.executebuiltin("Container.Update({})".format(_route("List", destinations[index])))
            return


@site.register()
def RelatedVideos(url):
    page_html = _fetch(url, BASE_URL)
    count = _add_videos(_related_html(page_html), url) if page_html else 0
    if not count:
        utils.notify("X-Fetish Tube", "No related videos found")
    utils.eod()


@site.register()
def Models(url):
    page_html = _fetch(url, BASE_URL)
    if not page_html:
        utils.eod()
        return
    seen = set()
    count = 0
    for m in re.finditer(
        r"<a\b([^>]*\bhref\s*=\s*([\"'])([^\"']*/models/[^\"']+)\2[^>]*)>([\s\S]*?)</a>",
        page_html, re.I,
    ):
        attrs, href, body = m.group(1), m.group(3), m.group(4)
        model_url = _absolute(href, url)
        path = urllib_parse.urlsplit(model_url).path.rstrip("/")
        # Filter and sort links share /models/ but lead to empty pages here.
        if (not _trusted(model_url) or model_url in seen or
                not re.fullmatch(r"/models/[^/]+", path) or
                path.split("/")[-1].isdigit()):
            continue
        name = _attr(attrs, "title")
        if not name:
            am = re.search(r"<img\b[^>]*\balt\s*=\s*([\"'])(.*?)\1", body, re.I | re.S)
            name = html_lib.unescape(am.group(2)).strip() if am else ""
        if not name:
            name = _clean(body)
        if not name:
            name = path.split("/")[-1].replace("-", " ").title()
        site.add_dir(name, model_url, "List", _image_from(body, url) or _site_icon("img_models", "img_cat"))
        seen.add(model_url)
        count += 1
    next_url = _next_page(page_html, url)
    if next_url:
        site.add_dir("[COLOR hotpink]Next Page...[/COLOR]", next_url, "Models", _site_icon("img_next", "img_cat"))
    if not count:
        utils.notify("X-Fetish Tube", "No models parsed")
    utils.eod()


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    player.progress.update(20, "[CR]Loading X-Fetish Tube page[CR]")
    page_html = _fetch(url, BASE_URL, fresh=True)
    if not page_html:
        utils.notify("X-Fetish Tube", "Unable to load video page")
        try:
            player.progress.close()
        except Exception:
            pass
        return

    player.progress.update(60, "[CR]Resolving public stream[CR]")
    sources = _extract_sources(page_html, url)
    _log("playback sources={}".format(
        ",".join(str(rank or "?") for rank, _, _ in sources) if sources else "<none>"
    ))
    if not sources:
        utils.notify("X-Fetish Tube", "No public stream source found - check kodi.log")
        try:
            player.progress.close()
        except Exception:
            pass
        return

    stream = _working_stream(sources, url)
    if not stream:
        video_id = re.search(r"/video/(\d+)/", urllib_parse.urlsplit(url).path)
        if video_id:
            embed_url = BASE_URL + "embed/{}".format(video_id.group(1))
            embed_html = _fetch(embed_url, url, fresh=True)
            if embed_html:
                stream = _working_stream(_extract_sources(embed_html, embed_url), embed_url)
                if stream:
                    url = embed_url
    if not stream:
        utils.notify("X-Fetish Tube", "Media server rejected all public streams")
        try:
            player.progress.close()
        except Exception:
            pass
        return
    stream = "{}|{}".format(stream, _play_headers(stream, url))
    player.progress.update(90, "[CR]Playing video[CR]")
    player.play_from_direct_link(stream)
