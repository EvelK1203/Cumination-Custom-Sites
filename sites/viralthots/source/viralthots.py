# -*- coding: utf-8 -*-
"""ViralThots custom site for CuMination by EvelK.

SPDX-License-Identifier: GPL-3.0-or-later
"""

import hashlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from html import unescape
from html.parser import HTMLParser
from http.client import HTTPException
from pathlib import Path
import re
from shutil import disk_usage
from string import ascii_uppercase
from tempfile import NamedTemporaryFile
from time import monotonic, time
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import xbmc
import xbmcgui
import xbmcvfs
from resources.lib import basics, utils
from resources.lib.customsite import CustomSite


site = CustomSite('EvelK', 'viralthots')
NAME = 'ViralThots'
BASE = 'https://viralthots.tv/'
POPULAR = BASE + 'most-popular/'
LATEST = BASE + 'latest-updates/'
MODELS = BASE + 'models/'
CATEGORIES = BASE + 'categories/'
TAGS = BASE + 'tags/'
SEARCH = BASE + 'search/'

POPULAR_BLOCK = 'list_videos_common_videos_list'
LATEST_BLOCK = 'list_videos_latest_videos_list'
MODELS_BLOCK = 'list_models_models_list'
CATEGORIES_BLOCK = 'list_categories_categories_list'
TAGS_BLOCK = 'list_tags_tags_list'
RELATED_BLOCK = 'list_videos_related_videos'

POPULARITY = (
    ('This Week', 'video_viewed_week'), ('Today', 'video_viewed_today'),
    ('This Month', 'video_viewed_month'), ('All Time', 'video_viewed'),
)
QUALITY = (('All', ''), ('HD', '1'), ('Full HD', '2'))
NEW_SORTS = (
    ('Latest', 'post_date'), ('Most Viewed', 'video_viewed'),
    ('Top Rated', 'custom3'), ('Longest', 'duration'),
    ('Most Commented', 'most_commented'), ('Most Favorited', 'most_favourited'),
)
CATEGORY_SORTS = (
    ('Alphabetically', 'title'), ('Most Viewed', 'avg_videos_popularity'),
    ('Top Rated', 'avg_videos_rating'), ('Most Videos', 'total_videos'),
)
CREATOR_LETTERS = (('All', ''),) + tuple((letter, letter) for letter in ascii_uppercase)
TAG_LETTERS = tuple((letter, letter.lower()) for letter in ascii_uppercase) + (('# / Other', 'other'),)
TAG_PAGE_SIZE = 100
IMAGE_TYPES = ('.jpg', '.png', '.gif', '.webp')
IMAGE_ACCEPT = 'image/jpeg,image/png,image/webp;q=0.8,*/*;q=0.1'
IMAGE_MAX_BYTES = 2 * 1024 * 1024
IMAGE_MAX_AGE = 14 * 86400
PLAYBACK_COPY_MAX_AGE = 86400
PLAYBACK_CHUNK = 256 * 1024

LISTING_FILTERS = {
    'PopularVideos': (
        POPULAR, POPULAR_BLOCK, (
            ('Quality', 'is_hd', QUALITY),
            ('Popularity', 'sort_by', POPULARITY),
        ),
    ),
    'New': (LATEST, LATEST_BLOCK, (('Sort by', 'sort_by', NEW_SORTS),)),
    'Creators': (MODELS, MODELS_BLOCK, (('A–Z', 'section', CREATOR_LETTERS),)),
    'Categories': (CATEGORIES, CATEGORIES_BLOCK, (('Sort by', 'sort_by', CATEGORY_SORTS),)),
}

PLAYER_SCRIPT = re.compile(r'<script\b[^>]*>(.*?)</script\s*>', re.I | re.S)
PLAYER_FIELD = re.compile(
    r"""(?<![\w-])['"]?(video(?:_alt)?_url\d*(?:_text)?)['"]?\s*:\s*(['"])(.*?)\2""",
    re.S,
)
CONTENT_RANGE = re.compile(r'bytes\s+(\d+)-(\d+)/(\d+)', re.I)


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
    if parts.scheme == 'https' and parts.hostname and not parts.username:
        return urlunsplit(parts._replace(fragment=''))
    return ''


def _site_url(value, base=BASE):
    url = _http_url(value, base)
    return url if urlsplit(url).hostname in ('viralthots.tv', 'www.viralthots.tv') else ''


def _query(url):
    return dict(parse_qsl(urlsplit(url).query, keep_blank_values=True))


def _with_query(url, params):
    return urlunsplit(urlsplit(url)._replace(query=urlencode(params), fragment=''))


def _block_url(url, block, params):
    return _with_query(url, {
        **params, 'mode': 'async', 'function': 'get_block', 'block_id': block,
    })


def _fetch(url, fresh=False):
    if fresh:
        source = utils._getHtml(url, BASE, headers={'Cache-Control': 'no-cache'})
    else:
        source = utils.getHtml(url, BASE)
    if isinstance(source, bytes):
        source = source.decode('utf-8', 'replace')
    if not source or 'Unable to access this site.' in source or '<title>Just a moment' in source:
        raise ValueError('Website unavailable')
    return source


def _page(url):
    if not _site_url(url):
        return None
    try:
        return _Page(_fetch(url))
    except (OSError, ValueError):
        utils.notify(NAME, 'Unable to load this page.')
        return None


def _plugin(mode, url, **params):
    return utils.addon_sys + '?' + urlencode({'mode': site.get_full_mode(mode), 'url': url, **params})


def _open(mode, url):
    xbmc.executebuiltin('Container.Update(' + _plugin(mode, url) + ')')


def _image(node, base):
    image = next(node.nodes('img'), None)
    if image is None:
        return '', False
    for key in ('data-webp', 'data-original', 'data-src', 'src'):
        url = _http_url(image.attrs.get(key, ''), base)
        if url:
            check_type = key == 'data-webp' or '/videos_screenshots/' in urlsplit(url).path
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
    """Keep video art available when Kodi returns to a listing after playback."""

    def __init__(self, listing):
        self.directory = Path(basics.profileDir) / 'thumbnails' / site.name / 'art'
        self.headers = {
            'User-Agent': utils.USER_AGENT,
            'Referer': urlunsplit(urlsplit(listing)._replace(query='', fragment='')),
            'Accept': IMAGE_ACCEPT,
            'Accept-Encoding': 'identity',
        }

    def _clean(self):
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

    def _remote_url(self, url):
        return url + '|' + urlencode(self.headers)

    def _write(self, path, data):
        temporary = None
        try:
            with NamedTemporaryFile(dir=self.directory, suffix='.tmp', delete=False) as target:
                temporary = Path(target.name)
                target.write(data)
            temporary.replace(path)
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

    def _display_path(self, path):
        if path.suffix != '.webp':
            return str(path)
        # Kodi's image VFS decodes the correctly labelled WebP into its JPEG or PNG cache.
        wrapped = 'image://' + quote(str(path), safe='') + '/'
        try:
            with closing(xbmcvfs.File(wrapped)) as image:
                data = image.readBytes(IMAGE_MAX_BYTES + 1)
            extension = _image_extension(data)
            if extension in ('.jpg', '.png') and len(data) <= IMAGE_MAX_BYTES:
                display = path.with_suffix(extension)
                self._write(display, data)
                return str(display)
        except (OSError, RuntimeError, ValueError):
            pass
        return str(path)

    def _get(self, url, deadline):
        key = hashlib.sha256(url.encode('utf-8')).hexdigest()
        try:
            for extension in IMAGE_TYPES:
                path = self.directory / (key + extension)
                if path.is_file() and time() - path.stat().st_mtime < IMAGE_MAX_AGE:
                    return self._display_path(path)

            remaining = deadline - monotonic()
            if remaining <= 0:
                return self._remote_url(url)
            request = Request(url, headers=self.headers)
            with urlopen(request, timeout=min(remaining, 3)) as response:
                data = response.read(IMAGE_MAX_BYTES + 1)
            extension = _image_extension(data)
            if not extension or len(data) > IMAGE_MAX_BYTES:
                return self._remote_url(url)
            path = self.directory / (key + extension)
            self._write(path, data)
            return self._display_path(path)
        except (OSError, ValueError):
            return self._remote_url(url)

    def prepare(self, urls):
        urls = tuple(dict.fromkeys(urls))
        if not urls:
            return {}
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            return {url: self._remote_url(url) for url in urls}
        self._clean()
        deadline = monotonic() + 4.0
        with ThreadPoolExecutor(max_workers=min(8, len(urls))) as pool:
            return dict(zip(urls, pool.map(lambda url: self._get(url, deadline), urls)))


def _video_cards(container, url):
    rows, seen = [], set()
    for anchor in container.nodes('a'):
        if not anchor.has_class('card__media'):
            continue
        link = _site_url(anchor.attrs.get('href', ''), url)
        path = urlsplit(link).path.rstrip('/')
        title = _clean(anchor.attrs.get('title'))
        if not path.startswith('/video/') or not title or path in seen:
            continue
        seen.add(path)
        image, check_type = _image(anchor, url)
        duration = anchor.first_class('card__duration')
        badge = anchor.first_class('badge--fhd') or anchor.first_class('badge--hd')
        rows.append((link, title, image, check_type,
                     duration.text() if duration else '', badge.text() if badge else ''))
    return rows


def _add_videos(rows, url):
    images = [row[2] for row in rows if row[2] and row[3]]
    cached = {}
    if images:
        cached = _Thumbnails(url).prepare(images)
        local = [value for value in cached.values() if '|' not in value]
        webp = sum(value.endswith('.webp') for value in local)
        utils.kodilog('ViralThots thumbnails: {} local ({} WebP), {} remote'.format(
            len(local), webp, len(cached) - len(local)), xbmc.LOGDEBUG)
    for link, title, image, _, duration, quality in rows:
        context = [
            (_white('Lookup Info'), 'RunPlugin(' + _plugin('LookupInfo', link) + ')'),
            (_white('Related Porn Videos'), 'Container.Update(' + _plugin('Related', link) + ')'),
            (_white('Play from temporary copy'), 'PlayMedia(' + _plugin('PlayCopy', link, name=title) + ')'),
        ]
        site.add_download_link(
            _white(title), link, 'Playvid', cached.get(image, image) or site.image or site.img_movies,
            desc=title, duration=duration, quality=quality, contextm=context,
        )


def _parameters(value):
    return dict(field.split(':', 1) for field in value.split(';') if ':' in field)


def _next_page(page, url, block, mode):
    pager = page.ids.get(block + '_pagination')
    if pager is None:
        return
    anchor = next((a for a in pager.nodes('a') if a.text().casefold() in ('next', 'load more...')
                   or a.attrs.get('rel') == 'next'), None)
    if anchor is None:
        return
    state = _query(url)
    pagination = _parameters(anchor.attrs.get('data-parameters', ''))
    if any(field == 'from' or field.startswith('from_') for field in pagination):
        # The site can omit these settings from its pagination link parameters.
        filters = {key: state[key] for key in ('sort_by', 'is_hd', 'section') if key in state}
        destination = _block_url(url, block, {**state, **pagination, **filters})
    else:
        destination = _site_url(anchor.attrs.get('href', ''), url)
        if destination and state:
            destination = _with_query(destination, {**state, **_query(destination)})
    if destination and destination != url:
        site.add_dir(_white('Next Page'), destination, mode, site.img_next)


def _video_section(page, exact):
    if exact:
        return exact, page.ids.get(exact + '_items') or page.ids.get(exact)
    for name, node in page.ids.items():
        if (name.startswith('list_videos_') and name.endswith('_items')
                and not name.startswith(('list_videos_related_', 'list_videos_sidebar_'))):
            return name[:-6], node
    return '', page.ids.get('main') or page.root


def _show_videos(page, url, mode, block=''):
    block, container = _video_section(page, block or _query(url).get('block_id'))
    if container is None and _query(url).get('mode') == 'async' and 'main' not in page.ids:
        container = page.root
    rows = _video_cards(container, url) if container is not None else []
    if mode == 'Related':
        current = urlsplit(url).path.rstrip('/')
        rows = [row for row in rows if urlsplit(row[0]).path.rstrip('/') != current]
    if rows:
        _add_videos(rows, url)
        if block:
            _next_page(page, url, block, mode)
    else:
        utils.notify(NAME, 'No related videos found.' if mode == 'Related' else 'No videos found.')


def _add_filters(url, mode):
    state = _query(url)
    for label, key, options in LISTING_FILTERS[mode][2]:
        value = state.get(key, options[0][1])
        selected = next((title for title, option in options if option == value), options[0][0])
        target = _with_query(url, {**state, '_filter': key, '_listing': mode})
        site.add_dir(_white('{}: {}'.format(label, selected)), target, 'Filter', site.img_filters, Folder=False)


def _select(label, options, current):
    values = [value for _, value in options]
    index = utils.dialog.select(label, [title for title, _ in options],
                                preselect=values.index(current) if current in values else -1)
    return values[index] if 0 <= index < len(values) else None


def _listing(url, mode):
    _add_filters(url, mode)
    page = _page(url)
    if page is not None:
        _show_videos(page, url, mode, LISTING_FILTERS[mode][1])
    utils.eod(cache=False)


def _directory(url, mode, prefix):
    _add_filters(url, mode)
    page = _page(url)
    block = LISTING_FILTERS[mode][1]
    if page is not None:
        container = page.ids.get(block + '_items') or page.ids.get(block)
        if container is None and _query(url).get('mode') == 'async' and 'main' not in page.ids:
            container = page.root
        rows = _lookup_links(container, url, prefix, card_only=True) if container else []
        for title, link, image in rows:
            site.add_dir(_white(title), link, 'Videos', image or site.image)
        if rows:
            _next_page(page, url, block, mode)
        else:
            utils.notify(NAME, 'No {} found.'.format(mode.lower()))
    utils.eod()


def _lookup_links(container, url, prefix, card_only=False):
    rows, seen = [], set()
    for anchor in container.nodes('a'):
        if card_only and not anchor.has_class('card__media'):
            continue
        link = _site_url(anchor.attrs.get('href', ''), url)
        path = urlsplit(link).path.rstrip('/')
        if not path.startswith(prefix) or path in seen:
            continue
        title = _clean(anchor.attrs.get('title')) or anchor.text()
        if title:
            seen.add(path)
            rows.append((title, link, _image(anchor, url)[0] if card_only else ''))
    return rows


def _details(page, url):
    main = page.ids.get('main') or page.root
    chips = main.first_class('entry-tags')
    sections = (
        ('Model', '/models/', 'video_view_video_view_models_items'),
        ('Categories', '/categories/', 'video_view_video_view_categories_items'),
        ('Tags', '/tags/', ''),
    )
    for label, prefix, block in sections:
        links = _lookup_links(chips, url, prefix) if chips else []
        if not links and block in page.ids:
            links = _lookup_links(page.ids[block], url, prefix)
        yield label, links


def _tag_rows(page, letter):
    container = page.ids.get(TAGS_BLOCK + '_items')
    if container is None:
        return []
    rows, seen = [], set()
    active = False
    for item in container.children:
        if not isinstance(item, _Node) or item.tag != 'li':
            continue
        marker = item.attrs.get('id', '')
        if marker.startswith(TAGS_BLOCK + '-'):
            if active:
                break
            active = marker == TAGS_BLOCK + '-' + letter
        if not active:
            continue
        anchor = next(item.nodes('a'), None)
        if anchor is not None:
            url = _site_url(anchor.attrs.get('href', ''), TAGS)
            name = _clean(''.join(child for child in anchor.children if isinstance(child, str)))
            if name.startswith('#'):
                name = name[1:]
            if url and name and url not in seen and urlsplit(url).path.rstrip('/').startswith('/tags/'):
                seen.add(url)
                rows.append((name, url))
    return rows


def _search_url(keyword):
    # Mirror the search form's URL encoding for spaces, punctuation and literal hyphens.
    keyword = re.sub(r' +', '-', keyword.strip().replace('-', '[dash]'))
    keyword = keyword.replace('?', '').replace('&', '%26').replace('/', '%2F').replace('[dash]', '--')
    return SEARCH + quote(keyword, safe="!'()*") + '/' if keyword else ''


def _stream_url(raw, url):
    target = _http_url(unescape(raw).replace(r'\/', '/'), url)
    path = urlsplit(target).path.rstrip('/').lower()
    if path.endswith(('.mp4', '.m3u8', '.webm')) or (
            _site_url(target) and path.startswith('/get_file/')):
        return target
    return ''


def _playback_sources(source, url):
    sources = {}
    for script in PLAYER_SCRIPT.findall(source):
        if 'kt_player' not in script and 'flashvars' not in script:
            continue
        fields = {name: value for name, _, value in PLAYER_FIELD.findall(script)}
        for field, value in fields.items():
            if field.endswith('_text'):
                continue
            target = _stream_url(value, url)
            if not target:
                continue
            label = fields.get(field + '_text', '').strip().lower()
            match = re.search(r'\b(\d{3,4})(?:p|\b)', label)
            quality = '2160p' if label == '4k' else match[1] + 'p' if match else ''
            sources.setdefault(quality, target)
    if sources:
        return sources
    page = _Page(source)
    player = page.ids.get('kt_player')
    if player:
        for node in (*player.nodes('video'), *player.nodes('source')):
            target = _stream_url(node.attrs.get('src', ''), url)
            if target:
                return {'': target}
    return sources


def _mp4_candidate(url):
    path = urlsplit(url).path.rstrip('/').lower()
    return path.endswith('.mp4') or bool(_site_url(url) and path.startswith('/get_file/'))


def _media_headers(referer):
    return {'Referer': referer, 'User-Agent': utils.USER_AGENT, 'Accept-Encoding': 'identity'}


def _is_mp4(response, sample):
    content_type = response.headers.get('Content-Type', '').partition(';')[0].strip().lower()
    return content_type in ('video/mp4', 'application/mp4') or (
        content_type in ('', 'video/mpeg', 'application/octet-stream', 'binary/octet-stream')
        and sample[4:8] in (b'ftyp', b'moov', b'mdat', b'free', b'wide', b'styp'))


def _range_total(response, offset):
    match = CONTENT_RANGE.fullmatch(response.headers.get('Content-Range', '').strip())
    if response.status != 206 or match is None:
        return None
    first, last, total = map(int, match.groups())
    if (first == offset and first <= last == total - 1
            and response.headers.get('Content-Encoding', 'identity').lower() == 'identity'
            and response.headers.get('Accept-Ranges', '').lower() != 'none'):
        return total
    return None


def _prepare_stream(stream, headers):
    """Check a distant byte offset, using the same open-ended Range syntax as Kodi."""
    try:
        request = Request(stream, headers={**headers, 'Range': 'bytes=0-'})
        with urlopen(request, timeout=4) as response:
            target = _http_url(response.geturl())
            if not target or not _is_mp4(response, response.read(32)):
                return stream, 'unknown'
            total = _range_total(response, 0)
            if total is None:
                return stream, 'unsupported' if response.status in (200, 206) else 'unknown'
        if total <= 64:
            return stream, 'unknown'

        offset = min(total * 3 // 4, total - 32)
        request = Request(target, headers={**headers, 'Range': 'bytes={}-'.format(offset)})
        try:
            with urlopen(request, timeout=4) as response:
                if _range_total(response, offset) != total:
                    return stream, 'unsupported' if response.status in (200, 206) else 'unknown'
                if response.geturl() == target and len(response.read(32)) == 32:
                    return target, 'verified'
        except HTTPError as error:
            error.close()
            if error.code == 416:
                return stream, 'unsupported'
    except HTTPError as error:
        error.close()
    except (OSError, ValueError, HTTPException):
        pass
    return stream, 'unknown'


def _copy_directory():
    directory = Path(basics.profileDir) / 'playback' / site.name
    directory.mkdir(parents=True, exist_ok=True)
    for path in directory.iterdir():
        if path.suffix in ('.mp4', '.part'):
            try:
                if time() - path.stat().st_mtime > PLAYBACK_COPY_MAX_AGE:
                    path.unlink(missing_ok=True)
            except OSError:
                pass
    return directory


def _copy_mp4(stream, headers, directory, progress):
    part = None
    monitor = xbmc.Monitor()
    try:
        with urlopen(Request(stream, headers=headers), timeout=12) as response:
            if (response.status != 200 or not _http_url(response.geturl())
                    or response.headers.get('Content-Encoding', 'identity').lower() != 'identity'):
                raise ValueError('Expected a full uncompressed media response')
            length = response.headers.get('Content-Length', '')
            length = int(length) if length.isascii() and length.isdecimal() else 0
            if length and length > disk_usage(directory).free:
                utils.notify(NAME, 'Not enough free space for this video.')
                return None
            sample = response.read(32)
            if not sample or not _is_mp4(response, sample):
                raise ValueError('Expected MP4 data')
            with NamedTemporaryFile(dir=directory, suffix='.part', delete=False) as handle:
                part = Path(handle.name)
                handle.write(sample)
                received = len(sample)
                updated = -1.0
                while True:
                    if progress.iscanceled() or monitor.abortRequested():
                        return None
                    data = response.read(PLAYBACK_CHUNK)
                    if not data:
                        break
                    handle.write(data)
                    received += len(data)
                    now = monotonic()
                    if now - updated >= 0.5:
                        percent = min(99, received * 100 // length) if length else 0
                        progress.update(percent, 'Downloaded {:.0f} MB'.format(received / (1024 * 1024)))
                        updated = now
            if length and received != length:
                raise ValueError('Incomplete video')
        path = part.with_suffix('.mp4')
        part.replace(path)
        return str(path)
    finally:
        if part is not None:
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass


def _play_copy(stream, url, name):
    if not _mp4_candidate(stream):
        utils.notify(NAME, 'A temporary copy is available for MP4 videos.')
        return
    progress = xbmcgui.DialogProgress()
    progress.create(NAME, 'Preparing a temporary video for seeking…')
    try:
        path = _copy_mp4(stream, _media_headers(url), _copy_directory(), progress)
    except (OSError, ValueError, HTTPException) as error:
        if isinstance(error, HTTPError):
            error.close()
        utils.kodilog('ViralThots temporary playback copy failed: ' + type(error).__name__)
        utils.notify(NAME, 'Unable to prepare the temporary video.')
        return
    finally:
        progress.close()
    if path:
        utils.playvid(path, name, IA_check='skip')


@site.register(default_mode=True)
def Main():
    PopularVideos(_with_query(POPULAR, {'sort_by': POPULARITY[0][1]}))


@site.register()
def PopularVideos(url):
    site.add_dir(_white('New'), LATEST, 'New', site.img_movies)
    site.add_dir(_white('Creators'), MODELS, 'Creators', site.img_movies)
    site.add_dir(_white('Categories'), CATEGORIES, 'Categories', site.img_cat)
    site.add_dir(_white('Tags'), TAGS, 'Tags', site.img_cat)
    site.add_dir(_white('Search'), SEARCH, 'Search', site.img_search)
    _listing(url, 'PopularVideos')


@site.register()
def New(url):
    _listing(url, 'New')


@site.register()
def Creators(url):
    _directory(url, 'Creators', '/models/')


@site.register()
def Categories(url):
    _directory(url, 'Categories', '/categories/')


@site.register()
def Filter(url):
    query = _query(url)
    mode = query.get('_listing')
    if mode not in LISTING_FILTERS:
        return
    base, block, filters = LISTING_FILTERS[mode]
    params = {key: query[key] for _, key, _ in filters if key in query}
    for label, key, options in filters:
        if key != query.get('_filter'):
            continue
        current = params.get(key, options[0][1])
        value = _select(label, options, current)
        if value is None or value == current:
            return
        if value:
            params[key] = value
        else:
            params.pop(key, None)
        if mode == 'PopularVideos':
            params.setdefault('sort_by', POPULARITY[0][1])
        if mode == 'Creators':
            destination = _with_query(base, params)
        else:
            destination = _block_url(base, block, params)
        _open(mode, destination)
        return


@site.register()
def Videos(url):
    page = _page(url)
    if page is not None:
        _show_videos(page, url, 'Videos')
    utils.eod(cache=False)


@site.register()
def Search(url, keyword=None):
    if not keyword:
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
    letter = query.get('letter', 'a')
    labels = {value: label for label, value in TAG_LETTERS}
    if letter not in labels:
        letter = 'a'
    try:
        number = max(1, int(query.get('page', 1)))
    except ValueError:
        number = 1
    site.add_dir(_white('A–Z: ' + labels[letter]), _with_query(TAGS, {'letter': letter}),
                 'TagLetter', site.img_filters, Folder=False)
    page = _page(TAGS)
    if page is not None:
        tags = _tag_rows(page, letter)
        start, stop = (number - 1) * TAG_PAGE_SIZE, number * TAG_PAGE_SIZE
        for label, target in tags[start:stop]:
            site.add_dir(_white(label), target, 'Videos', site.img_cat)
        if stop < len(tags):
            target = _with_query(TAGS, {'letter': letter, 'page': number + 1})
            site.add_dir(_white('Next Page'), target, 'Tags', site.img_next)
        if start >= len(tags):
            utils.notify(NAME, 'No tags found.')
    utils.eod()


@site.register()
def TagLetter(url):
    current = _query(url).get('letter', 'a')
    letter = _select('Tags A–Z', TAG_LETTERS, current)
    if letter and letter != current:
        _open('Tags', _with_query(TAGS, {'letter': letter}))


@site.register()
def LookupInfo(url):
    page = _page(url)
    if page is None:
        return
    rows = []
    for heading, links in _details(page, url):
        rows.append(('[B]' + heading + '[/B]', None))
        rows.extend(('    ' + label, target)
                    for label, target, _ in (links or [('None listed', None, '')]))
    labels = [label for label, _ in rows]
    while True:
        index = utils.dialog.select(NAME + ' - Lookup Info', labels)
        if not 0 <= index < len(rows):
            return
        target = rows[index][1]
        if target:
            _open('Videos', target)
            return


@site.register()
def Related(url):
    page = _page(url)
    if page is not None:
        _show_videos(page, url, 'Related', RELATED_BLOCK)
    utils.eod(cache=False)


def _pick_stream(url):
    try:
        sources = _playback_sources(_fetch(url, fresh=True), url)
    except (OSError, ValueError):
        utils.notify(NAME, 'Unable to load the video page.')
        return
    if not sources:
        utils.notify(NAME, 'No playable stream found on this page.')
        return
    fallback = sources.pop('', '')
    if len(sources) > 1:
        return utils.prefquality(sources, sort_by=lambda label: int(label[:-1]), reverse=True)
    return next(iter(sources.values()), fallback)


@site.register()
def Playvid(url, name, download=None):
    url = _site_url(url)
    stream = _pick_stream(url) if url else None
    if not stream:
        return
    headers = _media_headers(url)
    if str(download) == '1':
        utils.playvid(stream + '|' + urlencode(headers, quote_via=quote), name, 1)
        return
    if _mp4_candidate(stream):
        stream, state = _prepare_stream(stream, headers)
        utils.kodilog('ViralThots MP4 byte-range check: ' + state)
        if state == 'unsupported':
            choice = utils.dialog.select('ViralThots - Server did not support seeking',
                                         ['Play from temporary copy', 'Stream without seeking'])
            if choice == 0:
                _play_copy(stream, url, name)
                return
            if choice != 1:
                return
            headers['seekable'] = '0'
    utils.playvid(stream + '|' + urlencode(headers, quote_via=quote), name)


@site.register()
def PlayCopy(url, name):
    url = _site_url(url)
    stream = _pick_stream(url) if url else None
    if stream:
        _play_copy(stream, url, name)


