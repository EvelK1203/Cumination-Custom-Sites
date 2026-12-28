# -*- coding: utf-8 -*-
"""TGTS Porn custom site for CuMination / Kodi 19+.

Author: EvelK. Version: 1.0.3.
Only page addresses are stored in listings. Playback tokens are fetched afresh.
"""

import json
import os
import re
import string
import tempfile
import time
from html import unescape
from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener

from kodi_six import xbmc, xbmcgui, xbmcplugin
from resources.lib import basics, utils
from resources.lib.customsite import CustomSite


BASE = 'https://tgtsporn.com/'
CUSTOM_NAME = 'tgtsporn_evelk'
AUTHOR = 'EvelK'
VERSION = '1.0.3'
MEDIA_PROBE_BYTES = 1024
MEDIA_RETRY_DELAY = 2.0
FILTERS = [('Home', BASE), ('New', BASE + 'latest-updates/'),
           ('Trending', BASE + 'trending/'), ('Popular', BASE + 'popular/')]
VOID_TAGS = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
             'link', 'meta', 'param', 'source', 'track', 'wbr'}


class _TGTSSite(CustomSite):
    @property
    def image(self):
        # The importer renames the bundled artwork. Return its real local path
        # so Android artwork caching never has to fetch the remote site logo.
        filename = '{}_{}_img.png'.format(AUTHOR, CUSTOM_NAME)
        path = os.path.join(basics.customSitesDir, filename)
        translate = getattr(utils, 'TRANSLATEPATH', lambda value: value)
        return translate(path)


site = _TGTSSite(AUTHOR, CUSTOM_NAME)


def _setting(key, value=None, default=None):
    # Custom sites cannot add setting definitions to the parent addon.
    path = os.path.join(basics.customSitesDir, 'EvelK_tgtsporn_evelk_settings.json')
    temporary = None
    try:
        try:
            with open(path, encoding='utf-8') as source:
                data = json.load(source)
            if not isinstance(data, dict):
                data = {}
        except (OSError, ValueError):
            data = {}
        if value is None:
            return data.get(key, default)
        data[key] = value
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8',
                                         dir=basics.customSitesDir,
                                         prefix='tgtsporn-', suffix='.tmp',
                                         delete=False) as output:
            temporary = output.name
            json.dump(data, output)
        os.replace(temporary, path)
        temporary = None
    except (OSError, ValueError, AttributeError):
        return default
    finally:
        if temporary and os.path.isfile(temporary):
            os.remove(temporary)
    return value


def _filter_state(label=None):
    return _setting('main_filter', label, 'Home')


def _ffmpeg_direct_available():
    try:
        reply = json.loads(xbmc.executeJSONRPC(json.dumps({
            'jsonrpc': '2.0', 'id': 1, 'method': 'Addons.GetAddonDetails',
            'params': {'addonid': 'inputstream.ffmpegdirect', 'properties': ['enabled']}})))
        return bool(reply.get('result', {}).get('addon', {}).get('enabled'))
    except Exception:
        return False


def _playback_engine():
    preference = _setting('playback_engine', default='ffmpegdirect')
    return 'ffmpegdirect' if preference == 'ffmpegdirect' and _ffmpeg_direct_available() else 'standard'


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
    # Several site titles contain escaped bookmark HTML, including incomplete
    # markup in the shortened title. Strip it from Kodi labels.
    value = re.sub(r'<[^>]*(?:>|$)', '', value)
    return re.sub(r'\s+', ' ', value).strip()


def _url(value, base=BASE):
    value = unescape(value or '').strip().replace('\\/', '/')
    if not value or value.startswith(('#', 'javascript:', 'data:')):
        return ''
    result = urljoin(base, value)
    return result if urlsplit(result).scheme in ('http', 'https') else ''


def _query(url, **updates):
    split = urlsplit(url)
    params = dict(parse_qsl(split.query, keep_blank_values=True))
    params.update(updates)
    return urlunsplit((split.scheme, split.netloc, split.path,
                       urlencode(params), ''))


def _plugin(mode, url='', **kwargs):
    params = {'mode': site.get_full_mode(mode), 'url': url}
    params.update(kwargs)
    return utils.addon_sys + '?' + urlencode(params)


def _notify(message):
    utils.notify('TGTS Porn', message)


def _fetch(url, fresh=False):
    request_url = _query(url, _=str(time.time_ns())) if fresh else url
    # Keep CuMination's normal cookies / Cloudflare fallback available.
    markup = utils.getHtml(request_url, referer=BASE, headers={'Referer': BASE})
    if isinstance(markup, bytes):
        markup = markup.decode('utf-8', 'replace')
    if not markup:
        raise ValueError('The website did not return a page.')
    if re.search(r'<(?:title|h1)>\s*Site Unavailable\s*</', markup, re.I):
        raise ValueError('The website returned an unavailable page.')
    return markup


def _page(url, fresh=False):
    try:
        return _Tree(_fetch(url, fresh)).root
    except Exception as exc:
        utils.kodilog('TGTS Porn: page request failed ({})'.format(type(exc).__name__))
        _notify('Unable to load this page. Please try again.')
        return None


def _first_text(node, cls):
    return next((_clean(item.text()) for item in node.walk(cls=cls)), '')


def _image(node, base):
    for image in node.walk('img'):
        for attr in ('data-original', 'data-src', 'data-lazy-src', 'src', 'data-webp'):
            result = _url(image.get(attr), base)
            if result and not re.search(r'(?:blank|placeholder|loading)\.(?:gif|png)', result, re.I):
                return result
    return ''


def _video_scopes(root, related=False):
    scopes = [node for node in root.walk()
              if node.get('id').startswith('list_videos_')
              and node.get('id').endswith('_items')
              and (not related or 'related' in node.get('id'))]
    if scopes:
        return scopes
    if related:
        related_blocks = list(root.walk(cls='related-videos'))
        if related_blocks:
            return related_blocks
        if any(node.get('id').startswith('list_videos_') for node in root.walk()):
            return []
    scopes = list(root.walk(cls='list-videos'))
    return scopes or [root]


def _videos(root, base, related=False):
    result, seen = [], set()
    for scope in _video_scopes(root, related):
        cards = list(scope.walk(cls='item'))
        if not cards:
            cards = [node for node in scope.walk('a') if next(node.walk('img'), None)]
        for card in cards:
            anchor = next((node for node in card.walk('a')
                           if re.search(r'/videos/\d+(?:/|$)', node.get('href'))), None)
            if anchor is None:
                continue
            address = _url(anchor.get('href'), base)
            match = re.search(r'/videos/(\d+)', address)
            key = match.group(1) if match else address
            if not address or key in seen:
                continue
            title = _clean(anchor.get('title')) or _first_text(card, 'title')
            if not title:
                title = next((_clean(node.get('alt')) for node in card.walk('img')), '')
            if not title:
                continue
            seen.add(key)
            result.append({'url': address, 'title': title, 'image': _image(card, base),
                           'duration': _first_text(card, 'duration'),
                           'quality': _first_text(card, 'is-hd')})
    return result


def _parameters(value):
    return dict(item.split(':', 1) for item in unescape(value).split(';') if ':' in item)


def _next(root, current, block_prefix='list_videos_'):
    """Read real next-page links and KVS AJAX-only load-more controls."""
    controls = [node for node in root.walk()
                if node.get('id').startswith(block_prefix)
                and node.get('id').endswith('_pagination')]
    if not controls:
        controls = [node for node in root.walk()
                    if node.has_class('pagination') or node.has_class('load-more')]
    for control in controls:
        anchor = next((node for node in control.walk('a')
                       if node.get('rel') == 'next'
                       or (node.parent is not None and node.parent.has_class('next'))
                       or node.get('data-append-items-to')
                       or (control.has_class('load-more') and node.get('data-parameters'))), None)
        if anchor is None:
            continue
        address = _url(anchor.get('href'), current)
        parameters = _parameters(anchor.get('data-parameters'))
        existing = dict(parse_qsl(urlsplit(current).query, keep_blank_values=True))
        block = anchor.get('data-block-id') or control.get('id').rsplit('_pagination', 1)[0]
        async_page = (existing.get('mode') == 'async' or existing.get('section')
                      or parameters.get('section') or not address)
        if async_page and block:
            # Page controls must not reset an active letter or sort order.
            for key in ('section', 'sort_by'):
                if key in existing:
                    parameters[key] = existing[key]
            existing.update(parameters)
            existing.update(mode='async', function='get_block', block_id=block)
            existing.pop('_', None)
            split = urlsplit(current)
            address = urlunsplit((split.scheme, split.netloc, split.path,
                                  urlencode(existing), ''))
        if address and address != current:
            number = next((v for k, v in parameters.items() if k.startswith('from')), '')
            return address, str(int(number)) if number.isdigit() else ''
    return None


def _add_next(root, url, mode, prefix='list_videos_'):
    next_page = _next(root, url, prefix)
    if next_page:
        address, number = next_page
        title = 'Next Page' + (' ({})'.format(number) if number else '')
        site.add_dir(title, address, mode, site.img_next)


def _add_videos(root, url, related=False):
    videos = _videos(root, url, related)
    for item in videos:
        menu = [('Lookup Info', 'RunPlugin({})'.format(_plugin('LookupInfo', item['url']))),
                ('Related Porn Videos', 'Container.Update({})'.format(_plugin('Related', item['url'])))]
        site.add_download_link(item['title'], item['url'], 'Playvid',
                               item['image'] or site.image, item['title'],
                               stream=True,
                               duration=item['duration'], quality=item['quality'],
                               contextm=menu)
    _add_next(root, url, 'Related' if related else 'List',
              'list_videos_related' if related else 'list_videos_')
    if not videos:
        _notify('No videos found on this page.')


@site.register(default_mode=True)
def Main(url=None):
    saved = _filter_state()
    # CuMination passes the site's base URL on every ordinary site entry.
    # Respect the saved filter for that route as well as calls without a URL.
    selected = (next(((label, address) for label, address in FILTERS if address == url), None)
                if url and url != BASE else None)
    if selected is None:
        selected = next(((label, address) for label, address in FILTERS if label == saved), FILTERS[0])
    label, url = selected
    site.add_dir('Pornstars', BASE + 'models/', 'Models', site.img_models)
    site.add_dir('Tags', BASE + 'tags/', 'Tags', site.img_tags)
    site.add_dir('Search', BASE + 'search/', 'Search', site.img_search)
    site.add_dir('Filter: ' + label, url, 'Filter', site.img_filters, Folder=False)
    engine = 'FFmpeg Direct' if _playback_engine() == 'ffmpegdirect' else 'Standard'
    site.add_dir('Playback: ' + engine, url, 'Playback', site.img_player, Folder=False)
    root = _page(url)
    if root is not None:
        _add_videos(root, url)
    utils.eod()


@site.register()
def Filter(url):
    current = next((i for i, item in enumerate(FILTERS) if item[1] == url), 0)
    choice = xbmcgui.Dialog().select('Main page filter', [item[0] for item in FILTERS], preselect=current)
    if choice < 0:
        return
    label, address = FILTERS[choice]
    _filter_state(label)
    xbmc.executebuiltin('Container.Update({})'.format(_plugin('Main', address)))


@site.register()
def Playback(url=None):
    choice = xbmcgui.Dialog().select('Playback mode', ['FFmpeg Direct', 'Standard'],
                                     preselect=0 if _playback_engine() == 'ffmpegdirect' else 1)
    if choice < 0:
        return
    if choice == 0 and not _ffmpeg_direct_available():
        _notify('Enable InputStream FFmpeg Direct in Kodi to use this playback mode.')
        return
    _setting('playback_engine', 'ffmpegdirect' if choice == 0 else 'standard')
    xbmc.executebuiltin('Container.Refresh')


@site.register()
def List(url):
    root = _page(url)
    if root is not None:
        _add_videos(root, url)
    utils.eod()


def _model_items(root, url):
    scopes = [node for node in root.walk()
              if node.get('id').startswith('list_models_') and node.get('id').endswith('_items')]
    scopes = scopes or list(root.walk(cls='list-models')) or [root]
    result, seen = [], set()
    for scope in scopes:
        for anchor in scope.walk('a'):
            address = _url(anchor.get('href'), url)
            if not re.search(r'/models/(?!\d+/?$)[^/?#]+/?$', urlsplit(address).path):
                continue
            if address in seen:
                continue
            title = _clean(anchor.get('title')) or _first_text(anchor, 'title')
            if not title:
                continue
            seen.add(address)
            result.append((title, address, _image(anchor, url), _first_text(anchor, 'videos')))
    return result


@site.register()
def Models(url=None):
    url = url or BASE + 'models/'
    site.add_dir('A–Z', BASE + 'models/', 'ModelAlphabet', site.img_models)
    if dict(parse_qsl(urlsplit(url).query)).get('section'):
        site.add_dir('Popular Pornstars', BASE + 'models/', 'Models', site.img_models)
    root = _page(url)
    if root is not None:
        items = _model_items(root, url)
        for title, address, image, count in items:
            label = '{} ({})'.format(title, count) if count else title
            site.add_dir(label, address, 'List', image or site.image, desc=title)
        _add_next(root, url, 'Models', 'list_models_')
        if not items:
            _notify('No pornstars found on this page.')
    utils.eod()


@site.register()
def ModelAlphabet(url=None):
    site.add_dir('Popular Pornstars / All', BASE + 'models/', 'Models', site.img_models)
    for letter in string.ascii_uppercase:
        address = _query(BASE + 'models/', mode='async', function='get_block',
                         block_id='list_models_models_list', section=letter,
                         sort_by='title', **{'from': '1'})
        site.add_dir(letter, address, 'Models', site.img_models)
    utils.eod()


def _taxonomy(root, url, kind, detail=False):
    # Detail metadata is bounded before related listings so their tags cannot
    # leak into the selected video's Lookup Info.
    result, seen = [], set()
    boundary = False
    pattern = r'/{}/[^/?#]+/?$'.format(kind)
    for node in root.walk():
        if detail and node.get('id').startswith('list_videos_related'):
            boundary = True
        if boundary or node.tag != 'a':
            continue
        address = _url(node.get('href'), url)
        if not re.search(pattern, urlsplit(address).path) or address in seen:
            continue
        title = (_clean(node.get('title')) or _first_text(node, 'title')
                 or _clean(node.text()))
        if not title or not re.search(r'\w', title, re.UNICODE):
            continue
        seen.add(address)
        result.append((title, address, _image(node, url)))
    return result


@site.register()
def Tags(url=None):
    url = url or BASE + 'tags/'
    root = _page(url)
    if root is not None:
        items = _taxonomy(root, url, 'tags')
        for title, address, image in sorted(items, key=lambda item: item[0].casefold()):
            site.add_dir(title, address, 'List', image or site.img_tags)
        _add_next(root, url, 'Tags', 'list_tags_')
        if not items:
            _notify('No tags found on this page.')
    utils.eod()


@site.register()
def Search(url=None, keyword=None):
    url = url or BASE + 'search/'
    if not keyword:
        site.search_dir(url, 'Search')
        return
    keyword = unescape(keyword).strip()
    if not keyword:
        return
    address = BASE + 'search/' + quote(re.sub(r'\s+', '-', keyword), safe='') + '/'
    List(address)


@site.register()
def LookupInfo(url):
    root = _page(url)
    if root is None:
        return
    items = []
    for label, kind in [('Categories', 'categories'), ('Tags', 'tags')]:
        items.extend((label + ' - ' + title, address)
                     for title, address, image in _taxonomy(root, url, kind, detail=True))
    if not items:
        _notify('No categories or tags found for this video.')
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
        if not value or '?login' in value or '_preview' in value:
            continue
        if value.startswith('function/0/'):
            license_code = config.get('license_code')
            if not license_code:
                continue
            from resources.lib.decrypters.kvsplayer import kvs_decode
            value = kvs_decode(value, license_code)
        value = _url(value, page_url)
        if not value:
            continue
        label = config.get(key + '_text') or value
        sources.setdefault(str(_quality(label)) + 'p', value)
    if not sources:
        root = _Tree(markup).root
        for node in root.walk():
            if node.tag not in ('video', 'source'):
                continue
            address = _url(node.get('src'), page_url)
            if address and re.search(r'\.(?:mp4|m3u8)(?:/|\?|$)', address, re.I):
                sources.setdefault(str(_quality(node.get('label') or address)) + 'p', address)
    return sources


def _media_headers(page_url, target_url):
    ua = getattr(utils, 'USER_AGENT', '') or utils.base_hdrs.get('User-Agent', '')
    identity_getter = getattr(utils, '_cf_get_identity', None)
    if callable(identity_getter):
        try:
            identity = identity_getter(urlsplit(page_url).hostname)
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


class _MediaUnavailable(Exception):
    """A source rejected before Kodi starts playback; never includes tokens."""

    def __init__(self, reason, retryable=False):
        Exception.__init__(self, reason)
        self.retryable = retryable


def _resolve_media(source, page_url):
    # Resolve token redirects and check a small media prefix at playback time.
    # Kodi then seeks on the actual media URL with the storage host already open.
    if re.search(r'\.(?:m3u8|mpd)(?:/|\?|$)', source, re.I):
        return source
    headers = _media_headers(page_url, source)
    # The cookie processor scopes cookies again after each redirect. A manual
    # Cookie header would otherwise be copied to a different CDN hostname.
    headers.pop('Cookie', None)
    headers.update({'Range': 'bytes=0-{}'.format(MEDIA_PROBE_BYTES - 1),
                    'Accept': '*/*', 'Accept-Encoding': 'identity'})
    jar = getattr(utils, 'cj', None)
    opener = build_opener(HTTPCookieProcessor(jar)) if jar is not None else build_opener()
    for attempt in range(2):
        try:
            response = opener.open(Request(source, headers=headers), timeout=8)
            try:
                content_type = response.headers.get('Content-Type', '').lower()
                if 'text/html' in content_type or 'application/json' in content_type:
                    raise _MediaUnavailable('Non-video response')
                # Headers alone can arrive while a storage server is still
                # preparing the file. Require real bytes before handing the
                # stream to FFmpeg. Read at most this small prefix, including
                # when a server ignores Range and replies with a full-file 200.
                prefix = response.read(MEDIA_PROBE_BYTES)
                if not prefix:
                    raise _MediaUnavailable('No media data received', retryable=True)
                if prefix.lstrip().lower().startswith((b'<html', b'<!doctype', b'{')):
                    raise _MediaUnavailable('Non-video response')
                utils.kodilog('TGTS Porn: media ready ({} bytes checked)'.format(len(prefix)))
                return response.geturl()
            finally:
                response.close()
        except HTTPError as exc:
            status = exc.code
            exc.close()
            if attempt == 0 and status in (405, 416):
                # Some hosts reject Range on their token redirect endpoint.
                # A plain GET can still be checked without reading the body.
                headers.pop('Range', None)
                continue
            transient = status in (401, 403, 408, 425, 429, 500, 502, 503, 504)
            raise _MediaUnavailable('HTTP {}'.format(status), retryable=transient)
        except _MediaUnavailable:
            raise
        except Exception as exc:
            raise _MediaUnavailable(type(exc).__name__, retryable=True)


def _source_order(sources, selected):
    """Preferred quality first, then lower advertised qualities, once each."""
    selected_label = next((label for label, value in sources.items() if value == selected), '')
    result = [(selected_label, selected)]
    seen = {selected}
    for label in sorted(sources, key=_quality, reverse=True):
        address = sources[label]
        if _quality(label) <= _quality(selected_label) and address not in seen:
            result.append((label, address))
            seen.add(address)
    return result


def _wait_for_media(player):
    monitor = xbmc.Monitor()
    end = time.monotonic() + MEDIA_RETRY_DELAY
    while time.monotonic() < end:
        if player.progress.iscanceled():
            return False
        if monitor.waitForAbort(min(0.25, max(0, end - time.monotonic()))):
            return False
    return not player.progress.iscanceled()


def _prepare_media(sources, selected, page_url, player):
    """Try advertised qualities, with one delayed retry for transient failure."""
    current_sources = sources
    retry_used = False
    candidates = _source_order(sources, selected)
    for index, (label, original_address) in enumerate(candidates):
        address = current_sources.get(label) or original_address
        while True:
            if player.progress.iscanceled():
                return None
            player.progress.update(70, 'Checking {} video stream'.format(label))
            try:
                source = _resolve_media(address, page_url)
                if index:
                    _notify('{} unavailable; playing {}.'.format(candidates[0][0], label))
                return source, address
            except _MediaUnavailable as exc:
                utils.kodilog('TGTS Porn: {} source unavailable ({})'.format(label, exc))
                if retry_used or not exc.retryable:
                    break
                retry_used = True
                utils.kodilog('TGTS Porn: delayed media retry 1/1; refreshing player links')
                player.progress.update(60, 'Waiting for the video server; retrying...')
                if not _wait_for_media(player):
                    return None
                try:
                    refreshed = _sources(_fetch(page_url, fresh=True), page_url)
                    if refreshed:
                        current_sources = refreshed
                        address = current_sources.get(label) or address
                except Exception as refresh_error:
                    utils.kodilog('TGTS Porn: player refresh failed ({})'.format(type(refresh_error).__name__))
                # A fresh token may be needed; an unchanged link can also work
                # once the host has had time to prepare the underlying file.
                continue
    _notify('The advertised video sources are unavailable. Try another video or retry later.')
    return None


def _handoff(source, headers, original, page_url, name, download=None):
    stream_url = source + '|' + urlencode(headers)
    is_mp4 = not re.search(r'\.(?:m3u8|mpd)(?:/|\?|$)', original, re.I)
    if download == 1 or not is_mp4 or _playback_engine() != 'ffmpegdirect':
        utils.kodilog('TGTS Porn v{}: handoff=standard download={}'.format(VERSION, download == 1))
        utils.playvid(stream_url, name, download, IA_check='skip' if is_mp4 else 'check')
        return

    # Open and demux the MP4 through FFmpeg Direct's AVFormat path. This avoids
    # the standard Kodi CURL input/demux teardown used by the failing sessions.
    # Decoding/rendering remain Kodi's responsibility; this is a workaround to
    # test, not a promise that the native stop crash is fixed.
    item = xbmcgui.ListItem(label=name, path=stream_url)
    item.setArt({'thumb': xbmc.getInfoImage('ListItem.Thumb'), 'icon': 'DefaultVideo.png'})
    item.setMimeType('video/mp4')
    item.setContentLookup(False)
    item.setProperty('IsPlayable', 'true')
    item.setProperty('script.trakt.exclude', '1')
    item.setProperty('inputstream', 'inputstream.ffmpegdirect')
    item.setProperty('inputstream.ffmpegdirect.open_mode', 'ffmpeg')
    item.setProperty('inputstream.ffmpegdirect.is_realtime_stream', 'false')
    item.setProperty('inputstream.ffmpegdirect.playback_as_live', 'false')
    if basics.KODIVER > 19.8:
        tag = item.getVideoInfoTag()
        tag.setTitle(name)
        tag.setMediaType('movie')
        tag.setPlot(xbmc.getInfoLabel('ListItem.Plot'))
    else:
        item.setInfo('video', {'title': name, 'mediatype': 'movie'})
    utils.kodilog('TGTS Porn v{}: handoff=ffmpegdirect open_mode=ffmpeg type=mp4 realtime=false'.format(VERSION))
    handle = int(basics.addon_handle)
    if handle == -1:
        xbmc.Player().play(stream_url, item)
    else:
        xbmcplugin.setResolvedUrl(handle, True, item)


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    progress_closed = False
    try:
        player.progress.update(20, 'Loading video page')
        markup = _fetch(url, fresh=True)
        sources = _sources(markup, url)
        if not sources:
            _notify('No playable video source found on this page.')
            return
        selected = utils.prefquality(dict(sources), sort_by=_quality, reverse=True)
        if not selected or player.progress.iscanceled():
            return
        prepared = _prepare_media(sources, selected, url, player)
        if not prepared:
            return
        source, address = prepared
        headers = _media_headers(url, source)
        # Finish the modal progress UI before starting the native player.
        player.progress.close()
        progress_closed = True
        _handoff(source, headers, address, url, name, download)
    except Exception as exc:
        utils.kodilog('TGTS Porn: playback failed ({})'.format(type(exc).__name__))
        _notify('Unable to open this video. Please try again.')
    finally:
        if not progress_closed:
            player.progress.close()
        utils.kodilog('TGTS Porn v{}: resolver finished'.format(VERSION))
