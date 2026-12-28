# -*- coding: utf-8 -*-
"""ShesFreaky custom site for Cumination / Kodi 21. Author: EvelK.

SPDX-License-Identifier: GPL-3.0-or-later
"""

import json
import re
import time
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit

import xbmc
import xbmcgui
from resources.lib import utils
from resources.lib.customsite import CustomSite


site = CustomSite('EvelK', 'shesfreaky')
BASE = 'https://www.shesfreaky.com'
VERSION = '1.0.0'
FILTERS = (
    ('newest', 'Newest', '/videos'),
    ('featured', 'Featured', '/videos/featured'),
    ('most-viewed', 'Most Viewed', '/videos/most-viewed'),
    ('top-rated', 'Top Rated', '/videos/top-rated'),
    ('longest', 'Longest', '/videos/longest'),
    ('random', 'Random', '/random-video'),
)
FILTER_SETTING = 'evelk_shesfreaky_filter'
VOID_TAGS = frozenset(('area', 'base', 'br', 'col', 'embed', 'hr', 'img',
                       'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'))


class _Node:
    def __init__(self, tag='', attrs=(), parent=None):
        self.tag = tag
        self.attrs = dict(attrs)
        self.parent = parent
        self.children = []

    def get(self, key, default=''):
        return self.attrs.get(key, default) or default

    def has_class(self, name):
        return name in self.get('class').split()

    def walk(self):
        yield self
        for child in self.children:
            if isinstance(child, _Node):
                for node in child.walk():
                    yield node

    def text(self):
        return ''.join(child.text() if isinstance(child, _Node) else child
                       for child in self.children)

    def parents(self):
        node = self.parent
        while node is not None:
            yield node
            node = node.parent


class _HTML(HTMLParser):
    """Small standard-library DOM; no extra Kodi modules are required."""
    def __init__(self, content):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.root = _Node('document')
        self.stack = [self.root]
        if isinstance(content, bytes):
            content = content.decode('utf-8', 'replace')
        self.feed(content or '')
        self.close()

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, attrs, self.stack[-1])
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
                return

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def _clean(value):
    return ' '.join(unescape(value or '').split())


def _url(value, base=BASE + '/'):
    value = unescape(value or '').strip()
    if not value or value.startswith(('data:', 'javascript:', '#')):
        return ''
    result = urljoin(base, value)
    return result if urlsplit(result).scheme in ('http', 'https') else ''


def _is_path(value, pattern):
    parsed = urlsplit(_url(value))
    return (parsed.hostname in ('shesfreaky.com', 'www.shesfreaky.com')
            and re.search(pattern, parsed.path) is not None)


def _first(root, predicate):
    return next((node for node in root.walk() if predicate(node)), None)


def _main(root):
    return (_first(root, lambda n: n.has_class('site-main'))
            or _first(root, lambda n: n.tag == 'main') or root)


def _navigation(node):
    return any(p.tag in ('header', 'footer') or p.has_class('site-header')
               or p.has_class('nav-flyout') or p.get('id') in
               ('sidebar-nav', 'mobile-menu', 'search-modal-container')
               for p in node.parents())


def _image(root):
    for img in root.walk():
        if img.tag != 'img' or img.has_class('video-card-avatar'):
            continue
        for attr in ('data-src', 'data-original', 'data-lazy-src', 'src'):
            result = _url(img.get(attr))
            if result:
                return result
        srcset = img.get('srcset') or img.get('data-srcset')
        if srcset:
            return _url(srcset.split(',')[-1].strip().split()[0])
    return ''


def _plugin(mode, url='', **kwargs):
    params = {'mode': site.get_full_mode(mode), 'url': url}
    params.update(kwargs)
    return utils.addon_sys + '?' + urlencode(params)


def _update(mode, url='', **kwargs):
    xbmc.executebuiltin('Container.Update({})'.format(_plugin(mode, url, **kwargs)))


def _notify(message):
    utils.notify('ShesFreaky', message)


def _fetch(url, fresh=False):
    try:
        # Video/CDN tokens and random redirects must never use the HTML cache.
        getter = getattr(utils, '_getHtml', utils.getHtml) if fresh else utils.getHtml
        content = getter(url, referer=BASE + '/')
        if not content:
            raise ValueError('empty response')
        root = _HTML(content).root
        title = _first(root, lambda n: n.tag == 'title')
        if title and _clean(title.text()).lower() == 'site unavailable':
            raise ValueError('site unavailable')
        return root
    except Exception:
        # Do not log signed media URLs, cookies, or the page body.
        xbmc.log('[ShesFreaky] Unable to load page', xbmc.LOGWARNING)
        _notify('Unable to load this page. Please try again.')
        return None


def _video_items(root):
    items = []
    seen = set()
    for card in root.walk():
        if not card.has_class('video-card') or _navigation(card):
            continue
        links = [n for n in card.walk()
                 if n.tag == 'a' and _is_path(n.get('href'), r'^/video/[^/]+')]
        if not links:
            continue
        video = _url(links[0].get('href'))
        if video in seen:
            continue
        named = [n for n in links if _clean(n.text()) and
                 not re.fullmatch(r'[\d:]+', _clean(n.text()))]
        name = _clean(named[-1].text()) if named else _clean(links[0].get('title'))
        if not name:
            image = _first(card, lambda n: n.tag == 'img')
            name = _clean(image.get('alt')) if image else ''
        duration = _first(card, lambda n: n.has_class('video-card-duration'))
        items.append({'url': video, 'name': name or 'Video',
                      'image': _image(card),
                      'duration': _clean(duration.text()) if duration else ''})
        seen.add(video)
    return items


def _json_videos(root):
    result = []

    def visit(value):
        if isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            kind = value.get('@type', '')
            if kind == 'VideoObject' or isinstance(kind, list) and 'VideoObject' in kind:
                result.append(value)
            for item in value.values():
                if isinstance(item, (list, dict)):
                    visit(item)

    for node in root.walk():
        if node.tag == 'script' and node.get('type').lower() == 'application/ld+json':
            try:
                visit(json.loads(node.text()))
            except (ValueError, TypeError):
                pass
    return result


def _duration_iso(value):
    match = re.fullmatch(r'PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?', value or '')
    if not match:
        return ''
    hours, minutes, seconds = [int(float(x or 0)) for x in match.groups()]
    return '{}:{:02d}:{:02d}'.format(hours, minutes, seconds) if hours else '{}:{:02d}'.format(minutes, seconds)


def _single_video(root, requested_url):
    data = next(iter(_json_videos(root)), {})
    canonical = _first(root, lambda n: n.tag == 'link' and n.get('rel') == 'canonical')
    video = _url(data.get('url') or (canonical.get('href') if canonical else requested_url))
    if not _is_path(video, r'^/video/'):
        return None
    heading = _first(_main(root), lambda n: n.tag == 'h1')
    poster = data.get('thumbnailUrl') or data.get('image') or ''
    if isinstance(poster, list):
        poster = next(iter(poster), '')
    if isinstance(poster, dict):
        poster = poster.get('url') or poster.get('contentUrl') or ''
    if not poster:
        player = _first(_main(root), lambda n: n.tag == 'video')
        poster = player.get('poster') if player else ''
    return {'url': video, 'name': _clean(data.get('name') or (heading.text() if heading else 'Random Video')),
            'image': _url(poster), 'duration': _duration_iso(data.get('duration'))}


def _context(url):
    return [('[COLOR white]Lookup Info[/COLOR]', 'RunPlugin({})'.format(_plugin('LookupInfo', url))),
            ('[COLOR white]Related Porn Videos[/COLOR]', 'RunPlugin({})'.format(_plugin('Related', url)))]


def _add_videos(items):
    for item in items:
        site.add_download_link(item['name'], item['url'], 'Playvid', item['image'] or site.image,
                               item['name'], stream=True, duration=item['duration'],
                               contextm=_context(item['url']))


def _page_number(url):
    parsed = urlsplit(url)
    match = re.search(r'/page(\d+)\.html/?$|/page/(\d+)/?$', parsed.path)
    if match:
        return int(match.group(1) or match.group(2))
    try:
        return int(parse_qs(parsed.query).get('page', ['1'])[0])
    except (ValueError, TypeError):
        return 1


def _next_page(root, current):
    expected = _page_number(current) + 1
    candidates = []
    for a in root.walk():
        if a.tag != 'a' or _navigation(a):
            continue
        target = _url(a.get('href'), current)
        if not target or target == current or not _is_path(target, r'^/'):
            continue
        if 'next' in a.get('rel').lower().split():
            return target
        label = (a.get('aria-label') + ' ' + _clean(a.text())).lower()
        if 'next' in label and _page_number(target) > _page_number(current):
            return target
        if _page_number(target) == expected:
            candidates.append(target)
    return candidates[0] if candidates else ''


def _add_next(root, url, mode):
    target = _next_page(root, url)
    if target:
        site.add_dir('[COLOR white]Next Page ({})[/COLOR]'.format(_page_number(target)),
                     target, mode, site.img_next)


def _render_list(url):
    random = urlsplit(url).path.rstrip('/') == '/random-video'
    root = _fetch(url, fresh=random)
    if root is None:
        return
    if random:
        item = _single_video(root, url)
        _add_videos([item] if item else [])
        site.add_dir('[COLOR white]Another Random Video[/COLOR]', BASE + '/random-video',
                     'RefreshRandom', site.img_next, Folder=False)
        if not item:
            _notify('No random video was returned. Please try again.')
        return
    main = _main(root)
    items = _video_items(main)
    _add_videos(items)
    _add_next(main, url, 'List')
    if not items:
        _notify('No videos found on this page.')


def _filter_key(section=''):
    value = section or utils.addon.getSetting(FILTER_SETTING) or 'newest'
    return value if value in [row[0] for row in FILTERS] else 'newest'


@site.register(default_mode=True)
def Main(url='', section=''):
    selected = _filter_key(section)
    site.add_dir('[COLOR white]Categories[/COLOR]', BASE + '/', 'Categories', site.img_cat)
    site.add_dir('[COLOR white]Tags[/COLOR]', BASE + '/tags', 'Tags', site.img_tags)
    site.add_dir('[COLOR white]Playlists[/COLOR]', BASE + '/playlists', 'Playlists', site.img_cat)
    site.add_dir('[COLOR white]Search[/COLOR]', BASE + '/search/', 'Search', site.img_search)
    label, path = next((label, path) for key, label, path in FILTERS if key == selected)
    site.add_dir('[COLOR white]Filter: {}[/COLOR]'.format(label), BASE + '/', 'Filter',
                 site.img_filters, section=selected, Folder=False)
    _render_list(BASE + path)
    utils.eod(cache=selected != 'random')


@site.register()
def Filter(url='', section=''):
    current = _filter_key(section)
    index = xbmcgui.Dialog().select('ShesFreaky - Front Page Filter',
                                   [row[1] for row in FILTERS],
                                   preselect=[row[0] for row in FILTERS].index(current))
    if 0 <= index < len(FILTERS):
        key = FILTERS[index][0]
        utils.addon.setSetting(FILTER_SETTING, key)
        _update('Main', BASE + '/', section=key)


@site.register()
def RefreshRandom(url=''):
    # Update the same directory without caching the random redirect.
    _update('Main', BASE + '/', section='random', nonce=str(time.time()))


@site.register()
def List(url):
    _render_list(url)
    utils.eod(cache=urlsplit(url).path.rstrip('/') != '/random-video')


def _directory_links(root, pattern):
    found = {}
    for a in root.walk():
        if a.tag != 'a' or not _is_path(a.get('href'), pattern):
            continue
        target = _url(a.get('href'))
        name = _clean(a.text())
        if not name:
            image = _first(a, lambda n: n.tag == 'img')
            name = _clean(image.get('alt')) if image else ''
        if not name:
            continue
        item = found.get(target)
        if item is None:
            found[target] = {'url': target, 'name': name, 'image': _image(a)}
        elif not item['image']:
            item['image'] = _image(a)
    return list(found.values())


@site.register()
def Categories(url=''):
    root = _fetch(BASE + '/')
    if root is not None:
        # The live categories flyout and sidebar link directly to /channels/.
        items = _directory_links(root, r'^/channels/\d+/')
        for item in sorted(items, key=lambda row: row['name'].lower()):
            site.add_dir(item['name'], item['url'], 'List', item['image'] or site.img_cat)
        if not items:
            _notify('No categories found.')
    utils.eod()


@site.register()
def Tags(url=BASE + '/tags'):
    root = _fetch(url)
    match = re.search(r'^/tags/([a-z])/?$', urlsplit(url).path, re.I)
    letter = match.group(1).upper() if match else 'All'
    site.add_dir('[COLOR white]Filter by Letter: {}[/COLOR]'.format(letter), url,
                 'TagLetter', site.img_filters, Folder=False)
    if root is not None:
        main = _main(root)
        items = _directory_links(main, r'^/tag/[^/]+/')
        for item in items:
            site.add_dir(item['name'], item['url'], 'List', site.img_tags)
        _add_next(main, url, 'Tags')
        if not items:
            _notify('No tags found on this page.')
    utils.eod()


@site.register()
def TagLetter(url=''):
    letters = ['All'] + list('ABCDEFGHIJKLMNOPQRSTUVWXYZ')
    index = xbmcgui.Dialog().select('ShesFreaky - Tags', letters)
    if index >= 0:
        target = BASE + '/tags' + ('/' + letters[index].lower() if index else '')
        _update('Tags', target)


def _playlist_items(root):
    items = []
    seen = set()
    for a in root.walk():
        if a.tag != 'a' or _navigation(a) or not _is_path(a.get('href'), r'^/playlist/\d+/?$'):
            continue
        target = _url(a.get('href'))
        name = _clean(a.text())
        if not name or name.lower() in ('view playlist', 'play all') or target in seen:
            continue
        wrapper = next((p for p in a.parents() if p.has_class('group')), None)
        if wrapper is None:
            wrapper = next((p for p in a.parents() if _image(p)), a)
        count = re.search(r'\b([\d,]+)\s+Videos?\b', _clean(wrapper.text()), re.I)
        label = '{} ({} videos)'.format(name, count.group(1)) if count else name
        items.append({'url': target, 'name': label, 'image': _image(wrapper)})
        seen.add(target)
    return items


@site.register()
def Playlists(url=BASE + '/playlists'):
    root = _fetch(url)
    if root is not None:
        main = _main(root)
        items = _playlist_items(main)
        for item in items:
            site.add_dir(item['name'], item['url'], 'List', item['image'] or site.image)
        _add_next(main, url, 'Playlists')
        if not items:
            _notify('No playlists found on this page.')
    utils.eod()


@site.register()
def Search(url=BASE + '/search/', keyword=None):
    if not keyword:
        site.search_dir(BASE + '/search/', 'Search')
        utils.eod()
        return
    # Match the site's own search widget: spaces become hyphens, UTF-8 is escaped.
    keyword = _clean(keyword)
    target = BASE + '/search/' + quote(keyword, safe='').replace('%20', '-') + '/'
    List(target)


def _metadata(root):
    result = []
    seen = set()
    for a in _main(root).walk():
        if a.tag != 'a' or _navigation(a):
            continue
        if any(p.get('id') == 'relatedVideos' or p.has_class('video-card') for p in a.parents()):
            continue
        href = a.get('href')
        kind = ('Category' if _is_path(href, r'^/channels/\d+/') else
                'Tags' if _is_path(href, r'^/tag/[^/]+/') else '')
        name = _clean(a.text())
        target = _url(href)
        if kind and name and target not in seen:
            result.append((kind, name, target))
            seen.add(target)
    return sorted(result, key=lambda item: (item[0] != 'Category', item[1].lower()))


@site.register()
def LookupInfo(url):
    root = _fetch(url)
    if root is None:
        return
    items = _metadata(root)
    if not items:
        _notify('No category or tags found for this video.')
        return
    choice = xbmcgui.Dialog().select('Lookup Info',
                                    ['{} - {}'.format(kind, name) for kind, name, target in items])
    if choice >= 0:
        _update('List', items[choice][2])


@site.register()
def Related(url):
    _update('RelatedList', url)


@site.register()
def RelatedList(url):
    root = _fetch(url)
    if root is not None:
        related = _first(_main(root), lambda n: n.get('id') == 'relatedVideos')
        items = _video_items(related) if related is not None else []
        _add_videos(items)
        if not items:
            _notify('No related videos found for this video.')
    utils.eod()


def _stream_sources(root, page):
    sources = []
    main = _main(root)
    player = _first(main, lambda n: n.tag == 'video' and n.get('id') == 'video-id')
    player = player or _first(main, lambda n: n.tag == 'video')
    if player is not None:
        for source in player.walk():
            if source.tag in ('video', 'source'):
                value = source.get('src') or source.get('data-src')
                # Saved web pages may contain a rewritten local media attachment.
                if value and '_files/' not in value:
                    target = _url(value, page)
                    if target:
                        label = source.get('label') or source.get('res') or source.get('size') or 'Default'
                        sources.append((label, target))
    for data in _json_videos(root):
        target = _url(data.get('contentUrl'), page)
        if target:
            sources.append(('Default', target))
    unique = []
    seen = set()
    for label, target in sources:
        if target not in seen:
            unique.append((label, target))
            seen.add(target)
    return unique


@site.register()
def Playvid(url, name, download=None):
    root = _fetch(url, fresh=True)
    if root is None:
        return
    sources = _stream_sources(root, url)
    if not sources:
        _notify('No playable source was found for this video.')
        return
    if len(sources) == 1:
        stream = sources[0][1]
    else:
        options = {}
        for index, (label, target) in enumerate(sources):
            if label in options:
                label = '{} ({})'.format(label, index + 1)
            options[label] = target
        stream = utils.prefquality(options, sort_by=lambda text: int(next(iter(re.findall(r'\d+', text)), '0')),
                                   reverse=True)
    if stream:
        headers = {'Referer': url, 'User-Agent': getattr(utils, 'USER_AGENT', 'Mozilla/5.0')}
        stream += '|' + urlencode(headers)
        # Direct MP4 uses Kodi's native player and retains normal byte-range seeking.
        ia_check = 'skip' if '.mp4' in urlsplit(stream.split('|', 1)[0]).path.lower() else 'check'
        utils.playvid(stream, name, download, IA_check=ia_check)
