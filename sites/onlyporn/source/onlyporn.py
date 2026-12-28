# -*- coding: utf-8 -*-
"""OnlyPorn custom site for CuMination. Author: EvelK; version: 1.0.0."""

import ast
import base64
import json
import os
import re
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qsl, quote_plus, unquote, urlencode, urljoin, urlsplit, urlunsplit

import xbmc
import xbmcgui
from resources.lib import utils
from resources.lib.customsite import CustomSite


site = CustomSite('EvelK', 'onlyporn')
BASE = 'https://www.onlyporn.tube'
HOME = BASE + '/xxx/'
SORTS = [('Home', HOME),
         ('Latest', BASE + '/videos.php?p=1&s=l'),
         ('Top Rated', BASE + '/videos.php?p=1&s=bm'),
         ('Most Viewed', BASE + '/videos.php?p=1&s=pm')]
_VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link',
         'meta', 'param', 'source', 'track', 'wbr'}


class _Node(object):
    def __init__(self, tag='', attrs=()):
        self.tag, self.attrs, self.children = tag, dict(attrs), []

    def has(self, cls):
        return cls in self.attrs.get('class', '').split()

    def walk(self):
        yield self
        for child in self.children:
            if isinstance(child, _Node):
                for node in child.walk():
                    yield node

    def find(self, tag=None, cls=None, ident=None):
        return next((n for n in self.walk()
                     if (tag is None or n.tag == tag)
                     and (cls is None or n.has(cls))
                     and (ident is None or n.attrs.get('id') == ident)), None)

    def text(self):
        if self.tag in ('script', 'style'):
            return ''
        parts = [c.text() if isinstance(c, _Node) else c for c in self.children]
        return ' '.join(unescape(' '.join(parts)).split()).strip(' ,')


class _Document(HTMLParser):
    def __init__(self, html):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.root = _Node()
        self.stack = [self.root]
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, attrs)
        self.stack[-1].children.append(node)
        if tag not in _VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, text):
        self.stack[-1].children.append(text)


def _url(value, base=BASE + '/'):
    return urljoin(base, unescape(value or '').replace('\\/', '/').strip())


def _onsite(value):
    return urlsplit(value).hostname in ('onlyporn.tube', 'www.onlyporn.tube')


def _plugin(mode, url=None):
    query = 'mode=' + site.get_full_mode(mode)
    if url is not None:
        query += '&url=' + quote_plus(url)
    return utils.addon_sys + '?' + query


def _fetch(url, fresh=False):
    getter = getattr(utils, '_getHtml', utils.getHtml) if fresh else utils.getHtml
    html = getter(url, referer=BASE + '/')
    if not isinstance(html, str) or not html.strip() or '<h1>Site Unavailable</h1>' in html:
        raise ValueError('The site did not return a usable page.')
    return html


def _error(message):
    utils.notify('OnlyPorn', message)


def _thumb(node, video_id=None):
    images = [n for n in node.walk() if n.tag == 'img' and n.has('thumb')]
    if not images:
        images = [n for n in node.walk() if n.tag == 'img']
    for img in images:
        for key in ('data-original', 'data-src', 'data-lazy-src', 'src'):
            raw = img.attrs.get(key, '')
            if not raw or raw.startswith(('data:', 'blob:')):
                continue
            # Browser saves rewrite loaded images to a local *_files directory.
            if '_files/' in raw:
                match = re.search(r'/([0-9]{6,})_([0-9]+)(?:_|\.)', unquote(raw))
                if match:
                    return 'https://tn.onlyporn.tube/media/tn/{}_{}.jpg'.format(*match.groups())
                continue
            image = _url(raw)
            if urlsplit(image).scheme in ('http', 'https') and not image.lower().endswith('.svg'):
                return image
    if video_id:
        return 'https://tn.onlyporn.tube/media/tn/{}_1.jpg'.format(video_id)
    return site.image


def _videos(root):
    result, seen = [], set()
    for node in root.walk():
        if node.tag != 'article' or not node.has('item'):
            continue
        link = next((n for n in node.walk() if n.tag == 'a'
                     and re.search(r'/video/[0-9]+/', n.attrs.get('href', ''))), None)
        if link is None:
            continue
        url = _url(link.attrs['href'])
        match = re.search(r'/video/([0-9]+)/', url)
        vid = match.group(1)
        if not _onsite(url) or vid in seen:
            continue
        title = node.find(cls='title')
        name = title.text() if title is not None else link.attrs.get('title', '')
        if not name:
            image = node.find(tag='img')
            name = image.attrs.get('title', image.attrs.get('alt', '')) if image is not None else ''
        if not name:
            continue
        seen.add(vid)
        duration = node.find(cls='duration')
        quality = node.find(cls='is-hd')
        result.append({'name': name, 'url': url, 'image': _thumb(node, vid),
                       'duration': duration.text() if duration is not None else '',
                       'quality': quality.text() if quality is not None else ''})
    return result


def _directories(root, models=False):
    scope = root.find(cls='list-models') if models else root.find(ident='list_categories')
    if scope is None:
        scope = root
    result, seen = [], set()
    for node in scope.walk():
        if models:
            if node.tag != 'a' or not node.has('item'):
                continue
            anchor = node
        else:
            if node.tag != 'article' or not node.has('item'):
                continue
            anchor = node.find(tag='a')
        if anchor is None:
            continue
        url = _url(anchor.attrs.get('href'))
        params = dict(parse_qsl(urlsplit(url).query))
        if not _onsite(url) or not params.get('ps' if models else 'ct') or url in seen:
            continue
        title = node.find(cls='title')
        name = title.text() if title is not None else anchor.attrs.get('title', '')
        if not name:
            continue
        seen.add(url)
        count = node.find(cls='videos')
        result.append({'name': name, 'url': url, 'image': _thumb(node),
                       'count': count.text() if count is not None else ''})
    return result


def _next(root, current_url):
    holder = root.find(cls='pagination')
    if holder is None:
        return None
    link = next((n.find(tag='a') for n in holder.walk()
                 if n.has('next') and n.find(tag='a') is not None), None)
    if link is None:
        return None
    target = _url(link.attrs.get('href'), current_url)
    if not _onsite(target):
        return None
    old = dict(parse_qsl(urlsplit(current_url).query))
    new = dict(parse_qsl(urlsplit(target).query))
    # Keep the active query and directory filters if a pager omits them.
    for key in ('s', 'q', 'ct', 'ps', 'tag', 'tags', 'tg', 'mg'):
        if key in old and key not in new:
            new[key] = old[key]
    try:
        if int(new.get('p', '1')) <= int(old.get('p', '1')):
            return None
    except ValueError:
        return None
    return urlunsplit(urlsplit(target)._replace(query=urlencode(new)))


def _emit(videos):
    for video in videos:
        cm = [('Lookup Info', 'RunPlugin(' + _plugin('LookupInfo', video['url']) + ')'),
              ('Related Porn Videos', 'RunPlugin(' + _plugin('Related', video['url']) + ')')]
        site.add_download_link(video['name'], video['url'], 'Playvid', video['image'],
                               video['name'], duration=video['duration'],
                               quality=video.get('quality', ''), contextm=cm)


def _listing(url, models=False, categories=False):
    html = _fetch(url)
    root = _Document(html).root
    if models or categories:
        items = _directories(root, models)
        for item in items:
            label = item['name'] + ('  (' + item['count'] + ' videos)' if item['count'] else '')
            site.add_dir(label, item['url'], 'List', item['image'])
    else:
        items = _videos(root)
        _emit(items)
    next_url = _next(root, url)
    if next_url:
        number = dict(parse_qsl(urlsplit(next_url).query)).get('p', '')
        site.add_dir('Next Page (' + number + ')', next_url,
                     'Pornstars' if models else 'Categories' if categories else 'List', site.img_next)
    if not items:
        _error('No results found.')


def _sort_file():
    return os.path.join(utils.profileDir, 'onlyporn_sort.txt')


def _sort_index():
    try:
        with open(_sort_file(), 'r') as stream:
            value = int(stream.read().strip())
        return value if 0 <= value < len(SORTS) else 0
    except (OSError, ValueError):
        return 0


@site.register(default_mode=True)
def Main():
    site.add_dir('Categories', BASE + '/categories.php', 'Categories', site.img_cat)
    site.add_dir('Pornstars', BASE + '/pornstars.php?p=1&s=avp&mg=f', 'Pornstars', site.img_models)
    site.add_dir('Search', BASE + '/videos.php', 'Search', site.img_search)
    index = _sort_index()
    site.add_dir('Filter: ' + SORTS[index][0], '', 'Filter', site.img_filters, Folder=False)
    try:
        _listing(SORTS[index][1])
    except Exception:
        _error('Unable to load videos. Please try again.')
    utils.eod(cache=False)


@site.register()
def Filter(url=''):
    index = xbmcgui.Dialog().select('OnlyPorn - Main Page Filter', [x[0] for x in SORTS],
                                    preselect=_sort_index())
    if index < 0:
        return
    try:
        with open(_sort_file(), 'w') as stream:
            stream.write(str(index))
    except OSError:
        _error('Unable to save the selected filter.')
        return
    xbmc.executebuiltin('Container.Refresh')


@site.register()
def List(url):
    try:
        _listing(url)
    except Exception:
        _error('Unable to load videos. Please try again.')
    utils.eod()


@site.register()
def Categories(url):
    try:
        _listing(url, categories=True)
    except Exception:
        _error('Unable to load categories. Please try again.')
    utils.eod()


@site.register()
def Pornstars(url):
    try:
        _listing(url, models=True)
    except Exception:
        _error('Unable to load pornstars. Please try again.')
    utils.eod()


@site.register()
def Search(url=BASE + '/videos.php', keyword=None):
    if not keyword:
        site.search_dir(url, 'Search')
    else:
        List(BASE + '/videos.php?' + urlencode({'p': 1, 's': 'l', 'q': keyword}))


def _metadata(root):
    scope = root.find(ident='tab_video_info')
    if scope is None:
        scope = root.find(cls='block-details')
    groups = {'Category': [], 'Tag': [], 'Pornstar': []}
    if scope is None:
        return groups
    for anchor in scope.walk():
        if anchor.tag != 'a':
            continue
        url = _url(anchor.attrs.get('href'))
        if not _onsite(url):
            continue
        params = dict(parse_qsl(urlsplit(url).query))
        path = urlsplit(url).path
        if params.get('ct') or re.search(r'/categor(?:y|ies)/', path):
            group = 'Category'
        elif params.get('ps') or re.search(r'/(?:pornstars?|models?)/', path):
            group = 'Pornstar'
        elif any(params.get(x) for x in ('tag', 'tags', 'tg', 'q')) or re.search(r'/tags?/', path):
            group = 'Tag'
        else:
            continue
        entry = (anchor.text(), url)
        if entry[0] and entry not in groups[group]:
            groups[group].append(entry)
    return groups


@site.register()
def LookupInfo(url):
    try:
        groups = _metadata(_Document(_fetch(url)).root)
    except Exception:
        _error('Unable to load video information.')
        return
    entries = [(group, title, link) for group in ('Category', 'Tag', 'Pornstar')
               for title, link in sorted(groups[group], key=lambda x: x[0].lower())]
    if not entries:
        _error('No categories, tags, or pornstars were provided for this video.')
        return
    index = xbmcgui.Dialog().select('OnlyPorn - Lookup Info',
                                    ['[{}] {}'.format(group, title) for group, title, link in entries])
    if index >= 0:
        xbmc.executebuiltin('Container.Update(' + _plugin('List', entries[index][2]) + ')')


@site.register()
def Related(url):
    xbmc.executebuiltin('Container.Update(' + _plugin('RelatedList', url) + ')')


def _player_args(html):
    """Split initPlayer arguments without evaluating the page's JavaScript."""
    match = re.search(r'(?:window\.)?initPlayer\s*\(', html)
    if not match:
        return []
    start, depth, quote, escaped, args = match.end(), 0, '', False, []
    for index in range(start, len(html)):
        char = html[index]
        if quote:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == quote:
                quote = ''
        elif char in ('"', "'", '`'):
            quote = char
        elif char in '([{':
            depth += 1
        elif char == ')' and depth == 0:
            args.append(html[start:index].strip())
            return args
        elif char in ')]}':
            depth -= 1
        elif char == ',' and depth == 0:
            args.append(html[start:index].strip())
            start = index + 1
    return []


def _decode64(value):
    # The site's player uses Cyrillic lookalikes and a nonstandard +/= alphabet.
    alphabet = 'АВСDЕFGHIJKLМNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789.,~'
    standard = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/='
    value = ''.join(standard[alphabet.index(c)] for c in value if c in alphabet)
    value += '=' * (-len(value) % 4)
    return unquote(base64.b64decode(value).decode('utf-8'))


def _sources(html, page_url):
    args = _player_args(html)
    result = []
    if len(args) >= 2:
        raw = args[1]
        if raw.startswith(('"', "'")):
            data = json.loads(_decode64(ast.literal_eval(raw)))
        else:
            data = json.loads(raw)
        if isinstance(data, dict):
            data = list(data.values())
        for source in data:
            value = source.get('video_url', source.get('file', ''))
            if not value:
                continue
            if not value.startswith(('https://', 'http://', '//', '/get_file/')):
                value = _decode64(value)
            url = _url(value, page_url)
            if urlsplit(url).scheme not in ('http', 'https'):
                continue
            fmt = str(source.get('format', ''))
            match = re.search(r'(2160|1440|1080|720|576|540|480|360|240)', fmt)
            if match:
                quality, label = int(match.group(1)), match.group(1) + 'p'
            else:
                level = next((x for x in ('vhq', 'hq', 'lq') if '_' + x in fmt.lower()), '')
                quality = {'vhq': 1080, 'hq': 720, 'lq': 360}.get(level, 0)
                # Preserve the site's LQ/HQ/VHQ labels; these are not pixel heights.
                label = level.upper() if level else 'Original'
            result.append((quality, url, label))
    return sorted(set(result), reverse=True)


def _related(html, page_url):
    root = _Document(html).root
    section = root.find(tag='section', cls='related-videos')
    videos = _videos(section) if section is not None else []
    if videos:
        return videos
    args = _player_args(html)
    if len(args) < 3:
        return []
    try:
        data = json.loads(args[2])
    except ValueError:
        return []
    for item in data:
        if not item.get('video_id') or not item.get('dir'):
            continue
        videos.append({'name': item.get('title', 'Video'),
                       'url': BASE + '/video/{}/{}/'.format(item['video_id'], item['dir']),
                       'image': _url(item.get('scr', '')),
                       'duration': item.get('duration', ''), 'quality': ''})
    return videos


@site.register()
def RelatedList(url):
    try:
        videos = _related(_fetch(url), url)
        _emit(videos)
        if not videos:
            _error('No related videos were provided for this video.')
    except Exception:
        _error('Unable to load related videos.')
    utils.eod()


def _headers(page_url, stream_url):
    agent = getattr(utils, 'USER_AGENT', 'Mozilla/5.0')
    identity = getattr(utils, '_cf_get_identity', None)
    if identity:
        try:
            agent = identity(urlsplit(page_url).hostname).get('user_agent') or agent
        except Exception:
            pass
    headers = {'User-Agent': agent, 'Referer': page_url, 'Origin': BASE}
    host, path = urlsplit(stream_url).hostname, urlsplit(stream_url).path
    cookies = []
    for cookie in getattr(utils, 'cj', []):
        domain = cookie.domain.lstrip('.')
        matches = host == domain or (cookie.domain_specified and host.endswith('.' + domain))
        if matches and path.startswith(cookie.path or '/') and not cookie.is_expired():
            cookies.append(cookie.name + '=' + cookie.value)
    if cookies:
        headers['Cookie'] = '; '.join(cookies)
    return urlencode(headers)


@site.register()
def Playvid(url, name, download=None):
    try:
        sources = _sources(_fetch(url, fresh=True), url)
        if not sources:
            _error('No playable video source was found.')
            return
        choices = {label: link for quality, link, label in reversed(sources)}
        if len(choices) == 1:
            selected = sources[0][1]
        elif all(re.match(r'^[0-9]+p$', label) for label in choices):
            selected = utils.prefquality(choices)
        else:
            ranks = {label: quality for quality, link, label in sources}
            selected = utils.selector('OnlyPorn - Video Quality', choices,
                                      setting_valid='qualityask', sort_by=lambda label: ranks[label], reverse=True)
        if selected:
            utils.playvid(selected + '|' + _headers(url, selected), name, download)
    except Exception as error:
        utils.kodilog('OnlyPorn playback: ' + type(error).__name__)
        _error('Unable to open this video. Please try again.')
