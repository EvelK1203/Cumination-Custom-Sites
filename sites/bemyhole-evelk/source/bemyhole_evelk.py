# -*- coding: utf-8 -*-
"""BeMyHole custom site for CuMination on Kodi 19+.

Author: EvelK. Version: 1.0.1.
Listing entries store video pages; expiring media URLs are fetched on play.
"""
import os
import re
import time
from html import unescape
from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener

from kodi_six import xbmc, xbmcgui
from resources.lib import basics, utils
from resources.lib.customsite import CustomSite

BASE = 'https://www.bemyhole.com/'
AUTHOR = 'EvelK'
CUSTOM_NAME = 'bemyhole_evelk'
VERSION = '1.0.1'
VOID_TAGS = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
             'link', 'meta', 'param', 'source', 'track', 'wbr'}


class _BeMyHoleSite(CustomSite):
    @property
    def image(self):
        # CuMination renames artwork on import. Use the actual local PNG path
        # for Windows, Android / Fire TV, and other Kodi platforms.
        filename = '{}_{}_img.png'.format(AUTHOR, CUSTOM_NAME)
        path = os.path.join(basics.customSitesDir, filename)
        return getattr(utils, 'TRANSLATEPATH', lambda value: value)(path)


site = _BeMyHoleSite(AUTHOR, CUSTOM_NAME)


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


def _first_text(node, cls):
    return next((_clean(item.text()) for item in node.walk(cls=cls)), '')


def _parameters(value):
    return dict(item.split(':', 1) for item in unescape(value).split(';') if ':' in item)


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


def _resolve_media(source, page_url):
    # Resolve get_file redirects once at playback time. Kodi then seeks on the
    # actual media URL instead of repeatedly entering a token redirect endpoint.
    if '/get_file/' not in urlsplit(source).path:
        return source
    headers = _media_headers(page_url, source)
    # The cookie processor scopes cookies again after each redirect. A manual
    # Cookie header would otherwise be copied to a different CDN hostname.
    headers.pop('Cookie', None)
    headers.update({'Range': 'bytes=0-0', 'Accept': '*/*'})
    jar = getattr(utils, 'cj', None)
    opener = build_opener(HTTPCookieProcessor(jar)) if jar is not None else build_opener()
    for attempt in range(2):
        try:
            response = opener.open(Request(source, headers=headers), timeout=8)
            try:
                content_type = response.headers.get('Content-Type', '').lower()
                if 'text/html' in content_type or 'application/json' in content_type:
                    raise _MediaUnavailable('Non-video response')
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
            raise _MediaUnavailable('HTTP {}'.format(status))
        except _MediaUnavailable:
            raise
        except Exception as exc:
            raise _MediaUnavailable(type(exc).__name__)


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


def _notify(message):
    utils.notify('BeMyHole', message)


def _fetch(url, fresh=False):
    request_url = _query(url, _=str(time.time_ns())) if fresh else url
    markup = utils.getHtml(request_url, referer=BASE, headers={'Referer': BASE})
    if isinstance(markup, bytes):
        markup = markup.decode('utf-8', 'replace')
    if not markup or re.search(r'<(?:title|h1)>\s*Site Unavailable\s*</', markup, re.I):
        raise ValueError('Website unavailable')
    return markup


def _page(url):
    try:
        return _Tree(_fetch(url)).root
    except Exception as exc:
        utils.kodilog('BeMyHole: page request failed ({})'.format(type(exc).__name__))
        _notify('Unable to load this page. Please try again.')
        return None


def _image(node, base):
    for image in node.walk('img'):
        candidates = []
        webp = _url(image.get('data-webp'), base)
        for attr in ('data-original', 'data-src', 'data-lazy-src', 'src'):
            raw = image.get(attr)
            # Saved-page paths are not usable website thumbnail URLs.
            if '_files/' in raw or raw.startswith('data:'):
                continue
            address = _url(raw, base)
            if address and not re.search(r'(?:blank|placeholder|loading)\.(?:gif|png)', address, re.I):
                # data-webp can point to WebP bytes even with a .jpg suffix.
                # Prefer the regular source over that explicitly marked
                # alternate, including when JS copied it to data-original.
                alternate = address == webp or bool(re.search(r'\.(?:webp|avif)(?:\?|$)', address, re.I))
                candidates.append((alternate, address))
        if candidates:
            return sorted(candidates, key=lambda item: item[0])[0][1]
        # Saved exports may retain only the alternate's original URL.
        if webp:
            return webp
    return ''


def _video_scopes(root, related=False):
    scopes = [node for node in root.walk()
              if node.get('id').startswith('list_videos_')
              and not node.get('id').endswith(('_pagination', '_sort_list'))
              and (('related' in node.get('id')) if related else
                   not any(word in node.get('id') for word in ('related', 'rotated')))]
    if scopes:
        return scopes
    # A related request must never fall back to unrelated homepage listings.
    if related:
        return []
    return [root]


def _videos(root, base, related=False):
    result, seen = [], set()
    for scope in _video_scopes(root, related):
        for anchor in scope.walk('a'):
            address = _url(anchor.get('href'), base)
            parsed = urlsplit(address)
            if parsed.hostname not in ('bemyhole.com', 'www.bemyhole.com'):
                continue
            if not re.fullmatch(r'/v/[^/]+/?', parsed.path) or address in seen:
                continue
            if next(anchor.walk('img'), None) is None:
                continue
            title = (_first_text(anchor, 'video-title') or _clean(anchor.get('title'))
                     or next((_clean(image.get('alt')) for image in anchor.walk('img')), ''))
            if not title:
                continue
            seen.add(address)
            result.append({'url': address, 'title': title, 'image': _image(anchor, base),
                           'duration': _first_text(anchor, 'duration'),
                           'quality': _first_text(anchor, 'is-hd')})
    return result


def _next(root, current, block_prefix='list_videos_'):
    controls = [node for node in root.walk()
                if node.get('id').startswith(block_prefix)
                and node.get('id').endswith('_pagination')]
    if not controls:
        controls = [node for node in root.walk()
                    if node.has_class('pagination') or node.has_class('load-more')]
    for control in controls:
        for anchor in control.walk('a'):
            if not (anchor.get('rel') == 'next' or anchor.has_class('next')
                    or (anchor.parent is not None and anchor.parent.has_class('next'))
                    or anchor.get('data-append-items-to')
                    or (control.has_class('load-more') and anchor.get('data-parameters'))):
                continue
            block = anchor.get('data-block-id')
            if not block and control.get('id').endswith('_pagination'):
                block = control.get('id')[:-len('_pagination')]
            if block and not block.startswith(block_prefix):
                continue
            parameters = _parameters(anchor.get('data-parameters'))
            if block and parameters:
                # The homepage's href points to /popular/2/. The AJAX block
                # and sort parameters identify its actual homepage feed.
                address = _query(current, mode='async', function='get_block',
                                 block_id=block, **parameters)
            else:
                address = _url(anchor.get('href'), current)
            if not address or address == current:
                continue
            number = next((v for k, v in parameters.items() if k.startswith('from')), '')
            return address, str(int(number)) if number.isdigit() else ''
    return None


def _add_next(root, url, mode, prefix='list_videos_'):
    next_page = _next(root, url, prefix)
    if next_page:
        address, number = next_page
        label = 'Next Page' + (' ({})'.format(number) if number else '')
        site.add_dir(label, address, mode, site.img_next)


def _add_videos(root, url, related=False):
    videos = _videos(root, url, related)
    for item in videos:
        menu = [('Lookup Info', 'RunPlugin({})'.format(_plugin('LookupInfo', item['url']))),
                ('Related Porn Videos', 'Container.Update({})'.format(_plugin('Related', item['url'])))]
        site.add_download_link(item['title'], item['url'], 'Playvid',
                               item['image'] or site.image, item['title'],
                               stream=True, duration=item['duration'],
                               quality=item['quality'], contextm=menu)
    _add_next(root, url, 'Related' if related else 'List',
              'list_videos_related' if related else 'list_videos_')
    if not videos:
        _notify('No videos found on this page.')


@site.register(default_mode=True)
def Main(url=None):
    for title, path, mode, image in [
            ('Trending', 'popular/', 'List', site.img_cat),
            ('Latest', 'latest-shemale-porn/', 'List', site.img_cat),
            ('Pornstars', 'pornstars/', 'Models', site.img_models),
            ('Tags', 'tags/', 'Tags', site.img_tags),
            ('Search', 'search/', 'Search', site.img_search)]:
        site.add_dir(title, BASE + path, mode, image)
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


def _models(root, base):
    scopes = [node for node in root.walk() if node.get('id') == 'list_models_models_list']
    result, seen = [], set()
    for scope in scopes or [root]:
        for anchor in scope.walk('a'):
            address = _url(anchor.get('href'), base)
            if not re.fullmatch(r'/pornstars/(?!\d+/?$)[^/]+/?', urlsplit(address).path):
                continue
            if not anchor.has_class('item') or address in seen:
                continue
            title = _clean(anchor.get('title')) or _first_text(anchor, 'h3')
            if not title:
                continue
            count = re.search(r'(\d[\d,.]*)\s+videos?\b', _clean(anchor.text()), re.I)
            seen.add(address)
            result.append((title, address, _image(anchor, base), count.group(1) if count else ''))
    return result


@site.register()
def Models(url=None):
    url = url or BASE + 'pornstars/'
    root = _page(url)
    if root is not None:
        items = _models(root, url)
        for title, address, image, count in items:
            label = '{} ({} videos)'.format(title, count) if count else title
            site.add_dir(label, address, 'List', image or site.image, desc=title)
        _add_next(root, url, 'Models', 'list_models_')
        if not items:
            _notify('No pornstars found on this page.')
    utils.eod()


def _tags(root, base, detail=False):
    if detail:
        scopes = list(root.walk(cls='primary-tags-content'))
    else:
        scopes = list(root.walk(cls='list-tags')) or [root]
    result, seen = [], set()
    for scope in scopes:
        for anchor in scope.walk('a'):
            address = _url(anchor.get('href'), base)
            if not re.fullmatch(r'/tags/[^/]+/?', urlsplit(address).path) or address in seen:
                continue
            title = _clean(anchor.text()) or _clean(anchor.get('title'))
            if title:
                seen.add(address)
                result.append((title, address))
    return sorted(result, key=lambda item: item[0].casefold())


@site.register()
def Tags(url=None):
    url = url or BASE + 'tags/'
    root = _page(url)
    if root is not None:
        items = _tags(root, url)
        for title, address in items:
            site.add_dir(title, address, 'List', site.img_tags)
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
    if keyword:
        List(BASE + 'search/' + quote(re.sub(r'\s+', '-', keyword), safe='') + '/')


@site.register()
def LookupInfo(url):
    root = _page(url)
    if root is None:
        return
    items = _tags(root, url, detail=True)
    if not items:
        _notify('No tags found for this video.')
        return
    choice = xbmcgui.Dialog().select('Lookup Info - Tags', [item[0] for item in items])
    if choice >= 0:
        xbmc.executebuiltin('Container.Update({})'.format(_plugin('List', items[choice][1])))


@site.register()
def Related(url):
    root = _page(url)
    if root is not None:
        _add_videos(root, url, related=True)
    utils.eod()


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    progress_closed = False
    try:
        player.progress.update(20, 'Loading video page')
        sources = _sources(_fetch(url, fresh=True), url)
        if not sources:
            _notify('No playable video source found on this page.')
            return
        selected = utils.prefquality(dict(sources), sort_by=_quality, reverse=True)
        if not selected or player.progress.iscanceled():
            return
        candidates = _source_order(sources, selected)
        for index, (label, address) in enumerate(candidates):
            if player.progress.iscanceled():
                return
            player.progress.update(70, 'Checking video stream')
            try:
                source = _resolve_media(address, url)
            except _MediaUnavailable as exc:
                utils.kodilog('BeMyHole: {} source unavailable ({})'.format(label, exc))
                continue
            if index:
                _notify('Selected quality unavailable; playing {}.'.format(label))
            headers = _media_headers(url, source)
            stream_url = source + '|' + urlencode(headers)
            adaptive = bool(re.search(r'\.(?:m3u8|mpd)(?:/|\?|$)', address, re.I))
            player.progress.close()
            progress_closed = True
            utils.playvid(stream_url, name, download, IA_check='check' if adaptive else 'skip')
            return
        _notify('The video source is unavailable. Try another video or retry later.')
    except Exception as exc:
        utils.kodilog('BeMyHole: playback failed ({})'.format(type(exc).__name__))
        _notify('Unable to open this video. Please try again.')
    finally:
        if not progress_closed:
            player.progress.close()


