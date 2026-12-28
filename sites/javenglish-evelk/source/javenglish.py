# -*- coding: utf-8 -*-
"""CuMination custom site: JAVEnglish.cc"""

import re
from html import unescape
from six.moves import urllib_parse
from kodi_six import xbmc

from resources.lib import basics, favorites, utils
from resources.lib.adultsite import AdultSite

AUTHOR = 'EvelK'
NAME = 'javenglish_evelk'
VERSION = '1.0.2'

TITLE, IMAGE, ABOUT, BASE_URL = favorites.get_custom_data(AUTHOR, NAME)
TITLE = TITLE or 'JAVEnglish'
BASE_URL = BASE_URL or 'https://javenglish.cc/'
if not BASE_URL.endswith('/'):
    BASE_URL += '/'

SITE_ID = 'custom_{}_by_{}'.format(NAME, AUTHOR)
site = AdultSite(SITE_ID, '[COLOR hotpink]{}[/COLOR]'.format(TITLE), BASE_URL, None, ABOUT)
site.custom = True
site.image = basics.cum_image(IMAGE, True) if IMAGE else ''

HOSTER_NAMES = {
    'emturbovid.com': 'StreamTV',
    'streamtape.com': 'StreamST',
    'voe.sx': 'StreamVOE',
    'doodstream.com': 'StreamDS',
}

IMAGE_USER_AGENT = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                    'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36')


def _abs(url, base=None):
    if not url:
        return ''
    url = unescape(url).strip()
    return urllib_parse.urljoin(base or site.url, url)


def _clean(value):
    if not value:
        return ''
    value = unescape(value)
    value = re.sub(r'<[^>]+>', ' ', value)
    value = re.sub(r'\s+', ' ', value).strip()
    try:
        return utils.cleantext(value)
    except Exception:
        return value



def _attr(fragment, name):
    if not fragment:
        return ''
    m = re.search(r'(?<![\w:-]){}\s*=\s*(["\'])(.*?)\1'.format(re.escape(name)), fragment, re.I | re.S)
    return unescape(m.group(2)).strip() if m else ''

def _anchor_rows(html):
    """Yield (absolute href, visible text, raw attrs, body) for anchors."""
    for match in re.finditer(r'<a\b([^>]*)>(.*?)</a>', html or '', re.I | re.S):
        attrs, body = match.group(1), match.group(2)
        href = _attr(attrs, 'href')
        if not href:
            continue
        yield _abs(href), _clean(body), attrs, body


def _image_from(fragment):
    if not fragment:
        return ''
    # Prefer the actual thumbnail to placeholder src values and unrelated images.
    image_tags = re.findall(r'<(?:img|source)\b[^>]*>', fragment, re.I | re.S)
    if not image_tags and '<' not in fragment:
        image_tags = ['<img ' + fragment + '>']
    for tag in image_tags:
        for attr in ('data-lazy-src', 'data-src', 'data-original', 'data-thumb',
                     'data-poster', 'data-lazy-srcset', 'data-srcset', 'srcset',
                     'poster', 'src'):
            value = _attr(tag, attr)
            if attr.endswith('srcset'):
                value = value.split(',')[0].strip().split(' ')[0]
            if value and not value.lower().startswith(('data:', 'javascript:', 'blob:')):
                return _abs(value)

    # Several themes put the poster in an enclosing div instead of an img tag.
    tags = re.findall(r'<[^>]+>', fragment, re.I | re.S)
    if not tags and '<' not in fragment:
        tags = ['<div ' + fragment + '>']
    for tag in tags:
        for attr in ('data-bg', 'data-background', 'data-background-image',
                     'data-image', 'data-thumb', 'data-src', 'poster'):
            value = _attr(tag, attr)
            if value and not value.lower().startswith(('data:', 'javascript:', 'blob:')):
                return _abs(value)
        style = _attr(tag, 'style')
        match = re.search(r'background(?:-image)?\s*:\s*url\(\s*["\']?([^"\')]+)', style, re.I)
        if match:
            return _abs(match.group(1))
    return ''


def _fallback_title(url):
    path = urllib_parse.urlparse(url).path.rstrip('/')
    slug = path.split('/')[-1] if path else 'Video'
    return urllib_parse.unquote(slug).replace('-', ' ').strip().title()


def _extract_videos(html):
    """Return unique (url, title, image, duration) tuples from a listing block."""
    results = {}
    order = []
    source = html or ''
    anchor_re = re.compile(r'<a\b([^>]*)>(.*?)</a>', re.I | re.S)
    for match in anchor_re.finditer(source):
        attrs, body = match.group(1), match.group(2)
        raw_url = _attr(attrs, 'href')
        if not raw_url:
            continue
        url = _abs(raw_url)
        path = urllib_parse.urlparse(url).path.lower()
        if '/video/' not in path or '/video/actor/' in path:
            continue
        if path.rstrip('/') in ('/video',):
            continue

        title = ''
        title_attr = _attr(attrs, 'title')
        if title_attr:
            title = _clean(title_attr)
        if not title:
            img_tag = re.search(r'<img\b[^>]*>', body, re.I | re.S)
            if img_tag:
                image_alt = _attr(img_tag.group(0), 'alt') or _attr(img_tag.group(0), 'title')
                if image_alt:
                    title = _clean(image_alt)
        visible = _clean(body)
        if not title and visible:
            title = visible
        if not title:
            title = _fallback_title(url)

        # Some themes split image and title into separate anchors. Look around the link too.
        around = source[max(0, match.start() - 1000):min(len(source), match.end() + 1000)]
        image = _image_from(body) or _image_from(attrs) or _image_from(around)
        duration = ''
        dm = re.search(r'(?:duration|time)[^>]*>\s*([0-9]{1,2}:[0-9]{2}(?::[0-9]{2})?)\s*<', around, re.I | re.S)
        if dm:
            duration = dm.group(1)

        if url not in results:
            order.append(url)
            results[url] = [url, title, image, duration]
        else:
            old = results[url]
            if (not old[2]) and image:
                old[2] = image
            # Prefer a real displayed title over the slug fallback.
            if visible and len(visible) > 3:
                old[1] = title
            if not old[3] and duration:
                old[3] = duration
    return [tuple(results[u]) for u in order]


def _next_page(html, current_url):
    current = urllib_parse.urlparse(current_url)
    current_page = 1
    pm = re.search(r'/page/(\d+)/?', current.path)
    if pm:
        current_page = int(pm.group(1))

    candidates = []
    for href, text, attrs, _ in _anchor_rows(html):
        parsed = urllib_parse.urlparse(href)
        if parsed.netloc and parsed.netloc != current.netloc:
            continue
        page_match = re.search(r'/page/(\d+)/?', parsed.path)
        if not page_match:
            continue
        page_no = int(page_match.group(1))
        # Prefer an explicit next link, but collect numeric candidates as fallback.
        rel_next = bool(re.search(r'\brel\s*=\s*["\'][^"\']*next', attrs, re.I))
        text_next = text.strip().lower() in ('next', 'next page', '›', '»', '→')
        rank = 0 if (rel_next or text_next) else 1
        if page_no > current_page:
            candidates.append((rank, page_no, href))
    if candidates:
        candidates.sort(key=lambda x: (x[0], x[1]))
        return candidates[0][2]
    return ''


def _taxonomy_items(html, path_fragment):
    out = []
    seen = set()
    for href, text, _, _ in _anchor_rows(html):
        path = urllib_parse.urlparse(href).path.lower()
        if path_fragment not in path or not text:
            continue
        if href in seen:
            continue
        seen.add(href)
        out.append((text, href))
    return out


def _lookup_context(video_url):
    plugin = (utils.addon_sys + '?mode=' + SITE_ID + '.LookupInfo'
              + '&url=' + urllib_parse.quote_plus(video_url))
    return [('[COLOR deeppink]Lookup Info[/COLOR]', 'RunPlugin(' + plugin + ')')]


def _kodi_image_url(image):
    if not image:
        return ''
    # The image CDN denies Kodi's bare HTTP requests. Kodi supports request
    # headers as protocol options appended after a pipe on artwork URLs.
    headers = urllib_parse.urlencode({'Referer': site.url, 'User-Agent': IMAGE_USER_AGENT})
    return image + '|' + headers


def _add_video(url, title, image='', duration=''):
    site.add_download_link(title, url, 'Playvid', _kodi_image_url(image), title,
                           contextm=_lookup_context(url), duration=duration)


def _list_videos(url):
    html = utils.getHtml(url, site.url)
    for video_url, title, image, duration in _extract_videos(html):
        _add_video(video_url, title, image, duration)
    next_url = _next_page(html, url)
    if next_url:
        site.add_dir('Next Page', next_url, 'List', site.img_next)
    utils.eod()


@site.register(default_mode=True)
def Main():
    site.add_dir('[COLOR hotpink]New Releases[/COLOR]', site.url + '?filter=latest', 'List', site.img_movies)
    site.add_dir('[COLOR hotpink]Actress[/COLOR]', site.url + 'actress/', 'Actress', site.img_models)
    site.add_dir('[COLOR hotpink]Studios[/COLOR]', site.url + 'studios/', 'Studios', site.img_cat)
    site.add_dir('[COLOR hotpink]Categories[/COLOR]', site.url + 'categories/', 'Categories', site.img_cat)
    site.add_dir('[COLOR hotpink]Search[/COLOR]', site.url + '?s=', 'Search', site.img_search)
    _list_videos(site.url)


@site.register()
def List(url):
    _list_videos(url)


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(url, 'Search')
        return
    query = urllib_parse.quote_plus(keyword)
    _list_videos(url + query)


@site.register()
def Studios(url):
    html = utils.getHtml(url, site.url)
    for name, target in _taxonomy_items(html, '/studio/'):
        site.add_dir(name, target, 'List', site.img_cat)
    next_url = _next_page(html, url)
    if next_url:
        site.add_dir('Next Page', next_url, 'Studios', site.img_next)
    utils.eod()


@site.register()
def Categories(url):
    html = utils.getHtml(url, site.url)
    for name, target in _taxonomy_items(html, '/category/'):
        site.add_dir(name, target, 'List', site.img_cat)
    next_url = _next_page(html, url)
    if next_url:
        site.add_dir('Next Page', next_url, 'Categories', site.img_next)
    utils.eod()


@site.register()
def Actress(url):
    site.add_dir('[COLOR hotpink]All[/COLOR]', site.url + 'actress/', 'ActressPage', site.img_models)
    for letter in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ':
        site.add_dir(letter, letter, 'ActressLetter', site.img_models)
    utils.eod()


@site.register()
def ActressPage(url):
    html = utils.getHtml(url, site.url)
    for name, target in _taxonomy_items(html, '/video/actor/'):
        site.add_dir(name, target, 'List', site.img_models)
    next_url = _next_page(html, url)
    if next_url:
        site.add_dir('Next Page', next_url, 'ActressPage', site.img_next)
    utils.eod()


def _actress_page_url(page_no):
    if page_no <= 1:
        return site.url + 'actress/'
    return site.url + 'actress/page/{}/'.format(page_no)


def _initial(name):
    m = re.search(r'[A-Za-z]', name or '')
    return m.group(0).upper() if m else ''


def _max_actress_page(html):
    pages = [1]
    for href, _, _, _ in _anchor_rows(html):
        m = re.search(r'/actress/page/(\d+)/?', urllib_parse.urlparse(href).path, re.I)
        if m:
            pages.append(int(m.group(1)))
    return max(pages)


def _page_actresses(page_no, cache):
    if page_no not in cache:
        html = utils.getHtml(_actress_page_url(page_no), site.url)
        cache[page_no] = (html, _taxonomy_items(html, '/video/actor/'))
    return cache[page_no]


def _first_actress_page(letter):
    """Locate the first source page for a letter without loading every page."""
    first_html = utils.getHtml(_actress_page_url(1), site.url)
    if letter == 'A':
        return _actress_page_url(1), first_html
    cache = {1: (first_html, _taxonomy_items(first_html, '/video/actor/'))}
    last_page = _max_actress_page(first_html)
    lo, hi = 1, last_page
    while lo <= hi:
        mid = (lo + hi) // 2
        _, items = _page_actresses(mid, cache)
        initials = [_initial(name) for name, _ in items if _initial(name)]
        if not initials:
            break
        if letter > initials[-1]:
            lo = mid + 1
        else:
            hi = mid - 1
    if lo > last_page:
        return None, None
    page_html, items = _page_actresses(lo, cache)
    if not any(_initial(name) == letter for name, _ in items):
        return None, None
    return _actress_page_url(lo), page_html


@site.register()
def ActressLetter(url):
    letter, separator, page_url = (url or '').partition('|')
    letter = letter.upper()[:1]
    if letter not in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ':
        utils.eod()
        return
    if separator:
        html = utils.getHtml(page_url, site.url)
    else:
        page_url, html = _first_actress_page(letter)
    if not html:
        utils.eod()
        return
    items = _taxonomy_items(html, '/video/actor/')
    for name, target in items:
        if _initial(name) != letter:
            continue
        site.add_dir(name, target, 'List', site.img_models)
    next_url = _next_page(html, page_url)
    if next_url and items and _initial(items[-1][0]) == letter:
        site.add_dir('Next Page', letter + '|' + next_url, 'ActressLetter', site.img_next)
    utils.eod()


def _watch_sources(html):
    scope = html or ''
    start = re.search(r'Watch\s+Sources?', scope, re.I)
    if start:
        scope = scope[start.end():]
        stop = re.search(r'(?:>\s*)?(?:Cast|Studio|Tags)\s*:', scope, re.I)
        if stop:
            scope = scope[:stop.start()]

    sources = {}
    for href, text, _, _ in _anchor_rows(scope):
        host = urllib_parse.urlparse(href).netloc.lower().split(':')[0]
        label = ''
        for domain, friendly in HOSTER_NAMES.items():
            if domain in host:
                label = friendly
                break
        if not label and text.lower().startswith('stream'):
            label = text.strip()
        if not label:
            continue
        base_label = label
        suffix = 2
        while label in sources and sources[label] != href:
            label = '{} {}'.format(base_label, suffix)
            suffix += 1
        sources[label] = href
    return sources


@site.register()
def Playvid(url, name, download=None):
    page = utils.getHtml(url, site.url)
    sources = _watch_sources(page)
    selected = utils.selector('Select Hoster', sources) if sources else None

    vp = utils.VideoPlayer(name, download)
    if selected:
        vp.progress.update(35, '[CR]Loading selected hoster[CR]')
        vp.play_from_link_to_resolve(selected)
        return

    # Fallback for a temporary layout/hoster change: let ResolveURL inspect the
    # complete video page (including the JAVX iframe) rather than failing hard.
    vp.progress.update(35, '[CR]Searching video page[CR]')
    vp.play_from_html(page, url)


def _today_pick_videos(html):
    marker = re.search(r"Today(?:'|’|&(?:#0?39|apos|rsquo);)?s\s+Pick", html or '', re.I)
    if not marker:
        marker = re.search(r"Today(?:'|’|&(?:#0?39|apos|rsquo);)?s\s+Picks", html or '', re.I)
    if not marker:
        return []
    section = (html or '')[marker.end():]
    end = re.search(r'<(?:footer|form)\b|Registration\s+is\s+disabled|Login\s+to\s+JAVENGLISH', section, re.I)
    if end:
        section = section[:end.start()]
    return _extract_videos(section)


def _lookup_entries(html, original_url):
    entries = {}
    for name, target in _taxonomy_items(html, '/video/actor/'):
        entries['Cast - {}'.format(name)] = ('List', target)
    for name, target in _taxonomy_items(html, '/studio/'):
        entries['Studio - {}'.format(name)] = ('List', target)
    for name, target in _taxonomy_items(html, '/category/'):
        entries['Tag - {}'.format(name)] = ('List', target)
    if _today_pick_videos(html):
        entries["Today's Picks"] = ('TodaysPicks', original_url)
    return entries


@site.register()
def LookupInfo(url):
    html = utils.getHtml(url, site.url)
    entries = _lookup_entries(html, url)
    choice = utils.selector('Lookup Info', entries, show_on_one=True)
    if not choice:
        return
    mode, target = choice
    plugin = (utils.addon_sys + '?mode=' + SITE_ID + '.' + mode
              + '&url=' + urllib_parse.quote_plus(target))
    xbmc.executebuiltin('Container.Update({})'.format(plugin))


@site.register()
def TodaysPicks(url):
    html = utils.getHtml(url, site.url)
    for video_url, title, image, duration in _today_pick_videos(html):
        _add_video(video_url, title, image, duration)
    utils.eod()
