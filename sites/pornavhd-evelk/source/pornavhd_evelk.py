# -*- coding: utf-8 -*-
"""PornAVHD custom site for CuMination / Kodi 19+.
Author: EvelK. Version: 1.0.2.
Only page links are stored; media links are obtained afresh at playback.
"""
import json
import os
import re
import tempfile
import time
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener

from kodi_six import xbmc, xbmcgui, xbmcplugin
from resources.lib import basics, utils
from resources.lib.customsite import CustomSite

BASE = 'https://pornavhd.com/'
AUTHOR = 'EvelK'
CUSTOM_NAME = 'pornavhd_evelk'
VERSION = '1.0.2'
STREAM_ORIGIN_PLAY = 'https://embedorigin.cc/app/v1/play/'
STREAM_ORIGIN_HOSTS = {'video.playerrecord.cfd', 'playerrecord.cfd', 'embedorigin.cc'}
FILTERS = [('Newest', 'latest'), ('Best', 'popular'), ('Most Viewed', 'most-viewed'),
           ('Longest', 'longest'), ('Random', 'random')]
CATEGORIES = [('Onlyfans', 'onlyfans'), ('MyFans', 'myfans'),
              ('Twitter', 'twitter'), ('FC2PPV', 'fc2')]
VOID_TAGS = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
             'link', 'meta', 'param', 'source', 'track', 'wbr'}


class _PornAVHDSite(CustomSite):
    @property
    def image(self):
        path = os.path.join(basics.customSitesDir,
                            '{}_{}_img.png'.format(AUTHOR, CUSTOM_NAME))
        return getattr(utils, 'TRANSLATEPATH', lambda value: value)(path)


site = _PornAVHDSite(AUTHOR, CUSTOM_NAME)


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


def _js_string(value):
    value = re.sub(r'\\u([0-9a-fA-F]{4})', lambda m: chr(int(m.group(1), 16)), value)
    value = re.sub(r'\\x([0-9a-fA-F]{2})', lambda m: chr(int(m.group(1), 16)), value)
    return unescape(value.replace('\\/', '/').replace("\\'", "'").replace('\\"', '"'))


def _quality(value):
    if re.search(r'\b4k\b', value, re.I):
        return 2160
    match = re.search(r'(2160|1440|1080|720|576|540|480|360|240)(?:p|\b)', value, re.I)
    return int(match.group(1)) if match else 480


def _notify(message):
    utils.notify('PornAVHD', message)


def _fetch(url, referer=BASE, fresh=False):
    request_url = _query(url, _=str(time.time_ns())) if fresh else url
    markup = utils.getHtml(request_url, referer=referer, headers={'Referer': referer})
    if isinstance(markup, bytes):
        markup = markup.decode('utf-8', 'replace')
    if not markup or re.search(r'<(?:title|h1)>\s*Site Unavailable\s*</', markup, re.I):
        raise ValueError('Website unavailable')
    return markup


def _page(url):
    try:
        return _Tree(_fetch(url)).root
    except Exception as exc:
        utils.kodilog('PornAVHD: page failed ({})'.format(type(exc).__name__))
        _notify('Unable to load this page. Please try again.')
        return None


def _section(url):
    parsed = urlsplit(url)
    path = re.sub(r'/page/\d+/?$', '/', parsed.path) or '/'
    params = [(k, v) for k, v in parse_qsl(parsed.query) if k not in ('filter', 'paged', '_')]
    return urlunsplit((parsed.scheme, parsed.netloc, path, urlencode(params), ''))


def _saved_filter(section, value=None):
    path = os.path.join(basics.customSitesDir, 'EvelK_pornavhd_evelk_filters.json')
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
            saved = data.get(section, 'latest')
            return saved if saved in dict(FILTERS).values() else 'latest'
        data[section] = value
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8',
                                         dir=basics.customSitesDir,
                                         prefix='pornavhd-', suffix='.tmp', delete=False) as output:
            temporary = output.name
            json.dump(data, output)
        os.replace(temporary, path)
        temporary = None
    except (OSError, ValueError):
        pass
    finally:
        if temporary and os.path.isfile(temporary):
            os.remove(temporary)
    return value or 'latest'


def _listing_url(url):
    current = dict(parse_qsl(urlsplit(url).query)).get('filter')
    if current not in dict(FILTERS).values():
        current = _saved_filter(_section(url))
    return _query(url, filter=current)


def _filterable(url):
    parsed = urlsplit(_section(url))
    return ('s' not in dict(parse_qsl(parsed.query))
            and (parsed.path == '/' or parsed.path.startswith('/category/')))


def _add_filter(url):
    value = dict(parse_qsl(urlsplit(url).query)).get('filter', 'latest')
    label = next((title for title, code in FILTERS if code == value), 'Newest')
    site.add_dir('Filter: ' + label, url, 'Filter', site.img_filters, Folder=False)


@site.register()
def Filter(url):
    current = dict(parse_qsl(urlsplit(url).query)).get('filter', 'latest')
    selected = next((index for index, (_, code) in enumerate(FILTERS) if code == current), 0)
    choice = xbmcgui.Dialog().select('Sort videos', [title for title, _ in FILTERS], preselect=selected)
    if choice < 0:
        return
    section = _section(url)
    code = FILTERS[choice][1]
    _saved_filter(section, code)
    address = _query(section, filter=code)
    mode = 'Main' if section == BASE else 'List'
    xbmc.executebuiltin('Container.Update({})'.format(_plugin(mode, address)))


def _image(card, base):
    # The article keeps the original JPEG URL even in saved page exports.
    address = _url(card.get('data-main-thumb'), base)
    if address:
        return address
    candidates = []
    for image in card.walk('img'):
        for attr in ('data-original', 'data-src', 'data-lazy-src', 'src'):
            raw = image.get(attr)
            if '_files/' in raw:
                continue
            address = _url(raw, base)
            if address and not re.search(r'(?:blank|placeholder|loading)\.(?:gif|png)', address, re.I):
                alternate = bool(re.search(r'\.(?:webp|avif)(?:\?|$)', address, re.I))
                candidates.append((alternate, address))
    return sorted(candidates, key=lambda item: item[0])[0][1] if candidates else ''


def _videos(root, base, related=False):
    scopes = list(root.walk(cls='under-video-block')) if related else [root]
    result, seen = [], set()
    for scope in scopes:
        for card in scope.walk('article', cls='thumb-block'):
            anchor = next(card.walk('a'), None)
            if anchor is None:
                continue
            address = _url(anchor.get('href'), base)
            if urlsplit(address).hostname not in ('pornavhd.com', 'www.pornavhd.com') or address in seen:
                continue
            title = _clean(anchor.get('data-title') or anchor.get('title')) or _first_text(card, 'title')
            if not title:
                continue
            seen.add(address)
            result.append({'url': address, 'title': title, 'image': _image(card, base),
                           'duration': _first_text(card, 'duration')})
    return result


def _next(root, current):
    for scope in root.walk(cls='pagination'):
        for anchor in scope.walk('a'):
            if anchor.get('rel') != 'next' and _clean(anchor.text()).casefold() not in ('next', 'next page', 'next »'):
                continue
            address = _url(anchor.get('href'), current)
            if not address:
                continue
            parsed = urlsplit(address)
            params = dict(parse_qsl(parsed.query))
            # WordPress links in the exports omit the active filter.
            for key, value in parse_qsl(urlsplit(current).query):
                if key not in ('_', 'paged'):
                    params[key] = value
            address = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(params), ''))
            match = re.search(r'/page/(\d+)/?', parsed.path)
            number = match.group(1) if match else params.get('paged', '')
            return address, number
    return None


def _add_videos(root, url, related=False):
    items = _videos(root, url, related)
    for item in items:
        menu = [('Lookup Info', 'RunPlugin({})'.format(_plugin('LookupInfo', item['url']))),
                ('Related Porn Videos', 'Container.Update({})'.format(_plugin('Related', item['url'])))]
        site.add_download_link(item['title'], item['url'], 'Playvid',
                               item['image'] or site.image, item['title'],
                               stream=True, duration=item['duration'], contextm=menu)
    if related:
        for scope in root.walk(cls='show-more-related'):
            anchor = next(scope.walk('a'), None)
            if anchor is not None:
                address = _url(anchor.get('href'), url)
                if address:
                    site.add_dir('More videos in this category', address, 'List', site.img_next)
                    break
    else:
        next_page = _next(root, url)
        if next_page:
            address, number = next_page
            site.add_dir('Next Page' + (' ({})'.format(number) if number else ''), address, 'List', site.img_next)
    if not items:
        _notify('No videos found on this page.')


@site.register(default_mode=True)
def Main(url=None):
    for title, slug in CATEGORIES:
        address = _listing_url(BASE + 'category/' + slug + '/')
        site.add_dir(title, address, 'List', site.img_cat)
    site.add_dir('Search', BASE, 'Search', site.img_search)
    address = _listing_url(url or BASE)
    _add_filter(address)
    root = _page(address)
    if root is not None:
        _add_videos(root, address)
    utils.eod()


@site.register()
def List(url):
    if _filterable(url):
        url = _listing_url(url)
        _add_filter(url)
    root = _page(url)
    if root is not None:
        _add_videos(root, url)
    utils.eod()


@site.register()
def Search(url=None, keyword=None):
    if not keyword:
        site.search_dir(BASE, 'Search')
        return
    keyword = unescape(keyword).strip()
    if keyword:
        List(_query(BASE, s=keyword))


def _metadata(root, base):
    items, seen = [], set()
    for scope in root.walk(cls='video-player-area'):
        for anchor in scope.walk('a'):
            address = _url(anchor.get('href'), base)
            match = re.fullmatch(r'/(category|actor)/[^/]+/?', urlsplit(address).path)
            if not match or address in seen:
                continue
            title = _clean(anchor.get('title')) or _clean(anchor.text())
            if title:
                seen.add(address)
                items.append(('Category' if match.group(1) == 'category' else 'Actor', title, address))
    return items


@site.register()
def LookupInfo(url):
    root = _page(url)
    if root is None:
        return
    items = _metadata(root, url)
    if not items:
        _notify('No category or actor found for this video.')
        return
    choice = xbmcgui.Dialog().select('Lookup Info', ['{} - {}'.format(kind, title) for kind, title, _ in items])
    if choice >= 0:
        xbmc.executebuiltin('Container.Update({})'.format(_plugin('List', items[choice][2])))


@site.register()
def Related(url):
    root = _page(url)
    if root is not None:
        _add_videos(root, url, related=True)
    utils.eod()


def _recordplay(address):
    return urlsplit(address).hostname in {
        'recordplay.biz', 'www.recordplay.biz', 'playrecord.biz', 'www.playrecord.biz',
    }


def _streamorigin_code(address):
    parsed = urlsplit(address)
    if parsed.scheme != 'https' or parsed.netloc.lower() not in STREAM_ORIGIN_HOSTS:
        return ''
    match = re.fullmatch(r'/e/([a-z0-9]{12})/?', parsed.path, re.I)
    return match.group(1) if match else ''


def _embeds(root, base):
    result = []

    def remember(address):
        if address and address not in result:
            result.append(address)

    for node in root.walk():
        if node.tag in ('meta', 'link') and node.get('itemprop').casefold() == 'embedurl':
            remember(_url(node.get('content') or node.get('href'), base))
        if node.tag != 'iframe':
            continue
        scope = node.parent
        in_player = False
        while scope is not None:
            if scope.has_class('video-player') or scope.has_class('responsive-player'):
                in_player = True
                break
            scope = scope.parent
        for attr in ('data-src', 'data-lazy-src', 'src'):
            raw = node.get(attr)
            if '_files/' in raw or not raw:
                continue
            address = _url(raw, base)
            if not address:
                continue
            path = urlsplit(address).path
            if in_player or _streamorigin_code(address) or (
                    _recordplay(address) and re.match(r'^/(?:e|embed)/[^/]+', path)):
                remember(address)
                break

    # Some layouts expose only structured video metadata.
    if not result:
        for script in root.walk('script'):
            if script.get('type').casefold() != 'application/ld+json':
                continue
            try:
                pending = [json.loads(''.join(part for part in script.parts if isinstance(part, str)))]
            except (ValueError, TypeError):
                continue
            while pending:
                obj = pending.pop()
                if isinstance(obj, dict):
                    if obj.get('@type') == 'VideoObject' and isinstance(obj.get('embedUrl'), str):
                        remember(_url(obj['embedUrl'], base))
                    pending.extend(obj.values())
                elif isinstance(obj, list):
                    pending.extend(obj)
    return result


def _unpack(markup):
    parts = [markup]
    # Decode each packer block separately. A broken ad block must not hide
    # the player block. The existing Cumination unpacker never executes JS.
    prefix = r'eval\s*\(\s*function\s*\(\s*p\s*,\s*a\s*,\s*c\s*,\s*k\s*,\s*e\s*,\s*'
    for match in re.finditer(prefix + r'(.*?)</script\s*>', markup, re.S | re.I):
        try:
            parts.append(utils.get_packed_data('eval(function(p,a,c,k,e,' + match.group(1) + '</script>'))
        except Exception:
            continue
    return '\n'.join(parts)


def _host_sources(markup, base):
    script = _unpack(markup)
    result, seen = [], set()

    def add(value, kind=None):
        address = _url(_js_string(value), base)
        if not address or address in seen:
            return
        path = urlsplit(address).path.lower()
        if re.search(r'(?:preview|trailer|vast|advert|preroll)', path, re.I):
            return
        if kind is None:
            if path.endswith(('.m3u8', '.hls', '/master.txt')):
                kind = 'hls'
            elif path.endswith('.mp4'):
                kind = 'mp4'
            else:
                return
        seen.add(address)
        result.append((address, kind))

    literal = r'''(?:"((?:\\.|[^"\\])*)"|'((?:\\.|[^'\\])*)')'''
    for block in re.findall(r'\blinks\s*=\s*\{([^{}]+)\}', script, re.I):
        links = {}
        for match in re.finditer(r'''["']?\b(hls\d+)["']?\s*:\s*''' + literal, block, re.I):
            links.setdefault(match.group(1).lower(), match.group(2) or match.group(3) or '')
        order = ['hls2', 'hls3', 'hls4'] if _recordplay(base) else ['hls4', 'hls3', 'hls2']
        for key in order + [key for key in links if key not in order]:
            add(links.get(key, ''), 'hls')

    expression = r'''["']?\b(?:file|src|contentUrl)["']?\s*[:=]\s*''' + literal
    for match in re.finditer(expression, script, re.I):
        add(match.group(1) or match.group(2) or '')
    # A host can also publish a bare playlist URL in its unpacked player data.
    if not result and _recordplay(base):
        for value in re.findall(r'''https?://[^\s"'<>]+?\.m3u8(?:\?[^\s"'<>]*)?''', script, re.I):
            add(value, 'hls')
    return result


def _headers(referer, user_agent=''):
    headers = {'User-Agent': getattr(utils, 'USER_AGENT', '') or utils.base_hdrs.get('User-Agent', ''),
               'Referer': referer,
               'Origin': '{}://{}'.format(urlsplit(referer).scheme, urlsplit(referer).netloc)}
    identity = getattr(utils, '_cf_get_identity', None)
    if user_agent:
        headers['User-Agent'] = user_agent
    elif callable(identity):
        try:
            headers['User-Agent'] = identity(urlsplit(referer).hostname).get('user_agent') or headers['User-Agent']
        except Exception:
            pass
    return headers


def _opener():
    jar = getattr(utils, 'cj', None)
    return build_opener(HTTPCookieProcessor(jar)) if jar is not None else build_opener()


def _fetch_embed(address, referer):
    # Fetch the original embed URL fresh without changing signed query data.
    headers = _headers(address)
    headers['Referer'] = referer
    headers.pop('Origin', None)
    headers['Accept'] = 'text/html,application/xhtml+xml,*/*;q=0.8'
    with _opener().open(Request(address, headers=headers), timeout=12) as response:
        markup = response.read(2097152).decode('utf-8', 'replace')
        if not markup or re.search(r'<(?:title|h1)>\s*Site Unavailable\s*</', markup, re.I):
            raise ValueError('Embed page unavailable')
        return markup, response.geturl(), headers['User-Agent']


def _streamorigin_request(embed, page, user_agent, fallback=None):
    code = _streamorigin_code(embed)
    if not code:
        raise ValueError('Not a Stream Origin embed')
    params = {'embed': '1', 'ref': urljoin(page, '/')}
    viewer = next((value for key, value in parse_qsl(urlsplit(embed).query) if key == 'vt'), '')
    if viewer:
        params['vt'] = viewer
    address = STREAM_ORIGIN_PLAY + code
    headers = _headers(urljoin(embed, '/'), user_agent)
    headers.update({'Accept': 'application/json', 'Cache-Control': 'no-cache'})
    data = None
    if fallback:
        address += '/fallback'
        headers['Content-Type'] = 'application/json'
        data = json.dumps({'fb': fallback}).encode('utf-8')
    request = Request(address + '?' + urlencode(params), data=data, headers=headers)
    with _opener().open(request, timeout=12) as response:
        payload = json.loads(response.read(1048576))
    if not isinstance(payload, dict) or payload.get('file_code', code) != code:
        raise ValueError('Unexpected Stream Origin response')
    return payload


def _streamorigin_sources(payload, referer):
    sources = []
    for kind in ('hls', 'mp4'):
        value = payload.get(kind)
        if not isinstance(value, str) or not value.strip() or re.search(r'[\s|<>]', value.strip()):
            continue
        address = urljoin(referer, value.strip())
        parts = urlsplit(address)
        if parts.scheme == 'https' and parts.hostname and not (parts.username or parts.password):
            sources.append((address, kind))
    return sources


def _probe(address, referer, kind, user_agent=''):
    headers = _headers(referer, user_agent)
    headers['Accept'] = '*/*'
    if kind == 'mp4':
        headers['Range'] = 'bytes=0-0'
    response = _opener().open(Request(address, headers=headers), timeout=8)
    try:
        final = response.geturl()
        content_type = response.headers.get('Content-Type', '').lower()
        if kind == 'hls':
            manifest = response.read(262144).decode('utf-8-sig', 'replace').strip()
            if not manifest.startswith('#EXTM3U'):
                raise ValueError('Not an HLS playlist')
            return final, manifest
        if 'text/html' in content_type or 'application/json' in content_type:
            raise ValueError('Not a media response')
        return final, ''
    finally:
        response.close()


def _hls_variant(manifest, base):
    if re.search(r'^#EXT-X-MEDIA:.*\bTYPE=(?:AUDIO|VIDEO|SUBTITLES)\b', manifest, re.M):
        return base  # The master is needed to retain external tracks.
    sources = {}
    lines = manifest.splitlines()
    for index, line in enumerate(lines):
        if not line.startswith('#EXT-X-STREAM-INF:'):
            continue
        resolution = re.search(r'RESOLUTION=\d+x(\d+)', line, re.I)
        name = re.search(r'NAME="([^"]+)"', line, re.I)
        label = resolution.group(1) + 'p' if resolution else name.group(1) if name else ''
        if not label:
            continue
        uri = next((part.strip() for part in lines[index + 1:] if part.strip() and not part.startswith('#')), '')
        if uri:
            sources[str(_quality(label)) + 'p'] = _url(uri, base)
    return utils.prefquality(sources, sort_by=_quality, reverse=True) if sources else base


def _handoff(address, referer, kind, name, download, user_agent=''):
    # CookieJar scopes cookies on HTTP requests; do not copy them into Kodi
    # headers that can also be sent to other playlist or segment hosts.
    headers = _headers(referer, user_agent)
    stream = address + '|' + urlencode(headers)
    if kind != 'hls' or download == 1:
        utils.playvid(stream, name, download, IA_check='skip')
        return
    item = xbmcgui.ListItem(label=name, path=stream)
    item.setArt({'thumb': xbmc.getInfoImage('ListItem.Thumb'), 'icon': 'DefaultVideo.png'})
    item.setMimeType('application/vnd.apple.mpegurl')
    item.setContentLookup(False)
    item.setProperty('IsPlayable', 'true')
    item.setProperty('script.trakt.exclude', '1')
    if basics.KODIVER > 19.8:
        tag = item.getVideoInfoTag()
        tag.setTitle(name)
        tag.setMediaType('movie')
    else:
        item.setInfo('video', {'title': name, 'mediatype': 'movie'})
    if utils.addon.getSetting('m3u8_use_ia') == 'true':
        try:
            from inputstreamhelper import Helper
            if Helper('hls').check_inputstream():
                item.setPath(address)
                item.setProperty('inputstream', 'inputstream.adaptive')
                item.setProperty('inputstream.adaptive.stream_headers', urlencode(headers))
                property_name = 'common_headers' if basics.KODIVER > 21.8 else 'manifest_headers'
                item.setProperty('inputstream.adaptive.' + property_name, urlencode(headers))
                if basics.KODIVER < 20.8:
                    item.setProperty('inputstream.adaptive.manifest_type', 'hls')
        except ImportError:
            pass
    handle = int(basics.addon_handle)
    if handle == -1:
        xbmc.Player().play(item.getPath(), item)
    else:
        xbmcplugin.setResolvedUrl(handle, True, item)


class _PlaybackCancelled(Exception):
    pass


def _log_failure(stage, exc):
    code = getattr(exc, 'code', None)
    detail = 'HTTP {}'.format(code) if isinstance(code, int) else type(exc).__name__
    utils.kodilog('PornAVHD {}: {} ({})'.format(VERSION, stage, detail))


def _check_cancel(progress):
    if progress.iscanceled():
        raise _PlaybackCancelled()


def _choose_source(sources, referer, progress, user_agent=''):
    for address, kind in sources:
        _check_cancel(progress)
        progress.update(70, 'Checking video stream')
        try:
            final, manifest = _probe(address, referer, kind, user_agent)
        except Exception as exc:
            _log_failure('{} source rejected'.format(kind.upper()), exc)
            continue
        _check_cancel(progress)
        if kind == 'hls':
            chosen = _hls_variant(manifest, final)
            if not chosen:
                raise _PlaybackCancelled()
            if chosen != final:
                try:
                    final, _ = _probe(chosen, referer, 'hls', user_agent)
                except Exception as exc:
                    _log_failure('selected quality rejected; using the master playlist', exc)
        return final, kind
    return None


def _choose_streamorigin(embed, page, referer, progress, user_agent):
    _check_cancel(progress)
    progress.update(55, 'Requesting video stream')
    payload = _streamorigin_request(embed, page, user_agent)
    sources = _streamorigin_sources(payload, referer)
    utils.kodilog('PornAVHD {}: Stream Origin API returned {} source(s)'.format(VERSION, len(sources)))
    selected = _choose_source(sources, referer, progress, user_agent)
    fallback = payload.get('fb')
    if selected or not sources or not isinstance(fallback, str) or not fallback:
        return selected
    _check_cancel(progress)
    payload = _streamorigin_request(embed, page, user_agent, fallback=fallback)
    sources = _streamorigin_sources(payload, referer)
    utils.kodilog('PornAVHD {}: Stream Origin fallback returned {} source(s)'.format(VERSION, len(sources)))
    return _choose_source(sources, referer, progress, user_agent)


@site.register()
def Playvid(url, name, download=None):
    progress = None
    handed_off = False
    try:
        player = utils.VideoPlayer(name, download)
        progress = player.progress
        progress.update(15, 'Loading video page')
        markup = _fetch(url, fresh=True)
        embeds = _embeds(_Tree(markup).root, url)
        direct = _host_sources(markup, url)
        utils.kodilog('PornAVHD {}: {} embed(s), {} direct source(s)'.format(VERSION, len(embeds), len(direct)))
        selected = _choose_source(direct, url, progress)
        referer = url
        user_agent = ''
        resolved = None
        for embed in embeds if not selected else ():
            _check_cancel(progress)
            progress.update(40, 'Loading video host')
            try:
                host_markup, effective_url, user_agent = _fetch_embed(embed, url)
                if _streamorigin_code(effective_url):
                    referer = urljoin(effective_url, '/')
                    try:
                        selected = _choose_streamorigin(effective_url, url, referer, progress, user_agent)
                    except _PlaybackCancelled:
                        raise
                    except Exception as exc:
                        _log_failure('Stream Origin playback request failed', exc)
                    if selected:
                        break
                    continue
                sources = _host_sources(host_markup, effective_url)
                utils.kodilog('PornAVHD {}: {} advertised source(s)'.format(VERSION, len(sources)))
                referer = (urljoin(effective_url, '/') if _recordplay(effective_url) else effective_url)
                selected = _choose_source(sources, referer, progress, user_agent)
                if selected:
                    break
            except _PlaybackCancelled:
                raise
            except Exception as exc:
                _log_failure('video host request failed', exc)
            try:
                _check_cancel(progress)
                hoster = player.resolveurl.HostedMediaFile(url=embed)
                resolved = hoster.resolve() if hoster else None
                if resolved:
                    break
            except _PlaybackCancelled:
                raise
            except Exception as exc:
                _log_failure('ResolveURL could not open the host', exc)
        _check_cancel(progress)
        if not (selected or resolved):
            if embeds or direct:
                _notify('The video host did not return a playable stream.')
            else:
                _notify('No video source was found on this page.')
            return
        progress.close()
        progress = None
        if selected:
            _handoff(selected[0], referer, selected[1], name, download, user_agent)
        else:
            utils.playvid(resolved, name, download)
        handed_off = True
    except _PlaybackCancelled:
        pass
    except Exception as exc:
        _log_failure('playback lookup failed', exc)
        _notify('Unable to open this video. See the Kodi log for details.')
    finally:
        if progress is not None:
            progress.close()
        if not handed_off and download != 1 and int(basics.addon_handle) >= 0:
            xbmcplugin.setResolvedUrl(int(basics.addon_handle), False, xbmcgui.ListItem())


