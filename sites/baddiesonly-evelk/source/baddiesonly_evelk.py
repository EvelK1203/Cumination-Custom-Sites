# -*- coding: utf-8 -*-
"""BaddiesOnly custom site for CuMination. GPL-3.0-or-later."""

import html
import json
import re
from html.parser import HTMLParser
from urllib import parse, request

from kodi_six import xbmc, xbmcgui
from resources.lib import utils
from resources.lib.customsite import CustomSite


BASE = 'https://baddiesonly.tv/'
TITLE = 'BaddiesOnly'
site = CustomSite('EvelK', 'baddiesonly_evelk')
SECTIONS = (
    ('Home', '', 'List', 'img_movies'),
    ('Latest', 'latest-updates/', 'List', 'img_movies'),
    ('Categories', 'categories/', 'Categories', 'img_cat'),
    ('Top Rated', 'top-rated/', 'List', 'img_movies'),
    ('Most Viewed', 'most-popular/', 'List', 'img_movies'),
    ('Tags', 'tags/', 'Tags', 'img_tags'),
    ('Search', 'search/', 'Search', 'img_search'),
)


def _text(value):
    return re.sub(r'\s+', ' ', html.unescape(value or '')).strip()


def _absolute(value, base=BASE):
    return parse.urljoin(base, html.unescape(value or '').replace(r'\/', '/').strip())


def _onsite(url):
    try:
        parts = parse.urlsplit(url)
        return parts.scheme in ('http', 'https') and parts.hostname in (
            'baddiesonly.tv', 'www.baddiesonly.tv') and not parts.username
    except ValueError:
        return False


def _fetch(url, fresh=False):
    if not _onsite(url):
        return ''
    try:
        getter = getattr(utils, '_getHtml', utils.getHtml) if fresh else utils.getHtml
        page = getter(url, BASE, headers={
            'User-Agent': utils.USER_AGENT,
            'Referer': BASE,
            'Accept-Language': 'en-US,en;q=0.9',
        }) or ''
        if isinstance(page, bytes):
            page = page.decode('utf-8', 'replace')
        if re.search(r'<h1\b[^>]*>\s*Site Unavailable\s*</h1>', page, re.I):
            return ''
        return page
    except Exception as exc:
        utils.kodilog('{}: page request failed ({})'.format(TITLE, type(exc).__name__))
        return ''


class _Links(HTMLParser):
    """Read cards, lazy images, pagination data and labelled metadata rows."""
    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
            'link', 'meta', 'param', 'source', 'track', 'wbr'}

    def __init__(self):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.items = []
        self.scopes = []
        self.stack = []
        self.labels = []
        self.head_next = ''
        self.current = None
        self.position = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.position += 1
        if tag not in self.VOID:
            scope = {'tag': tag, 'attrs': attrs}
            self.scopes.append(scope)
            self.stack.append(len(self.scopes) - 1)
        if tag == 'a':
            if self.current:
                self.items.append(self.current)
            self.current = {'attrs': attrs, 'text': [], 'title': [],
                            'duration': [], 'quality': [], 'image': '', 'alt': '',
                            'scopes': tuple(self.stack), 'position': self.position}
        elif tag == 'img' and self.current:
            image = next((attrs.get(key) for key in (
                'data-original', 'data-src', 'data-lazy-src', 'data-thumb', 'src')
                if attrs.get(key) and not attrs[key].startswith('data:')), '')
            if not image:
                srcset = attrs.get('data-srcset') or attrs.get('srcset') or ''
                image = srcset.split(',')[0].strip().split(' ')[0]
            if image and not self.current['image']:
                self.current['image'] = image
            self.current['alt'] = self.current['alt'] or attrs.get('alt', '')
        elif tag == 'link' and 'next' in attrs.get('rel', '').lower().split():
            self.head_next = attrs.get('href', '')

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == 'a' and self.current:
            self.items.append(self.current)
            self.current = None
        for index in range(len(self.stack) - 1, -1, -1):
            if self.scopes[self.stack[index]]['tag'] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        self.position += 1
        if any(self.scopes[index]['tag'] in ('script', 'style') for index in self.stack):
            return
        for match in re.finditer(r'\b(Categories|Category|Tags|Tag)\s*:', data, re.I):
            kind = 'categories' if match.group(1).lower().startswith('categor') else 'tags'
            self.labels.append((kind, tuple(self.stack), self.position))
        if not self.current:
            return
        self.current['text'].append(data)
        for key, tokens in (('title', {'title', 'video-title'}),
                            ('duration', {'duration', 'time', 'video-duration'}),
                            ('quality', {'is-hd', 'is-uhd', 'quality', 'video-quality'})):
            if any(tokens.intersection(self.scopes[index]['attrs'].get('class', '').lower().split())
                   for index in self.stack if index in self.current['scopes']
                   or self.scopes[index]['tag'] not in ('body', 'html')):
                self.current[key].append(data)


def _links(page):
    parser = _Links()
    parser.feed(page or '')
    parser.close()
    if parser.current:
        parser.items.append(parser.current)
    return parser


def _label(item, url, video=False):
    value = (item['attrs'].get('title') or _text(' '.join(item['title']))
             or item['alt'] or _text(' '.join(item['text'])))
    value = _text(value)
    if video:
        value = re.sub(r'^(?:(?:HD|UHD|4K)|\d{1,3}:\d{2}(?::\d{2})?)\s+', '', value, flags=re.I)
        value = re.sub(r'^(?:(?:HD|UHD|4K)|\d{1,3}:\d{2}(?::\d{2})?)\s+', '', value, flags=re.I)
    if not value:
        value = parse.unquote(parse.urlsplit(url).path.rstrip('/').split('/')[-1])
        value = value.replace('-', ' ').replace('_', ' ').title()
    return value


def _items(parser, page_url, kind):
    pattern = r'/videos/\d+/[^/]+/?' if kind == 'video' else r'/{}/[^/]+/?'.format(kind)
    found = {}
    for item in parser.items:
        href = item['attrs'].get('href', '')
        if not href or href.startswith(('#', 'javascript:')):
            continue
        target = _absolute(href, page_url)
        if not _onsite(target) or not re.fullmatch(pattern, parse.urlsplit(target).path, re.I):
            continue
        identity = parse.urlsplit(target).path.rstrip('/')
        image = _absolute(item['image'], page_url) if item['image'] else ''
        if image and parse.urlsplit(image).scheme not in ('http', 'https'):
            image = ''
        duration = _text(' '.join(item['duration']))
        if not duration:
            match = re.search(r'\b\d{1,3}:\d{2}(?::\d{2})?\b', ' '.join(item['text']))
            duration = match.group() if match else ''
        values = {'url': target, 'name': _label(item, target, kind == 'video'),
                  'image': image, 'duration': duration,
                  'quality': _text(' '.join(item['quality']))}
        if identity not in found:
            found[identity] = values
        else:
            # Separate thumbnail/title anchors and repeated homepage sections
            # can describe the same video. Keep one complete card per URL.
            for key in ('image', 'duration', 'quality'):
                found[identity][key] = found[identity][key] or values[key]
            if item['attrs'].get('title') or item['title'] or item['alt']:
                found[identity]['name'] = values['name']
    return list(found.values())


def _page_number(url):
    parts = parse.urlsplit(url)
    for key, value in parse.parse_qsl(parts.query):
        if (key == 'page' or key == 'from' or key.startswith('from_')) and value.isdigit():
            return int(value)
    match = re.search(r'/(\d+)/?$', parts.path)
    return int(match.group(1)) if match else 1


def _async_url(current, attrs):
    block = attrs.get('data-block-id')
    values = attrs.get('data-parameters')
    if not block or not values:
        return ''
    parts = parse.urlsplit(current)
    parameters = dict(parse.parse_qsl(parts.query, keep_blank_values=True))
    for item in html.unescape(values).split(';'):
        if ':' not in item:
            continue
        key, value = item.split(':', 1)
        if re.fullmatch(r'[a-zA-Z_][\w]*', key):
            parameters[key] = value
    if not any((key == 'from' or key.startswith('from_')) and value.isdigit()
               and int(value) > _page_number(current) for key, value in parameters.items()):
        return ''
    parameters.update(mode='async', function='get_block', block_id=block)
    parameters.pop('_', None)
    return parse.urlunsplit((parts.scheme, parts.netloc, parts.path,
                            parse.urlencode(parameters), ''))


def _same_listing(current, target):
    current_path = re.sub(r'/\d+/?$', '/', parse.urlsplit(current).path)
    target_path = re.sub(r'/\d+/?$', '/', parse.urlsplit(target).path)
    return current_path == target_path or (
        current_path == '/' and target_path == '/latest-updates/')


def _next(parser, current):
    if parser.head_next:
        target = _absolute(parser.head_next, current)
        if _onsite(target) and target != current and _same_listing(current, target):
            return target
    numbered = []
    for item in parser.items:
        attrs = item['attrs']
        label = _text(' '.join(item['text'])).lower()
        is_next = ('next' in attrs.get('rel', '').lower().split()
                   or label in ('next', 'next page', 'next page...', '›', '»', '→')
                   or re.fullmatch(r'next(?:\s+page)?\s*[>›»→]+', label))
        href = attrs.get('href', '')
        target = _absolute(href, current) if href and not href.startswith(('#', 'javascript:')) else ''
        if is_next:
            if _onsite(target) and target != current and _same_listing(current, target):
                return target
            target = _async_url(current, attrs)
            if target:
                return target
        elif label.isdigit() and int(label) == _page_number(current) + 1:
            if _onsite(target) and _same_listing(current, target):
                numbered.append(target)
    return numbered[0] if numbered else ''


def _metadata_links(parser, page_url, kind):
    expected = r'/{}/[^/]+/?'.format(kind)

    def candidates(scope_id, after=0, buttons=False):
        entries = []
        seen = set()
        for item in parser.items:
            if scope_id not in item['scopes'] or item['position'] <= after:
                continue
            if buttons and 'btn' not in item['attrs'].get('class', '').split():
                continue
            target = _absolute(item['attrs'].get('href', ''), page_url)
            if (_onsite(target) and re.fullmatch(expected, parse.urlsplit(target).path, re.I)
                    and target not in seen):
                seen.add(target)
                entries.append((_label(item, target), target))
        return entries

    for label_kind, scopes, position in parser.labels:
        if label_kind != kind:
            continue
        # Use the nearest row containing the labelled links. Navigation,
        # related cards and footer tag clouds must not become video metadata.
        for scope_id in reversed(scopes[-4:]):
            scope = parser.scopes[scope_id]
            if scope['tag'] not in ('div', 'p', 'li', 'td', 'dd', 'dl', 'section'):
                continue
            attrs = scope['attrs']
            scope_name = attrs.get('id', '') + ' ' + attrs.get('class', '')
            if re.search(r'\b(?:container|wrapper|main|content|page|footer|sidebar|navigation)\b',
                         scope_name, re.I) and not re.search(r'info|details|metadata', scope_name, re.I):
                continue
            entries = candidates(scope_id, position)
            if entries:
                return entries
    for scope_id, scope in enumerate(parser.scopes):
        scope_name = scope['attrs'].get('id', '') + ' ' + scope['attrs'].get('class', '')
        if re.search(r'(?:video[-_](?:info|details)|info[-_]holder|metadata|block-details)',
                     scope_name, re.I):
            entries = candidates(scope_id, buttons=True)
            if entries:
                return entries
    return []


def _route(mode, url):
    return utils.addon_sys + '?' + parse.urlencode({'mode': site.get_full_mode(mode), 'url': url})


def _headers(url, referer):
    headers = {'User-Agent': utils.USER_AGENT, 'Referer': referer}
    jar = getattr(utils, 'cj', None)
    if jar is not None:
        try:
            req = request.Request(url)
            jar.add_cookie_header(req)
            cookie = req.get_header('Cookie')
            if cookie:
                headers['Cookie'] = cookie
        except (AttributeError, ValueError):
            pass
    return parse.urlencode(headers)


def _show_videos(page, url):
    parser = _links(page)
    videos = _items(parser, url, 'video')
    for item in videos:
        image = item['image']
        if image:
            image += '|' + _headers(image, BASE)
        site.add_download_link(
            item['name'], item['url'], 'Playvid', image or site.img_movies,
            item['name'], duration=item['duration'], quality=item['quality'],
            contextm=[('[COLOR hotpink]Lookup Info[/COLOR]',
                       'RunPlugin({})'.format(_route('LookupInfo', item['url'])))])
    following = _next(parser, url)
    if following:
        site.add_dir('Next Page...', following, 'List', site.img_next)
    return len(videos)


def _js_strings(page):
    pattern = r'''(?:["']?)([a-zA-Z_]\w*)(?:["']?)\s*[:=]\s*(["'])((?:\\.|(?!\2).)*?)\2'''
    found = {}
    for match in re.finditer(pattern, page or '', re.S):
        key, quote, value = match.groups()
        try:
            if quote == '"':
                value = json.loads('"' + value + '"')
            else:
                value = re.sub(r'\\u([0-9a-fA-F]{4})', lambda m: chr(int(m.group(1), 16)), value)
                value = re.sub(r'\\x([0-9a-fA-F]{2})', lambda m: chr(int(m.group(1), 16)), value)
                value = value.replace(r'\/', '/').replace(r"\'", "'").replace(r'\\', '\\')
        except ValueError:
            continue
        found[key] = html.unescape(value)
    return found


def _rank(label, url=''):
    resolutions = r'(2160|1440|1080|720|576|540|480|360|240)'
    match = re.search(r'(?<!\d)' + resolutions + r'(?!\d)', label, re.I)
    if not match:
        match = re.search(r'[_.\-/]' + resolutions + r'(?:p\b|(?=\.(?:mp4|webm|m4v)))', url, re.I)
    if match:
        return int(match.group(1))
    return 2160 if re.search(r'\b4k\b', label, re.I) else 0


def _sources(page, url):
    values = _js_strings(page)
    raw_sources = []
    for key, value in values.items():
        if re.fullmatch(r'video(?:_alt)?_url\d*', key):
            raw_sources.append((values.get(key + '_text') or values.get('postfix') or '', value))
    for match in re.finditer(r'<(?:video|source)\b[^>]*>', page or '', re.I):
        attrs = dict(re.findall(r'''([\w-]+)\s*=\s*["']([^"']*)["']''', match.group()))
        if attrs.get('src'):
            raw_sources.append((attrs.get('label') or attrs.get('data-res') or '', attrs['src']))
    license_code = values.get('license_code', '')
    result = []
    seen = set()
    for quality, raw in raw_sources:
        try:
            raw = html.unescape(raw).replace(r'\/', '/')
            if '?login' in raw.lower() or 'preview' in quality.lower() or 'trailer' in quality.lower():
                continue
            if raw.startswith('function/0/'):
                if not re.fullmatch(r'\$\d+', license_code):
                    continue
                from resources.lib.decrypters.kvsplayer import kvs_decode
                raw = kvs_decode(raw, license_code)
            media = _absolute(raw, url)
            parts = parse.urlsplit(media)
            if parts.scheme not in ('http', 'https'):
                continue
            # Avoid accidentally choosing login pages, thumbnails, adverts or
            # a site's own video detail URL as a playable media source.
            if not re.search(r'\.(?:mp4|m3u8|webm|m4v)(?:/|$)|/get_file/', parts.path, re.I):
                continue
            if media in seen:
                continue
            seen.add(media)
            result.append((_rank(quality, media), media))
        except (ImportError, ValueError, IndexError, TypeError) as exc:
            utils.kodilog('{}: source decoding failed ({})'.format(TITLE, type(exc).__name__))
    return sorted(result, key=lambda item: item[0], reverse=True)


@site.register(default_mode=True)
def Main():
    for name, path, mode, icon in SECTIONS:
        site.add_dir(name, BASE + path, mode, getattr(site, icon))
    page = _fetch(BASE)
    if page:
        _show_videos(page, BASE)
    else:
        utils.notify(TITLE, 'Unable to load front-page videos')
    utils.eod()


@site.register()
def List(url):
    page = _fetch(url)
    if not page:
        utils.notify(TITLE, 'Unable to load page')
    elif not _show_videos(page, url):
        utils.notify(TITLE, 'No videos found')
    utils.eod()


def _directory(url, kind, mode):
    page = _fetch(url)
    if not page:
        utils.notify(TITLE, 'Unable to load ' + kind)
    else:
        parser = _links(page)
        entries = _items(parser, url, kind)
        for item in entries:
            image = item['image']
            if image:
                image += '|' + _headers(image, BASE)
            site.add_dir(item['name'], item['url'], 'List',
                         image or (site.img_tags if kind == 'tags' else site.img_cat))
        following = _next(parser, url)
        if following:
            site.add_dir('Next Page...', following, mode, site.img_next)
        if not entries:
            utils.notify(TITLE, 'No ' + kind + ' found')
    utils.eod()


@site.register()
def Categories(url):
    _directory(url, 'categories', 'Categories')


@site.register()
def Tags(url):
    _directory(url, 'tags', 'Tags')


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(BASE + 'search/', 'Search')
        return
    keyword = keyword.strip()
    if not keyword:
        utils.eod()
        return
    List(BASE + 'search/' + parse.quote(re.sub(r'\s+', '-', keyword), safe='') + '/')


@site.register()
def LookupInfo(url):
    page = _fetch(url)
    if not page:
        utils.notify(TITLE, 'Unable to load video information')
        return
    parser = _links(page)
    entries = []
    for kind, prefix in (('categories', 'Category'), ('tags', 'Tag')):
        for label, target in _metadata_links(parser, url, kind):
            entries.append(('{} - {}'.format(prefix, label), target))
    if not entries:
        utils.notify(TITLE, 'No categories or tags listed for this video')
        return
    choice = xbmcgui.Dialog().select(TITLE + ' - Lookup Info', [label for label, _ in entries])
    if 0 <= choice < len(entries):
        xbmc.executebuiltin('Container.Update({})'.format(_route('List', entries[choice][1])))


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    try:
        player.progress.update(25, '[CR]Loading video page[CR]')
        page = _fetch(url, fresh=True)
        if player.progress.iscanceled():
            return
        if not page:
            utils.notify(TITLE, 'Unable to load video page')
            return
        sources = _sources(page, url)
        if not sources:
            utils.notify(TITLE, 'No playable video source found')
            return
        if len(sources) == 1:
            selected = sources[0][1]
        elif all(quality > 0 for quality, _ in sources):
            selected = utils.prefquality({'{}p'.format(quality): media for quality, media in sources},
                                         sort_by=lambda label: int(label[:-1]), reverse=True)
        else:
            options = {'{} ({})'.format('{}p'.format(quality) if quality else 'Original', index + 1): media
                       for index, (quality, media) in enumerate(sources)}
            selected = utils.selector('Select video quality', options, reverse=True)
        if selected and not player.progress.iscanceled():
            player.progress.update(90, '[CR]Playing video[CR]')
            player.play_from_direct_link(selected + '|' + _headers(selected, url))
    except Exception as exc:
        utils.kodilog('{}: playback failed ({})'.format(TITLE, type(exc).__name__))
        utils.notify(TITLE, 'Playback failed; see Kodi log')
    finally:
        player.progress.close()
