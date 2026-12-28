# -*- coding: utf-8 -*-
"""CamHub custom site for CuMination / Kodi 19+. Author: EvelK."""

import hashlib
import os
import re
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener

from kodi_six import xbmc, xbmcgui, xbmcvfs
from resources.lib import basics, utils
from resources.lib.customsite import CustomSite


BASE = 'https://www.camhub.cc/'
AUTHOR = 'EvelK'
CUSTOM_NAME = 'camhub_evelk'
VERSION = '1.0.2'
MAX_THUMB_BYTES = 4 * 1024 * 1024
VOID_TAGS = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
             'link', 'meta', 'param', 'source', 'track', 'wbr'}


class _CamHubSite(CustomSite):
    @property
    def image(self):
        # CuMination renames artwork during import. Use its absolute local path
        # so Windows and Android do not have to decode the site's SVG.
        path = os.path.join(basics.customSitesDir,
                            '{}_{}_img.png'.format(AUTHOR, CUSTOM_NAME))
        return getattr(utils, 'TRANSLATEPATH', lambda value: value)(path)


site = _CamHubSite(AUTHOR, CUSTOM_NAME)


class _Node:
    def __init__(self, tag='', attrs=None, parent=None):
        self.tag = tag
        self.attrs = dict(attrs or [])
        self.parent = parent
        self.parts = []

    def get(self, key, default=''):
        return self.attrs.get(key, default) or default

    def has_class(self, name):
        return name in self.get('class').split()

    def walk(self, tag=None, cls=None):
        if (tag is None or self.tag == tag) and (cls is None or self.has_class(cls)):
            yield self
        for part in self.parts:
            if isinstance(part, _Node):
                for node in part.walk(tag, cls):
                    yield node

    def text(self):
        if self.tag in ('script', 'style'):
            return ''
        return ' '.join(part.text() if isinstance(part, _Node) else part
                        for part in self.parts)


class _Tree(HTMLParser):
    def __init__(self, markup):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.root = _Node()
        self.stack = [self.root]
        self.feed(markup)
        self.close()

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, attrs, self.stack[-1])
        self.stack[-1].parts.append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        self.stack[-1].parts.append(data)


def _clean(value):
    value = unescape(unescape(value or ''))
    value = re.sub(r'<[^>]*(?:>|$)', '', value)
    return re.sub(r'\s+', ' ', value).strip()


def _url(value, base=BASE):
    value = unescape(value or '').strip().replace('\\/', '/')
    if not value or value.lower().startswith(('#', 'javascript:', 'data:', 'blob:')):
        return ''
    address = urljoin(base, value)
    return address if urlsplit(address).scheme in ('http', 'https') else ''


def _query(url, **updates):
    split = urlsplit(url)
    params = dict(parse_qsl(split.query, keep_blank_values=True))
    params.update(updates)
    return urlunsplit((split.scheme, split.netloc, split.path, urlencode(params), ''))


def _plugin(mode, url):
    return utils.addon_sys + '?' + urlencode({'mode': site.get_full_mode(mode), 'url': url})


def _notify(message):
    utils.notify('CamHub', message)


def _fetch(url, fresh=False):
    # Playback tokens and AJAX blocks must not come from the addon's page cache.
    fresh = fresh or dict(parse_qsl(urlsplit(url).query)).get('mode') == 'async'
    for attempt in range(2):
        request_url = _query(url, _=str(int(time.time() * 1000000))) if fresh or attempt else url
        try:
            markup = utils.getHtml(request_url, referer=BASE, headers={'Referer': BASE})
        except HTTPError as exc:
            status = exc.code
            exc.close()
            if attempt == 0 and status in (408, 429, 500, 502, 503, 504):
                continue
            raise
        if isinstance(markup, bytes):
            markup = markup.decode('utf-8', 'replace')
        if not markup or re.search(r'<(?:title|h1)>\s*Site Unavailable\s*</', markup, re.I):
            raise ValueError('Website unavailable')
        return markup


def _log_failure(action, exc):
    status = ' HTTP {}'.format(exc.code) if isinstance(exc, HTTPError) else ''
    utils.kodilog('CamHub v{}: {} failed ({}{})'.format(
        VERSION, action, type(exc).__name__, status))


def _page(url):
    try:
        return _Tree(_fetch(url)).root
    except Exception as exc:
        _log_failure('page request', exc)
        _notify('Unable to load this page. Please try again.')
        return None


def _first_text(node, *classes):
    for cls in classes:
        value = next((_clean(item.text()) for item in node.walk(cls=cls)), '')
        if value:
            return value
    return ''


def _is_private(card):
    markers = {'private', 'is-private', 'private-video', 'video-private',
               'line-private', 'ico-private', 'icon-private'}
    for node in card.walk():
        if markers.intersection(node.get('class').lower().split()):
            return True
        if any(node.get(key).lower() in ('1', 'true', 'yes', 'private')
               for key in ('data-private', 'data-is-private', 'data-visibility')):
            return True
    return False


def _image(node, base, video_url=''):
    alternatives = []
    for image in node.walk('img'):
        # KVS can copy data-webp into data-original when a browser or
        # FlareSolverr renders a page. That URL can end in .jpg while returning
        # WebP bytes. Check every regular source before using that alternate.
        webp = _url(image.get('data-webp'), base)
        for attr in ('data-jpeg', 'data-jpg', 'data-original', 'data-src',
                     'data-lazy-src', 'src'):
            value = image.get(attr)
            address = _url(value, base)
            if not address or re.search(r'_files(?:/|%2f)', address, re.I):
                continue
            if re.search(r'(?:blank|placeholder|loading|no[_-]?image)\.(?:gif|png|svg)', address, re.I):
                continue
            if address == webp or re.search(r'\.(?:webp|avif)(?:\?|$)', address, re.I):
                alternatives.append(address)
                continue
            return address
        if webp and not re.search(r'_files(?:/|%2f)', webp, re.I):
            alternatives.append(webp)
    if alternatives:
        return alternatives[0]
    match = re.search(r'/videos/(\d+)(?:/|$)', video_url)
    if match:
        number = int(match.group(1))
        return BASE + 'contents/videos_screenshots/{}/{}/336x189/1.jpg'.format(
            number // 1000 * 1000, number)
    return ''


def _thumb_type(data):
    if data.startswith(b'\xff\xd8\xff'):
        return 'jpg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'webp'
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return 'gif'
    return ''


def _thumb_directory():
    directory = os.path.join(basics.customSitesDir, 'EvelK_camhub_thumbnails_v2')
    directory = getattr(utils, 'TRANSLATEPATH', lambda value: value)(directory)
    os.makedirs(directory, exist_ok=True)
    return directory


def _write_image(path, data):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=os.path.dirname(path), suffix='.tmp',
                                         delete=False) as output:
            temporary = output.name
            output.write(data)
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary and os.path.isfile(temporary):
            os.unlink(temporary)


def _download_thumbnail(url, referer):
    headers = _media_headers(referer, url)
    headers.pop('Cookie', None)
    headers['Accept'] = 'image/jpeg,image/png,image/webp,image/*;q=0.8'
    jar = getattr(utils, 'cj', None)
    opener = build_opener(HTTPCookieProcessor(jar)) if jar is not None else build_opener()
    response = opener.open(Request(url, headers=headers), timeout=8)
    try:
        data = response.read(MAX_THUMB_BYTES + 1)
    finally:
        response.close()
    if len(data) > MAX_THUMB_BYTES or not _thumb_type(data):
        raise ValueError('Invalid thumbnail data')
    return data


def _cached_thumbnail(url, referer):
    temporary = None
    try:
        directory = _thumb_directory()
        key = hashlib.sha256(url.encode('utf-8')).hexdigest()
        for extension in ('jpg', 'png'):
            path = os.path.join(directory, key + '.' + extension)
            if os.path.isfile(path):
                with open(path, 'rb') as existing:
                    if _thumb_type(existing.read(16)) == extension:
                        os.utime(path, None)
                        return path, 'hit'
        data = _download_thumbnail(url, referer)
        extension = _thumb_type(data)
        converted = extension not in ('jpg', 'png')
        if converted:
            # Kodi 21 selects its decoder from the extension and only sniffs
            # JPEG/PNG/TIFF. A WebP response named .jpg is therefore decoded
            # incorrectly. Save it as .webp, then read Kodi's image:// VFS:
            # CImageFile opens the texture cache, which decodes through native
            # FFmpeg and returns a newly encoded JPEG or PNG. No Pillow or
            # platform-specific binary module is needed.
            with tempfile.NamedTemporaryFile(dir=directory, suffix='.' + extension,
                                             delete=False) as source:
                temporary = source.name
                source.write(data)
            wrapped = 'image://' + quote(temporary, safe='') + '/'
            decoded = xbmcvfs.File(wrapped)
            try:
                data = bytes(decoded.readBytes(MAX_THUMB_BYTES + 1))
            finally:
                decoded.close()
            extension = _thumb_type(data)
        if extension not in ('jpg', 'png') or len(data) > MAX_THUMB_BYTES:
            raise ValueError('Native image conversion failed')
        path = os.path.join(directory, key + '.' + extension)
        _write_image(path, data)
        return path, 'converted' if converted else 'downloaded'
    except Exception as exc:
        status = str(exc.code) if isinstance(exc, HTTPError) else type(exc).__name__
        if isinstance(exc, HTTPError):
            exc.close()
        return '', 'failed:' + status
    finally:
        if temporary and os.path.isfile(temporary):
            os.unlink(temporary)


def _prepare_thumbnails(urls, referer):
    urls = list(dict.fromkeys(url for url in urls if url.startswith(('https://', 'http://'))))
    if not urls:
        return {}
    with ThreadPoolExecutor(max_workers=min(6, len(urls))) as pool:
        results = list(pool.map(lambda url: _cached_thumbnail(url, referer), urls))
    counts = Counter(status for path, status in results)
    utils.kodilog('CamHub v{}: thumbnail cache {}'.format(
        VERSION, ', '.join('{}={}'.format(key, counts[key]) for key in sorted(counts))))
    # Only the plugin's generated thumbnail files are managed here.
    try:
        directory = _thumb_directory()
        files = [os.path.join(directory, name) for name in os.listdir(directory)
                 if re.fullmatch(r'[0-9a-f]{64}\.(?:jpg|png)', name)]
        if len(files) > 2000:
            for path in sorted(files, key=os.path.getmtime)[:-2000]:
                os.unlink(path)
    except OSError:
        pass
    return {url: path for url, (path, status) in zip(urls, results) if path}


def _cards(scope):
    result = list(scope.walk(cls='item')) or list(scope.walk(cls='thumb'))
    return result or [node for node in scope.walk('a') if next(node.walk('img'), None)]


def _video_scopes(root, current, related=False):
    scopes = [node for node in root.walk()
              if node.get('id').endswith('_items')
              and node.get('id').startswith(('list_videos_', 'playlist_view_'))]
    if related:
        return [node for node in scopes if 'related' in node.get('id')]
    active = dict(parse_qsl(urlsplit(current).query)).get('block_id')
    if active:
        matching = [node for node in scopes if node.get('id') == active + '_items']
        if matching:
            return matching
    if scopes:
        return [node for node in scopes if 'related' not in node.get('id')]
    # Some KVS asynchronous responses contain only the requested card fragment.
    if dict(parse_qsl(urlsplit(current).query)).get('mode') == 'async':
        return [root]
    return list(root.walk(cls='list-videos')) or list(root.walk(cls='playlist')) or [root]


def _video_anchor(card):
    return next((node for node in card.walk('a')
                 if re.search(r'/videos/\d+(?:/|$)', node.get('href'))), None)


def _videos(root, current, related=False):
    scopes = _video_scopes(root, current, related)
    cards = [card for scope in scopes for card in _cards(scope)]
    # If the same ID appears in two homepage sections, a private marker wins.
    private_ids = set()
    for card in cards:
        anchor = _video_anchor(card)
        if anchor is not None and _is_private(card):
            private_ids.add(re.search(r'/videos/(\d+)', anchor.get('href')).group(1))
    result, seen = [], set()
    for card in cards:
        anchor = _video_anchor(card)
        if anchor is None:
            continue
        address = _url(anchor.get('href'), current)
        key = re.search(r'/videos/(\d+)', address).group(1) if address else ''
        if not key or key in seen or key in private_ids:
            continue
        title = _clean(anchor.get('title')) or _first_text(card, 'title', 'video-title')
        if not title:
            title = next((_clean(node.get('alt')) for node in card.walk('img')), '')
        if not title:
            continue
        seen.add(key)
        result.append({'url': address, 'title': title,
                       'image': _image(card, current, address),
                       'duration': _first_text(card, 'time', 'duration'),
                       'quality': _first_text(card, 'qualtiy', 'quality', 'is-hd')})
    return result


def _parameters(value):
    return dict(part.split(':', 1) for part in unescape(value).split(';') if ':' in part)


def _next(root, current, prefixes=('list_videos_', 'playlist_view_')):
    existing = dict(parse_qsl(urlsplit(current).query, keep_blank_values=True))
    active = existing.get('block_id')
    controls = [node for node in root.walk()
                if node.get('id').endswith('_pagination')
                and node.get('id').startswith(prefixes)]
    if active:
        controls = [node for node in controls if node.get('id') == active + '_pagination']
    if not controls:
        controls = list(root.walk(cls='pagination')) + list(root.walk(cls='load-more'))
        if active:
            controls = [node for node in controls
                        if not node.get('id') or node.get('id') == active + '_pagination']
    # The homepage also has a watched-now carousel. Continue its main feed.
    controls.sort(key=lambda node: ('watched_right_now' in node.get('id'),
                                    'most_recent' not in node.get('id')))
    for control in controls:
        anchor = next((node for node in control.walk('a')
                       if node.has_class('next') or node.get('rel') == 'next'
                       or (node.parent is not None and node.parent.has_class('next'))
                       or node.get('data-append-items-to')
                       or (control.has_class('load-more') and node.get('data-parameters'))), None)
        if anchor is None:
            continue
        params = _parameters(anchor.get('data-parameters'))
        block = anchor.get('data-block-id') or control.get('id').rsplit('_pagination', 1)[0]
        address = _url(anchor.get('href'), current)
        if params and block:
            merged = {key: value for key, value in existing.items()
                      if key != '_' and not key.startswith('from')}
            merged.update(params)
            merged.update(mode='async', function='get_block', block_id=block)
            split = urlsplit(current)
            address = urlunsplit((split.scheme, split.netloc, split.path, urlencode(merged), ''))
        if address and address != current:
            number = next((value for key, value in params.items() if key.startswith('from')), '')
            return address, str(int(number)) if number.isdigit() else ''
    return None


def _add_next(root, url, mode, prefixes=('list_videos_', 'playlist_view_')):
    page = _next(root, url, prefixes)
    if page:
        address, number = page
        site.add_dir('Next Page' + (' ({})'.format(number) if number else ''),
                     address, mode, site.img_next)


def _add_videos(root, url, related=False):
    videos = _videos(root, url, related)
    artwork = _prepare_thumbnails([item['image'] for item in videos], url)
    for item in videos:
        menu = [('Lookup Info', 'RunPlugin({})'.format(_plugin('LookupInfo', item['url']))),
                ('Related Porn Videos', 'Container.Update({})'.format(_plugin('Related', item['url'])))]
        site.add_download_link(item['title'], item['url'], 'Playvid',
                               artwork.get(item['image']) or site.image, item['title'], stream=True,
                               duration=item['duration'], quality=item['quality'], contextm=menu)
    _add_next(root, url, 'Related' if related else 'List',
              ('list_videos_related',) if related else ('list_videos_', 'playlist_view_'))
    if not videos:
        _notify('No public videos found on this page.')


@site.register(default_mode=True)
def Main(url=None):
    for label, path in [('Latest', 'latest-updates/'), ('Top Rated', 'top-rated/'),
                        ('Most Viewed', 'most-popular/')]:
        site.add_dir(label, BASE + path, 'List', site.img_movies)
    site.add_dir('Sites', BASE + 'sites/', 'Sites', site.img_cat)
    site.add_dir('Playlists', BASE + 'playlists/', 'Playlists', site.img_favorites)
    site.add_dir('Search', BASE + 'search/', 'Search', site.img_search)
    root = _page(BASE)
    if root is not None:
        _add_videos(root, BASE)
    utils.eod()


@site.register()
def List(url):
    root = _page(url)
    if root is not None:
        _add_videos(root, url)
    utils.eod()


def _directories(root, current, kind):
    pattern = (r'/playlists/\d+/[^/?#]+/?$' if kind == 'playlists'
               else r'/sites/[^/?#]+/?$')
    prefixes = ('list_playlists_',) if kind == 'playlists' else ('list_content_sources_', 'list_sites_')
    scopes = [node for node in root.walk()
              if node.get('id').startswith(prefixes) and node.get('id').endswith('_items')]
    scopes = scopes or [root]
    result, seen = [], set()
    for scope in scopes:
        cards = _cards(scope)
        if not cards:
            cards = list(scope.walk('a'))
        for card in cards:
            anchor = next((node for node in card.walk('a')
                           if re.search(pattern, urlsplit(_url(node.get('href'), current)).path)), None)
            if anchor is None or _is_private(card):
                continue
            address = _url(anchor.get('href'), current)
            if address in seen:
                continue
            title = _clean(anchor.get('title')) or _first_text(card, 'title') or _clean(anchor.text())
            if not title:
                continue
            seen.add(address)
            result.append((title, address, _image(card, current)))
    return result


def _catalog(url, kind, mode):
    root = _page(url)
    if root is not None:
        items = _directories(root, url, kind)
        artwork = _prepare_thumbnails([item[2] for item in items], url)
        for title, address, image in items:
            site.add_dir(title, address, 'List', artwork.get(image) or site.image, desc=title)
        prefixes = ('list_playlists_',) if kind == 'playlists' else ('list_content_sources_', 'list_sites_')
        _add_next(root, url, mode, prefixes)
        if not items:
            _notify('No {} found on this page.'.format(kind))
    utils.eod()


@site.register()
def Sites(url=None):
    _catalog(url or BASE + 'sites/', 'sites', 'Sites')


@site.register()
def Playlists(url=None):
    _catalog(url or BASE + 'playlists/', 'playlists', 'Playlists')


@site.register()
def Search(url=None, keyword=None):
    if not keyword:
        site.search_dir(BASE + 'search/', 'Search')
        return
    keyword = re.sub(r'\s+', ' ', unescape(keyword)).strip()
    if not keyword:
        return
    for address in _search_urls(keyword):
        try:
            root = _Tree(_fetch(address, fresh=True)).root
        except Exception as exc:
            _log_failure('search request', exc)
            continue
        _add_videos(root, address)
        utils.eod()
        return
    _notify('Unable to load search results. Please try again.')
    utils.eod()


def _search_urls(keyword):
    # Match the site's main.min.js form handler: literal hyphens are doubled,
    # question marks are removed, and & and / are escaped before the entire
    # slug is encoded with encodeURIComponent. A single quote() is different.
    slug = keyword.replace('-', '[dash]')
    slug = slug.replace(' ', '-').replace('?', '')
    slug = slug.replace('&', '%26').replace('/', '%2F').replace('[dash]', '--')
    pretty = BASE + 'search/' + quote(slug, safe="!~*'()") + '/'
    # The original HTML form also supports GET /search/?q=..., which avoids
    # pretty-route failures for keywords that the server cannot route.
    return [pretty, _query(BASE + 'search/', q=keyword)]


def _metadata(root, url):
    scopes = list(root.walk(cls='top-options'))
    if not scopes:
        scopes = list(root.walk(cls='video-info')) or list(root.walk(cls='info-holder'))
    result, seen = [], set()
    for label, kind in [('Sites', 'sites'), ('Models', 'models'), ('Tags', 'tags')]:
        for scope in scopes:
            for anchor in scope.walk('a'):
                address = _url(anchor.get('href'), url)
                if not re.fullmatch(r'/{}/[^/?#]+/?'.format(kind), urlsplit(address).path):
                    continue
                title = _clean(anchor.text()) or _clean(anchor.get('title'))
                if address in seen or not re.search(r'\w', title, re.UNICODE):
                    continue
                seen.add(address)
                result.append((label + ' - ' + title, address))
    return result


@site.register()
def LookupInfo(url):
    root = _page(url)
    if root is None:
        return
    items = _metadata(root, url)
    if not items:
        _notify('No sites, models or tags found for this video.')
        return
    choice = xbmcgui.Dialog().select('Lookup Info', [item[0] for item in items])
    if choice >= 0:
        xbmc.executebuiltin('Container.Update({})'.format(_plugin('List', items[choice][1])))


@site.register()
def Related(url):
    root = _page(url)
    if root is not None:
        _add_videos(root, url, related=True)
    utils.eod()


def _js_string(value):
    value = re.sub(r'\\u([0-9a-fA-F]{4})', lambda m: chr(int(m.group(1), 16)), value)
    value = re.sub(r'\\x([0-9a-fA-F]{2})', lambda m: chr(int(m.group(1), 16)), value)
    return unescape(value.replace('\\/', '/').replace("\\'", "'").replace('\\"', '"'))


def _player_vars(markup):
    match = re.search(r'\bflashvars\s*=\s*\{(.*?)\}\s*;', markup, re.S)
    if not match:
        return {}
    expression = r'''(?:^|[,\n])\s*["']?(\w+)["']?\s*:\s*(?:"((?:\\.|[^"\\])*)"|'((?:\\.|[^'\\])*)')'''
    return {item.group(1): _js_string(item.group(2) if item.group(2) is not None else item.group(3))
            for item in re.finditer(expression, match.group(1), re.S)}


def _quality(value):
    if re.search(r'\b4k\b', value, re.I):
        return 2160
    match = re.search(r'(2160|1440|1080|720|576|540|480|360|240)(?:p|\b)', value, re.I)
    return int(match.group(1)) if match else 480


def _sources(markup, page_url):
    config = _player_vars(markup)
    sources = {}
    for key, value in config.items():
        if not re.fullmatch(r'video_(?:alt_)?url\d*', key):
            continue
        if not value or re.search(r'(?:[?&]login(?:[=&]|$)|_preview)', value, re.I):
            continue
        if value.startswith('function/'):
            license_code = config.get('license_code')
            if not license_code:
                continue
            from resources.lib.decrypters.kvsplayer import kvs_decode
            value = kvs_decode(value, license_code)
        address = _url(value, page_url)
        if not address:
            continue
        label = config.get(key + '_text') or config.get('preview_height1') or (
            '720' if config.get(key + '_hd') == '1' else '480')
        sources.setdefault(str(_quality(label)) + 'p', address)
    if not sources:
        for node in _Tree(markup).root.walk():
            if node.tag not in ('video', 'source'):
                continue
            address = _url(node.get('src'), page_url)
            if address and re.search(r'\.(?:mp4|m3u8)(?:/|\?|$)', address, re.I):
                sources.setdefault(str(_quality(node.get('label') or address)) + 'p', address)
    return sources


def _media_headers(page_url, target_url):
    ua = getattr(utils, 'USER_AGENT', '') or getattr(utils, 'base_hdrs', {}).get('User-Agent', '')
    getter = getattr(utils, '_cf_get_identity', None)
    if callable(getter):
        try:
            identity = getter(urlsplit(page_url).hostname)
            if isinstance(identity, dict):
                ua = identity.get('user_agent') or ua
        except Exception:
            pass
    headers = {'User-Agent': ua, 'Referer': page_url, 'Origin': BASE.rstrip('/')}
    jar = getattr(utils, 'cj', None)
    if jar is not None:
        request = Request(target_url)
        jar.add_cookie_header(request)
        cookie = request.get_header('Cookie')
        if cookie:
            headers['Cookie'] = cookie
    return headers


def _resolve_media(source, page_url):
    if '/get_file/' not in urlsplit(source).path:
        return source
    headers = _media_headers(page_url, source)
    # Let the cookie jar scope cookies across redirects to the media server.
    headers.pop('Cookie', None)
    headers.update({'Range': 'bytes=0-0', 'Accept': '*/*'})
    jar = getattr(utils, 'cj', None)
    opener = build_opener(HTTPCookieProcessor(jar)) if jar is not None else build_opener()
    for attempt in range(2):
        try:
            response = opener.open(Request(source, headers=headers), timeout=10)
            try:
                content_type = response.headers.get('Content-Type', '').lower()
                if 'text/html' in content_type or 'application/json' in content_type:
                    raise ValueError('Media server returned a page instead of a video')
                return response.geturl()
            finally:
                response.close()
        except HTTPError as exc:
            status = exc.code
            exc.close()
            if attempt == 0 and status in (405, 416):
                headers.pop('Range', None)
                continue
            raise ValueError('Media server HTTP {}'.format(status))


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    closed = False
    try:
        player.progress.update(25, '[CR]Loading video page[CR]')
        markup = _fetch(url, fresh=True)
        if player.progress.iscanceled():
            return
        sources = _sources(markup, url)
        if not sources:
            _notify('No public playable source found for this video.')
            return
        player.progress.close()
        closed = True
        source = utils.prefquality(sources.copy(), sort_by=_quality, reverse=True)
        if not source:
            return
        address = _resolve_media(source, url)
        headers = _media_headers(url, address)
        is_mp4 = not re.search(r'\.(?:m3u8|mpd)(?:/|\?|$)', source, re.I)
        utils.playvid(address + '|' + urlencode(headers), name, download,
                      IA_check='skip' if is_mp4 else 'check')
    except Exception as exc:
        # Do not log signed media addresses, cookies or account tokens.
        utils.kodilog('CamHub v{}: playback failed ({})'.format(VERSION, type(exc).__name__))
        _notify('Unable to play this video. Please try another public video.')
    finally:
        if not closed:
            player.progress.close()
