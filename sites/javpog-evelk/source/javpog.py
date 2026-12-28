# -*- coding: utf-8 -*-
"""CuMination custom site for JAVPog. Kodi 19 and later / Python 3."""

import base64
import json
import re
from collections import OrderedDict
from html import unescape
from six.moves import html_parser, urllib_parse
from kodi_six import xbmc

from resources.lib import basics, favorites, utils
from resources.lib.adultsite import AdultSite

AUTHOR = 'EvelK'
NAME = 'javpog_evelk'
VERSION = '1.0.3'

TITLE, IMAGE, ABOUT, BASE_URL = favorites.get_custom_data(AUTHOR, NAME)
TITLE = TITLE or 'JAVPog'
BASE_URL = (BASE_URL or 'https://javpog.com/').rstrip('/') + '/'
SITE_ID = 'custom_{}_by_{}'.format(NAME, AUTHOR)
site = AdultSite(SITE_ID, '[COLOR white]{}[/COLOR]'.format(TITLE), BASE_URL, None, ABOUT)
site.custom = True
site.image = basics.cum_image(IMAGE, True) if IMAGE else ''

USER_AGENT = getattr(utils, 'USER_AGENT', '') or (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
    'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36')
VOID_TAGS = frozenset(('area', 'base', 'br', 'col', 'embed', 'hr', 'img',
                       'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'))


def _clean(value):
    return re.sub(r'\s+', ' ', unescape(value or '')).strip()


def _abs(value, base=None):
    value = unescape(value or '').strip().replace('\\/', '/')
    if not value or value.lower().startswith(('javascript:', 'data:', 'blob:', '#')):
        return ''
    result = urllib_parse.urljoin(base or site.url, value)
    return result if urllib_parse.urlparse(result).scheme in ('http', 'https') else ''


def _same_site(url):
    host = (urllib_parse.urlparse(url).hostname or '').lower()
    site_host = (urllib_parse.urlparse(site.url).hostname or '').lower()
    return re.sub(r'^www\.', '', host) == re.sub(r'^www\.', '', site_host)


class _Node(object):
    """Small HTML tree: avoids a BeautifulSoup dependency on Fire TV."""
    def __init__(self, tag, attrs=None, parent=None):
        self.tag = tag
        self.attrs = dict(attrs or [])
        self.parent = parent
        self.children = []

    def has_class(self, value):
        return value in (self.attrs.get('class') or '').split()

    def walk(self, tag=None, cls=None):
        for child in self.children:
            if isinstance(child, _Node):
                if (tag is None or child.tag == tag) and (cls is None or child.has_class(cls)):
                    yield child
                for descendant in child.walk(tag, cls):
                    yield descendant

    def first(self, tag=None, cls=None):
        return next(self.walk(tag, cls), None)

    def text(self):
        if self.tag in ('script', 'style', 'head'):
            return ''
        return _clean(' '.join(child.text() if isinstance(child, _Node) else child
                               for child in self.children))


class _Tree(html_parser.HTMLParser):
    def __init__(self, html):
        html_parser.HTMLParser.__init__(self, convert_charrefs=True)
        self.root = _Node('document')
        self.stack = [self.root]
        self.feed(html or '')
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
                self.stack = self.stack[:index]
                return

    def handle_data(self, data):
        if self.stack[-1].tag not in ('script', 'style'):
            self.stack[-1].children.append(data)


def _main(root):
    # Indexes and archives have a main element; widgets and footer stay outside.
    return root.first('main')


def _image(node, base):
    if node is None:
        return ''
    for image in node.walk('img'):
        for key in ('data-lazy-src', 'data-src', 'data-original', 'data-lazy-srcset',
                    'data-srcset', 'srcset', 'src'):
            value = image.attrs.get(key, '')
            if key.endswith('srcset') and value:
                value = value.split(',')[0].strip().split()[0]
            result = _abs(value, base)
            if result:
                return result
    return ''


def _image_headers(url):
    if not url or '|' in url:
        return url
    return url + '|' + urllib_parse.urlencode({'Referer': site.url, 'User-Agent': USER_AGENT})


def _get_page(url, referer=None):
    html = utils.getHtml(url, referer or site.url)
    if isinstance(html, bytes):
        html = html.decode('utf-8', 'replace')
    html = html or ''
    if re.search(r'<title>\s*Site Unavailable\s*</title>', html, re.I):
        return ''
    return html


def _extract_videos(html, base):
    main = _main(_Tree(html).root)
    if main is None:
        return []
    results = []
    seen = set()
    for card in main.walk(cls='inside-article'):
        title_node = card.first('h2') or card.first('h3')
        link = title_node.first('a') if title_node is not None else None
        if link is None:
            continue
        url = _abs(link.attrs.get('href'), base)
        title = link.text() or _clean(link.attrs.get('title', ''))
        if not url or not _same_site(url) or not title or url in seen:
            continue
        seen.add(url)
        results.append((url, title, _image(card, base)))
    return results


def _page_number(url):
    parsed = urllib_parse.urlparse(url)
    match = re.search(r'/page/(\d+)/?', parsed.path)
    if match:
        return int(match.group(1))
    query = dict(urllib_parse.parse_qsl(parsed.query))
    for key in ('paged', 'page'):
        if query.get(key, '').isdigit():
            return int(query[key])
    return 1


def _page_scope(url):
    parsed = urllib_parse.urlparse(url)
    path = re.sub(r'/page/\d+/?$', '/', parsed.path).rstrip('/')
    query = sorted((key, value) for key, value in urllib_parse.parse_qsl(parsed.query)
                   if key not in ('page', 'paged'))
    return path, query


def _next_page(html, current):
    root = _Tree(html).root
    page = _page_number(current)
    scope = _page_scope(current)
    candidates = []
    for tag in ('link', 'a'):
        for node in root.walk(tag):
            target = _abs(node.attrs.get('href'), current)
            if not target or not _same_site(target) or _page_scope(target) != scope:
                continue
            number = _page_number(target)
            if number <= page:
                continue
            explicit = ('next' in (node.attrs.get('rel') or '').split()
                        or node.has_class('next') or node.text().lower().startswith('next')
                        or node.text().lower() == 'older posts')
            candidates.append((0 if explicit else 1, number, target))
    return sorted(candidates)[0][2] if candidates else ''


def _taxonomy_items(html, base, kind):
    main = _main(_Tree(html).root)
    if main is None:
        return []
    items = []
    seen = set()
    prefix = '/{}/'.format(kind)
    for link in main.walk('a'):
        target = _abs(link.attrs.get('href'), base)
        if not target or not _same_site(target):
            continue
        if not urllib_parse.urlparse(target).path.startswith(prefix) or target in seen:
            continue
        if kind == 'actress':
            name_node = link.first(cls='actrees-name') or link.first(cls='actress-name')
            name = name_node.text() if name_node is not None else ''
            if not name:
                image = link.first('img')
                name = _clean(image.attrs.get('alt')) if image is not None else link.text()
            count = re.search(r'([\d,]+)\s+videos\b', link.text(), re.I)
            if count:
                name += ' ({})'.format(count.group(1))
            image = _image(link, base)
        else:
            name = link.text()
            if kind == 'studio':
                parent = link.parent
                while parent is not None and parent.tag not in ('li', 'main'):
                    parent = parent.parent
                count = re.search(r'\(([\d,]+)\)', parent.text() if parent is not None else '')
                if count and not re.search(r'\([\d,]+\)$', name):
                    name += ' ({})'.format(count.group(1))
            image = ''
        if name:
            seen.add(target)
            items.append((name, target, image))
    return items


def _plugin_url(mode, url):
    return utils.addon_sys + '?' + urllib_parse.urlencode({'mode': SITE_ID + '.' + mode, 'url': url})


def _lookup_context(url):
    return [('[COLOR white]Lookup Info[/COLOR]',
             'RunPlugin({})'.format(_plugin_url('LookupInfo', url)))]


def _list_videos(url):
    html = _get_page(url)
    if not html:
        utils.notify(TITLE, 'Unable to load this page. Check the Kodi log.')
        utils.eod()
        return
    for target, name, image in _extract_videos(html, url):
        site.add_download_link(name, target, 'Playvid', _image_headers(image), name,
                               contextm=_lookup_context(target))
    next_url = _next_page(html, url)
    if next_url:
        site.add_dir('Next Page', next_url, 'List', site.img_next)
    utils.eod()


@site.register(default_mode=True)
def Main():
    site.add_dir('[COLOR white]JAV[/COLOR]', site.url + 'category/jav/', 'List', site.img_movies)
    site.add_dir('[COLOR white]FC2[/COLOR]', site.url + 'category/fc2/', 'List', site.img_movies)
    site.add_dir('[COLOR white]Uncensored[/COLOR]', site.url + 'category/uncensored/', 'List', site.img_movies)
    site.add_dir('[COLOR white]Actress[/COLOR]', site.url + 'jav-actress-list/', 'Actress', site.img_models)
    site.add_dir('[COLOR white]Tags[/COLOR]', site.url + 'tags/', 'Tags', site.img_tags)
    site.add_dir('[COLOR white]Labels[/COLOR]', site.url + 'jav-studio-list/', 'Labels', site.img_cat)
    site.add_dir('[COLOR white]Search[/COLOR]', site.url + '?s=', 'Search', site.img_search)
    _list_videos(site.url)


@site.register()
def List(url):
    _list_videos(url)


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(url, 'Search')
        return
    _list_videos(site.url + '?' + urllib_parse.urlencode({'s': keyword}))


def _index(url, kind, mode, icon):
    html = _get_page(url)
    if not html:
        utils.notify(TITLE, 'Unable to load this page. Check the Kodi log.')
    for name, target, image in _taxonomy_items(html, url, kind):
        site.add_dir(name, target, 'List', _image_headers(image) if image else icon)
    next_url = _next_page(html, url)
    if next_url:
        site.add_dir('Next Page', next_url, mode, site.img_next)
    utils.eod()


@site.register()
def Actress(url):
    _index(url, 'actress', 'Actress', site.img_models)


@site.register()
def Tags(url):
    _index(url, 'tag', 'Tags', site.img_tags)


@site.register()
def Labels(url):
    _index(url, 'studio', 'Labels', site.img_cat)


def _unique_entry(entries, title, target):
    if ('List', target) in entries.values():
        return
    key = title
    index = 2
    while key in entries:
        key = '{} ({})'.format(title, index)
        index += 1
    entries[key] = ('List', target)


def _lookup_entries(html, base):
    root = _Tree(html).root
    entries = OrderedDict()
    info = root.first(cls='infoleft')
    if info is not None:
        for kind, label in (('category', 'Category'), ('tag', 'Tag')):
            for link in info.walk('a'):
                target = _abs(link.attrs.get('href'), base)
                if target and _same_site(target) and urllib_parse.urlparse(target).path.startswith('/' + kind + '/'):
                    name = link.text()
                    if name:
                        _unique_entry(entries, '{} - {}'.format(label, name), target)
    content = root.first(cls='contentbox')
    if content is not None:
        for box in content.walk(cls='actress-box'):
            for link in box.walk('a'):
                target = _abs(link.attrs.get('href'), base)
                if not target or not _same_site(target) or not urllib_parse.urlparse(target).path.startswith('/actress/'):
                    continue
                node = link.first(cls='actrees-name') or link.first(cls='actress-name')
                name = node.text() if node is not None else re.sub(r'\s*\([\d,]+\)\s*$', '', link.text())
                if name:
                    _unique_entry(entries, 'Actress - ' + name, target)
    return entries


@site.register()
def LookupInfo(url):
    entries = _lookup_entries(_get_page(url), url)
    if not entries:
        utils.notify(TITLE, 'No video information found.')
        return
    chosen = utils.selector('Lookup Info', entries, show_on_one=True)
    if chosen:
        mode, target = chosen
        xbmc.executebuiltin('Container.Update({})'.format(_plugin_url(mode, target)))


def _decode64(value):
    try:
        value = re.sub(r'\s+', '', unescape(value or ''))
        return base64.urlsafe_b64decode((value + '=' * (-len(value) % 4)).encode('ascii')).decode('utf-8')
    except (ValueError, UnicodeError):
        return ''


def _localized_configs(html):
    configs = {}
    decoder = json.JSONDecoder()
    for match in re.finditer(r'\b(?:var|let|const)\s+([A-Za-z_$][\w$]*)\s*=\s*(?=\{)', html or ''):
        try:
            value, unused = decoder.raw_decode(html[match.end():])
        except ValueError:
            continue
        if isinstance(value, dict) and value.get('iframe_url'):
            configs[match.group(1)] = value
    return configs


def _watch_sources(html, base):
    configs = _localized_configs(html)
    root = _Tree(html).root
    sources = OrderedDict()
    seen = set()
    for link in root.walk('a'):
        config = configs.get(link.attrs.get('data-localize', ''))
        if not config:
            continue
        name = link.text()
        # The blank poster button repeats Stream PO. Keep the labelled buttons.
        if not name:
            continue
        raw_url = config['iframe_url']
        target = _abs(raw_url if raw_url.startswith(('https:', 'http:', '//')) else _decode64(raw_url), base)
        if not target or target in seen:
            continue
        seen.add(target)
        key = name
        index = 2
        while key in sources:
            key = '{} ({})'.format(name, index)
            index += 1
        sources[key] = target
    if not sources:
        for config in configs.values():
            raw_url = config['iframe_url']
            target = _abs(raw_url if raw_url.startswith(('http:', 'https:', '//')) else _decode64(raw_url), base)
            if target and target not in seen:
                seen.add(target)
                sources['Stream {}'.format(len(sources) + 1)] = target
    return sources


def _is_rapidgator(url):
    host = (urllib_parse.urlparse(url).hostname or '').lower()
    return re.sub(r'^www\.', '', host) in ('rapidgator.net', 'rg.to')


def _disabled_po(label, url):
    if re.match(r'^Stream\s+PO\b', label, re.I):
        return True
    parsed = urllib_parse.urlsplit(url)
    if re.sub(r'^www\.', '', (parsed.hostname or '').lower()) == 'maxstream.org':
        return True
    if _same_site(url) and parsed.path.rstrip('/') == '/searcho':
        query = urllib_parse.parse_qs(parsed.query)
        return 'dd' in query or 'dr' in query
    return False


def _rapidgator_url(url):
    """Decode JAVPog's download redirect without contacting another hoster."""
    if _is_rapidgator(url):
        return url
    if not _same_site(url):
        return ''
    query = urllib_parse.parse_qs(urllib_parse.urlsplit(url).query)
    token = query.get('r', [''])[0]
    decoded = _decode64(_decode64(token[::-1]))[::-1]
    target = _abs(decoded, url)
    return target if target and _is_rapidgator(target) else ''


def _rapidgator_sources(html, base):
    root = _Tree(html).root
    content = root.first(cls='videobox') or root.first(cls='contentbox') or _main(root) or root
    sources = OrderedDict()
    seen = set()
    for link in content.walk('a'):
        candidates = [link.attrs.get('href', '')]
        opened = re.search(r'\bwindow\.open\s*\(\s*([\"\'])(.*?)\1',
                           link.attrs.get('onclick', ''), re.S)
        if opened:
            candidates.insert(0, opened.group(2))
        for value in candidates:
            target = _abs(value, base)
            if not target:
                continue
            rapidgator = _rapidgator_url(target)
            # If the redirect encoding changes, follow only the explicitly
            # labelled Rapidgator download button when the user selects it.
            if not rapidgator and _same_site(target) and re.search(r'\brapidgator\b', link.text(), re.I):
                if 'r' in urllib_parse.parse_qs(urllib_parse.urlsplit(target).query):
                    rapidgator = target
            if rapidgator and rapidgator not in seen:
                seen.add(rapidgator)
                number = len(sources) + 1
                label = 'Rapidgator (debrid)' if number == 1 else 'Rapidgator {} (debrid)'.format(number)
                sources[label] = rapidgator
                break
    return sources


def _without_poster(url):
    # CuMination filters URLs ending in .jpg before resolving them. JAVPog's
    # bg query is just the player poster; preserve all actual stream parameters.
    parsed = urllib_parse.urlsplit(url)
    query = urllib_parse.parse_qsl(parsed.query, keep_blank_values=True)
    cleaned = [(key, value) for key, value in query if key != 'bg']
    if cleaned == query:
        return url
    return urllib_parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path,
                                   urllib_parse.urlencode(cleaned), parsed.fragment))


def _media_headers(url, referer):
    if '|' in url:
        return url
    return url + '|' + urllib_parse.urlencode({'Referer': referer, 'User-Agent': USER_AGENT})


def _javclan_stream(html, base):
    """Read the current packed player's stream configuration, excluding ads."""
    try:
        unpacked = utils.get_packed_data(html)
    except Exception as exc:
        utils.kodilog('JAVPog {}: player unpack failed: {}'.format(VERSION, exc))
        unpacked = ''
    script = (html or '') + '\n' + (unpacked or '')
    decoder = json.JSONDecoder()
    for match in re.finditer(r'\b(?:var|let|const)\s+[A-Za-z_$][\w$]*\s*=\s*(?=\{)', script):
        try:
            config, unused = decoder.raw_decode(script[match.end():])
        except ValueError:
            continue
        if not isinstance(config, dict):
            continue
        # This is the same preference order as the hoster's own JW Player.
        for key in ('hls4', 'hls3', 'hls2'):
            value = config.get(key)
            if isinstance(value, str):
                target = _abs(value, base)
                if target:
                    return target
    return ''


def _player_targets(html, base):
    """Extract player URLs from a selected JAVPog wrapper, without ads/downloads."""
    root = _Tree(html).root
    targets = []
    seen = set()

    def add(value):
        target = _abs(value, base)
        if target and target != base and target not in seen:
            seen.add(target)
            targets.append(target)

    for tag in ('source', 'video', 'iframe'):
        for node in root.walk(tag):
            for attr in ('data-src', 'src'):
                value = node.attrs.get(attr)
                if value:
                    add(value)
                    break
    for node in root.walk('meta'):
        if (node.attrs.get('http-equiv') or '').lower() == 'refresh':
            match = re.search(r'\burl\s*=\s*[\"\']?(.*?)[\"\']?$', node.attrs.get('content', ''), re.I)
            if match:
                add(match.group(1))
    for match in re.finditer(r'(?:window\.|top\.|document\.)?location(?:\.href)?\s*=\s*[\"\']([^\"\']+)', html or '', re.I):
        add(match.group(1))
    for match in re.finditer(r'location\.(?:replace|assign)\(\s*[\"\']([^\"\']+)', html or '', re.I):
        add(match.group(1))
    for value in _watch_sources(html, base).values():
        add(value)
    for match in re.finditer(r'(?:atob|Base64\.decode)\(\s*[\"\']([A-Za-z0-9+/_=\-]+)[\"\']\s*\)', html or ''):
        decoded = _decode64(match.group(1))
        if decoded.startswith(('http:', 'https:', '//')):
            add(decoded)
        elif '<iframe' in decoded.lower() or '<source' in decoded.lower():
            for node in _Tree(decoded).root.walk():
                if node.tag in ('iframe', 'source'):
                    add(node.attrs.get('src'))
    return targets


def _direct_media(url):
    return bool(re.search(r'\.(?:mp4|m3u8|mpd|webm)(?:$|\?)', url, re.I))


def _supported(vp, url):
    try:
        return bool(vp.resolveurl.HostedMediaFile(url=url).valid_url())
    except Exception:
        return False


def _wrapper_redirect(url):
    """Turn a searcho display URL into its HTTP hoster-lookup URL.

    Like CuMination's JAV Guru handler, replace the final 'd' in the player
    parameter with 'r' and reverse its encoded value. Do not reverse bg or
    decode the hex into a guessed hoster URL: searcho supplies that domain.
    """
    parsed = urllib_parse.urlsplit(url)
    if not _same_site(url) or parsed.path.rstrip('/') != '/searcho':
        return url
    query = urllib_parse.parse_qsl(parsed.query, keep_blank_values=True)
    changed = False
    for index, (key, value) in enumerate(query):
        if key in ('dd', 'cd') and value:
            query[index] = (key[:-1] + 'r', value[::-1])
            changed = True
    if not changed:
        return url
    return urllib_parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path,
                                   urllib_parse.urlencode(query), parsed.fragment))


def _play_selected(vp, selected, referer):
    current = selected
    visited = set()
    for hop in range(4):
        if vp.progress.iscanceled():
            return
        if current in visited:
            break
        visited.add(current)
        if _direct_media(current) and not _is_rapidgator(current):
            utils.kodilog('JAVPog {}: playing direct media from {}'.format(
                VERSION, urllib_parse.urlparse(current).netloc))
            vp.play_from_direct_link(current)
            return
        if _is_rapidgator(current):
            # Pass an HMF object: VideoPlayer's string overload recreates it
            # using CuMination's global universal_resolvers toggle. The user
            # explicitly chose this download for an enabled debrid account.
            source = vp.resolveurl.HostedMediaFile(url=current, title='Rapidgator',
                                                   include_universal=True, include_popups=False)
            if not source.valid_url():
                utils.notify(TITLE, 'No enabled Rapidgator/debrid resolver. Check your ResolveURL account settings.')
                return
            utils.kodilog('JAVPog {}: resolving Rapidgator with debrid enabled'.format(VERSION))
            vp.play_from_link_to_resolve(source)
            return
        host = (urllib_parse.urlparse(current).hostname or '').lower()
        if host in ('javclan.com', 'www.javclan.com', 'maxstream.org', 'www.maxstream.org'):
            player_page = _get_page(current, referer)
            if 'maxstream' in host and re.search(r'\bEmbeds\s+disabled', player_page, re.I):
                utils.kodilog('JAVPog {}: Stream PO hoster reports embeds disabled'.format(VERSION))
                utils.notify(TITLE, 'Stream PO has disabled embedding. Try Rapidgator or another hoster.')
                return
            if 'javclan' in host:
                stream = _javclan_stream(player_page, current)
                if stream:
                    utils.kodilog('JAVPog {}: playing Stream SB from current player configuration'.format(VERSION))
                    vp.play_from_direct_link(_media_headers(stream, current))
                    return
        if _supported(vp, current):
            utils.kodilog('JAVPog {}: handing selected hoster to ResolveURL: {}'.format(
                VERSION, urllib_parse.urlparse(current).netloc))
            vp.play_from_link_to_resolve(_without_poster(current))
            return
        vp.progress.update(35 + hop * 10, '[CR]Loading selected hoster[CR]')
        # The display form (dd/cd) loads a JS player. The reversed redirect
        # form (dr/cr) reveals the current hoster without running that player.
        lookup = _wrapper_redirect(current)
        lookup_referer = current if lookup != current else referer
        if lookup != current:
            utils.kodilog('JAVPog {}: hoster lookup: {}'.format(VERSION, lookup))
        redirected = utils.getVideoLink(lookup, lookup_referer)
        target = _abs(redirected, lookup)
        if target and target != lookup:
            utils.kodilog('JAVPog {}: redirect to {}'.format(VERSION, target))
            referer, current = lookup, target
            continue
        # Retain iframe/HTML extraction if the endpoint no longer redirects.
        page = _get_page(current, referer)
        if not page:
            utils.kodilog('JAVPog {}: selected wrapper returned no usable page'.format(VERSION))
            utils.notify(TITLE, 'The selected hoster page could not be loaded.')
            return
        targets = _player_targets(page, current)
        utils.kodilog('JAVPog {}: selected wrapper: {} bytes, {} player targets'.format(
            VERSION, len(page), len(targets)))
        # Prefer a recognized stream over a third-party advertising iframe.
        targets.sort(key=lambda value: 0 if (_direct_media(value) or _supported(vp, value)) else 1)
        if targets:
            referer, current = current, targets[0]
            continue
        vp.play_from_html(page, current)
        return
    utils.notify(TITLE, 'The selected hoster could not be resolved. Try another hoster.')


@site.register()
def Playvid(url, name, download=None):
    page = _get_page(url)
    if not page:
        utils.notify(TITLE, 'Unable to load this video page.')
        return
    streams = _watch_sources(page, url)
    sources = OrderedDict((label, target) for label, target in streams.items()
                          if not _disabled_po(label, target))
    sources.update(_rapidgator_sources(page, url))
    if sources:
        selected = utils.selector('Select Hoster', sources, show_on_one=True,
                                  sort_by=lambda label: (label.lower().startswith('rapidgator'), label.lower()))
        if not selected:
            return
    elif streams:
        utils.notify(TITLE, 'No available hosters for this video.')
        return
    else:
        selected = None
    vp = utils.VideoPlayer(name, download)
    try:
        if selected:
            label = next((key for key, value in sources.items() if value == selected), '')
            utils.kodilog('JAVPog {}: selected {}'.format(VERSION, label))
            _play_selected(vp, selected, url)
        else:
            vp.play_from_html(page, url)
    except Exception as exc:
        utils.kodilog('JAVPog: selected hoster failed: {}'.format(exc))
        utils.notify(TITLE, 'The selected hoster failed. Try another hoster or check the Kodi log.')
    finally:
        vp.progress.close()
