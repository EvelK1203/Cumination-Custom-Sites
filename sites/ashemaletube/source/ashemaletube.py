# -*- coding: utf-8 -*-
"""aShemaleTube custom site for CuMination (Kodi 19+)."""

import json
import re
import sys
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import xbmc
import xbmcgui
import xbmcplugin
from resources.lib import utils
from resources.lib.customsite import CustomSite


site = CustomSite('EvelK', 'ashemaletube')
ROOT = 'https://www.ashemaletube.com/'
SORTS = [
    ('Trending', ''),
    ('Date Added', 'newest'),
    ('Most Popular', 'most-popular'),
    ('Top Rated', 'top-rated'),
    ('Longest', 'longest'),
]
LENGTHS = [('All', ''), ('Short', 'short'), ('Normal', 'normal'), ('Long', 'long')]
PROPERTY = 'cumination.custom.ashemaletube.EvelK.'
VOID_TAGS = set('area base br col embed hr img input link meta param source track wbr'.split())


def _clean(value):
    value = unescape(value or '')
    value = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', value)
    return re.sub(r'\s+', ' ', value).strip()


class _Node(object):
    def __init__(self, tag='', attrs=None):
        self.tag = tag
        self.attrs = dict(attrs or [])
        self.children = []

    def has(self, classname):
        return classname in (self.attrs.get('class') or '').split()

    def walk(self):
        yield self
        for child in self.children:
            if isinstance(child, _Node):
                for node in child.walk():
                    yield node

    def find(self, tag=None, classname=None, ident=None):
        return next((n for n in self.walk()
                     if (not tag or n.tag == tag)
                     and (not classname or n.has(classname))
                     and (not ident or n.attrs.get('id') == ident)), None)

    def text(self):
        return _clean(' '.join(c.text() if isinstance(c, _Node) else c
                              for c in self.children))


class _Document(HTMLParser):
    def __init__(self, content):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.root = _Node()
        self.stack = [self.root]
        self.feed(content or '')
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag in ('li', 'p', 'option') and self.stack[-1].tag == tag:
            self.stack.pop()
        node = _Node(tag, attrs)
        self.stack[-1].children.append(node)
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
        self.stack[-1].children.append(data)


def _parse(content):
    if isinstance(content, bytes):
        content = content.decode('utf-8', 'replace')
    return _Document(content).root


def _absolute(value, base=ROOT):
    value = unescape(value or '').strip()
    if not value or value.startswith(('#', 'javascript:', 'data:', 'blob:')):
        return ''
    return urljoin(base, value)


def _site_url(value, base=ROOT):
    value = _absolute(value, base)
    parts = urlsplit(value)
    if parts.scheme not in ('http', 'https'):
        return ''
    if parts.hostname not in ('ashemaletube.com', 'www.ashemaletube.com'):
        return ''
    return urlunsplit(('https', 'www.ashemaletube.com', parts.path,
                       parts.query, ''))


def _static_url(value):
    value = _site_url(value)
    parts = urlsplit(value)
    if not re.match(r'^/videos/\d+(?:/|$)', parts.path):
        return ''
    # Listing tracking parameters are not needed to open the video page.
    return urlunsplit((parts.scheme, parts.netloc, parts.path, '', ''))


def _query_url(url, changes):
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    for key, value in changes.items():
        if value is None or value == '':
            query.pop(key, None)
        else:
            query[key] = str(value)
    return urlunsplit((parts.scheme, parts.netloc, parts.path,
                       urlencode(query), ''))


def _request(url, fresh=False, referer=ROOT):
    fetch = getattr(utils, '_getHtml', utils.getHtml) if fresh else utils.getHtml
    result = fetch(url, referer)
    return result.decode('utf-8', 'replace') if isinstance(result, bytes) else result or ''


def _thumbnail(node, base=ROOT):
    if node is None:
        return ''
    for img in node.walk():
        if img.tag != 'img':
            continue
        for key in ('data-original', 'data-src', 'data-lazy-src', 'src'):
            value = _absolute(img.attrs.get(key), base)
            if value:
                return value
        for key in ('data-srcset', 'srcset'):
            value = img.attrs.get(key)
            if value:
                return _absolute(value.split(',')[0].strip().split()[0], base)
    return ''


def _listing_scope(doc):
    # Footer recommendations and hidden tabs must not dilute sorted results.
    main = doc.find(ident='maincolumn')
    if main is not None:
        return main
    for node in doc.walk():
        if node.has('main-content') and node.has('videos'):
            return node
    grids = [n for n in doc.walk() if n.has('media-listing-grid')
             and not n.has('additional-content-listing-padding')]
    if grids:
        scope = _Node()
        scope.children = grids
        return scope
    return doc


def _videos(doc):
    entries = []
    seen = set()
    for card in _listing_scope(doc).walk():
        playlist_item = card.has('playlist-video-item')
        if not (card.has('mtile-x7') or playlist_item) or card.attrs.get('data-playlist-id'):
            continue
        anchors = [n for n in card.walk() if n.tag == 'a'
                   and _static_url(n.attrs.get('href'))]
        if not anchors:
            continue
        link = next((n for n in anchors if n.has('mtile-x7__title')), None)
        if playlist_item:
            heading = card.find(tag='h3')
            heading_link = heading.find(tag='a') if heading is not None else None
            if heading_link in anchors:
                link = heading_link
        if link is None:
            link = next((n for n in anchors if n.attrs.get('title')), anchors[0])
        url = _static_url(link.attrs.get('href'))
        if url in seen:
            continue
        img = card.find(tag='img')
        name = _clean(link.attrs.get('title')) or link.text()
        if not name and img is not None:
            name = _clean(img.attrs.get('alt'))
        if not name:
            continue
        length = card.find(classname='mtile-x7__info-item-length')
        quality = card.find(classname='mtile-x7__info-item--resolution')
        duration_text = length.text() if length is not None else ''
        quality_text = quality.text() if quality is not None else ''
        if playlist_item:
            # Playlist rows put resolution and duration in one metadata span.
            for meta in card.walk():
                if not meta.has('viddata'):
                    continue
                match = re.search(r'(?:^|\s)(\d{1,3}(?::\d{2}){1,2})$', meta.text())
                if match:
                    duration_text = match.group(1)
                    resolution = re.search(r'\b(\d{3,4}p|[248]K|HD)\b', meta.text(), re.I)
                    if resolution:
                        quality_text = resolution.group(1)
                    break
        entries.append({
            'url': url, 'name': name, 'image': _thumbnail(card),
            'duration': duration_text,
            'quality': quality_text,
        })
        seen.add(url)
    return entries


def _directories(doc, kind):
    entries = []
    seen = set()
    for card in doc.walk():
        is_card = (
            kind == 'playlists' and card.attrs.get('data-playlist-id')
            or kind == 'channels' and card.has('channel-item')
            or kind == 'tags' and card.has('tag-single-wrapper')
            or kind in ('pornstars', 'creators') and card.has('model-item')
        )
        if not is_card:
            continue
        anchors = [n for n in card.walk() if n.tag == 'a'
                   and re.match(r'^/' + kind + r'/[^/?#]+/',
                                urlsplit(_site_url(n.attrs.get('href'))).path)]
        if not anchors:
            continue
        anchor = anchors[0]
        url = _site_url(anchor.attrs.get('href'))
        if url in seen:
            continue
        label = card.find(classname='tag-name') if kind == 'tags' else (
            card.find(classname='username-wrapper') if kind in ('pornstars', 'creators') else (
                card.find(classname='visited-link-effect') if kind == 'playlists'
                else card.find(classname='title')))
        img = anchor.find(tag='img')
        name = label.text() if label is not None else (
            _clean(anchor.attrs.get('title')) or
            (_clean(img.attrs.get('alt')) if img is not None else '') or anchor.text())
        count_node = card.find(classname={
            'playlists': 'plist-littles-wrapper', 'channels': 'count', 'tags': 'tag-badge',
        }.get(kind, ''))
        count = ''
        if kind in ('playlists', 'channels', 'tags') and count_node is not None:
            match = re.search(r'([\d][\d,.\s]*[kKmM]?)', count_node.text())
            if match:
                count = match.group(1).strip().replace(' ', '')
        if name:
            entries.append({'name': name, 'url': url,
                            'image': _thumbnail(anchor) or _thumbnail(card),
                            'count': count})
            seen.add(url)
    return entries


def _tags_feed(content):
    # The server sends an empty React mount; the browser loads this JSON feed.
    try:
        payload = json.loads(content.lstrip('\ufeff'))
    except (ValueError, TypeError, AttributeError):
        return []
    rows = payload.get('data', []) if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        return []
    entries = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('link'), str):
            continue
        url = _site_url(row['link'])
        if not re.match(r'^/tags/[^/?#]+/', urlsplit(url).path) or url in seen:
            continue
        name = _clean(str(row.get('name') or ''))
        if not name:
            continue
        image = row.get('image') if isinstance(row.get('image'), str) else ''
        count = _clean(str(row['videos'])) if row.get('videos') is not None else ''
        entries.append({'name': name, 'url': url, 'image': _absolute(image),
                        'count': count})
        seen.add(url)
    # Match the browser's default "Most Videos" ordering.
    return sorted(entries, key=lambda item: int(re.sub(r'\D', '', item['count']) or '0'),
                  reverse=True)


def _canonical(doc, url):
    for node in doc.walk():
        if node.tag == 'link' and node.attrs.get('rel') == 'canonical':
            canonical = _site_url(node.attrs.get('href'))
            if canonical:
                return _query_url(canonical, dict(parse_qsl(urlsplit(url).query)))
    return url


def _next_page(doc, url):
    base = _canonical(doc, url)
    for pager in doc.walk():
        if not (pager.has('pagination') or pager.has('ajax-pager')):
            continue
        for anchor in pager.walk():
            if anchor.tag != 'a':
                continue
            if anchor.text().lower().strip() not in ('next', 'next page') and anchor.attrs.get('rel') != 'next':
                continue
            next_url = _site_url(anchor.attrs.get('href'), base)
            if next_url:
                # Some next-page links omit the active filters.
                query = dict(parse_qsl(urlsplit(base).query, keep_blank_values=True))
                query.update(dict(parse_qsl(urlsplit(next_url).query, keep_blank_values=True)))
                next_url = _query_url(next_url, query)
                if next_url != base:
                    return next_url
    return ''


def _plugin_url(mode, url):
    return utils.addon_sys + '?' + urlencode({'mode': site.get_full_mode(mode), 'url': url})


def _update(mode, url):
    xbmc.executebuiltin('Container.Update(' + _plugin_url(mode, url) + ')')


def _main_url(url=None):
    window = xbmcgui.Window(10000)
    query = dict(parse_qsl(urlsplit(url or '').query, keep_blank_values=True))
    for key, choices in (('sort', SORTS), ('filter_length', LENGTHS)):
        value = query.get(key, window.getProperty(PROPERTY + key))
        if value not in dict((v, n) for n, v in choices):
            value = ''
        window.setProperty(PROPERTY + key, value)
        if value:
            query[key] = value
        else:
            query.pop(key, None)
    return _query_url(ROOT, query)


def _add_videos(doc):
    for item in _videos(doc):
        context = [
            ('[COLOR white]Lookup Info[/COLOR]',
             'RunPlugin(' + _plugin_url('Lookupinfo', item['url']) + ')'),
            ('[COLOR white]Related Porn Videos[/COLOR]',
             'RunPlugin(' + _plugin_url('Related', item['url']) + ')'),
        ]
        site.add_download_link(item['name'], item['url'], 'Playvid', item['image'],
                               item['name'], stream=True, noDownload=True,
                               contextm=context, duration=item['duration'],
                               quality=item['quality'])


def _add_next(doc, url, mode):
    next_url = _next_page(doc, url)
    if next_url:
        page = dict(parse_qsl(urlsplit(next_url).query)).get('page', '')
        if not page:
            numbered_path = re.match(r'^/playlists/\d+/(\d+)/?$', urlsplit(next_url).path)
            if numbered_path:
                page = numbered_path.group(1)
        label = 'Next Page' + (' (' + page + ')' if page else '')
        site.add_dir('[COLOR white]' + label + '[/COLOR]', next_url, mode, site.img_next)


@site.register(default_mode=True)
def Main(url=None):
    url = _main_url(url)
    for label, path, icon in (
        ('Playlists', 'playlists/', site.img_cat),
        ('Channels', 'channels/', site.img_cat),
        ('Tags', 'tags/', site.img_tags),
        ('Pornstars', 'pornstars/', site.img_models),
        ('Creators', 'creators/', site.img_models),
    ):
        site.add_dir('[COLOR white]' + label + '[/COLOR]', ROOT + path, 'Index', icon)
    site.add_dir('[COLOR white]Search[/COLOR]', ROOT + 'searchgate/', 'Search', site.img_search)
    query = dict(parse_qsl(urlsplit(url).query))
    for label, key, choices, mode in (
        ('Sort', 'sort', SORTS, 'FilterSort'),
        ('Length', 'filter_length', LENGTHS, 'FilterLength'),
    ):
        value = dict((v, n) for n, v in choices).get(query.get(key, ''), choices[0][0])
        site.add_dir('[COLOR white]' + label + ': ' + value + '[/COLOR]',
                     url, mode, site.img_filters, Folder=False)
    doc = _parse(_request(url))
    _add_videos(doc)
    _add_next(doc, url, 'Main')
    utils.eod()


def _filter(url, key, choices):
    query = dict(parse_qsl(urlsplit(_main_url(url)).query))
    current = query.get(key, '')
    index = next((i for i, choice in enumerate(choices) if choice[1] == current), 0)
    selected = xbmcgui.Dialog().select('Choose ' + ('sort order' if key == 'sort' else 'video length'),
                                      [n for n, v in choices], preselect=index)
    if selected < 0:
        return
    value = choices[selected][1]
    url = _query_url(_main_url(url), {key: value, 'page': None})
    xbmcgui.Window(10000).setProperty(PROPERTY + key, value)
    _update('Main', url)


@site.register()
def FilterSort(url):
    _filter(url, 'sort', SORTS)


@site.register()
def FilterLength(url):
    _filter(url, 'filter_length', LENGTHS)


@site.register()
def Index(url):
    kind = urlsplit(url).path.strip('/').split('/')[0]
    doc = None
    items = []
    if kind == 'tags':
        feed_url = _query_url(url, {'response_format': 'json', 'page': None})
        items = _tags_feed(_request(feed_url))
    if not items:
        doc = _parse(_request(url))
        items = _directories(doc, kind)
    for item in items:
        label = item['name'] + (' (' + item['count'] + ')' if item['count'] else '')
        site.add_dir(label, item['url'], 'List', item['image'] or site.image)
    if doc is not None:
        _add_next(doc, url, 'Index')
    if kind == 'tags' and not items:
        utils.notify('aShemaleTube', 'The tag list could not be loaded. Please try again.')
    utils.eod()


@site.register()
def List(url):
    if urlsplit(url).path in ('', '/'):
        return Main(url)
    doc = _parse(_request(url))
    _add_videos(doc)
    _add_next(doc, url, 'List')
    utils.eod()


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(url, 'Search')
    else:
        List(ROOT + 'searchgate/?' + urlencode({'q': keyword, 'contenttype': '1'}))


def _lookup(doc):
    scope = doc.find(ident='video-tags-list')
    if scope is None:
        scope = doc.find(classname='tagbar__list') or doc
    result = {}
    for anchor in scope.walk():
        if anchor.tag != 'a':
            continue
        url = _site_url(anchor.attrs.get('href'))
        path = urlsplit(url).path
        name = anchor.text() or _clean(anchor.attrs.get('title'))
        if not name:
            continue
        if re.match(r'^/tags/[^/]+/', path) and (
                scope is not doc or anchor.has('btn-tag')):
            result['Tag - ' + name] = url
        elif re.match(r'^/(profiles|creators|pornstars)/[^/]+/', path) and (
                anchor.has('user-uploader') or anchor.has('uploader')):
            result['Uploader - ' + name] = url
    return result


@site.register()
def Lookupinfo(url):
    items = _lookup(_parse(_request(url)))
    if not items:
        utils.notify('aShemaleTube', 'No uploader or tags were found for this video.')
        return
    selected = utils.selector('Lookup Info', items, show_on_one=True)
    if selected:
        _update('List', selected)


def _related_url(doc):
    nav = doc.find(ident='loadRelated')
    for node in (nav or doc).walk():
        if node.tag == 'a':
            url = _site_url(node.attrs.get('href'))
            if urlsplit(url).path.rstrip('/') == '/ajax-template/related-video':
                return url
    return ''


@site.register()
def Related(url):
    _update('RelatedList', url)


@site.register()
def RelatedList(url):
    doc = _parse(_request(url))
    if _static_url(url):
        target = doc.find(ident='targetdiv2')
        if target is not None and _videos(target):
            doc = target
        else:
            related = _related_url(doc)
            if not related:
                utils.notify('aShemaleTube', 'No related videos were found.')
                utils.eod()
                return
            url = related
            doc = _parse(_request(url))
    _add_videos(doc)
    _add_next(doc, url, 'RelatedList')
    utils.eod()


def _sources(content):
    """Read the main player configuration; never use thumbnail-preview media."""
    player = re.search(r'\b(?:var|let|const)\s+playerConfig\s*=', content)
    if player:
        match = re.search(r'\bsources\s*:\s*', content[player.end():])
        if match:
            start = player.end() + match.end()
            try:
                sources, end = json.JSONDecoder().raw_decode(content[start:].lstrip())
            except (ValueError, TypeError):
                sources = {}
            if isinstance(sources, dict):
                for kind in ('mp4', 'hls'):
                    rows = sources.get(kind)
                    if rows:
                        result = []
                        if isinstance(rows, str):
                            rows = [{'src': rows, 'quality': '0p'}]
                        elif isinstance(rows, dict):
                            rows = [{'src': v, 'quality': k} for k, v in rows.items()]
                        for row in rows:
                            if isinstance(row, str):
                                row = {'src': row, 'quality': '0p'}
                            if not isinstance(row, dict):
                                continue
                            source = _absolute(row.get('src') or row.get('url'))
                            if urlsplit(source).scheme in ('http', 'https'):
                                quality = re.search(r'\d+', str(row.get('quality', '0')))
                                label = (quality.group() if quality else '0') + 'p'
                                result.append((label, source, kind))
                        if result:
                            return result
                source = sources.get('hlsAuto')
                if isinstance(source, dict):
                    source = source.get('src') or source.get('url')
                if isinstance(source, str) and source:
                    source = _absolute(source)
                    if urlsplit(source).scheme in ('http', 'https'):
                        return [('Auto', source, 'hls')]
    # Compatibility for pages with an ordinary HTML5 player.
    result = []
    for video in _parse(content).walk():
        if video.tag != 'video':
            continue
        for node in video.walk():
            if node.tag not in ('source', 'video'):
                continue
            source = _absolute(node.attrs.get('src'))
            if urlsplit(source).scheme not in ('http', 'https'):
                continue
            kind = 'hls' if 'mpegurl' in (node.attrs.get('type') or '').lower() or '.m3u8' in source else 'mp4'
            result.append(('0p', source, kind))
    return result


def _media_headers(page, source):
    headers = {'Referer': page, 'Origin': ROOT.rstrip('/'),
               'User-Agent': getattr(utils, 'USER_AGENT', '') or utils.base_hdrs.get('User-Agent', '')}
    host = urlsplit(source).hostname or ''
    cookies = []
    for cookie in getattr(utils, 'cj', []):
        domain = cookie.domain.lstrip('.')
        if (host == domain or host.endswith('.' + domain)) and not cookie.is_expired():
            cookies.append(cookie.name + '=' + cookie.value)
    if cookies:
        headers['Cookie'] = '; '.join(cookies)
    return dict((k, v) for k, v in headers.items() if v)


def _play_hls(url, name, headers):
    item = xbmcgui.ListItem(label=name)
    item.setMimeType('application/vnd.apple.mpegurl')
    item.setContentLookup(False)
    item.setProperty('IsPlayable', 'true')
    item.setProperty('script.trakt.exclude', '1')
    item.setArt({'thumb': xbmc.getInfoImage('ListItem.Thumb')})
    encoded_headers = urlencode(headers)
    adaptive = False
    try:
        from inputstreamhelper import Helper
        adaptive = Helper('hls').check_inputstream()
    except Exception:
        pass
    if adaptive:
        item.setProperty('inputstream', 'inputstream.adaptive')
        item.setProperty('inputstream.adaptive.manifest_type', 'hls')
        item.setProperty('inputstream.adaptive.manifest_headers', encoded_headers)
        item.setProperty('inputstream.adaptive.stream_headers', encoded_headers)
        item.setPath(url)
    else:
        item.setPath(url + '|' + encoded_headers)
    handle = int(sys.argv[1])
    if handle < 0:
        xbmc.Player().play(item.getPath(), item)
    else:
        xbmcplugin.setResolvedUrl(handle, True, item)


def _playback_failed(download=None):
    # Release Kodi's pending playback request on missing sources or cancellation.
    if not download and int(sys.argv[1]) >= 0:
        xbmcplugin.setResolvedUrl(int(sys.argv[1]), False, xbmcgui.ListItem())


@site.register()
def Playvid(url, name, download=None):
    url = _static_url(url)
    if not url:
        utils.notify('aShemaleTube', 'This is not a static video link.')
        _playback_failed(download)
        return
    vp = utils.VideoPlayer(name, download, IA_check='skip')
    played = False
    try:
        vp.progress.update(25, '[CR]Loading video page[CR]')
        # Signed CDN URLs expire. Always resolve from the current video page.
        rows = _sources(_request(url, fresh=True))
        if not rows:
            utils.notify('aShemaleTube', 'No static stream was found on this video page.')
            return
        if vp.progress.iscanceled():
            return
        if len(rows) == 1:
            label, source, kind = rows[0]
        else:
            choice = utils.prefquality(dict((label, source) for label, source, kind in rows),
                                       sort_by=lambda label: int(re.sub(r'\D', '', label) or '0'),
                                       reverse=True)
            if not choice:
                return
            label, source, kind = next(row for row in rows if row[1] == choice)
        headers = _media_headers(url, source)
        is_hls = kind == 'hls' or '.m3u8' in source or '/media=hls' in source
        vp.progress.update(90, '[CR]Starting video[CR]')
        if is_hls:
            if download:
                utils.notify('aShemaleTube', 'This stream uses HLS and is available for playback.')
                return
            vp.progress.close()
            _play_hls(source, name, headers)
        else:
            vp.play_from_direct_link(source + '|' + urlencode(headers))
        played = True
    finally:
        vp.progress.close()
        if not played:
            _playback_failed(download)
