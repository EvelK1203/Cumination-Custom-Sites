# -*- coding: utf-8 -*-
"""TrannyTube custom site for CuMination. Author: EvelK. GPL-3.0-or-later."""

import json
import re
import time
from urllib.error import HTTPError, URLError
from html import unescape
from html.parser import HTMLParser
from urllib.parse import (parse_qs, parse_qsl, quote, quote_plus, unquote, urldefrag,
                         urlencode, urljoin, urlparse)
from urllib.request import Request

from kodi_six import xbmc
from resources.lib import utils
from resources.lib.customsite import CustomSite


site = CustomSite('EvelK', 'trannytube')
BASE = 'https://www.trannytube.tv/'
TITLE = 'TrannyTube'
VERSION = '1.0.3'
VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
        'link', 'meta', 'param', 'source', 'track', 'wbr'}


class Node:
    def __init__(self, tag='', attrs=None, parent=None):
        self.tag, self.attrs, self.parent = tag, attrs or {}, parent
        self.children = []

    def walk(self):
        yield self
        for child in self.children:
            if isinstance(child, Node):
                for node in child.walk():
                    yield node

    def has(self, class_name):
        return class_name in self.attrs.get('class', '').split()

    def text(self):
        if self.tag in ('script', 'style', 'svg'):
            return ''
        return ' '.join(child.text() if isinstance(child, Node) else child
                        for child in self.children)

    def raw(self):
        return ''.join(x for x in self.children if isinstance(x, str))


class Page(HTMLParser):
    def __init__(self, html):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.root = Node()
        self.stack = [self.root]
        self._nuxt = None
        self.feed(html or '')
        self.close()

    def handle_starttag(self, tag, attrs):
        node = Node(tag, dict(attrs), self.stack[-1])
        self.stack[-1].children.append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        self.stack[-1].children.append(data)

    def nuxt(self):
        if self._nuxt is None:
            self._nuxt = {}
            for node in self.root.walk():
                if node.tag == 'script' and (node.attrs.get('id') == '__NUXT_DATA__'
                                            or 'data-nuxt-data' in node.attrs):
                    try:
                        raw = json.loads(node.raw())
                        self._nuxt = _hydrate(raw) if isinstance(raw, list) else raw
                    except (ValueError, TypeError, IndexError, RecursionError):
                        pass
                    break
        return self._nuxt if isinstance(self._nuxt, dict) else {}


def _hydrate(flat):
    """Decode Nuxt's indexed devalue payload without executing Javascript."""
    memo = {}

    def resolve(index):
        if not isinstance(index, int) or index < 0 or index >= len(flat):
            return None
        if index in memo:
            return memo[index]
        raw = flat[index]
        if isinstance(raw, dict):
            value = {}
            memo[index] = value
            value.update((key, resolve(pointer)) for key, pointer in raw.items())
            return value
        if isinstance(raw, list):
            if raw and isinstance(raw[0], str):
                value = resolve(raw[1]) if len(raw) > 1 else None
                memo[index] = value
                return value
            value = []
            memo[index] = value
            value.extend(resolve(pointer) for pointer in raw)
            return value
        memo[index] = raw
        return raw

    return resolve(0)


def _text(value):
    return re.sub(r'\s+', ' ', unescape(str(value or ''))).strip()


def _absolute(value, base=BASE):
    value = unescape(str(value or '')).replace('\\/', '/').strip()
    if not value or value.startswith(('blob:', 'data:', 'javascript:')):
        return ''
    result = urljoin(base, value)
    return result if urlparse(result).scheme in ('http', 'https') else ''


def _image(value):
    # The image service can still serve a cached thumbnail after its original
    # JPEG has been removed. Keep the site's signed URL intact.
    return _absolute(value) or site.image or ''


def _fetch(url, referer=BASE, fresh=False, headers=None):
    getter = getattr(utils, '_getHtml', utils.getHtml) if fresh else utils.getHtml
    if headers is not None:
        return getter(urldefrag(url)[0], referer, headers=headers) or ''
    return getter(urldefrag(url)[0], referer) or ''


def _path_key(url):
    path = unquote(urlparse(url).path).rstrip('/')
    return re.sub(r'/(popular|alphabetical|most-videos)$', '', path)


def _blocks(page, url, kind):
    """Only use hydrated data for the requested page, never cached sidebars."""
    data = page.nuxt()
    if _path_key(data.get('path', '')) != _path_key(url):
        return []
    cache = data.get('pinia_colada', {})
    route = [x for x in urlparse(url).path.split('/') if x]
    expected = kind
    slug = ''
    if kind == 'videos':
        if not route:
            expected = 'home'
        elif route[0] in ('category', 'pornstar', 'tags', 'channels', 'search') and len(route) > 1:
            expected = {'tags': 'tag', 'channels': 'channel'}.get(route[0], route[0])
            slug = unquote(route[1])
        else:
            expected = route[0]
    results = []
    for key, packed in cache.items():
        try:
            tokens = json.loads(key)
        except (ValueError, TypeError):
            continue
        if not isinstance(tokens, list) or not tokens:
            continue
        first = str(tokens[0]).lower()
        aliases = {'home': ('home', 'galleries', 'popular', 'best'),
                   'newest': ('newest', 'galleries'),
                   'search': ('search', 'galleries')}.get(expected, (expected,))
        if first not in aliases or any(x in tokens for x in ('meta', 'related', 'recommended')):
            continue
        if slug and slug not in tokens:
            continue
        if expected == 'newest' and first == 'galleries' and 'newest' not in tokens:
            continue
        if expected == 'home' and 'newest' in tokens:
            continue
        value = packed[0] if isinstance(packed, list) and packed else packed
        if isinstance(value, dict) and isinstance(value.get('items'), list):
            results.append(value)
        elif isinstance(value, list) and all(isinstance(x, dict) for x in value):
            results.append({'items': value})
    return sorted(results, key=lambda x: len(x['items']), reverse=True)


def _row_url(row, kind):
    link = row.get('link') or row.get('url')
    if isinstance(link, str) and link.startswith(('/', 'http')) and urlparse(_absolute(link)).hostname == urlparse(BASE).hostname:
        return _absolute(link)
    slug = row.get('urlTitle') or row.get('slug')
    if not slug:
        return ''
    slug = str(slug)
    if kind == 'videos':
        match = re.match(r'^(\d+)[-/](.+)$', slug)
        if match:
            return BASE + 'movies/' + match.group(1) + '/' + match.group(2)
        if row.get('id'):
            return BASE + 'movies/' + str(row['id']) + '/' + slug
        return ''
    prefix = {'categories': 'category', 'pornstars': 'pornstar',
              'channels': 'channels', 'tags': 'tags'}[kind]
    return BASE + prefix + '/' + quote(slug, safe='-')


def _duration(seconds):
    try:
        seconds = int(seconds)
        if seconds <= 0:
            return ''
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        return '%d:%02d:%02d' % (hours, minutes, seconds) if hours else '%d:%02d' % (minutes, seconds)
    except (ValueError, TypeError):
        return ''


def _cards(page, kind='videos', scope=None):
    prefix = {'videos': '/movies/', 'categories': '/category/',
              'channels': '/channels/', 'pornstars': '/pornstar/'}[kind]
    rows, seen = [], set()
    for card in (scope or page.root).walk():
        if not card.has('un-card') or card.has('un-card-ad'):
            continue
        nodes = list(card.walk())
        links = [n for n in nodes if n.tag == 'a' and n.has('un-card-link')
                 and urlparse(_absolute(n.attrs.get('href'))).path.startswith(prefix)]
        if not links:
            continue
        link = links[0]
        url = _absolute(link.attrs.get('href'))
        if url in seen or urlparse(url).hostname != urlparse(BASE).hostname:
            continue
        seen.add(url)
        title = link.attrs.get('title', '')
        title_nodes = [n for n in nodes if n.has('un-card-title')]
        if not title and title_nodes:
            title = title_nodes[0].attrs.get('title') or title_nodes[0].text()
        images = [n for n in nodes if n.tag == 'img' and n.has('un-card-media-img')]
        if not images:
            images = [n for n in nodes if n.tag == 'img']
        image = ''
        if images:
            image = (images[0].attrs.get('data-src') or images[0].attrs.get('data-original')
                     or images[0].attrs.get('src') or '')
            title = title or images[0].attrs.get('alt', '')
        duration, count, quality = '', '', ''
        if kind == 'videos':
            match = re.search(r'(?<!\d)(?:\d+:)?\d{1,3}:\d{2}(?!\d)', card.text())
            duration = match.group(0) if match else ''
            quality_match = re.search(r'\b(4K|2160p|1080p|720p|HD)\b', card.text(), re.I)
            quality = quality_match.group(1) if quality_match else ''
        else:
            chips = [n for n in nodes if n.has('un-card-chip')]
            for chip in chips:
                value = _text(chip.text())
                if re.match(r'^\d[\d,.]*\s*[kKmM]?$', value):
                    count = value
                    break
        if title:
            rows.append({'url': url, 'title': _text(title), 'image': _image(image),
                         'duration': duration, 'quality': quality, 'count': count})
    return rows


def _data_rows(page, url, kind):
    blocks = _blocks(page, url, kind)
    if not blocks:
        return []
    rows, seen = [], set()
    for item in blocks[0]['items']:
        if not isinstance(item, dict):
            continue
        link, title = _row_url(item, kind), item.get('title') or item.get('name')
        if not link or not title or link in seen:
            continue
        seen.add(link)
        rows.append({'url': link, 'title': _text(title),
                     'image': _image(item.get('thumbUrl') or item.get('avatarUrl') or item.get('image')),
                     'duration': _duration(item.get('duration')), 'quality': '',
                     'count': str(item.get('total') or item.get('videosCount') or '')})
    return rows


def _next(page, url, kind):
    for node in page.root.walk():
        candidate = ''
        if node.tag == 'link' and 'next' in node.attrs.get('rel', '').split():
            candidate = node.attrs.get('href', '')
        elif node.tag == 'a':
            label = ' '.join((node.attrs.get('aria-label', ''), node.attrs.get('title', ''), _text(node.text())))
            if re.search(r'\bnext\b', label, re.I) or node.has('next'):
                candidate = node.attrs.get('href', '')
        next_url = _absolute(candidate, url)
        if (next_url and urlparse(next_url).hostname == urlparse(url).hostname
                and _path_key(next_url) == _path_key(url)
                and urldefrag(next_url)[0] != urldefrag(url)[0]):
            return next_url
    blocks = _blocks(page, url, kind)
    if blocks:
        meta = blocks[0].get('meta') or {}
        try:
            current = int(meta.get('currentPage') or meta.get('page')
                          or parse_qs(urlparse(url).query).get('page', ['1'])[0])
            last = int(meta.get('lastPage') or meta.get('totalPages') or 0)
            if not last and meta.get('total') and meta.get('perPage'):
                last = (int(meta['total']) + int(meta['perPage']) - 1) // int(meta['perPage'])
            if current < last:
                parts = urlparse(url)
                query = parse_qs(parts.query)
                query['page'] = [str(current + 1)]
                return parts._replace(query=urlencode(query, doseq=True), fragment='').geturl()
        except (TypeError, ValueError, ZeroDivisionError):
            pass
    return ''


def _plugin_url(mode, url):
    return utils.addon_sys + '?mode=' + site.get_full_mode(mode) + '&url=' + quote_plus(url)


def _context(url):
    return [('Lookup Info', 'RunPlugin(' + _plugin_url('Lookupinfo', url) + ')'),
            ('Related Porn Videos', 'RunPlugin(' + _plugin_url('Related', url) + ')')]


def _show_videos(rows):
    for row in rows:
        site.add_download_link(row['title'], row['url'], 'Playvid', row['image'],
                               row['title'], duration=row['duration'], quality=row['quality'],
                               contextm=_context(row['url']))


def _add_next(page, url, kind, mode, section=None):
    next_url = _next(page, url, kind)
    if next_url:
        number = parse_qs(urlparse(next_url).query).get('page', [''])[0]
        label = 'Next Page' + (' (%s)' % number if number else '')
        site.add_dir(label, next_url, mode, site.img_next, section=section)


def _list(url):
    page = Page(_fetch(url))
    rows = _cards(page) or _data_rows(page, url, 'videos')
    _show_videos(rows)
    _add_next(page, url, 'videos', 'List')


@site.register(default_mode=True)
def Main():
    site.add_dir('New', BASE + 'newest', 'List', site.img_movies)
    site.add_dir('Categories', BASE + 'categories', 'Directory', site.img_cat, section='categories')
    site.add_dir('Channels', BASE + 'channels', 'Directory', site.img_cat, section='channels')
    site.add_dir('Porn Stars', BASE + 'pornstars', 'Directory', site.img_models, section='pornstars')
    site.add_dir('Tags', BASE + 'tags', 'Tags', site.img_tags)
    site.add_dir('Search', BASE + 'search/', 'Search', site.img_search)
    _list(BASE)
    utils.eod()


@site.register()
def List(url):
    _list(url)
    utils.eod()


@site.register()
def Directory(url, section='categories'):
    if section not in ('categories', 'channels', 'pornstars'):
        section = 'categories'
    page = Page(_fetch(url))
    rows = _cards(page, section) or _data_rows(page, url, section)
    for row in rows:
        label = row['title'] + (' (%s)' % row['count'] if row['count'] else '')
        site.add_dir(label, row['url'], 'List', row['image'])
    _add_next(page, url, section, 'Directory', section)
    utils.eod()


def _tags(page, letter=None):
    scope = page.root
    if letter:
        groups = [node for node in page.root.walk() if node.attrs.get('id') == 'letter-' + letter.lower()]
        if groups:
            scope = groups[0]
    rows, seen = [], set()
    for node in scope.walk():
        if node.tag != 'a':
            continue
        url = _absolute(node.attrs.get('href'))
        path = urlparse(url).path
        if not path.startswith('/tags/') or not path[len('/tags/'):].strip('/') or url in seen:
            continue
        name = _text(node.text()) or node.attrs.get('title') or unquote(path.rsplit('/', 1)[-1])
        title = re.sub(r'\s*\([\d,.]+\)\s*$', '', name).strip()
        if letter and not groups:
            first = title[:1].lower()
            if first != letter.lower() and not (letter == '#' and not first.isalpha()):
                continue
        seen.add(url)
        rows.append({'title': title, 'name': name, 'url': url})
    return sorted(rows, key=lambda row: row['title'].casefold())


@site.register()
def Tags(url=BASE + 'tags'):
    page = Page(_fetch(url))
    letters = []
    for node in page.root.walk():
        ident = node.attrs.get('id', '')
        if ident.startswith('letter-'):
            value = ident[len('letter-'):]
            if value and value not in letters:
                letters.append(value)
    if not letters:
        letters = sorted(set(row['title'][:1].lower() if row['title'][:1].isalpha() else '#'
                             for row in _tags(page)))
    if letters:
        site.add_dir('All Tags (A-Z)', BASE + 'tags', 'TagList', site.img_tags)
        for letter in sorted(letters, key=lambda x: (len(x) == 1 and x.isalpha(), x)):
            label = letter.upper() if letter.isalpha() else ('0-9' if letter in ('0-9', 'numbers', 'num', '#') else letter)
            site.add_dir(label, BASE + 'tags#letter-' + letter, 'TagList', site.img_tags)
    else:
        utils.notify(TITLE, 'No tags were found on this page.')
    utils.eod()


@site.register()
def TagList(url):
    fragment = urlparse(url).fragment
    letter = fragment[len('letter-'):] if fragment.startswith('letter-') else None
    page = Page(_fetch(url))
    for row in _tags(page, letter):
        site.add_dir(row['name'], row['url'], 'List', site.img_tags)
    utils.eod()


@site.register()
def Search(url=BASE + 'search/', keyword=None):
    if not keyword:
        site.search_dir(url, 'Search')
        return
    List(BASE + 'search/' + quote(str(keyword).strip(), safe=''))


def _metadata(page):
    scopes = [node for node in page.root.walk()
              if node.has('l-gal-meta') or node.has('l-gal-top')
              or node.attrs.get('data-attr') in ('related-tags', 'related-pornstars')]
    found = {}
    for scope in scopes:
        for node in scope.walk():
            if node.tag != 'a':
                continue
            url = _absolute(node.attrs.get('href'))
            path = urlparse(url).path
            label = next((name for prefix, name in [('/pornstar/', 'Pornstar'),
                                                    ('/category/', 'Category'), ('/tags/', 'Tag')]
                          if path.startswith(prefix)), None)
            name = _text(node.text()) or _text(node.attrs.get('title'))
            if label and name:
                found[(label, url)] = name
    return sorted([(label, name, url) for (label, url), name in found.items()],
                  key=lambda item: (['Pornstar', 'Category', 'Tag'].index(item[0]), item[1].casefold()))


@site.register()
def Lookupinfo(url):
    choices = {'%s - %s' % (kind, name): target for kind, name, target in _metadata(Page(_fetch(url)))}
    if not choices:
        utils.notify(TITLE, 'No pornstar, category, or tag information was found for this video.')
        return
    selected = utils.selector('Lookup Info', choices, show_on_one=True)
    if selected:
        xbmc.executebuiltin('Container.Update(' + _plugin_url('List', selected) + ')')


@site.register()
def Related(url):
    xbmc.executebuiltin('Container.Update(' + _plugin_url('RelatedList', url) + ')')


@site.register()
def RelatedList(url):
    page = Page(_fetch(url))
    scopes = [node for node in page.root.walk() if node.attrs.get('data-area') == 'related']
    if not scopes:
        for node in page.root.walk():
            if node.tag in ('h2', 'h3') and re.search(r'\brelated\b', node.text(), re.I):
                scopes.append(node.parent)
                break
    rows, seen = [], set()
    for scope in scopes:
        for row in _cards(page, scope=scope):
            if row['url'] not in seen and urldefrag(row['url'])[0] != urldefrag(url)[0]:
                seen.add(row['url'])
                rows.append(row)
    _show_videos(rows)
    if not rows:
        utils.notify(TITLE, 'No related videos were found for this video.')
    utils.eod()


def _is_hls(url):
    path = urlparse(url).path.lower()
    return '.m3u8' in path or '/media=hls' in path


def _gallery_slug(url):
    match = re.search(r'/(?:movies|embed)/(\d+)(?:/|-)([^?#]+)', urlparse(url).path)
    return '-'.join(match.groups()).strip('/').replace('/', '-') if match else ''


def _matches_gallery(value, url):
    if not isinstance(value, dict):
        return False
    identity = re.search(r'/(?:movies|embed)/(\d+)', urlparse(url).path)
    identity = identity.group(1) if identity else ''
    if identity and str(value.get('id', '')) == identity:
        return True
    # Older public URLs retain a different ID from the internal gallery ID.
    # Match the entire public slug, rather than accepting an unrelated object.
    slug = _gallery_slug(url)
    return bool(slug and value.get('urlTitle') == slug)


def _gallery_values(page, url):
    identity = re.search(r'/(?:movies|embed)/(\d+)', urlparse(url).path)
    identity = identity.group(1) if identity else ''
    for key, packed in page.nuxt().get('pinia_colada', {}).items():
        try:
            tokens = json.loads(key)
        except (TypeError, ValueError):
            continue
        if not isinstance(tokens, list) or not tokens:
            continue
        if not any(x in str(tokens[0]).lower() for x in ('gallery', 'video', 'player', 'stream')):
            continue
        if any(isinstance(token, str) and token.lower() in ('related', 'recommended', 'list', 'playlist')
               for token in tokens[1:]):
            continue
        token_matches = identity and any(re.match(r'^' + re.escape(identity) + r'(?:[-/]|$)', str(token))
                                         for token in tokens)
        value = packed[0] if isinstance(packed, list) and packed else packed
        if not token_matches or not isinstance(value, dict):
            continue
        if not value.get('id') or _matches_gallery(value, url):
            yield value


def _video_duration(page, url):
    for gallery in _gallery_values(page, url):
        try:
            duration = int(gallery.get('duration', 0))
            if duration > 0:
                return duration
        except (TypeError, ValueError):
            pass
    return 0


def _streams(value, base=BASE):
    """Read actual media sources, excluding previews, advertising, and images."""
    found = {}
    visited = set()
    exclude = re.compile(r'preview|thumb|poster|avatar|banner|related|recommend|advert|^ads?$', re.I)

    def walk(obj, label='', hint=''):
        if isinstance(obj, (dict, list)):
            if id(obj) in visited:
                return
            visited.add(id(obj))
        if isinstance(obj, dict):
            quality = obj.get('height') or obj.get('quality') or obj.get('label') or label
            media_type = str(obj.get('type') or obj.get('mimeType') or '')
            for key, item in obj.items():
                if not exclude.search(str(key)):
                    walk(item, str(quality), str(key) + ' ' + media_type)
        elif isinstance(obj, list):
            for item in obj:
                walk(item, label, hint)
        elif isinstance(obj, str):
            url = _absolute(obj, base)
            if not url or re.search(r'/preview/|(?:^|[/?_-])(?:preroll|vast|ads)(?:[/?_.-]|$)', url, re.I):
                return
            path = urlparse(url).path
            is_media = bool(re.search(r'\.(?:m3u8|mp4|mpd|webm|m4v)(?:/|$)', path, re.I))
            if not is_media and not re.search(r'video/|hls|m3u8|mp4', hint, re.I):
                return
            if not obj.startswith(('http', '//', '/')):
                return
            if url not in found:
                number = re.search(r'(2160|1440|1080|720|576|480|360|240)', label)
                if not number:
                    number = re.search(r'[_-](2160|1440|1080|720|576|480|360|240)(?:p)?\.(?:mp4|m4v|webm)$', path, re.I)
                number = number.group(1) if number else '0'
                suffix = 'HLS' if _is_hls(url) or 'hls' in hint.lower() else 'MP4'
                key = number + 'p (' + suffix + ')'
                while key in found.values():
                    key += ' '
                found[url] = key

    walk(value)
    return {label: url for url, label in found.items()}


def _page_streams(page, url):
    candidates = []
    for node in page.root.walk():
        if node.tag in ('video', 'source'):
            parent = node
            blocked = False
            while parent:
                if (parent.has('un-card') or 'ad-video' in parent.attrs.get('class', '')
                        or 'preview' in parent.attrs.get('class', '')):
                    blocked = True
                    break
                parent = parent.parent
            if not blocked:
                candidates.append({'src': node.attrs.get('src'), 'type': node.attrs.get('type', ''),
                                   'label': node.attrs.get('label') or node.attrs.get('data-quality') or ''})
        if node.tag == 'meta' and (node.attrs.get('itemprop') == 'contentUrl'
                                   or node.attrs.get('property') in ('og:video', 'og:video:url')):
            candidates.append({'contentUrl': node.attrs.get('content', '')})
        if node.tag == 'script' and node.attrs.get('type') == 'application/ld+json':
            try:
                candidates.append(json.loads(node.raw()))
            except ValueError:
                pass
    candidates.extend(_gallery_values(page, url))
    hydrated = page.nuxt()
    for container in ('data', 'state', 'pinia'):
        data = hydrated.get(container, {})
        if isinstance(data, dict):
            for key, value in data.items():
                if re.search(r'gallery|player|stream|video', str(key), re.I) and not re.search(r'related|recommend|list|preview', str(key), re.I):
                    candidates.append(value)
    sources = _streams(candidates, url)
    # Older/player-only documents can put the source directly in a config script.
    for node in page.root.walk():
        if node.tag != 'script' or node.attrs.get('type') in ('application/json', 'application/ld+json'):
            continue
        script = node.raw()
        for match in re.finditer(r'''(?:video_url|videoUrl|streamUrl|hlsUrl|file|src)\s*[:=]\s*["']([^"']+)["']''', script):
            sources.update(_streams({'src': match.group(1)}, url))
    return sources


def _media_headers(url, referer):
    if urlparse(url).hostname != urlparse(referer).hostname:
        referer = urlparse(referer)._replace(path='/', params='', query='', fragment='').geturl()
    headers = {'User-Agent': utils.USER_AGENT, 'Referer': referer}
    try:
        request = Request(url)
        utils.cj.add_cookie_header(request)
        cookie = request.get_header('Cookie')
        if cookie:
            headers['Cookie'] = cookie
    except (AttributeError, ValueError):
        pass
    return urlencode(headers)


def _api_sources(url):
    """Fallback to the same public gallery endpoint used by the site's app."""
    match = re.search(r'/(?:movies|embed)/(\d+)(?:/|-)([^?#]+)', urlparse(url).path)
    if not match:
        return {}
    identity, slug = match.groups()
    query = {'tubeUrl': 'trannytube.tv', 'lang': 'en',
             'presets[gallery]': 'thumbUrl', 'presets[poster]': 'posterUrl',
             'presets[twitter_image]': 'twitterThumbUrl'}
    endpoint = BASE + 'api/v1/galleries/' + quote(identity + '-' + slug.strip('/').replace('/', '-'), safe='-')
    try:
        payload = json.loads(_fetch(endpoint + '?' + urlencode(query), url, fresh=True,
                                    headers={'Accept': 'application/json', 'X-Prefetch': 'true'}))
        if isinstance(payload, dict) and payload.get('error'):
            return {}
        if isinstance(payload, dict) and isinstance(payload.get('data'), dict):
            payload = payload['data']
        if not _matches_gallery(payload, url):
            return {}
        return _streams(payload, url)
    except (ValueError, TypeError):
        return {}


def _refresh_expired(source, page, referer):
    expiry = re.search(r'end=(\d+)', source)
    if not expiry or int(expiry.group(1)) > time.time() + 30:
        return source
    config = page.nuxt().get('state', {}).get('$stubeConfig', {})
    host = config.get('media_video_url_update_url') or 'u3.trannytube.tv'
    endpoint = _absolute(host if str(host).startswith('https://') else 'https://' + str(host))
    hostname = urlparse(endpoint).hostname or ''
    source_host = urlparse(source).hostname or ''
    if not hostname.endswith('.trannytube.tv') or not (source_host.endswith('.trannytube.tv') or source_host.endswith('.ahcdn.com')):
        return source
    raw = _fetch(endpoint.rstrip('/') + '/ah/sign?' + urlencode({'url': source}), referer, fresh=True,
                 headers={'Accept': 'application/json', 'Origin': BASE.rstrip('/')})
    try:
        refreshed = json.loads(raw)
    except ValueError:
        refreshed = raw.strip()
    if isinstance(refreshed, dict):
        refreshed = refreshed.get('url') or refreshed.get('src')
    refreshed = _absolute(refreshed)
    refreshed_host = urlparse(refreshed).hostname or ''
    if refreshed and (refreshed_host.endswith('.trannytube.tv') or refreshed_host.endswith('.ahcdn.com')):
        utils.kodilog('TrannyTube 1.0.3: refreshed expired media signature')
        return refreshed
    utils.kodilog('TrannyTube 1.0.3: expired media signature could not be refreshed')
    return source


def _resolve_mp4(source, referer):
    """Follow the CDN redirect once, without downloading the video body.

    Kodi can then issue its own byte ranges against the final URL when seeking.
    The probe's Range header is deliberately not attached to the playable URL.
    """
    headers = dict(parse_qsl(_media_headers(source, referer)))
    cookie = headers.pop('Cookie', None)
    headers.update({'Range': 'bytes=0-0', 'Accept-Encoding': 'identity'})
    request = Request(source, headers=headers)
    if cookie:
        request.add_unredirected_header('Cookie', cookie)
    response = None
    try:
        response = utils.urlopen(request, timeout=12)
        code = response.getcode()
        target = response.geturl()
        mime = response.headers.get('Content-Type', '').lower()
        if code in (200, 206) and urlparse(target).scheme in ('http', 'https') and 'text/html' not in mime:
            utils.kodilog('TrannyTube 1.0.3: resolved media redirect; byte-range status=%s' % code)
            return target
    except (HTTPError, URLError, OSError, AttributeError) as exc:
        utils.kodilog('TrannyTube 1.0.3: media redirect probe failed (%s); using source URL' % type(exc).__name__)
    finally:
        if response is not None:
            response.close()
    return source


def _play_hls(source, name, referer, duration=0):
    """Keep clipped HLS on Kodi's native demuxer, including .mp4 masters.

    Adaptive reports empty periods on the provider's stitched clip playlists.
    Explicit HLS MIME and inputstream.ffmpeg avoid both that parser and the
    generic byte-stream route used when the filename is mistaken for an MP4.
    The complete master is retained so separate audio is still available.
    """
    native = bool(re.search(r'/(?:clip|multi)=', urlparse(source).path, re.I))
    if not native:
        try:
            import inputstreamhelper
            native = not inputstreamhelper.Helper('hls').check_inputstream()
        except ImportError:
            native = True
    from kodi_six import xbmcgui, xbmcplugin
    headers = dict(parse_qsl(_media_headers(source, referer)))
    headers['Origin'] = BASE.rstrip('/')
    encoded_headers = urlencode(headers)
    playable = source + '|' + encoded_headers if native else source
    item = xbmcgui.ListItem(label=name, path=playable)
    item.setContentLookup(False)
    item.setMimeType('application/vnd.apple.mpegurl')
    item.setProperty('IsPlayable', 'true')
    version = getattr(utils, 'KODIVER', 21)
    if native:
        item.setProperty('inputstream', 'inputstream.ffmpeg')
    else:
        item.setProperty('inputstream', 'inputstream.adaptive')
        item.setProperty('inputstream.adaptive.manifest_headers', encoded_headers)
        item.setProperty('inputstream.adaptive.stream_headers', encoded_headers)
        if version < 21:
            item.setProperty('inputstream.adaptive.manifest_type', 'hls')
        if version >= 22:
            item.setProperty('inputstream.adaptive.common_headers', encoded_headers)
        try:
            quality = int(utils.addon.getSetting('qualityask'))
        except (ValueError, TypeError):
            quality = 1
        if quality == 4:
            item.setProperty('inputstream.adaptive.stream_selection_type', 'ask-quality')
        else:
            item.setProperty('inputstream.adaptive.stream_selection_type', 'adaptive')
            if version >= 21:
                resolution = {0: '4K', 1: '1080p', 2: '720p', 3: '480p'}.get(quality, '1080p')
                item.setProperty('inputstream.adaptive.chooser_resolution_max', resolution)
    if version >= 20:
        item.getVideoInfoTag().setTitle(name)
        if duration:
            item.getVideoInfoTag().setDuration(duration)
    else:
        item.setInfo('video', {'Title': name, 'Duration': duration})
    item.setProperty('script.trakt.exclude', '1')
    utils.kodilog('TrannyTube %s: HLS master opened with %s; duration=%s' %
                  (VERSION, 'native FFmpeg' if native else 'InputStream Adaptive', duration))
    if utils.addon_handle < 0:
        xbmc.Player().play(playable, item)
    else:
        xbmcplugin.setResolvedUrl(utils.addon_handle, True, item)
    return True


@site.register()
def Playvid(url, name, download=None):
    is_download = download in (1, '1', True, 'true')
    player = utils.VideoPlayer(name, 1 if is_download else None)
    try:
        player.progress.update(25, 'Loading video page')
        page = Page(_fetch(url, fresh=True))
        sources = _page_streams(page, url)
        referer = url
        if not sources:
            sources = _api_sources(url)
        if not sources:
            embeds = []
            for node in page.root.walk():
                if node.tag == 'iframe':
                    target = _absolute(node.attrs.get('src'), url)
                    if target and urlparse(target).hostname == urlparse(BASE).hostname and '/embed/' in urlparse(target).path:
                        embeds.append(target)
            if '/movies/' in urlparse(url).path:
                embeds.append(url.replace('/movies/', '/embed/', 1))
            for target in dict.fromkeys(embeds):
                player.progress.update(55, 'Loading video player')
                embed_page = Page(_fetch(target, url, fresh=True))
                sources = _page_streams(embed_page, target)
                if sources:
                    page = embed_page
                    referer = target
                    break
        if not sources:
            identity = re.search(r'/(?:movies|embed)/(\d+)', url)
            utils.kodilog('TrannyTube 1.0.3: no full-video source; gallery=%s; cache entries=%s' %
                          (identity.group(1) if identity else 'unknown', len(page.nuxt().get('pinia_colada', {}))))
            utils.notify(TITLE, 'No playable source was found. Please provide a Kodi log and the saved video/player page.')
            return
        player.progress.update(80, 'Video source found')
        hls = {label: source for label, source in sources.items() if _is_hls(source) or 'HLS' in label}
        progressive = {label: source for label, source in sources.items() if source not in hls.values()}
        # Match the browser: prefer native MP4, except when only the HLS
        # source carries the clip edits. Never invent an unclipped URL.
        clipped_hls = {label: source for label, source in hls.items()
                       if '/clip=' in urlparse(source).path.lower()}
        prefer_clipped = bool(clipped_hls) and not any('/clip=' in urlparse(source).path.lower()
                                                      for source in progressive.values())
        identity = re.search(r'/(?:movies|embed)/(\d+)', url)
        utils.kodilog('TrannyTube %s: gallery=%s; mp4=%s; hls=%s; clipped HLS=%s' %
                      (VERSION, identity.group(1) if identity else 'unknown',
                       len(progressive), len(hls), len(clipped_hls)))
        if hls and not is_download and (not progressive or prefer_clipped):
            hls = clipped_hls if prefer_clipped else hls
            selected = next(iter(hls.values())) if len(hls) == 1 else utils.prefquality(
                hls, sort_by=lambda key: int(re.search(r'\d+', key).group(0)), reverse=True)
            if not selected:
                return
            selected = _refresh_expired(selected, page, BASE)
            player.progress.close()
            _play_hls(selected, name, referer, _video_duration(page, referer))
            return
        sources = progressive
        if not sources:
            utils.notify(TITLE, 'This segmented video cannot be downloaded as a single MP4.')
            return
        if len(sources) == 1:
            selected = next(iter(sources.values()))
        else:
            selected = utils.prefquality(sources, sort_by=lambda key: int(re.search(r'\d+', key).group(0)), reverse=True)
        if selected:
            selected = _refresh_expired(selected, page, BASE)
            if urlparse(selected).path.lower().endswith(('.mp4', '.m4v')):
                selected = _resolve_mp4(selected, referer)
            utils.kodilog('TrannyTube 1.0.3: progressive video opened; fresh source')
            player.play_from_direct_link(selected + '|' + _media_headers(selected, referer))
    finally:
        player.progress.close()
