# -*- coding: utf-8 -*-
"""ZeusPorn custom site for CuMination by EvelK.

SPDX-License-Identifier: GPL-3.0-or-later
"""

import json
import re
import time
from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.parse import parse_qs, parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener

import xbmc
import xbmcgui
import xbmcplugin

from resources.lib import basics, utils
from resources.lib.customsite import CustomSite


site = CustomSite('EvelK', 'zeusporn')
NAME = 'ZeusPorn'
BASE = 'https://zeusporn.com/'
SITE_HOSTS = {'zeusporn.com', 'www.zeusporn.com'}
SEARCH_URL = BASE + 'searchgate.php'
CHANNEL_PATH = re.compile(r'^/channels/[^/]+/[^/]+/?$')
UPLOADER_PATH = re.compile(r'^/user/[^/]+-(\d+)/?$')
THUMB_RESET = re.compile(r"""\bthis\.src\s*=\s*(['"])([^'"]+)\1""", re.I)
MEDIA_TYPES = ('.mp4', '.m3u8', '.mpd', '.webm')


class _Node:
    __slots__ = ('tag', 'attrs', 'children')

    def __init__(self, tag, attrs=()):
        self.tag = tag
        self.attrs = {key: value or '' for key, value in attrs}
        self.children = []

    def nodes(self, tag=None):
        if tag is None or self.tag == tag:
            yield self
        for child in self.children:
            if isinstance(child, _Node):
                yield from child.nodes(tag)

    def text(self):
        parts = (child.text() if isinstance(child, _Node) else child for child in self.children)
        return ' '.join(' '.join(parts).split())

    def has_class(self, name):
        return name in self.attrs.get('class', '').split()

    def first_class(self, name):
        return next((node for node in self.nodes() if node.has_class(name)), None)


class _Page(HTMLParser):
    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link',
            'meta', 'param', 'source', 'track', 'wbr'}

    def __init__(self, source, url):
        super().__init__(convert_charrefs=True)
        self.root = _Node('')
        self.stack = [self.root]
        self.ids = {}
        self.structured_data = []
        self.feed(source)
        self.close()
        self.url = url
        for link in self.root.nodes('link'):
            if link.attrs.get('rel', '').lower() == 'canonical':
                self.url = _site_url(link.attrs.get('href', ''), url) or url
                break

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, attrs)
        self.stack[-1].children.append(node)
        element_id = node.attrs.get('id')
        if element_id:
            self.ids.setdefault(element_id, node)
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        node = self.stack[-1]
        if node.tag == 'script':
            if node.attrs.get('type', '').lower() == 'application/ld+json':
                try:
                    self.structured_data.append(json.loads(data))
                except ValueError:
                    pass
        elif node.tag != 'style' and data.strip():
            node.children.append(data)


def _white(label):
    return '[COLOR white]' + label + '[/COLOR]'


def _http_url(value, base):
    value = value.strip()
    if not value or value.startswith('#'):
        return ''
    try:
        parts = urlsplit(urljoin(base, value))
        if parts.scheme in ('https', 'http') and parts.hostname and parts.username is None:
            return urlunsplit(parts._replace(fragment=''))
    except ValueError:
        pass
    return ''


def _site_url(value, base=BASE):
    target = _http_url(value, base)
    if urlsplit(target).hostname in SITE_HOSTS:
        return target
    return ''


def _asset_url(value, base):
    target = _http_url(value, base)
    if '_files/' not in urlsplit(target).path:
        return target
    return ''


def _load(url, fresh=False):
    if url:
        try:
            if fresh:
                fetch = getattr(utils, '_getHtml', utils.getHtml)
                headers = dict(getattr(utils, 'base_hdrs', {}))
                headers['Cache-Control'] = 'no-cache'
                source = fetch(url, BASE, headers=headers)
            else:
                source = utils.getHtml(url, BASE)
            if isinstance(source, bytes):
                source = source.decode('utf-8-sig', 'replace')
            if isinstance(source, str) and source.strip():
                page = _Page(source, url)
                if 'main' in page.ids:
                    return page
        except (OSError, ValueError, RecursionError):
            pass
    utils.notify(NAME, 'Unable to load this page.')
    return None


def _command(action, mode, url):
    query = urlencode({'mode': site.get_full_mode(mode), 'url': url})
    return '{}({}?{})'.format(action, basics.addon_sys, query)


def _thumbnail(card, url):
    for image in card.nodes('img'):
        for field in ('data-src', 'data-original', 'src'):
            thumb = _asset_url(image.attrs.get(field, ''), url)
            if urlsplit(thumb).path.lower().endswith(('.jpg', '.jpeg', '.png', '.webp')):
                return thumb
        # Some cards only keep the original still in the hover reset handler.
        reset = THUMB_RESET.search(image.attrs.get('onmouseout', ''))
        if reset:
            thumb = _asset_url(reset[2], url)
            if thumb:
                return thumb
    return ''


def _video_id(url):
    path = urlsplit(url).path
    if path.startswith('/video/') and path.endswith('.html'):
        match = re.search(r'-(\d+)\.html$', path)
        return match[1] if match else path
    return ''


def _video_rows(container, url, exclude=''):
    if container is None:
        return
    seen = {exclude} if exclude else set()
    for card in container.nodes():
        if not card.has_class('content'):
            continue
        title = card.first_class('title-thumb')
        anchor = next(title.nodes('a'), None) if title else None
        if anchor is None:
            continue
        target = _site_url(anchor.attrs.get('href', ''), url)
        label = anchor.text() or anchor.attrs.get('title', '').strip()
        video_id = _video_id(target)
        if not video_id or not label or video_id in seen:
            continue
        seen.add(video_id)
        duration = card.first_class('text-time')
        yield label, target, _thumbnail(card, url), duration.text() if duration else ''


def _add_videos(rows):
    found = False
    for label, url, thumb, duration in rows:
        actions = [
            (_white('Lookup Info'), _command('RunPlugin', 'LookupInfo', url)),
            (_white('Related Media'), _command('Container.Update', 'Related', url)),
        ]
        site.add_download_link(_white(label), url, 'Playvid', thumb or site.image or '',
                               stream=True, contextm=actions, duration=duration)
        found = True
    return found


def _next_page(page, requested_url):
    pager = page.ids.get('pagination')
    if pager is None:
        return ''
    for anchor in pager.nodes('a'):
        rel = anchor.attrs.get('rel', '').lower().split()
        if not (anchor.has_class('next') or 'next' in rel
                or anchor.text().casefold().startswith('next')):
            continue
        target = _site_url(anchor.attrs.get('href', ''), page.url)
        if not target:
            continue
        parts = urlsplit(target)
        if parts.path in ('/searchgate.php', '/search.php'):
            params = dict(parse_qsl(parts.query, keep_blank_values=True))
            current = parse_qs(urlsplit(requested_url).query)
            for key in ('mode', 'type', 'q'):
                if key in current and key not in params:
                    params[key] = current[key][0]
            target = urlunsplit(parts._replace(query=urlencode(params)))
        if target not in (requested_url, page.url):
            return target
    return ''


def _show_videos(url):
    page = _load(url)
    if page:
        listing = page.ids.get('left') or page.ids['main']
        if not _add_videos(_video_rows(listing, page.url)):
            utils.notify(NAME, 'No videos found.')
        next_url = _next_page(page, url)
        if next_url:
            site.add_dir(_white('Next Page'), next_url, 'Videos', site.img_next)
    basics.eod()


@site.register(default_mode=True)
def Main():
    for label, url, mode, icon in (
        ('Channels', BASE, 'Channels', site.img_cat),
        ('Most Discussed', BASE + 'most-discussed/', 'Videos', site.img_star),
        ('Longest', BASE + 'longest/', 'Videos', site.img_cat),
        ('Top Rated', BASE + 'top-rated/', 'Videos', site.img_star),
        ('Most Viewed', BASE + 'most-viewed/', 'Videos', site.img_cat),
        ('Search', BASE, 'Search', site.img_search),
    ):
        site.add_dir(_white(label), url, mode, icon)
    _show_videos(BASE)


@site.register()
def Videos(url):
    _show_videos(_site_url(url))


def _channel_links(container, url):
    channels = {}
    if container:
        for anchor in container.nodes('a'):
            target = _site_url(anchor.attrs.get('href', ''), url)
            label = anchor.text()
            if label and CHANNEL_PATH.fullmatch(urlsplit(target).path):
                channels.setdefault(target, label)
    return channels


@site.register()
def Channels(url):
    page = _load(_site_url(url))
    if page:
        sidebar = page.root.first_class('left-menu-area')
        channels = _channel_links(sidebar, page.url)
        for target, label in channels.items():
            site.add_dir(_white(label), target, 'Videos', site.img_cat)
        if not channels:
            utils.notify(NAME, 'No sidebar channels found.')
    basics.eod()


def _search_url(keyword):
    return SEARCH_URL + '?' + urlencode({'mode': 'search', 'type': 'videos', 'q': keyword})


@site.register()
def Search(url, keyword=None):
    term = str(keyword).strip() if keyword is not None else ''
    if not term:
        site.search_dir(BASE, 'Search')
        return
    _show_videos(_search_url(term))


def _details(page):
    info = page.ids.get('video')
    if info is None:
        return {}, {}
    channels = _channel_links(info, page.url)
    uploaders = {}
    submitted_by = info.first_class('name_r') or info.first_class('info-video-right')
    if submitted_by:
        for anchor in submitted_by.nodes('a'):
            profile = _site_url(anchor.attrs.get('href', ''), page.url)
            uploader = UPLOADER_PATH.fullmatch(urlsplit(profile).path)
            label = anchor.text()
            if uploader and label:
                # The profile's View All link uses the numeric uploader ID.
                target = urljoin(BASE, 'uploads-user/{}/'.format(uploader[1]))
                uploaders.setdefault(target, label)
    return channels, uploaders


@site.register()
def LookupInfo(url):
    page = _load(_site_url(url))
    if not page:
        return
    rows = []
    for heading, links in zip(('Channels', 'Submitted By'), _details(page)):
        rows.append(('[B]' + heading + '[/B]', ''))
        rows.extend(('    ' + label, target) for target, label in links.items())
        if not links:
            rows.append(('    None listed', ''))
    labels = [label for label, _ in rows]
    while True:
        index = utils.dialog.select(NAME + ' - Lookup Info', labels)
        if not 0 <= index < len(rows):
            return
        target = rows[index][1]
        if target:
            xbmc.executebuiltin(_command('Container.Update', 'Videos', target))
            return


def _related_block(main):
    # The ad sections reuse the same "similar" ID. Match the heading first.
    for parent in main.nodes():
        children = [child for child in parent.children if isinstance(child, _Node)]
        for heading, block in zip(children, children[1:]):
            if heading.has_class('header') and heading.text().casefold() == 'related media':
                return block
    return None


@site.register()
def Related(url):
    url = _site_url(url)
    page = _load(url)
    if page:
        block = _related_block(page.ids['main'])
        if not _add_videos(_video_rows(block, page.url, exclude=_video_id(url))):
            utils.notify(NAME, 'No related media found.')
    basics.eod()


def _video_metadata(item):
    if isinstance(item, list):
        for child in item:
            yield from _video_metadata(child)
    elif isinstance(item, dict):
        if item.get('@type') == 'VideoObject':
            yield item
        yield from _video_metadata(item.get('@graph'))


def _streams(page):
    player = page.ids.get('player') or page.ids.get('thisPlayer')
    values = []
    if player:
        for video in player.nodes('video'):
            values.extend(source.attrs.get('src', '') for source in video.nodes('source'))
            values.append(video.attrs.get('src', ''))
    for data in page.structured_data:
        values.extend(item['contentUrl'] for item in _video_metadata(data)
                      if isinstance(item.get('contentUrl'), str))
    seen = set()
    for value in values:
        link = _asset_url(value, page.url)
        parts = urlsplit(link)
        if not parts.path.lower().endswith(MEDIA_TYPES) or link in seen:
            continue
        if parts.hostname in SITE_HOSTS:
            query = parse_qs(parts.query)
            expires = query.get('expires', [''])[0]
            if query.get('md5') and expires.isdecimal() and int(expires) <= time.time():
                continue
        seen.add(link)
        yield link


def _media_headers(page_url, stream, user_agent):
    headers = {'User-Agent': user_agent}
    page_parts = urlsplit(page_url)
    stream_parts = urlsplit(stream)
    if (page_parts.scheme, page_parts.netloc) == (stream_parts.scheme, stream_parts.netloc):
        headers['Referer'] = page_url
    return headers


def _page_user_agent(url):
    identity_for = getattr(utils, '_cf_get_identity', None)
    has_clearance = getattr(utils, '_cf_has_clearance', None)
    host = urlsplit(url).hostname
    if identity_for and has_clearance and has_clearance(host, url):
        return identity_for(host).get('user_agent') or utils.USER_AGENT
    return utils.USER_AGENT


def _probe_media(opener, stream, page_url, user_agent):
    headers = _media_headers(page_url, stream, user_agent)
    request = Request(stream, headers={'User-Agent': user_agent, 'Range': 'bytes=0-1'})
    if 'Referer' in headers:
        request.add_unredirected_header('Referer', headers['Referer'])
    try:
        with opener.open(request, timeout=8) as response:
            mime = response.headers.get_content_type()
            if mime in ('text/html', 'application/xhtml+xml'):
                return '', None
            return _http_url(response.geturl(), stream), None
    except HTTPError as error:
        error.close()
        return '', error.code
    except (OSError, ValueError):
        return '', None


def _playable_stream(page, page_url, downloading):
    jar = getattr(utils, 'cj', None)
    opener = build_opener(HTTPCookieProcessor(jar))
    user_agent = _page_user_agent(page_url)
    first_failure = None
    for stream in _streams(page):
        target, status = _probe_media(opener, stream, page_url, user_agent)
        if not target:
            first_failure = first_failure or status
            continue
        headers = _media_headers(page_url, target, user_agent)
        parts = urlsplit(target)
        if not downloading and jar is not None and parts.scheme == 'https' and parts.hostname in SITE_HOSTS:
            request = Request(target)
            jar.add_cookie_header(request)
            cookie = request.get_header('Cookie')
            if cookie:
                headers['Cookie'] = cookie
                # The probe already followed redirects with the scoped cookie jar.
                headers['redirect-limit'] = '0'
        return target + '|' + urlencode(headers), None
    return '', first_failure


@site.register()
def Playvid(url, name, download=None):
    url = _site_url(url)
    downloading = int(str(download) == '1')
    page = _load(url, fresh=True)
    if page:
        stream, status = _playable_stream(page, url, downloading)
        if stream:
            utils.playvid(stream, name, downloading)
            return
        if status:
            utils.notify(NAME, 'Video server rejected playback (HTTP {}).'.format(status))
        else:
            utils.notify(NAME, 'The video server did not return playable media.')
    if not downloading and basics.addon_handle >= 0:
        xbmcplugin.setResolvedUrl(basics.addon_handle, False, xbmcgui.ListItem())
