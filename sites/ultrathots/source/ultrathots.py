# -*- coding: utf-8 -*-
"""Ultrathots custom site for CuMination by EvelK.

SPDX-License-Identifier: GPL-3.0-or-later
"""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
from http.client import HTTPException
import os
from pathlib import Path
import re
from shutil import disk_usage
from string import ascii_uppercase
from tempfile import NamedTemporaryFile
from time import monotonic, time
from typing import NamedTuple
from urllib.parse import parse_qsl, quote, unquote_plus, urlencode, urljoin, urlsplit, urlunsplit
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import xbmc
import xbmcgui
import xbmcplugin
import xbmcvfs

from resources.lib import basics, utils
from resources.lib.customsite import CustomSite


site = CustomSite('EvelK', 'ultrathots')
NAME = 'Ultrathots'
BASE = 'https://ultrathots.com/'
SITE_HOSTS = {'ultrathots.com', 'www.ultrathots.com'}
ROOTS = {
    'latest': BASE + 'latest-updates/',
    'categories': BASE + 'categories/',
    'models': BASE + 'models/',
    'countries': BASE + 'countries/',
    'trending': BASE + 'trending/',
    'top': BASE + 'top-rated/',
    'popular': BASE + 'most-popular/',
}
TERM_PREFIX = {'categories': '/categories/', 'models': '/models/'}
RELATED_BLOCK = 'list_videos_related_videos'
VIDEO_SORTS = {
    'Newest': 'post_date', 'Most Viewed': 'video_viewed', 'Top Rated': 'custom3',
    'Longest': 'duration', 'Most Commented': 'most_commented', 'Most Favorited': 'most_favourited',
}
SORT_OPTIONS = {
    'latest': VIDEO_SORTS,
    'top': VIDEO_SORTS,
    'popular': VIDEO_SORTS,
    'categories': {
        'Alphabetical': 'title', 'Most Videos': 'total_videos',
        'Most Viewed': 'avg_videos_popularity', 'Top Rated': 'avg_videos_rating',
    },
    'models': {
        'Top Ranked': 'rank', 'Most Viewed': 'model_viewed',
        'Most Videos': 'total_videos', 'Newest': 'added_date',
    },
}
DEFAULT_SORT = {
    'latest': 'Newest', 'top': 'Top Rated', 'popular': 'Most Viewed',
    'categories': 'Alphabetical', 'models': 'Top Ranked',
}
PERIODS = ('Today', 'This Week', 'This Month', 'All Time')
PERIOD_NAMES = {
    'today': 'Today', 'day': 'Today', 'last 24 hours': 'Today', '24 hours': 'Today',
    '24h': 'Today', 'hot today': 'Today', 'this week': 'This Week', 'week': 'This Week',
    'last 7 days': 'This Week', 'top this week': 'This Week', 'this month': 'This Month',
    'month': 'This Month', 'last 30 days': 'This Month', 'all time': 'All Time',
}
PERIOD_SUFFIXES = {'Today': ('_today', '_day'), 'This Week': ('_week',), 'This Month': ('_month',)}
VIDEO_PATH = re.compile(r'^/videos/\d+(?:/[^/]+)?/?$', re.I)
MEDIA_PATH = re.compile(r'\.(?:mp4|m3u8|mpd|webm)/?$', re.I)
CONTENT_RANGE = re.compile(r'bytes\s+(\d+)-(\d+)/(\d+)', re.I)
MP4_BOXES = (b'ftyp', b'styp', b'moov', b'mdat', b'free', b'wide')
RESOLUTION = re.compile(r'(?<![a-z0-9])(\d{3,4})p(?:\d{2})?(?![a-z0-9])', re.I)
QUALITY_LABELS = {'8k': 4320, '4k': 2160, 'uhd': 2160, 'fhd': 1080, 'fullhd': 1080,
                  'hd': 720, 'sd': 480}
PLAYER_KEYS = re.compile(
    r"""['"]?\b(video_(?:alt_)?url\d*(?:_text|_redirect)?)['"]?\s*:\s*(['"])(.*?)\2""",
    re.S,
)
HOST_CONTROL = re.compile(
    r'(?:^|[\s_-])(?:hosters?|servers?|mirrors?|player[-_]options?|'
    r'player[-_]sources?|embed[-_]options?)(?:[\s_-]|$)', re.I,
)
EMBED_CALL = re.compile(r"""\b(?:playEmbed|loadEmbed|loadPlayer)\s*\(\s*(['"])(.*?)\1""", re.I)
UA = utils.USER_AGENT
IMAGE_HEADERS = {
    'User-Agent': UA,
    'Referer': BASE,
    'Accept': 'image/jpeg,image/webp,image/png,image/gif;q=0.8',
}


class PlaybackSource(NamedTuple):
    host: str
    url: str
    direct: bool
    height: int = 0


class Node:
    __slots__ = ('tag', 'attrs', 'children')

    def __init__(self, tag='', attrs=()):
        self.tag = tag
        self.attrs = {key: value or '' for key, value in attrs}
        self.children = []

    def nodes(self, tag=None):
        stack = [self]
        while stack:
            node = stack.pop()
            if tag is None or node.tag == tag:
                yield node
            stack.extend(child for child in reversed(node.children) if isinstance(child, Node))

    def text(self):
        parts = (child.text() if isinstance(child, Node) else child for child in self.children)
        return ' '.join(' '.join(parts).split())

    def has_class(self, value):
        return value in self.attrs.get('class', '').split()

    def first_class(self, value):
        return next((node for node in self.nodes() if node.has_class(value)), None)


class Page(HTMLParser):
    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link',
            'meta', 'param', 'source', 'track', 'wbr'}
    IGNORE = {'script', 'style', 'template', 'svg'}

    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.root = Node()
        self.stack = [self.root]
        self.ids = {}
        self.skip = ''
        self.feed(source)
        self.close()
        self.main = next(self.root.nodes('main'), self.root)

    def handle_starttag(self, tag, attrs):
        if self.skip:
            return
        if tag in self.IGNORE:
            self.skip = tag
            return
        self._append(tag, attrs)

    def handle_startendtag(self, tag, attrs):
        if not self.skip and tag not in self.IGNORE:
            self._append(tag, attrs)
            if tag not in self.VOID:
                self.stack.pop()

    def _append(self, tag, attrs):
        node = Node(tag, attrs)
        self.stack[-1].children.append(node)
        if node.attrs.get('id'):
            self.ids.setdefault(node.attrs['id'], node)
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip:
                self.skip = ''
            return
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if not self.skip and data.strip():
            self.stack[-1].children.append(data)


def _white(label):
    return '[COLOR white]' + label + '[/COLOR]'


def _url(value, base=BASE, site_only=False):
    value = unescape(value).replace(r'\/', '/').strip()
    if not value or value.startswith('#') or '_files/' in value:
        return ''
    try:
        parsed = urlsplit(urljoin(base, value))
        if parsed.scheme in ('https', 'http') and parsed.hostname and parsed.username is None:
            if not site_only or parsed.hostname in SITE_HOSTS:
                return urlunsplit(parsed._replace(fragment=''))
    except ValueError:
        pass
    return ''


def _site_url(value, base=BASE):
    return _url(value, base, site_only=True)


def _fetch(url, fresh=False):
    if not _site_url(url):
        raise ValueError('Invalid Ultrathots URL.')
    if fresh:
        # The play page issues fresh, short-lived media URLs on each request.
        request = Request(url, headers={'User-Agent': UA, 'Referer': BASE, 'Accept': 'text/html'})
        with urlopen(request, timeout=12) as response:
            return response.read(4 * 1024 * 1024).decode('utf-8', 'replace')
    headers = {'User-Agent': UA, 'Accept': 'text/html,*/*;q=0.8'}
    if _query(url).get('mode') == 'async':
        headers['X-Requested-With'] = 'XMLHttpRequest'
    source = utils.getHtml(url, BASE, headers=headers)
    if isinstance(source, bytes):
        source = source.decode('utf-8', 'replace')
    if not source or not isinstance(source, str):
        raise ValueError('Unable to load the Ultrathots page.')
    return source


def _query(url):
    return dict(parse_qsl(urlsplit(url).query, keep_blank_values=True))


def _with_query(url, params):
    return urlunsplit(urlsplit(url)._replace(query=urlencode(params)))


def _params(node):
    result = {}
    for pair in node.attrs.get('data-parameters', '').split(';'):
        keys, sep, value = pair.partition(':')
        if sep:
            result.update((key, unquote_plus(value)) for key in keys.split('+') if key)
    return result


def _page_param(key):
    return key == 'page' or key == 'from' or key.startswith('from_')


def _ajax_url(url, block, options, reset=False):
    parts = urlsplit(url)
    params = _query(url)
    if reset:
        params = {key: val for key, val in params.items() if not _page_param(key)}
        parts = parts._replace(path=re.sub(r'/\d+/?$', '/', parts.path))
    params.update(options)
    params.update(mode='async', function='get_block', block_id=block)
    return urlunsplit(parts._replace(query=urlencode(params)))


def _block(page, url, view):
    current = _query(url).get('block_id', '')
    if current in page.ids or current + '_items' in page.ids:
        return current
    if view == 'related':
        return RELATED_BLOCK
    if view == 'categories':
        return 'list_categories_categories_list'
    if view == 'models':
        return 'list_models_models_list'
    choices = [key[:-6] for key in page.ids if key.startswith('list_videos_') and key.endswith('_items')]
    hint = {'latest': 'latest', 'top': 'rated', 'popular': 'popular', 'trending': 'trend'}.get(view, '')
    return next((key for key in choices if hint and hint in key), choices[0] if choices else '')


def _content(page, block):
    return page.ids.get(block + '_items') or page.ids.get(block) or page.main


def _command(action, mode, url, **params):
    query = urlencode(dict(params, mode=site.get_full_mode(mode), url=url))
    return '{}({}?{})'.format(action, basics.addon_sys, query)


def _open(url, view='videos', model=''):
    xbmc.executebuiltin(_command('Container.Update', 'Browse', url, section=view, keyword=model))


def _thumb(anchor, base):
    for img in anchor.nodes('img'):
        for attr in ('data-webp', 'data-original', 'data-src', 'src'):
            image = _url(img.attrs.get(attr, ''), base)
            if image:
                # Model artwork can have literal spaces or Unicode in its filename.
                # Preserve escapes already present in the site's URL.
                parts = urlsplit(image)
                path = quote(parts.path, safe="/%:@!$&'()*+,;=")
                query = quote(parts.query, safe="/%?:@!$&'()*+,;=[]")
                return urlunsplit(parts._replace(path=path, query=query))
    return ''


def _image_suffix(data):
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return '.webp'
    if data.startswith(b'\xff\xd8\xff'):
        return '.jpg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return '.png'
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return '.gif'
    return ''


def _cache_image(url, directory):
    digest = sha256(url.encode('utf-8')).hexdigest()
    for suffix in ('.webp', '.jpg', '.png', '.gif'):
        candidate = os.path.join(directory, digest + suffix)
        if os.path.isfile(candidate):
            return candidate
    temp_path = None
    try:
        with urlopen(Request(url, headers=IMAGE_HEADERS), timeout=2.5) as response:
            data = response.read(1024 * 1024 + 1)
        suffix = _image_suffix(data)
        if not suffix or len(data) > 1024 * 1024:
            return ''
        candidate = os.path.join(directory, digest + suffix)
        with NamedTemporaryFile(dir=directory, delete=False) as temp:
            temp_path = temp.name
            temp.write(data)
        os.replace(temp_path, candidate)
        temp_path = None
        return candidate
    except (HTTPException, OSError, ValueError):
        return url + '|' + urlencode(IMAGE_HEADERS)
    finally:
        if temp_path:
            try:
                os.unlink(temp_path)
            except OSError:
                pass


def _artwork(urls, check_jpeg=True):
    urls = tuple(dict.fromkeys(url for url in urls if url))
    if not urls:
        return {}
    remote = {url: url + '|' + urlencode(IMAGE_HEADERS) for url in urls}
    suspect = [url for url in urls if check_jpeg and urlsplit(url).path.lower().endswith(('.jpg', '.jpeg'))]
    if not suspect:
        return remote
    directory = os.path.join(xbmcvfs.translatePath(basics.addon.getAddonInfo('profile')), 'ultrathots-thumbs')
    try:
        os.makedirs(directory, exist_ok=True)
        _prune_thumbnails(directory)
    except OSError:
        return remote
    with ThreadPoolExecutor(max_workers=min(12, len(suspect))) as pool:
        images = pool.map(lambda url: _cache_image(url, directory), suspect)
        remote.update(zip(suspect, images))
    return remote


def _prune_thumbnails(directory):
    now = time()
    marker = os.path.join(directory, 'last-cleanup')
    if os.path.isfile(marker) and now - os.path.getmtime(marker) < 86400:
        return
    with open(marker, 'a', encoding='utf-8'):
        os.utime(marker, None)
    with os.scandir(directory) as entries:
        for entry in entries:
            if entry.name.endswith(('.jpg', '.webp', '.png', '.gif')):
                try:
                    if now - entry.stat().st_mtime > 14 * 86400:
                        os.unlink(entry.path)
                except OSError:
                    pass


def _video_rows(root, base, exclude=''):
    rows = []
    seen = set()
    exclude_path = urlsplit(exclude).path.rstrip('/')
    for node in root.nodes('a'):
        target = _site_url(node.attrs.get('href', ''), base)
        path = urlsplit(target).path.rstrip('/')
        if not VIDEO_PATH.fullmatch(path) or path == exclude_path or path in seen:
            continue
        title_node = node.first_class('main-card-title') or node.first_class('uvsk-mf__n')
        duration = node.first_class('card-duration') or node.first_class('uvsk-mf__t')
        image = next(node.nodes('img'), None)
        name = node.attrs.get('title') or (title_node.text() if title_node else '')
        if not name and image:
            name = image.attrs.get('alt', '') or node.text()
        if name:
            seen.add(path)
            model = node.attrs.get('data-model-name') or node.attrs.get('data-actress', '')
            rows.append((name, target, _thumb(node, base), duration.text() if duration else '', model))
    return rows


def _add_videos(rows, model=''):
    images = _artwork(row[2] for row in rows)
    fallback = site.image or ''
    for name, url, thumb, duration, listed_model in rows:
        model_name = listed_model or model
        more = 'More From ' + (model_name or 'Model')
        actions = [
            (_white('Lookup Info'), _command('RunPlugin', 'LookupInfo', url)),
            (_white('Related Porn Videos'), _command('Container.Update', 'Browse', url, section='related')),
            (_white(more), _command('Container.Update', 'MoreFrom', url, keyword=model_name)),
            (_white('Play from temporary copy'), _command('RunPlugin', 'PlayCopy', url, name=name)),
        ]
        site.add_download_link(_white(name), url, 'Playvid', images.get(thumb) or fallback,
                               stream=True, contextm=actions, duration=duration)


def _directory_rows(root, base, view):
    rows = []
    seen = set()
    for node in root.nodes('a'):
        target = _site_url(node.attrs.get('href', ''), base)
        path = urlsplit(target).path.rstrip('/')
        if not target or path in seen:
            continue
        if view == 'countries':
            if not node.has_class('uvc-card'):
                continue
            heading = next(node.nodes('h3'), None)
            name = heading.text() if heading else ''
        else:
            if not node.has_class('second-card') or not path.startswith(TERM_PREFIX[view]):
                continue
            title = node.first_class('main-card-title')
            name = node.attrs.get('title') or (title.text() if title else '')
        if name:
            seen.add(path)
            rows.append((name, target, _thumb(node, base)))
    return rows


def _add_directories(rows, view):
    images = _artwork((row[2] for row in rows), check_jpeg=view != 'categories')
    fallback = site.img_models if view == 'models' else site.img_cat
    for name, url, thumb in rows:
        site.add_dir(_white(name), url, 'Browse', images.get(thumb) or fallback,
                     section='videos', keyword=name if view == 'models' else '')


def _pager(page, block, url, view):
    root = page.ids.get(block + '_pagination') if block else None
    if not root and view != 'related':
        root = page.main.first_class('wrap-pagination')
    if not root:
        return ''
    for link in root.nodes('a'):
        is_next = (link.has_class('pagination-next') or link.attrs.get('rel') == 'next'
                   or (view == 'related' and link.attrs.get('data-append-items-to')))
        if not is_next:
            continue
        params = _params(link)
        href = _site_url(link.attrs.get('href', ''), url)
        query = _query(url)
        if params and (query.get('mode') == 'async' or query.get('sort_by')
                       or view == 'related' or not href):
            target = _ajax_url(url, link.attrs.get('data-block-id') or block, params)
        else:
            target = href
        if target and target != url:
            return target
    return ''


def _filter_choices(page, block, view, group):
    """Use the same control parameters as the site's browser UI."""
    root = page.ids.get(block) or page.main
    choices = {}
    if group == 'sort':
        choices = {name: ({'sort_by': sort}, '') for name, sort in SORT_OPTIONS[view].items()}
        aliases = {label.casefold(): label for label in choices}
        aliases.update(latest='Newest', alphabetically='Alphabetical')
    elif group == 'letter':
        choices = {letter: ({'section': letter if letter != 'All' else ''}, '')
                   for letter in ('All', *ascii_uppercase)}
        aliases = {}
    else:
        aliases = PERIOD_NAMES
    # Some landing pages place period shortcuts beside the Ajax block.
    nodes = root.nodes() if group != 'period' or view != 'trending' else page.main.nodes()
    for node in nodes:
        attrs = node.attrs
        if not (attrs.get('data-parameters') or attrs.get('data-href') or attrs.get('href')):
            continue
        if '_pagination' in attrs.get('data-container-id', ''):
            continue
        if attrs.get('data-block-id') and attrs['data-block-id'] != block:
            continue
        label = node.text().strip()
        if len(label) > 36:
            continue
        params = _params(node)
        if group == 'letter':
            name = (params['section'] or 'All') if 'section' in params and len(label) <= 3 else ''
        else:
            name = aliases.get(label.casefold())
        target = _site_url(attrs.get('data-href') or attrs.get('href') or '')
        if name and (params or target):
            choices[name] = (params, target)
    if group == 'period':
        if view == 'trending':
            choices['Today'] = ({}, ROOTS['trending'])
            # The site's own weekly link points to Most Viewed. Read the other
            # native time controls there if the Trending page has no selector.
            for period in PERIODS:
                choices.setdefault(period, ({}, ''))
        return {label: choices[label] for label in PERIODS if label in choices}
    return choices


def _active_filter(page, block, url, view, group, choices):
    query = _query(url)
    if group == 'letter':
        return query.get('section') or 'All'
    sort = query.get('sort_by', '')
    if group == 'sort':
        for name, value in SORT_OPTIONS[view].items():
            if sort == value or sort.startswith(value + '_'):
                return name
        return DEFAULT_SORT[view]
    if view == 'trending' and urlsplit(url).path.rstrip('/') == '/trending' and not query:
        return 'Today'
    root = page.ids.get(block) or page.main
    for node in root.nodes('button'):
        if node.has_class('drop-btn'):
            current = PERIOD_NAMES.get(node.text().casefold())
            if current:
                return current
    for name, (params, target) in choices.items():
        relevant = {key: val for key, val in params.items() if not _page_param(key)}
        if relevant and all(query.get(key, '') == val for key, val in relevant.items()):
            return name
        target_query = _query(target)
        if target_query and all(query.get(key) == val for key, val in target_query.items()):
            return name
    for name, suffixes in PERIOD_SUFFIXES.items():
        if sort.endswith(suffixes):
            return name
    return 'Today' if view == 'trending' and '/trending/' in url else 'All Time'


def _trending_target(label):
    if label == 'All Time':
        return ROOTS['popular']
    popular = ROOTS['popular']
    try:
        page = Page(_fetch(popular))
        block = _block(page, popular, 'popular')
        params, target = _filter_choices(page, block, 'popular', 'period').get(label, ({}, ''))
        if params and block:
            return _ajax_url(popular, block, params, reset=True)
        if target:
            return target
    except (OSError, ValueError):
        pass
    if label == 'This Week':
        return _with_query(popular, {'sort_by': 'video_viewed_week'})
    return ''


@site.register(default_mode=True)
def Main():
    Browse(ROOTS['latest'], section='latest')


@site.register()
def Browse(url, section=None, keyword=None):
    view = section or 'videos'
    model = keyword or ''
    url = _site_url(url)
    if view == 'latest' and not _query(url).get('from') and urlsplit(url).path == '/latest-updates/':
        for label, key, icon in (
            ('Categories', 'categories', site.img_cat),
            ('Models', 'models', site.img_models),
            ('Countries', 'countries', site.img_cat),
            ('Trending', 'trending', site.img_star),
            ('Top Rated', 'top', site.img_star),
            ('Most Viewed', 'popular', site.img_star),
        ):
            site.add_dir(_white(label), ROOTS[key], 'Browse', icon, section=key)
        site.add_dir(_white('Search'), BASE, 'Search', site.img_search)
    try:
        if view == 'categories' and url == ROOTS['categories']:
            url = _ajax_url(url, 'list_categories_categories_list', {'sort_by': 'title'})
        page = Page(_fetch(url))
        block = _block(page, url, view)
        filters = []
        if view in SORT_OPTIONS and view != 'popular':
            filters.append(('sort', 'Sort'))
        if view in ('trending', 'top', 'popular'):
            filters.append(('period', 'Period'))
        if view == 'models':
            filters.append(('letter', 'A–Z'))
        for group, title in filters:
            choices = _filter_choices(page, block, view, group)
            if not choices:
                continue
            current = _active_filter(page, block, url, view, group, choices)
            site.add_dir(_white('{}  [B]{}[/B]'.format(title, current)), url, 'SelectFilter',
                         site.img_filters, section=view, channel=group, Folder=False, list_avail=False)

        root = _content(page, block)
        if view in ('categories', 'models', 'countries'):
            rows = _directory_rows(root, url, view)
            _add_directories(rows, view)
        else:
            rows = _video_rows(root, url, exclude=url if view == 'related' else '')
            _add_videos(rows, model)
        if not rows:
            utils.notify(NAME, 'No items found on this page.')
        target = _pager(page, block, url, view)
        if target:
            site.add_dir(_white('Next Page'), target, 'Browse', site.img_next, section=view, keyword=model)
    except (OSError, ValueError):
        utils.notify(NAME, 'Unable to load this page.')
    finally:
        basics.eod()


@site.register()
def SelectFilter(url, section=None, channel=None):
    try:
        view = section
        group = channel
        page = Page(_fetch(url))
        block = _block(page, url, view)
        choices = _filter_choices(page, block, view, group)
        if not choices:
            utils.notify(NAME, 'No filters were available on this page.')
            return
        labels = list(choices)
        current = _active_filter(page, block, url, view, group, choices)
        index = utils.dialog.select({'sort': 'Sort', 'period': 'Period', 'letter': 'A–Z'}[group],
                                    labels, preselect=labels.index(current) if current in labels else -1)
        if not 0 <= index < len(labels) or labels[index] == current:
            return
        label = labels[index]
        params, target = choices[label]
        if params and block:
            if view == 'models' and group == 'sort':
                params = dict(params, section=_query(url).get('section', ''))
            if view == 'models' and group == 'letter':
                params = dict(params, sort_by=_query(url).get('sort_by') or SORT_OPTIONS[view]['Top Ranked'])
            target = _ajax_url(url, block, params, reset=True)
        elif view == 'trending' and not target:
            target = _trending_target(label)
        if target and target != url:
            _open(target, view)
        elif not target:
            utils.notify(NAME, 'The site did not provide this filter.')
    except (OSError, ValueError):
        utils.notify(NAME, 'Unable to load the filters.')


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(BASE, 'Search')
        return
    # Use the site's search form route. Quote punctuation inside one path segment.
    Browse(BASE + 'search/' + quote(str(keyword).strip(), safe='') + '/', section='videos')


def _details(page, url):
    models = {}
    categories = {}
    for node in page.main.nodes('a'):
        target = _site_url(node.attrs.get('href', ''), url)
        label = node.text()
        if not target or not label:
            continue
        path = urlsplit(target).path
        if path.startswith('/models/') and node.has_class('uv-uploader__name'):
            models.setdefault(target, label)
        if path.startswith('/categories/') and node.has_class('trailer-link'):
            categories.setdefault(target, label)
    more = page.main.first_class('uvsk-mf')
    if more:
        node = more.first_class('uvsk-mf__all')
        if node:
            target = _site_url(node.attrs.get('href', ''), url)
            if target and urlsplit(target).path.startswith('/models/'):
                model = urlsplit(target).path.rstrip('/').rsplit('/', 1)[-1]
                models.setdefault(target, unquote_plus(model).replace('-', ' ').title())
    return models, categories, more


@site.register()
def LookupInfo(url):
    try:
        models, categories, _ = _details(Page(_fetch(url)), url)
    except (OSError, ValueError):
        utils.notify(NAME, 'Unable to load video information.')
        return
    rows = []
    for heading, entries in (('Actress', models), ('Categories', categories)):
        rows.append(('[B]' + heading + '[/B]', '', ''))
        rows.extend(('    ' + name, target, name if heading == 'Actress' else '')
                    for target, name in entries.items())
        if not entries:
            rows.append(('    None listed', '', ''))
    while True:
        index = utils.dialog.select(NAME + ' - Lookup Info', [row[0] for row in rows])
        if not 0 <= index < len(rows):
            return
        _, target, model = rows[index]
        if target:
            _open(target, model=model)
            return


@site.register()
def MoreFrom(url, keyword=None):
    try:
        models, _, more = _details(Page(_fetch(url)), url)
        for target, name in models.items():
            site.add_dir(_white('More From ' + name + '  [B]View All[/B]'), target, 'Browse',
                         site.img_models, section='videos', keyword=name)
        if more:
            _add_videos(_video_rows(more, url, exclude=url), next(iter(models.values()), keyword or ''))
        elif not models:
            utils.notify(NAME, 'No model or additional videos found.')
    except (OSError, ValueError):
        utils.notify(NAME, 'Unable to load more videos from this model.')
    finally:
        basics.eod()


def _is_direct(url):
    path = urlsplit(url).path
    return bool(MEDIA_PATH.search(path) or path.startswith('/get_file/'))


def _height(label, url):
    label = label.strip().lower()
    if label in QUALITY_LABELS:
        return QUALITY_LABELS[label]
    if re.fullmatch(r'\d{3,4}', label):
        return int(label)
    match = RESOLUTION.search(label) or RESOLUTION.search(urlsplit(url).path)
    return int(match[1]) if match else 0


def _sources(page, source, url):
    sources = {}
    variables = {key: value for key, _, value in PLAYER_KEYS.findall(source)}
    for key, value in variables.items():
        if key.endswith(('_text', '_redirect')) or variables.get(key + '_redirect') == '1':
            continue
        target = _url(value, url)
        if target and _is_direct(target):
            quality = variables.get(key + '_text', '')
            sources[target] = PlaybackSource(NAME, target, True, _height(quality, target))

    player = page.main.first_class('player-holder')
    control_roots = [node for node in page.main.nodes()
                     if HOST_CONTROL.search(node.attrs.get('id', '') + ' ' + node.attrs.get('class', ''))]
    if player:
        control_roots.insert(0, player)
    for root in control_roots:
        for node in root.nodes():
            attrs = node.attrs
            candidates = [attrs.get(key, '') for key in
                          ('data-embed', 'data-embed-url', 'data-player-url', 'data-source', 'data-url',
                           'data-server-url', 'data-stream-url', 'data-href', 'data-src')]
            if node.tag in ('iframe', 'video', 'source'):
                candidates.append(attrs.get('src', ''))
            if node.tag == 'option' and root is not player:
                candidates.append(attrs.get('value', ''))
            if HOST_CONTROL.search(attrs.get('class', '')) or root is not player:
                candidates.append(attrs.get('href', ''))
            match = EMBED_CALL.search(attrs.get('onclick', ''))
            if match:
                candidates.append(match[2])
            for value in candidates:
                target = _url(value, url)
                parts = urlsplit(target)
                if not target or target in sources:
                    continue
                direct = _is_direct(target)
                site_embed = parts.hostname in SITE_HOSTS and bool(re.fullmatch(r'/embed/\d+/?', parts.path))
                # Ignore internal navigation, login buttons, and ad widgets.
                if not (direct or site_embed) and (parts.hostname in SITE_HOSTS or not parts.path.strip('/')
                                   or not (node.tag == 'iframe' or attrs.get('data-embed')
                                           or attrs.get('data-embed-url') or match or root is not player)):
                    continue
                label = attrs.get('data-label') or attrs.get('title') or node.text()
                if not label or len(label) > 48:
                    label = parts.hostname or NAME
                if direct:
                    host = NAME if parts.hostname in SITE_HOSTS else parts.hostname
                    sources[target] = PlaybackSource(host, target, True, _height(label, target))
                else:
                    sources[target] = PlaybackSource(label, target, False)
    return list(sources.values())


def _choose_quality(sources):
    qualities = {}
    for source in sources:
        if source.height:
            qualities.setdefault('{}p'.format(source.height), source)
    if len(qualities) < 2:
        return next(iter(qualities.values()), sources[0])
    return utils.prefquality(qualities, sort_by=lambda label: int(label[:-1]), reverse=True)


def _choose_source(sources):
    by_host = {}
    for source in sources:
        key = (source.host, '' if source.direct else source.url)
        by_host.setdefault(key, []).append(source)
    hosts = list(by_host.values())
    index = 0
    if len(hosts) > 1 and basics.addon.getSetting('dontask') != 'true':
        index = utils.dialog.select('Select video host', [group[0].host for group in hosts])
    if 0 <= index < len(hosts):
        group = hosts[index]
        return _choose_quality(group) if group[0].direct else group[0]
    return None


def _pick_playback(url):
    source = _fetch(url, fresh=True)
    options = _sources(Page(source), source, url)
    if not options:
        utils.notify(NAME, 'No public playback sources were found.')
        return None
    selected = _choose_source(options)
    if not selected or selected.direct or not _site_url(selected.url):
        return selected
    embed = _fetch(selected.url, fresh=True)
    available = [entry for entry in _sources(Page(embed), embed, selected.url) if entry.direct]
    if available:
        return _choose_quality(available)
    utils.notify(NAME, 'No public video source was found in this player.')
    return None


def _media_headers(url):
    return {'User-Agent': UA, 'Referer': url, 'Accept-Encoding': 'identity'}


def _is_mp4(url):
    return urlsplit(url).path.rstrip('/').lower().endswith('.mp4')


def _mp4_header(data):
    return len(data) >= 8 and data[4:8] in MP4_BOXES


def _content_length(response):
    value = response.headers.get('Content-Length', '')
    return int(value) if value.isascii() and value.isdecimal() else 0


def _range_size(response, offset):
    match = CONTENT_RANGE.fullmatch(response.headers.get('Content-Range', '').strip())
    if response.status != 206 or not match:
        return 0
    first, last, total = map(int, match.groups())
    if first == offset and first <= last < total:
        return total
    return 0


def _probe_mp4(stream, headers):
    """Verify a nonzero open-ended range before selecting a media URL for seeking."""
    offset = 0
    try:
        request = Request(stream, headers=dict(headers, Range='bytes=0-31'))
        with urlopen(request, timeout=3) as response:
            target = response.geturl()
            if not _url(target) or not _mp4_header(response.read(32)):
                return stream, 'unverified'
            size = _range_size(response, 0) if response.status == 206 else _content_length(response)
            refuses_ranges = response.headers.get('Accept-Ranges', '').lower() == 'none'
        if size <= 64:
            return stream, 'unsupported' if refuses_ranges else 'unverified'
        offset = min(size * 3 // 4, size - 32)
        request = Request(target, headers=dict(headers, Range='bytes={}-'.format(offset)))
        with urlopen(request, timeout=3) as response:
            if (response.geturl() == target and _range_size(response, offset) == size
                    and response.headers.get('Content-Encoding', 'identity').lower() == 'identity'
                    and len(response.read(32)) == 32):
                return target, 'verified'
            if response.status == 200:
                # A full response to a later byte request cannot support this seek.
                if _mp4_header(response.read(32)):
                    return stream, 'unsupported'
    except HTTPError as error:
        error.close()
        if offset and error.code == 416:
            return stream, 'unsupported'
    except (HTTPException, OSError, ValueError):
        pass
    return stream, 'unverified'


def _play_ffmpeg_mp4(stream, headers, name):
    options = {key: value for key, value in headers.items() if key != 'Accept-Encoding'}
    options['!Accept-Encoding'] = 'identity'
    path = stream + '|' + urlencode(options, quote_via=quote)
    item = xbmcgui.ListItem(label=name, path=path)
    item.setProperty('inputstream', 'inputstream.ffmpegdirect')
    item.setProperty('inputstream.ffmpegdirect.open_mode', 'ffmpeg')
    item.setProperty('inputstream.ffmpegdirect.is_realtime_stream', 'false')
    item.setProperty('IsPlayable', 'true')
    item.setProperty('script.trakt.exclude', '1')
    item.setMimeType('video/mp4')
    item.setContentLookup(False)
    info = item.getVideoInfoTag()
    info.setTitle(name)
    info.setGenres(['Porn'])
    info.setPlot(xbmc.getInfoLabel('ListItem.Plot'))
    image = xbmc.getInfoImage('ListItem.Thumb')
    item.setArt({'thumb': image, 'icon': 'DefaultVideo.png', 'poster': image})
    if basics.addon_handle >= 0:
        xbmcplugin.setResolvedUrl(basics.addon_handle, True, item)
    else:
        xbmc.Player().play(path, item)


def _play_direct(stream, url, name, download):
    headers = _media_headers(url)
    if download or not _is_mp4(stream):
        headers.pop('Accept-Encoding')
        utils.playvid(stream + '|' + urlencode(headers, quote_via=quote), name, download)
        return
    stream, status = _probe_mp4(stream, headers)
    ffmpeg = status == 'verified' and xbmc.getCondVisibility('System.HasAddon(inputstream.ffmpegdirect)')
    backend = 'ffmpegdirect' if ffmpeg else 'kodi'
    utils.kodilog('Ultrathots MP4 playback: byte ranges {}, backend {}'.format(status, backend))
    if ffmpeg:
        _play_ffmpeg_mp4(stream, headers, name)
        return
    headers['acceptencoding'] = headers.pop('Accept-Encoding')
    if status == 'unsupported':
        headers['seekable'] = '0'
        utils.notify(NAME, 'This stream cannot seek. Use Play from temporary copy to seek.')
    utils.playvid(stream + '|' + urlencode(headers, quote_via=quote), name, download)


def _copy_directory():
    directory = Path(xbmcvfs.translatePath(basics.addon.getAddonInfo('profile'))) / 'ultrathots-playback'
    directory.mkdir(parents=True, exist_ok=True)
    cutoff = time() - 86400
    for path in directory.iterdir():
        if path.name.startswith('ut-') and path.suffix in ('.mp4', '.part'):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
            except OSError:
                pass
    return directory


def _temporary_mp4(stream, headers, progress):
    directory = _copy_directory()
    monitor = xbmc.Monitor()
    part = None
    try:
        with urlopen(Request(stream, headers=headers), timeout=12) as response:
            if (response.status != 200 or not _url(response.geturl())
                    or response.headers.get('Content-Encoding', 'identity').lower() != 'identity'):
                raise ValueError('Expected an uncompressed full-file response.')
            size = _content_length(response)
            if size > disk_usage(directory).free:
                utils.notify(NAME, 'There is not enough free space for this temporary copy.')
                return None
            data = response.read(32)
            if not _mp4_header(data):
                raise ValueError('The server did not return MP4 data.')
            with NamedTemporaryFile(dir=directory, prefix='ut-', suffix='.part', delete=False) as handle:
                part = Path(handle.name)
                received = 0
                updated = float('-inf')
                while data:
                    if progress.iscanceled() or monitor.abortRequested():
                        return None
                    handle.write(data)
                    received += len(data)
                    now = monotonic()
                    if now - updated >= 0.5:
                        percent = min(99, received * 100 // size) if size else 0
                        progress.update(percent, 'Downloaded {:.1f} MB'.format(received / (1024 * 1024)))
                        updated = now
                    data = response.read(256 * 1024)
                if progress.iscanceled() or monitor.abortRequested():
                    return None
            if size and received != size:
                raise ValueError('Incomplete temporary copy.')
        complete = part.with_suffix('.mp4')
        part.replace(complete)
        return str(complete)
    finally:
        if part:
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass


def _finish_playback(download):
    if not download and basics.addon_handle >= 0:
        xbmcplugin.setResolvedUrl(basics.addon_handle, False, xbmcgui.ListItem())


@site.register()
def Playvid(url, name, download=None):
    download = int(str(download) == '1')
    try:
        selected = _pick_playback(url)
        if selected:
            if selected.direct:
                _play_direct(selected.url, url, name, download)
                return
            player = utils.VideoPlayer(name, download)
            try:
                use_universal = basics.addon.getSetting('universal_resolvers') == 'true'
                media = player.resolveurl.HostedMediaFile(selected.url, title=selected.host,
                                                        include_universal=use_universal)
                if media and player.play_from_link_to_resolve(media):
                    return
                if not media:
                    utils.notify(NAME, 'This host is unavailable in the installed ResolveURL version.')
            finally:
                player.progress.close()
    except (HTTPException, OSError, ValueError):
        utils.notify(NAME, 'Unable to load the video source.')
    _finish_playback(download)


@site.register()
def PlayCopy(url, name):
    try:
        selected = _pick_playback(url)
        if not selected:
            return
        if not selected.direct or not _is_mp4(selected.url):
            utils.notify(NAME, 'A temporary copy is available for direct MP4 sources.')
            return
        progress = xbmcgui.DialogProgress()
        progress.create(NAME, 'Preparing a temporary video for seeking…')
        try:
            path = _temporary_mp4(selected.url, _media_headers(url), progress)
        finally:
            progress.close()
        if path:
            utils.playvid(path, name, IA_check='skip')
    except (HTTPException, OSError, ValueError):
        utils.notify(NAME, 'Unable to prepare the temporary video.')
