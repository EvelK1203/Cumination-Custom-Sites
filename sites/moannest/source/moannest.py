# -*- coding: utf-8 -*-
"""Moannest custom site for CuMination by EvelK.

SPDX-License-Identifier: GPL-3.0-or-later
"""

import hashlib
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
import re
from string import ascii_uppercase
from tempfile import NamedTemporaryFile
from time import monotonic, time
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen

import xbmc
from resources.lib import basics, utils
from resources.lib.customsite import CustomSite


site = CustomSite('EvelK', 'moannest')
NAME = 'Moannest'
BASE = 'https://moannest.com/'
LATEST = BASE + 'latest-updates/'
POPULAR = BASE + 'top-rated/'
CATEGORIES = BASE + 'categories/'
MODELS = BASE + 'onlyfans-models/'
SEARCH = BASE + 'search/'
TAG_INDEX = 'https://sheeshfans.com/tags/'

HOME_RECENT = 'list_videos_most_recent_videos'
POPULAR_BLOCK = 'list_videos_common_videos_list'
RELATED_BLOCK = 'list_videos_related_videos'
PERIODS = (
    ('All Time', 'rating'), ('This Month', 'rating_month'),
    ('This Week', 'rating_week'), ('Today', 'rating_today'),
)
SORTS = (
    ('Alphabetically', 'title'), ('Most Viewed', 'avg_videos_popularity'),
    ('Top Rated', 'avg_videos_rating'), ('Most Videos', 'total_videos'),
)
DIRECTORIES = {
    CATEGORIES: ('Categories', 'list_categories_categories_list',
                 SORTS[:2] + (('Most Popular', 'avg_videos_rating'),) + SORTS[3:]),
    MODELS: ('Onlyfans Models', 'list_models_models_list', SORTS),
}
LETTERS = ('#',) + tuple(ascii_uppercase)
TAG_PAGE_SIZE = 100
TAG_HEADING = re.compile(
    r'<(?P<tag>[a-z][a-z0-9]*)\b[^>]*class=["\'][^"\']*\bvx-tags-letter\b[^"\']*["\'][^>]*>'
    r'\s*(?P<letter>[A-Z#])\s*</(?P=tag)>', re.I,
)
PLAYER = re.compile(r'\b(?:var|let|const)\s+flashvars\s*=\s*\{(.*?)\}\s*;', re.S)
PLAYER_FIELD = re.compile(
    r"""\b(video(?:_alt)?_url\d*(?:_text)?)\s*:\s*(['"])(.*?)\2""", re.S,
)
IMAGE_TYPES = ('.webp', '.jpg', '.png', '.gif')
IMAGE_MAX_BYTES = 2 * 1024 * 1024
IMAGE_MAX_AGE = 14 * 86400


def _white(text):
    return '[COLOR white]' + text + '[/COLOR]'


def _clean(text):
    return ' '.join((text or '').split())


class _Node:
    __slots__ = ('tag', 'attrs', 'children')

    def __init__(self, tag='', attrs=()):
        self.tag = tag
        self.attrs = {name: value or '' for name, value in attrs}
        self.children = []

    def nodes(self, tag=None):
        if tag is None or tag == self.tag:
            yield self
        for node in self.children:
            if isinstance(node, _Node):
                yield from node.nodes(tag)

    def text(self):
        return _clean(' '.join(child if isinstance(child, str) else child.text()
                               for child in self.children))

    def has_class(self, name):
        return name in self.attrs.get('class', '').split()

    def first_class(self, name):
        return next((node for node in self.nodes() if node.has_class(name)), None)


class _Page(HTMLParser):
    """Parse site blocks without optional Python dependencies on Kodi."""
    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link',
            'meta', 'param', 'source', 'track', 'wbr'}

    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.root = _Node()
        self.ids = {}
        self.stack = [self.root]
        self.skip = ''
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attrs):
        if self.skip:
            return
        if tag in ('script', 'style', 'svg', 'template'):
            self.skip = tag
            return
        node = _Node(tag, attrs)
        self.stack[-1].children.append(node)
        if node.attrs.get('id'):
            self.ids.setdefault(node.attrs['id'], node)
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_endtag(self, tag):
        if self.skip:
            if self.skip == tag:
                self.skip = ''
            return
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if not self.skip and data.strip():
            self.stack[-1].children.append(data)


def _http_url(value, base=BASE):
    value = value.strip()
    if not value or value.startswith(('#', 'data:', 'javascript:')):
        return ''
    url = urljoin(base, value)
    parts = urlsplit(url)
    if parts.scheme in ('https', 'http') and parts.hostname and not parts.username:
        return url
    return ''


def _site_url(value, base=BASE):
    url = _http_url(value, base)
    return url if urlsplit(url).hostname in ('moannest.com', 'www.moannest.com') else ''


def _query(url):
    return dict(parse_qsl(urlsplit(url).query, keep_blank_values=True))


def _with_query(url, params):
    parts = urlsplit(url)
    return urlunsplit(parts._replace(query=urlencode(params), fragment=''))


def _block_url(url, block, params):
    query = _query(url)
    query.update(params)
    query.update(mode='async', function='get_block', block_id=block)
    return _with_query(url, query)


def _fetch(url, fresh=False):
    if fresh:
        source = utils._getHtml(url, BASE, headers={'Cache-Control': 'no-cache'})
    else:
        source = utils.getHtml(url, BASE if _site_url(url) else TAG_INDEX)
    if isinstance(source, bytes):
        source = source.decode('utf-8', 'replace')
    if not source or 'Unable to access this site.' in source:
        raise ValueError('Website unavailable')
    return source


def _page(url):
    try:
        return _Page(_fetch(url))
    except (OSError, ValueError):
        utils.notify(NAME, 'Unable to load this page.')
        return None


def _plugin(mode, url):
    return utils.addon_sys + '?' + urlencode({'mode': site.get_full_mode(mode), 'url': url})


def _open(mode, url):
    xbmc.executebuiltin('Container.Update(' + _plugin(mode, url) + ')')


def _image(node, base):
    for img in node.nodes('img'):
        for key in ('data-original', 'data-src', 'data-webp', 'src'):
            url = _http_url(img.attrs.get(key, ''), base)
            if url:
                check_type = bool(img.attrs.get('data-webp')) or '/videos_screenshots/' in urlsplit(url).path
                return url, check_type
    return '', False


def _image_extension(data):
    if data.startswith(b'RIFF') and data[8:12] == b'WEBP':
        return '.webp'
    if data.startswith(b'\xff\xd8\xff'):
        return '.jpg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return '.png'
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return '.gif'
    return ''


class _Thumbnails:
    """Cache the actual image type for cards with a WebP source hint."""

    def __init__(self):
        self.directory = Path(basics.profileDir) / 'thumbnails' / site.name
        self.directory.mkdir(parents=True, exist_ok=True)
        try:
            marker = self.directory / '.last-clean'
            now = time()
            if not marker.exists() or now - marker.stat().st_mtime > 86400:
                for path in self.directory.iterdir():
                    if path.suffix in IMAGE_TYPES and now - path.stat().st_mtime > IMAGE_MAX_AGE:
                        path.unlink(missing_ok=True)
                marker.touch()
        except OSError:
            pass

    def _get(self, url, deadline):
        key = hashlib.sha256(url.encode('utf-8')).hexdigest()
        temporary = None
        try:
            for extension in IMAGE_TYPES:
                path = self.directory / (key + extension)
                if path.is_file() and time() - path.stat().st_mtime < IMAGE_MAX_AGE:
                    return str(path)

            remaining = deadline - monotonic()
            if remaining <= 0:
                return url
            request = Request(url, headers={
                'User-Agent': utils.USER_AGENT,
                'Referer': BASE,
                'Accept': 'image/webp,image/png,image/jpeg,*/*;q=0.1',
            })
            with urlopen(request, timeout=min(remaining, 3)) as response:
                data = response.read(IMAGE_MAX_BYTES + 1)
            extension = _image_extension(data)
            if not extension or len(data) > IMAGE_MAX_BYTES:
                return url
            path = self.directory / (key + extension)
            with NamedTemporaryFile(dir=self.directory, suffix='.tmp', delete=False) as target:
                temporary = Path(target.name)
                target.write(data)
            temporary.replace(path)
            return str(path)
        except (OSError, ValueError):
            return url
        finally:
            if temporary:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

    def prepare(self, urls):
        urls = tuple(dict.fromkeys(urls))
        if not urls:
            return {}
        deadline = monotonic() + 4.0
        with ThreadPoolExecutor(max_workers=min(8, len(urls))) as pool:
            return dict(zip(urls, pool.map(lambda url: self._get(url, deadline), urls)))


def _video_rows(containers, url):
    rows, seen = [], set()
    for block in containers:
        for anchor in block.nodes('a'):
            link = _site_url(anchor.attrs.get('href', ''), url)
            path = urlsplit(link).path.rstrip('/')
            if not path.startswith('/video/') or path in seen:
                continue
            image, check_type = _image(anchor, url)
            title_node = anchor.first_class('title')
            if not image and title_node is None:
                continue
            title = _clean(anchor.attrs.get('title')) or (title_node.text() if title_node else anchor.text())
            if not title:
                continue
            seen.add(path)
            duration = anchor.first_class('duration-time') or anchor.first_class('duration')
            quality = anchor.first_class('is-hd') or anchor.first_class('quality')
            rows.append((link, title, image, check_type,
                         duration.text() if duration else '', quality.text() if quality else ''))
    return rows


def _add_videos(rows):
    cached_images = {}
    images = [image for _, _, image, check_type, _, _ in rows if image and check_type]
    if images:
        try:
            cached_images = _Thumbnails().prepare(images)
        except OSError:
            pass
    for link, title, image, _, duration, quality in rows:
        context = [
            (_white('Lookup Info'), 'RunPlugin(' + _plugin('LookupInfo', link) + ')'),
            (_white('Related Porn Videos'), 'Container.Update(' + _plugin('Related', link) + ')'),
        ]
        site.add_download_link(_white(title), link, 'Playvid',
                               cached_images.get(image, image) or site.image or site.img_movies,
                               desc=title, duration=duration, quality=quality, contextm=context)


def _next_page(page, url, mode, block):
    pager = page.ids.get(block + '_pagination')
    if not pager:
        return
    item = pager.first_class('next') or pager
    anchor = next((node for node in item.nodes('a')
                   if item is not pager or node.attrs.get('rel') == 'next'), None)
    if anchor is None:
        return
    params = {}
    for field in anchor.attrs.get('data-parameters', '').split(';'):
        key, separator, value = field.partition(':')
        if separator:
            params[key] = value.strip()
    href = _site_url(anchor.attrs.get('href', ''), url)
    state = _query(url)
    if state.get('block_id') or block == HOME_RECENT or not href or href == url:
        if not any(key == 'from' or key.startswith('from_') for key in params):
            return
        if 'sort_by' in state:
            params['sort_by'] = state['sort_by']
        href = _block_url(url, anchor.attrs.get('data-block-id') or block, params)
    if href != url:
        site.add_dir(_white('Next Page'), href, mode, site.img_next)


def _show_videos(url, mode='Videos', home=False, related=False):
    page = _page(url)
    if page:
        expected = RELATED_BLOCK if related else _query(url).get('block_id')
        blocks = {name[:-6]: node for name, node in page.ids.items()
                  if name.startswith('list_videos_') and name.endswith('_items')}
        if home:
            block = HOME_RECENT
            containers = [node for key, node in blocks.items() if key != RELATED_BLOCK]
        elif expected:
            block = expected
            containers = [blocks[block]] if block in blocks else []
        else:
            block = next((key for key in blocks if key != RELATED_BLOCK), '')
            containers = [blocks[block]] if block else [page.root]

        rows = _video_rows(containers, url)
        if related:
            current = urlsplit(url).path.rstrip('/')
            rows = [row for row in rows if urlsplit(row[0]).path.rstrip('/') != current]
        if rows:
            _add_videos(rows)
            if block and not related:
                _next_page(page, url, mode, block)
        else:
            utils.notify(NAME, 'No related videos found.' if related else 'No videos found.')
    utils.eod()


def _select(title, options, current):
    values = [value for _, value in options]
    index = utils.dialog.select(title, [label for label, _ in options],
                                preselect=values.index(current) if current in values else -1)
    return values[index] if 0 <= index < len(values) else None


def _filter_entry(title, url, options, value, mode):
    selected = next((label for label, option in options if option == value), options[0][0])
    site.add_dir(_white('{}: {}'.format(title, selected)), url, mode, site.img_filters, Folder=False)


def _directory_base(url):
    return MODELS if urlsplit(url).path.startswith('/onlyfans-models/') else CATEGORIES


def _search_url(keyword):
    # Match the search form's JavaScript path encoding, including literal hyphens.
    keyword = re.sub(r' +', '-', keyword.strip().replace('-', '[dash]'))
    keyword = keyword.replace('?', '').replace('&', '%26').replace('/', '%2F').replace('[dash]', '--')
    return SEARCH + quote(keyword, safe='') + '/' if keyword else ''


def _tag_rows(source, letter):
    headings = list(TAG_HEADING.finditer(source))
    if headings:
        for index, heading in enumerate(headings):
            if heading['letter'].upper() == letter:
                end = headings[index + 1].start() if index + 1 < len(headings) else len(source)
                source = source[heading.end():end]
                break
        else:
            return []

    page = _Page(source)
    titles = {}
    for anchor in page.root.nodes('a'):
        target = _http_url(anchor.attrs.get('href') or anchor.attrs.get('data-href', ''), TAG_INDEX)
        parts = urlsplit(target)
        if parts.hostname not in ('sheeshfans.com', 'www.sheeshfans.com'):
            continue
        if not parts.path.startswith('/tags/') or not parts.path[6:].strip('/'):
            continue
        spans = list(anchor.nodes('span'))
        title = spans[0].text() if spans else re.sub(r'\s+\d+\s*$', '', anchor.text())
        title = title.strip(' \u200b\ufeff')
        if not title:
            continue
        initial = title[0].upper()
        if not headings and (initial if initial in ascii_uppercase else '#') != letter:
            continue
        titles.setdefault(title.casefold(), title)
    return list(titles.values())


def _details(page, url):
    sections = [('Model', []), ('Categories', []), ('Uploader', [])]
    info = page.ids.get('tab_video_info')
    if info is None:
        return sections
    model, categories, uploader = [items for _, items in sections]
    links = {
        'onlyfans-models': model,
        'categories': categories,
        'members': uploader,
    }
    for anchor in info.nodes('a'):
        link = _site_url(anchor.attrs.get('href', ''), url)
        pieces = urlsplit(link).path.strip('/').split('/')
        title = anchor.text()
        if len(pieces) < 2 or pieces[0] not in links or not title:
            continue
        group = links[pieces[0]]
        if group is uploader:
            if not pieces[1].isdigit() or anchor.has_class('subscribe-user'):
                continue
            link = urljoin(link, '/members/' + pieces[1] + '/videos/')
        if not any(item_url == link for _, item_url in group):
            group.append((title, link))
    return sections


def _playback_sources(source, url):
    match = PLAYER.search(source)
    fields = {key: value for key, _, value in PLAYER_FIELD.findall(match[1])} if match else {}
    streams = {}
    for key, value in fields.items():
        if key.endswith('_text'):
            continue
        stream = _http_url(unescape(value.replace(r'\/', '/').replace(r'\u0026', '&')), url)
        if not re.search(r'\.(?:mp4|m3u8)(?:/|$)', urlsplit(stream).path, re.I):
            continue
        label = fields.get(key + '_text', '')
        quality = re.search(r'(\d{3,4})p', label + ' ' + urlsplit(stream).path, re.I)
        height = 2160 if label.lower() == '4k' else int(quality[1]) if quality else 0
        streams.setdefault(str(height) + 'p', stream)
    if not streams:
        for video in _Page(source).root.nodes('video'):
            for item in video.nodes():
                stream = _http_url(item.attrs.get('src', ''), url)
                if item.tag in ('video', 'source') and re.search(
                        r'\.(?:mp4|m3u8)(?:/|$)', urlsplit(stream).path, re.I):
                    return {'0p': stream}
    return streams


@site.register(default_mode=True)
def Main():
    for label, url, mode, icon in (
        ('Latest', LATEST, 'Videos', site.img_movies),
        ('Popular', POPULAR, 'Popular', site.img_star),
        ('Categories', CATEGORIES, 'Directory', site.img_cat),
        ('Onlyfans Models', MODELS, 'Directory', site.img_models),
        ('Tags', TAG_INDEX, 'Tags', site.img_tags),
        ('Search', SEARCH, 'Search', site.img_search),
    ):
        site.add_dir(_white(label), url, mode, icon)
    _show_videos(BASE, home=True)


@site.register()
def Videos(url):
    _show_videos(_site_url(url) or LATEST)


@site.register()
def Popular(url):
    _filter_entry('Period', url, PERIODS, _query(url).get('sort_by', 'rating'), 'Period')
    _show_videos(_site_url(url) or POPULAR, mode='Popular')


@site.register()
def Period(url):
    current = _query(url).get('sort_by', 'rating')
    sort = _select('Popular videos', PERIODS, current)
    if sort and sort != current:
        target = POPULAR if sort == 'rating' else _block_url(POPULAR, POPULAR_BLOCK, {'sort_by': sort})
        _open('Popular', target)


@site.register()
def Directory(url):
    url = _site_url(url) or CATEGORIES
    base = _directory_base(url)
    label, block, sorts = DIRECTORIES[base]
    _filter_entry('Sort', url, sorts, _query(url).get('sort_by', 'title'), 'Sort')
    page = _page(url)
    if page:
        container = page.ids.get(block + '_items')
        if container:
            base_path = urlsplit(base).path
            for anchor in container.nodes('a'):
                link = _site_url(anchor.attrs.get('href', ''), base)
                path = urlsplit(link).path
                title = _clean(anchor.attrs.get('title'))
                if not path.startswith(base_path) or path == base_path or not title:
                    continue
                image, _ = _image(anchor, base)
                count = re.search(r'\b([\d, ]+\s+videos?)\b', anchor.text(), re.I)
                name = _white(title) + (' [COLOR silver](' + count[1].strip() + ')[/COLOR]' if count else '')
                icon = site.img_models if base == MODELS else site.img_cat
                site.add_dir(name, link, 'Videos', image or icon)
            _next_page(page, url, 'Directory', block)
        else:
            utils.notify(NAME, 'No {} found.'.format(label.lower()))
    utils.eod()


@site.register()
def Sort(url):
    base = _directory_base(url)
    label, block, sorts = DIRECTORIES[base]
    current = _query(url).get('sort_by', 'title')
    sort = _select('Sort ' + label, sorts, current)
    if sort and sort != current:
        target = base if sort == 'title' else _block_url(base, block, {'sort_by': sort})
        _open('Directory', target)


@site.register()
def Search(url, keyword=None):
    if keyword is None or keyword == '':
        site.search_dir(SEARCH, 'Search')
        return
    target = _search_url(str(keyword))
    if target:
        Videos(target)
    else:
        utils.eod()


@site.register()
def Tags(url):
    query = _query(url)
    letter = query.get('letter', 'A').upper()
    if letter not in LETTERS:
        letter = 'A'
    try:
        page = max(1, int(query.get('page', '1')))
    except ValueError:
        page = 1
    site.add_dir(_white('A–Z: ' + letter), url, 'TagLetter', site.img_filters, Folder=False)
    try:
        titles = _tag_rows(_fetch(TAG_INDEX), letter)
        start = (page - 1) * TAG_PAGE_SIZE
        for title in titles[start:start + TAG_PAGE_SIZE]:
            target = _search_url(title)
            if target:
                site.add_dir(_white(title), target, 'Videos', site.img_tags)
        if len(titles) > start + TAG_PAGE_SIZE:
            next_url = _with_query(TAG_INDEX, {'letter': letter, 'page': page + 1})
            site.add_dir(_white('Next Page'), next_url, 'Tags', site.img_next)
        if start >= len(titles):
            utils.notify(NAME, 'No tags found for ' + letter + '.')
    except (OSError, ValueError):
        utils.notify(NAME, 'Unable to load the SheeshFans tag index.')
    utils.eod()


@site.register()
def TagLetter(url):
    current = _query(url).get('letter', 'A')
    letter = _select('Tags A–Z', [(letter, letter) for letter in LETTERS], current)
    if letter and letter != current:
        _open('Tags', _with_query(TAG_INDEX, {'letter': letter}))


@site.register()
def LookupInfo(url):
    url = _site_url(url)
    page = _page(url) if url else None
    if page is None:
        return
    rows = []
    for heading, links in _details(page, url):
        rows.append(('[B]' + heading + '[/B]', None))
        rows.extend(('    ' + label, destination)
                    for label, destination in (links or [('None listed', None)]))
    labels = [label for label, _ in rows]
    while True:
        index = utils.dialog.select(NAME + ' - Lookup Info', labels)
        if not 0 <= index < len(rows):
            return
        destination = rows[index][1]
        if destination:
            _open('Videos', destination)
            return


@site.register()
def Related(url):
    url = _site_url(url)
    if url:
        _show_videos(url, related=True)
    else:
        utils.eod()


@site.register()
def Playvid(url, name, download=None):
    url = _site_url(url)
    if not url:
        return
    try:
        streams = _playback_sources(_fetch(url, fresh=True), url)
    except (OSError, ValueError):
        utils.notify(NAME, 'Unable to load the video page.')
        return
    if not streams:
        utils.notify(NAME, 'No playable stream found on this page.')
        return
    stream = next(iter(streams.values())) if len(streams) == 1 else utils.prefquality(
        streams, sort_by=lambda label: int(label[:-1]), reverse=True)
    if stream:
        headers = urlencode({'Referer': url, 'User-Agent': utils.USER_AGENT})
        utils.playvid(stream + '|' + headers, name, int(str(download) == '1'))
