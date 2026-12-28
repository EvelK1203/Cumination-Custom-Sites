# -*- coding: utf-8 -*-
"""HooPorn custom site for Cumination / Kodi 19+ (EvelK, v1.0.0)."""

import html
import re
import sys
from html.parser import HTMLParser
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit

from kodi_six import xbmc
from resources.lib import utils
from resources.lib.customsite import CustomSite


site = CustomSite('EvelK', 'hooporn')
BASE = 'https://hooporn.com/'
VERSION = '1.0.0'


class _Node:
    """Small HTML tree, using only the Python library bundled with Kodi."""

    def __init__(self, tag='', attrs=None, parent=None):
        self.tag = tag
        self.attrs = dict(attrs or ())
        self.parent = parent
        self.children = []

    def get(self, key, default=''):
        return self.attrs.get(key) or default

    def has_class(self, name):
        return name in self.get('class').split()

    def nodes(self, tag=None, cls=None):
        for child in self.children:
            if isinstance(child, _Node):
                if (tag is None or child.tag == tag) and (cls is None or child.has_class(cls)):
                    yield child
                for node in child.nodes(tag, cls):
                    yield node

    def text(self):
        return ''.join(c.text() if isinstance(c, _Node) else c for c in self.children)


class _Tree(HTMLParser):
    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
            'link', 'meta', 'param', 'source', 'track', 'wbr'}

    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.root = _Node()
        self.current = self.root
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, attrs, self.current)
        self.current.children.append(node)
        if tag not in self.VOID:
            self.current = node

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        node = self.current
        while node.parent is not None:
            if node.tag == tag:
                self.current = node.parent
                return
            node = node.parent

    def handle_data(self, data):
        self.current.children.append(data)


def _clean(text):
    return re.sub(r'\s+', ' ', html.unescape(text or '')).strip()


def _absolute(value, base=BASE):
    value = html.unescape(value or '').strip().replace('\\/', '/')
    if not value or value.startswith(('#', 'javascript:', 'data:', 'blob:')):
        return ''
    result = urljoin(base, value)
    if urlsplit(result).scheme not in ('http', 'https'):
        return ''
    return quote(result, safe=":/?&=%+;,@!$'()*~-._")


def _plugin_url(mode, **params):
    params['mode'] = site.get_full_mode(mode)
    return sys.argv[0] + '?' + urlencode(params)


def _load(url, referer=BASE, fresh=False):
    # Playback must not reuse a cached player document containing expired URLs.
    getter = getattr(utils, '_getHtml', utils.getHtml) if fresh else utils.getHtml
    source = getter(url, referer=referer)
    if isinstance(source, bytes):
        source = source.decode('utf-8', 'replace')
    if not source or '<title>site unavailable</title>' in source.lower():
        raise ValueError('The site did not return a usable page')
    return source


def _report(message, error=None):
    utils.notify('HooPorn', message)
    if error is not None:
        # Do not log signed source URLs, cookies, or full player documents.
        utils.kodilog('HooPorn: ' + message + ' (' + type(error).__name__ + ')')


def _image_url(container, base):
    for image in container.nodes('img'):
        for key in ('data-src', 'data-original', 'data-lazy-src', 'src'):
            value = image.get(key)
            if value and not any(x in value.lower() for x in ('blank.gif', 'placeholder', 'data:image')):
                result = _absolute(value, base)
                if result:
                    return result
    return ''


def _thumb(url):
    if not url:
        return site.image or ''
    # The supplied .jpg files have JPEG signatures. Avoid negotiating WebP on
    # image servers that vary the format according to the browser Accept header.
    headers = {'Referer': BASE, 'Accept': 'image/jpeg,image/png;q=0.9',
               'User-Agent': utils.USER_AGENT}
    return url + '|' + urlencode(headers)


def _video_items(root, base, exclude=''):
    seen = {urlsplit(exclude)._replace(fragment='').geturl()} if exclude else set()
    for card in root.nodes(cls='video-card'):
        title_block = next(card.nodes(cls='video-title'), None)
        links = list((title_block or card).nodes('a'))
        link = next((a for a in links if urlsplit(_absolute(a.get('href'), base)).path.startswith('/watch/')), None)
        if link is None:
            continue
        url = _absolute(link.get('href'), base)
        if not url or url in seen:
            continue
        seen.add(url)
        image = next(card.nodes('img'), None)
        title = _clean(link.text()) or _clean(image.get('alt') if image else '')
        duration = next(card.nodes(cls='time'), None)
        yield {'url': url, 'title': title or 'Video', 'image': _image_url(card, base),
               'duration': _clean(duration.text()) if duration else ''}


def _directory_items(root, base, section):
    prefix = {'Studios': '/studio/', 'Pornstars': '/pornstar/', 'Categories': '/category/'}[section]
    seen = set()
    for card in root.nodes(cls='channels-card'):
        link = next((a for a in card.nodes('a')
                     if urlsplit(_absolute(a.get('href'), base)).path.startswith(prefix)), None)
        if link is None:
            continue
        url = _absolute(link.get('href'), base)
        if not url or url in seen:
            continue
        seen.add(url)
        body = next(card.nodes(cls='person-name'), None)
        image = next(card.nodes('img'), None)
        title = _clean(body.text() if body else '') or _clean(image.get('alt') if image else '')
        title = title or _clean(link.text()) or urlsplit(url).path.rsplit('/', 1)[-1].replace('-', ' ')
        yield {'title': title, 'url': url, 'image': _image_url(card, base)}


def _next_url(root, base):
    # Follow the site's real href, preserving category paths and search queries.
    # Never append guessed pagination parameters to a first-page URL.
    containers = list(root.nodes(cls='pagination'))
    candidates = list(root.nodes('a')) if not containers else [a for c in containers for a in c.nodes('a')]
    for a in candidates:
        label = _clean(a.text()).lower()
        aria = a.get('aria-label').lower()
        is_next = ('next' in a.get('rel').lower().split() or a.has_class('next') or
                   'next' in aria or label in ('>', '＞', '»', '›', 'next', 'next page'))
        disabled = a.has_class('disabled') or (a.parent and a.parent.has_class('disabled'))
        target = _absolute(a.get('href'), base)
        if is_next and not disabled and target and target.rstrip('/') != base.rstrip('/'):
            return target
    for container in containers:
        anchors = list(container.nodes('a'))
        current = next((int(_clean(a.text())) for a in anchors
                        if a.has_class('active') and _clean(a.text()).isdigit()), None)
        if current is None:
            active = next((n for n in container.nodes(cls='active') if _clean(n.text()).isdigit()), None)
            current = int(_clean(active.text())) if active else None
        if current is not None:
            for a in anchors:
                if _clean(a.text()) == str(current + 1):
                    target = _absolute(a.get('href'), base)
                    if target and target.rstrip('/') != base.rstrip('/'):
                        return target
    return ''


def _add_videos(root, url, exclude=''):
    count = 0
    for item in _video_items(root, url, exclude):
        contexts = [
            ('Lookup Info', 'RunPlugin(' + _plugin_url('LookupInfo', url=item['url']) + ')'),
            ('Related Porn Videos', 'Container.Update(' + _plugin_url('Related', url=item['url']) + ')')]
        site.add_download_link(item['title'], item['url'], 'Playvid', _thumb(item['image']),
                               item['title'], stream=True, contextm=contexts, duration=item['duration'])
        count += 1
    return count


def _list(url, related=False):
    try:
        root = _Tree(_load(url)).root
        count = _add_videos(root, url, url if related else '')
        next_url = '' if related else _next_url(root, url)
        if next_url:
            site.add_dir('Next Page', next_url, 'List', site.img_next)
        if not count:
            _report('No related videos found.' if related else 'No videos found on this page.')
    except Exception as error:
        _report('Unable to load the video listing.', error)
    utils.eod()


@site.register(default_mode=True)
def Main():
    site.add_dir('Studios', BASE + 'studios', 'Directory', site.img_cat, section='Studios')
    site.add_dir('Pornstars', BASE + 'pornstars', 'Directory', site.img_models, section='Pornstars')
    site.add_dir('Categories', BASE + 'category', 'Directory', site.img_cat, section='Categories')
    site.add_dir('Search', BASE + 'search', 'Search', site.img_search)
    _list(BASE)


@site.register()
def List(url):
    _list(url)


@site.register()
def Directory(url, section='Categories'):
    try:
        root = _Tree(_load(url)).root
        count = 0
        for item in _directory_items(root, url, section):
            site.add_dir(item['title'], item['url'], 'List', _thumb(item['image']))
            count += 1
        next_url = _next_url(root, url)
        if next_url:
            site.add_dir('Next Page', next_url, 'Directory', site.img_next, section=section)
        if not count:
            _report('No ' + section.lower() + ' found on this page.')
    except Exception as error:
        _report('Unable to load ' + section.lower() + '.', error)
    utils.eod()


@site.register()
def Search(url=BASE + 'search', keyword=None):
    if not keyword or not str(keyword).strip():
        site.search_dir(url, 'Search')
        utils.eod()
        return
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query) if k not in ('q', 'page', 'p')]
    query.append(('q', str(keyword).strip()))
    _list(urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), '')))


def _lookup_items(root, base):
    found = []
    seen = set()
    groups = [('Pornstar', 'single-video-info-content', '/pornstar/'),
              ('Channel', 'single-video-info-content', '/studio/'),
              ('Category', 'single-video-title', '/category/')]
    for label, cls, prefix in groups:
        for scope in root.nodes(cls=cls):
            for a in scope.nodes('a'):
                target = _absolute(a.get('href'), base)
                if not urlsplit(target).path.startswith(prefix) or target in seen:
                    continue
                title = _clean(a.text()).lstrip('#').strip()
                if title:
                    found.append((label + ' - ' + title, target))
                    seen.add(target)
    return found


@site.register()
def LookupInfo(url):
    try:
        items = _lookup_items(_Tree(_load(url)).root, url)
        if not items:
            _report('No Pornstar, Channel or Category information found.')
            return
        selected = utils.selector('HooPorn - Lookup Info', dict(items), show_on_one=True)
        if selected:
            xbmc.executebuiltin('Container.Update(' + _plugin_url('List', url=selected) + ')')
    except Exception as error:
        _report('Unable to load video information.', error)


@site.register()
def Related(url):
    _list(url, related=True)


def _unescape_js(value):
    value = value.replace('\\/', '/')
    value = re.sub(r'\\u([0-9a-fA-F]{4})', lambda m: chr(int(m.group(1), 16)), value)
    return re.sub(r'\\x([0-9a-fA-F]{2})', lambda m: chr(int(m.group(1), 16)), value)


def _media_sources(source, base):
    """Fluid Player's <video>/<source>, plus common inline source declarations."""
    root = _Tree(source).root
    results = []
    seen = set()

    def add(value, label='', mime=''):
        target = _absolute(_unescape_js(value), base)
        media = re.search(r'\.(mp4|m3u8|mpd|webm)(?:$|[?&])', urlsplit(target).path + '?' + urlsplit(target).query, re.I)
        if not target or target in seen or not (media or mime.startswith(('video/', 'application/'))):
            return
        seen.add(target)
        kind = media.group(1).upper() if media else ('HLS' if 'mpegurl' in mime.lower() else 'Video')
        results.append((_clean(label) or kind, target))

    for node in root.nodes():
        if node.tag in ('video', 'source'):
            label = node.get('title') or node.get('label') or node.get('res') or node.get('data-quality')
            add(node.get('src') or node.get('data-src'), label, node.get('type'))
    for script in root.nodes('script'):
        code = _unescape_js(script.text())
        for match in re.finditer(r'''["']((?:https?:)?//[^\s"'<>]+?\.(?:mp4|m3u8|mpd|webm)(?:\?[^\s"'<>]*)?)["']''', code, re.I):
            add(match.group(1))
        for match in re.finditer(r'''(?:["']?(?:file|src|video_url|hls|dash)["']?)\s*[:=]\s*["']([^"']+)["']''', code, re.I):
            add(match.group(1))
    return results


def _player_frames(source, base):
    root = _Tree(source).root
    scopes = list(root.nodes(cls='single-video'))
    frames = [n for scope in scopes for n in scope.nodes('iframe')] if scopes else list(root.nodes('iframe'))
    result = []
    for frame in frames:
        target = _absolute(frame.get('src') or frame.get('data-src'), base)
        if target:
            result.append((target, '' if frame.get('referrerpolicy').lower() == 'no-referrer' else base))
    return result


def _quality_key(label):
    numbers = re.findall(r'\d{3,4}', str(label))
    return int(numbers[0]) if numbers else (2160 if '4k' in str(label).lower() else 0)


def _choose_source(sources):
    if len(sources) == 1:
        return sources[0][1]
    choices = {}
    for label, target in sources:
        key = label if label not in choices else label + ' (' + str(len(choices) + 1) + ')'
        choices[key] = target
    try:
        preference = int(utils.addon.getSetting('qualityask') or '0')
    except (ValueError, TypeError):
        preference = 0
    if preference == 4:
        return utils.selector('HooPorn - Select quality', choices, sort_by=_quality_key, reverse=True)
    # Cumination's prefquality expects numeric labels. Fluid Player can supply
    # only MIME names, so handle those without converting MP4/HLS into numbers.
    ranked = sorted(((_quality_key(label), target) for label, target in sources
                     if _quality_key(label)), reverse=True)
    if ranked:
        cap = (2160, 1080, 720, 576)[max(0, min(preference, 3))]
        return next((target for quality, target in ranked if quality <= cap), ranked[-1][1])
    return next((target for label, target in sources if '.m3u8' in urlsplit(target).path.lower()), sources[0][1])


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    try:
        queue = [(url, BASE)]
        seen = set()
        external = []
        while queue and len(seen) < 4:
            if player.progress.iscanceled():
                return
            page, referer = queue.pop(0)
            if page in seen:
                continue
            seen.add(page)
            player.progress.update(25 + len(seen) * 10, 'Loading HooPorn player')
            source = _load(page, referer=referer, fresh=True)
            if 'eval(function(p,a,c,k,e' in source:
                source += '\n' + utils.get_packed_data(source)
            sources = _media_sources(source, page)
            if sources:
                direct = _choose_source(sources)
                if direct:
                    origin = urlsplit(page).scheme + '://' + urlsplit(page).netloc
                    headers = {'User-Agent': utils.USER_AGENT, 'Referer': page, 'Origin': origin}
                    player.play_from_direct_link(direct + '|' + urlencode(headers))
                return
            for target, frame_referer in _player_frames(source, page):
                host = (urlsplit(target).hostname or '').lower()
                if host == 'hooporn.com' or host.endswith('.hooporn.com'):
                    if target not in seen:
                        queue.append((target, frame_referer))
                else:
                    external.append(target)
        # Retain Cumination's resolver support if the site supplies another host.
        supported = [target for target in external if player.resolveurl.HostedMediaFile(url=target)]
        if supported:
            player.play_from_link_list(supported)
        else:
            _report('No playable source found. Please provide a Kodi log and a saved player-frame page.')
    except Exception as error:
        _report('Unable to open the video player.', error)
    finally:
        player.progress.close()
