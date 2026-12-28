# -*- coding: utf-8 -*-
"""SheeshFans custom site for Cumination. Author: EvelK. Version: 1.0.2.

SPDX-License-Identifier: GPL-3.0-or-later
"""

import hashlib
import html as html_lib
import os
import re
import string
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from email.utils import formatdate
from html.parser import HTMLParser
from http.cookiejar import CookieJar
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen

import xbmc
import xbmcgui
import xbmcplugin
from resources.lib import basics, utils
from resources.lib.customsite import CustomSite


site = CustomSite('EvelK', 'sheeshfans')
BASE = 'https://sheeshfans.com/'
LATEST = BASE + 'latest-updates/'
TAG_PAGE_SIZE = 150
PERIODS = [('All Time', ''), ('This Week', '_week'), ('Today', '_today')]
CATEGORY_SORTS = [('Alphabetically', 'title'),
                  ('Most Viewed', 'avg_videos_popularity'),
                  ('Top Rated', 'avg_videos_rating'), ('Most Videos', 'total_videos')]
KNOWN_BLOCKS = {
    '/latest-updates/': ('list_videos_latest_videos_list', 'post_date'),
    '/top-rated/': ('list_videos_common_videos_list', 'rating'),
    '/most-popular/': ('list_videos_common_videos_list', 'video_viewed'),
    '/categories/': ('list_categories_categories_list', 'title'),
    '/models/': ('list_models_models_list', 'rank'),
    '/playlists/': ('list_playlists_common_playlists_list', 'rating'),
}


def _clean(value):
    return re.sub(r'\s+', ' ', html_lib.unescape(value or '')).strip()


class _Node:
    __slots__ = ('tag', 'attrs', 'children')

    def __init__(self, tag='', attrs=()):
        self.tag, self.attrs, self.children = tag, dict(attrs), []

    def has_class(self, name):
        return name in self.attrs.get('class', '').split()

    def nodes(self, tag=None):
        pending = [self]
        while pending:
            item = pending.pop()
            if tag is None or item.tag == tag:
                yield item
            pending.extend(c for c in reversed(item.children) if isinstance(c, _Node))

    def text(self):
        parts, pending = [], list(reversed(self.children))
        while pending:
            item = pending.pop()
            if isinstance(item, str):
                parts.append(item)
            else:
                pending.extend(reversed(item.children))
        return _clean(' '.join(parts))


class _Document(HTMLParser):
    """Small stdlib parser; ignore scripts, CSS and the large SVG sprite."""
    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
            'link', 'meta', 'param', 'source', 'track', 'wbr'}

    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.root, self.skip = _Node(), None
        self.stack = [self.root]
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attrs):
        if self.skip:
            return
        if tag in ('script', 'style', 'svg'):
            self.skip = tag
            return
        node = _Node(tag, attrs)
        self.stack[-1].children.append(node)
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip:
                self.skip = None
            return
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if not self.skip:
            self.stack[-1].children.append(data)


def _find(root, predicate):
    return next((n for n in root.nodes() if predicate(n)), None)


def _absolute(value):
    value = html_lib.unescape(value or '').strip()
    if not value or value.startswith(('#', 'data:', 'javascript:')):
        return ''
    url = urljoin(BASE, value)
    return url if urlsplit(url).scheme in ('http', 'https') else ''


def _site_link(value, section):
    url = _absolute(value)
    parsed = urlsplit(url)
    path = '/' + section + '/'
    return url if (parsed.hostname in ('sheeshfans.com', 'www.sheeshfans.com')
                   and parsed.path.startswith(path) and parsed.path != path) else ''


def _query(url):
    return dict(parse_qsl(urlsplit(url).query, keep_blank_values=True))


def _with_query(url, **changes):
    parts = urlsplit(url)
    query = _query(url)
    query.update({k: str(v) for k, v in changes.items()})
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ''))


def _async_url(url, block, params=None):
    parts = urlsplit(url)
    path = re.sub(r'/\d+/$', '/', parts.path)
    query = _query(url)
    query.pop('sf_letter', None)
    query.update(params or {})
    query.update(mode='async', function='get_block', block_id=block)
    return urlunsplit((parts.scheme, parts.netloc, path, urlencode(query), ''))


def _request_url(url):
    known = KNOWN_BLOCKS.get(urlsplit(url).path)
    if known:
        query = _query(url)
        return _async_url(url, known[0], {
            'sort_by': query.get('sort_by', known[1]), 'from': query.get('from', '1')})
    return url


def _fetch(url, fresh=False):
    getter = utils._getHtml if fresh else utils.getHtml
    source = getter(url, BASE)
    if isinstance(source, bytes):
        source = source.decode('utf-8', 'replace')
    if not source or 'Unable to access this site.' in source:
        raise ValueError('The website did not return a usable page.')
    return source


def _plugin(mode, url, **params):
    params.update(mode=site.get_full_mode(mode), url=url)
    return utils.addon_sys + '?' + urlencode(params)


def _update(mode, url, **params):
    xbmc.executebuiltin('Container.Update(' + _plugin(mode, url, **params) + ')')


def _error(message):
    utils.notify('SheeshFans', message)


def _image_url(node):
    for image in node.nodes('img'):
        for key in ('data-original', 'data-src', 'data-webp', 'src'):
            value = image.attrs.get(key, '')
            if value and not value.startswith('data:'):
                return _absolute(value)
    return ''


def _image_extension(data):
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return '.webp'
    if data[:3] == b'\xff\xd8\xff':
        return '.jpg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return '.png'
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return '.gif'
    return None


class _Thumbnails:
    """Cache with the actual image extension, including WebP served as .jpg."""
    MAX_AGE = 14 * 86400

    def __init__(self):
        self.path = os.path.join(basics.profileDir, 'thumbnails', site.name)
        os.makedirs(self.path, exist_ok=True)
        # Sweep at most once per day so thumbnail storage stays bounded in age.
        marker = os.path.join(self.path, '.last-clean')
        try:
            now = time.time()
            if not os.path.exists(marker) or now - os.path.getmtime(marker) > 86400:
                for entry in os.scandir(self.path):
                    if entry.is_file() and now - entry.stat().st_mtime > self.MAX_AGE:
                        try:
                            os.remove(entry.path)
                        except OSError:
                            pass
                with open(marker, 'a'):
                    os.utime(marker, None)
        except OSError:
            pass

    def one(self, url):
        if not url:
            return site.image
        prefix = os.path.join(self.path, hashlib.sha256(url.encode('utf-8')).hexdigest())
        for ext in ('.webp', '.jpg', '.png', '.gif'):
            path = prefix + ext
            if os.path.isfile(path) and time.time() - os.path.getmtime(path) < self.MAX_AGE:
                return path
        temp = None
        try:
            headers = {'User-Agent': utils.USER_AGENT, 'Referer': BASE}
            with urlopen(Request(url, headers=headers), timeout=6) as response:
                data = response.read(2 * 1024 * 1024 + 1)
            extension = _image_extension(data)
            if not extension or len(data) > 2 * 1024 * 1024:
                return url
            with tempfile.NamedTemporaryFile(dir=self.path, suffix='.tmp', delete=False) as target:
                temp = target.name
                target.write(data)
            path = prefix + extension
            os.replace(temp, path)
            return path
        except Exception:
            return url
        finally:
            if temp and os.path.exists(temp):
                os.remove(temp)

    def prepare(self, urls):
        unique = list(dict.fromkeys(u for u in urls if u))
        with ThreadPoolExecutor(max_workers=4) as pool:
            return dict(zip(unique, pool.map(self.one, unique)))


def _video_items(root, related=False):
    blocks = [n for n in root.nodes() if n.attrs.get('id', '').startswith('list_videos_')
              and n.attrs.get('id', '').endswith('_items')]
    if related:
        block = next((n for n in blocks if 'related' in n.attrs['id']), None)
    else:
        block = next((n for n in blocks if 'related' not in n.attrs['id']), None)
    if block is None:
        return [], ''
    items, seen = [], set()
    for card in block.children:
        if not isinstance(card, _Node):
            continue
        anchor = next((a for a in card.nodes('a') if _site_link(a.attrs.get('href'), 'video')), None)
        if anchor is None:
            continue
        url = _site_link(anchor.attrs.get('href'), 'video')
        if url in seen:
            continue
        seen.add(url)
        title = _clean(anchor.attrs.get('title'))
        if not title:
            desc = _find(card, lambda n: n.has_class('desc'))
            title = desc.text() if desc is not None else anchor.text()
        duration = _find(card, lambda n: n.has_class('time'))
        quality = _find(card, lambda n: n.has_class('quality'))
        items.append((url, title, _image_url(anchor),
                      duration.text() if duration is not None else '',
                      quality.text() if quality is not None else ''))
    return items, block.attrs['id'][:-6]


def _navigation(root, url, block, mode, section=None):
    pager = _find(root, lambda n: n.attrs.get('id') == block + '_pagination')
    if pager is None:
        return
    nextnode = _find(pager, lambda n: n.has_class('next'))
    anchor = next((a for a in nextnode.nodes('a')), None) if nextnode else None
    if anchor is None:
        return
    params = {}
    for part in anchor.attrs.get('data-parameters', '').split(';'):
        key, sep, value = part.partition(':')
        if sep:
            params[key] = value
    if not any(k.startswith('from') for k in params):
        return
    current = _query(url)
    for key in ('sort_by', 'q', 'section'):
        if key in current:
            params[key] = current[key]
    block = anchor.attrs.get('data-block-id', block)
    nexturl = _async_url(url, block, params)
    page = next((v for k, v in params.items() if k.startswith('from')), '?')
    extra = {'section': section} if section else {}
    site.add_dir('Next Page (' + page + ')', nexturl, mode, site.img_next, **extra)


def _show_videos(url, related=False, menu=False):
    if menu:
        for label, path, mode, icon, section in (
                ('Latest', 'latest-updates/', 'Videos', site.img_movies, None),
                ('Top Rated', 'top-rated/', 'Videos', site.img_star, None),
                ('Most Viewed', 'most-popular/', 'Videos', site.img_movies, None),
                ('Categories', 'categories/', 'Directory', site.img_cat, 'categories'),
                ('Models', 'models/', 'Directory', site.img_models, 'models'),
                ('Playlists', 'playlists/', 'Directory', site.img_favorites, 'playlists'),
                ('Tags', 'tags/', 'Tags', site.img_tags, None),
                ('Search', 'search/', 'Search', site.img_search, None)):
            kwargs = {'section': section} if section else {}
            site.add_dir('[COLOR white]' + label + '[/COLOR]', BASE + path, mode, icon, **kwargs)
    path = urlsplit(url).path
    if not related and not menu and path in ('/top-rated/', '/most-popular/'):
        base = 'rating' if path == '/top-rated/' else 'video_viewed'
        value = _query(url).get('sort_by', base)
        label = next((title for title, suffix in PERIODS if value == base + suffix), 'All Time')
        site.add_dir('[COLOR white]Period: ' + label + ' (change)[/COLOR]', url, 'Filter',
                     site.img_filters, section='period', Folder=False)
    try:
        request = _request_url(url) if not related else url
        root = _Document(_fetch(request)).root
        items, block = _video_items(root, related)
        images = _Thumbnails().prepare(item[2] for item in items) if items else {}
        for link, title, image, duration, quality in items:
            context = [('[COLOR white]Lookup Info[/COLOR]',
                        'RunPlugin(' + _plugin('LookupInfo', link) + ')'),
                       ('[COLOR white]Related Porn Videos[/COLOR]',
                        'Container.Update(' + _plugin('Related', link) + ')')]
            site.add_download_link(title, link, 'Playvid', images.get(image, site.image), title,
                                   duration=duration, quality=quality, contextm=context)
        if not related:
            _navigation(root, request, block, 'Videos')
        if not items:
            _error('No related videos found.' if related else 'No videos found on this page.')
    except Exception as error:
        _error('Unable to load videos. ' + str(error))
    utils.eod()


@site.register(default_mode=True)
def Main():
    # The home page's New Videos section uses the same latest catalogue.
    _show_videos(LATEST, menu=True)


@site.register()
def Videos(url):
    _show_videos(url)


@site.register()
def Related(url):
    _show_videos(url, related=True)


def _directory_items(root, section):
    block = KNOWN_BLOCKS['/' + section + '/'][0]
    container = _find(root, lambda n: n.attrs.get('id') == block + '_items')
    if container is None:
        return [], block
    items, seen = [], set()
    for card in container.children:
        if not isinstance(card, _Node):
            continue
        anchor = next((a for a in card.nodes('a') if _site_link(a.attrs.get('href'), section)), None)
        if anchor is None:
            continue
        link = _site_link(anchor.attrs.get('href'), section)
        if link in seen:
            continue
        seen.add(link)
        title = _clean(anchor.attrs.get('title'))
        if not title:
            name = _find(card, lambda n: any(n.has_class(c) for c in ('name-cat', 'name', 'title')))
            title = name.text() if name is not None else anchor.text()
        count = next((n.text() for n in card.nodes() if n.has_class('box')
                      and re.search(r'\bvideos?\b', n.text(), re.I)), '')
        if section == 'playlists':
            box = _find(card, lambda n: n.has_class('play-box'))
            count = box.text() + ' videos' if box is not None else count
        items.append((link, title, _image_url(anchor), count))
    return items, block


@site.register()
def Directory(url, section):
    if section not in ('categories', 'models', 'playlists'):
        return
    if section == 'categories':
        sort = _query(url).get('sort_by', 'title')
        label = next((title for title, value in CATEGORY_SORTS if sort == value), 'Alphabetically')
        site.add_dir('[COLOR white]Sort: ' + label + ' (change)[/COLOR]', url, 'Filter',
                     site.img_filters, section='category_sort', Folder=False)
    elif section == 'models':
        site.add_dir('[COLOR white]Search Models[/COLOR]', BASE + 'models/', 'ModelSearch',
                     site.img_search, Folder=False)
        if _query(url).get('q'):
            site.add_dir('[COLOR white]All Models[/COLOR]', BASE + 'models/', 'Directory',
                         site.img_models, section='models')
    try:
        request = _request_url(url)
        root = _Document(_fetch(request)).root
        items, block = _directory_items(root, section)
        images = _Thumbnails().prepare(item[2] for item in items) if items else {}
        for link, title, image, count in items:
            label = title + (' [COLOR silver](' + count + ')[/COLOR]' if count else '')
            site.add_dir(label, link, 'Videos', images.get(image, site.image))
        _navigation(root, request, block, 'Directory', section)
        if not items:
            _error('No ' + section + ' found.')
    except Exception as error:
        _error('Unable to load ' + section + '. ' + str(error))
    utils.eod()


@site.register()
def Filter(url, section):
    if section == 'period':
        base = 'rating' if urlsplit(url).path == '/top-rated/' else 'video_viewed'
        selected = utils.dialog.select('Time period', [v[0] for v in PERIODS])
        if selected >= 0:
            _update('Videos', _with_query(url, sort_by=base + PERIODS[selected][1], **{'from': 1}))
    elif section == 'category_sort':
        selected = utils.dialog.select('Sort categories', [v[0] for v in CATEGORY_SORTS])
        if selected >= 0:
            _update('Directory', _with_query(url, sort_by=CATEGORY_SORTS[selected][1], **{'from': 1}),
                    section='categories')
    elif section == 'letter':
        letters = ['#'] + list(string.ascii_uppercase)
        selected = utils.dialog.select('Tags A–Z', letters)
        if selected >= 0:
            _update('Tags', _with_query(BASE + 'tags/', sf_letter=letters[selected], **{'from': 1}))


@site.register()
def ModelSearch(url):
    keyword = utils._get_keyboard(heading='Search models')
    if keyword and keyword.strip():
        _update('Directory', _with_query(BASE + 'models/', q=keyword.strip(), sort_by='rank',
                                        **{'from': 1}), section='models')


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(BASE + 'search/', 'Search')
    elif keyword.strip():
        Videos(_with_query(BASE + 'search/', q=keyword.strip()))


def _tags_for_letter(source, letter):
    headings = list(re.finditer(
        r'<strong\b[^>]*class=["\'][^"\']*\bvx-tags-letter\b[^"\']*["\'][^>]*>(.*?)</strong>',
        source, re.I | re.S))
    for index, heading in enumerate(headings):
        if _clean(heading.group(1)).upper() == letter:
            end = headings[index + 1].start() if index + 1 < len(headings) else source.find('</ul>', heading.end())
            fragment = source[heading.end():end if end >= 0 else len(source)]
            items, seen = [], set()
            for match in re.finditer(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', fragment, re.I | re.S):
                url = _site_link(match.group(1), 'tags')
                if not url or url in seen:
                    continue
                spans = re.findall(r'<span\b[^>]*>(.*?)</span>', match.group(2), re.I | re.S)
                title = _clean(re.sub('<[^>]+>', '', spans[0] if spans else match.group(2)))
                count = _clean(re.sub('<[^>]+>', '', spans[1])) if len(spans) > 1 else ''
                items.append((url, title, count))
                seen.add(url)
            return items
    return []


@site.register()
def Tags(url):
    query = _query(url)
    letter = query.get('sf_letter', 'A').upper()
    if letter not in ['#'] + list(string.ascii_uppercase):
        letter = 'A'
    try:
        page = max(1, int(query.get('from', '1')))
    except ValueError:
        page = 1
    site.add_dir('[COLOR white]A–Z: ' + letter + ' (change)[/COLOR]', url, 'Filter',
                 site.img_filters, section='letter', Folder=False)
    try:
        items = _tags_for_letter(_fetch(BASE + 'tags/'), letter)
        start = (page - 1) * TAG_PAGE_SIZE
        for link, title, count in items[start:start + TAG_PAGE_SIZE]:
            site.add_dir(title + (' [COLOR silver](' + count + ')[/COLOR]' if count else ''),
                         link, 'Videos', site.img_tags)
        if len(items) > start + TAG_PAGE_SIZE:
            site.add_dir('Next Page (' + str(page + 1) + ')',
                         _with_query(BASE + 'tags/', sf_letter=letter, **{'from': page + 1}),
                         'Tags', site.img_next)
        if not items:
            _error('No tags found for ' + letter + '.')
    except Exception as error:
        _error('Unable to load tags. ' + str(error))
    utils.eod()


def _metadata(source):
    root = _Document(source).root
    container = _find(root, lambda n: n.has_class('list-columns'))
    groups = [('Model', 'models'), ('Tags', 'tags'), ('Categories', 'categories')]
    result = []
    for label, section in groups:
        items, seen = [], set()
        for anchor in (container.nodes('a') if container is not None else []):
            link = _site_link(anchor.attrs.get('href'), section)
            if link and link not in seen:
                title = anchor.text()
                if not title:
                    image = next(anchor.nodes('img'), None)
                    title = image.attrs.get('alt', '') if image is not None else ''
                if title:
                    items.append((title, link))
                    seen.add(link)
        if items:
            result.append((label, items))
    return result


@site.register()
def LookupInfo(url):
    try:
        groups = _metadata(_fetch(url))
        labels, links = [], []
        for label, items in groups:
            labels.append('[B]' + label + '[/B]')
            links.append(None)
            for title, link in items:
                labels.append('    ' + title)
                links.append(link)
        if not labels:
            _error('No model, tags or categories found.')
            return
        while True:
            choice = utils.dialog.select('Lookup Info', labels)
            if choice < 0:
                return
            if links[choice]:
                _update('Videos', links[choice])
                return
    except Exception as error:
        _error('Unable to load Lookup Info. ' + str(error))


def _sources(source):
    """Extract only playable sources; preview URLs and player flags are excluded."""
    license_match = re.search(r'''license_code\s*:\s*['"]([^'"]+)''', source)
    license_code = license_match.group(1) if license_match else None
    postfix = re.search(r'''postfix\s*:\s*['"]([^'"]+)''', source)
    fields = dict(re.findall(r'''\b(video(?:_alt)?_url\d*(?:_text)?)\s*:\s*['"]([^'"]+)''', source))
    result = {}
    for key, value in fields.items():
        if key.endswith('_text'):
            continue
        value = html_lib.unescape(value.replace(r'\/', '/').replace(r'\u0026', '&'))
        if '?login' in value:
            continue
        if value.startswith('function/0/'):
            if not license_code:
                continue
            from resources.lib.decrypters.kvsplayer import kvs_decode
            value = kvs_decode(value, license_code)
        value = _absolute(value)
        if not value or not re.search(r'\.(?:mp4|m3u8)(?:[/?#]|$)', value, re.I):
            continue
        label = fields.get(key + '_text', '')
        quality = re.search(r'(?<!\d)(\d{3,4})p?\b', label)
        quality = quality or re.search(r'(?<!\d)(\d{3,4})p', value)
        if not quality and key == 'video_url' and postfix:
            quality = re.search(r'(?<!\d)(\d{3,4})p', postfix.group(1))
        name = '2160p' if label.lower() == '4k' else (quality.group(1) + 'p' if quality else '0p')
        result[name] = value
    return result


def _transport_log(state, **fields):
    # No signed URLs or cookie values in transport diagnostics.
    details = ' '.join('{}={}'.format(key, value) for key, value in fields.items())
    xbmc.log('[SheeshFans 1.0.2] Playback {} {}'.format(state, details), xbmc.LOGINFO)


def _range_info(response, start, end):
    value = response.headers.get('Content-Range', '')
    match = re.fullmatch(r'bytes\s+(\d+)-(\d+)/(\d+)', value.strip(), re.I)
    if not match or response.status != 206:
        return None
    first, last, total = map(int, match.groups())
    if first != start or last != min(end, total - 1) or total <= last:
        return None
    if response.headers.get('Content-Encoding', 'identity').lower() != 'identity':
        return None
    return total


def _prepare_playback(stream, referer, source):
    """Resolve media redirects and check real, nonzero byte-range reads.

    Range is never passed in Kodi's pipe options: Kodi must generate a new
    header for every seek. CookieJar scopes cookies for each probe and again
    for the final destination.
    """
    jar = getattr(utils, 'cj', None)
    if jar is None:
        jar = CookieJar()
    headers = {'User-Agent': utils.USER_AGENT, 'Referer': referer,
               'Accept-Encoding': 'identity'}
    target, seekable = stream, None
    is_mp4 = bool(re.search(r'\.mp4(?:[/?#]|$)', stream, re.I))
    if is_mp4:
        # Match KVS's millisecond cache-buster without rebuilding signed fields.
        if re.search(r'''\brnd\s*:\s*['"]\d+['"]''', source) and 'rnd' not in _query(stream):
            stream += ('&' if '?' in stream else '?') + 'rnd=' + str(int(time.time() * 1000))
            target = stream
        opener = build_opener(HTTPCookieProcessor(jar))
        try:
            request = Request(stream, headers=dict(headers, Range='bytes=0-31'))
            with opener.open(request, timeout=10) as response:
                final = response.geturl()
                content_type = response.headers.get('Content-Type', '').split(';', 1)[0].lower()
                sample = response.read(32)
                media = (content_type.startswith('video/') or
                         (content_type in ('application/octet-stream', 'application/mp4', '')
                          and sample[4:8] in (b'ftyp', b'styp', b'moov')))
                total = _range_info(response, 0, 31)
                status = response.status
                no_ranges = response.headers.get('Accept-Ranges', '').lower() == 'none'
            if not media or urlsplit(final).scheme not in ('http', 'https'):
                raise ValueError('The media probe returned non-video content')
            target = final
            if total and total > 64 and len(sample) == 32:
                offset = min(1024 * 1024, total - 32)
                request = Request(target, headers=dict(headers, Range='bytes={}-{}'.format(offset, offset + 31)))
                with opener.open(request, timeout=10) as response:
                    next_total = _range_info(response, offset, offset + 31)
                    sample = response.read(32)
                    seekable = bool(next_total == total and len(sample) == 32
                                    and response.geturl() == target)
            elif status == 200 or no_ranges:
                seekable = False
            _transport_log('ready', host=urlsplit(target).hostname, status=status,
                           ranges='yes' if seekable else ('no' if seekable is False else 'unknown'),
                           redirected='yes' if target != stream else 'no')
        except Exception as error:
            # A blocked probe is not proof that the playing URL cannot seek.
            _transport_log('probe-unavailable', host=urlsplit(stream).hostname,
                           reason=type(error).__name__)
    options = {'User-Agent': utils.USER_AGENT, 'Referer': referer,
               'acceptencoding': 'identity'}
    request = Request(target)
    jar.add_cookie_header(request)
    cookie = request.get_header('Cookie')
    if cookie:
        options['Cookie'] = cookie
        # Cookies belong to the resolved destination, including on later seeks.
        options['redirect-limit'] = '0'
    if seekable is True:
        options['seekable'] = '1'
    elif seekable is False:
        options['seekable'] = '0'
        _error('This video server did not return seekable data. Seeking is disabled to prevent a freeze.')
    return target + '|' + urlencode(options, quote_via=quote)


def _ffmpeg_cookies(target):
    """Use FFmpeg's cookie store, which retains domain and path restrictions."""
    jar = getattr(utils, 'cj', None)
    lines = []
    if jar is None:
        return ''
    for cookie in jar:
        scoped = CookieJar()
        scoped.set_cookie(cookie)
        request = Request(target)
        scoped.add_cookie_header(request)
        if not request.get_header('Cookie'):
            continue
        fields = ['{}={}'.format(cookie.name, cookie.value),
                  'domain=' + (cookie.domain or urlsplit(target).hostname),
                  'path=' + (cookie.path or '/')]
        if cookie.secure:
            fields.append('secure')
        if cookie.expires:
            fields.append('expires=' + formatdate(cookie.expires, usegmt=True))
        lines.append('; '.join(fields))
    return '\n'.join(lines)


def _play_ffmpegdirect(prepared, name):
    """Route MP4 I/O and seeking through libavformat rather than Kodi cURL."""
    handle = int(sys.argv[1])
    if not xbmc.getCondVisibility('System.HasAddon(inputstream.ffmpegdirect)'):
        _error('Enable InputStream FFmpeg Direct in Kodi under Add-ons > VideoPlayer InputStream, then retry.')
        if handle >= 0:
            xbmcplugin.setResolvedUrl(handle, False, xbmcgui.ListItem())
        return False
    target, _, pipe = prepared.partition('|')
    headers = dict(parse_qsl(pipe, keep_blank_values=True))
    # FFmpeg Direct maps these options differently from Kodi's cURL path.
    headers.pop('acceptencoding', None)
    headers.pop('redirect-limit', None)
    headers.pop('Cookie', None)
    headers['!Accept-Encoding'] = 'identity'
    cookies = _ffmpeg_cookies(target)
    # Supplying an empty cookie store also prevents a fallback to Kodi's
    # separate cookie cache when the Python session has no matching cookies.
    headers['cookies'] = cookies
    resolved = target + '|' + urlencode(headers, quote_via=quote)
    item = xbmcgui.ListItem(label=name, path=resolved)
    item.setProperty('inputstream', 'inputstream.ffmpegdirect')
    item.setProperty('inputstream.ffmpegdirect.open_mode', 'ffmpeg')
    item.setProperty('inputstream.ffmpegdirect.is_realtime_stream', 'false')
    item.setProperty('IsPlayable', 'true')
    item.setProperty('script.trakt.exclude', '1')
    item.setMimeType('video/mp4')
    item.setContentLookup(False)
    item.getVideoInfoTag().setTitle(name)
    image = xbmc.getInfoImage('ListItem.Thumb')
    item.setArt({'thumb': image, 'icon': image or 'DefaultVideo.png'})
    _transport_log('engine', backend='inputstream.ffmpegdirect', open_mode='ffmpeg', vod='yes')
    if handle < 0:
        xbmc.Player().play(resolved, item)
    else:
        xbmcplugin.setResolvedUrl(handle, True, item)
    return True


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    try:
        player.progress.update(25, '[CR]Loading video page[CR]')
        # Stream tokens expire: obtain the page afresh on every playback attempt.
        source = _fetch(url, fresh=True)
        sources = _sources(source)
        if not sources:
            _error('No playable stream found. The video may require website access.')
            player.progress.close()
            return
        stream = next(iter(sources.values())) if len(sources) == 1 else utils.prefquality(
            sources, sort_by=lambda key: int(re.sub(r'\D', '', key) or '0'), reverse=True)
        if not stream:
            player.progress.close()
            return
        player.progress.update(65, '[CR]Preparing video for seeking[CR]')
        prepared = _prepare_playback(stream, url, source)
        player.progress.update(90, '[CR]Starting video[CR]')
        is_mp4 = bool(re.search(r'\.mp4(?:[/?#]|$)', stream, re.I))
        if is_mp4 and str(download) != '1':
            player.progress.close()
            _play_ffmpegdirect(prepared, name)
        else:
            player.play_from_direct_link(prepared)
    except Exception as error:
        player.progress.close()
        _error('Unable to play video. ' + str(error))
