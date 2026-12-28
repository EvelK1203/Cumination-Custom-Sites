# -*- coding: utf-8 -*-
"""Internet Chicks custom site for CuMination by EvelK.

SPDX-License-Identifier: GPL-3.0-or-later
"""

from html.parser import HTMLParser
import re
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import xbmc
import xbmcgui
import xbmcplugin

from resources.lib import basics, utils
from resources.lib.customsite import CustomSite


site = CustomSite('EvelK', 'internetchicks')
NAME = 'Internet Chicks'
BASE = 'https://internetchicks.com/'
TRENDING = BASE + 'trending/'
ACTRESSES = BASE + 'actresses/'
CATEGORIES = BASE + 'categories/'
SITE_HOSTS = {'internetchicks.com', 'www.internetchicks.com'}
PERIODS = ('Today', 'Week', 'Month')
VIDEO_TITLES = {
    'type-post': 'entry-title-link',
    'tp-card': 'tp-title',
    'relatedposts-item': 'relatedtitle',
    'recentposts-item': 'recenttitle',
}
HOST_NAMES = {
    'streamtape.com': 'Streamtape',
    'embedorigin.cc': 'Stream Origin',
    'voe.sx': 'VOE',
    'bysezejataos.com': 'Byse',
}
EMBED_CALL = re.compile(r"""\bplayEmbed\s*\(\s*(['"])([^'"]+)\1""", re.I)


def _white(label):
    return '[COLOR white]' + label + '[/COLOR]'


class _Node:
    __slots__ = ('tag', 'attrs', 'children')

    def __init__(self, tag='', attrs=()):
        self.tag = tag
        self.attrs = {key: value or '' for key, value in attrs}
        self.children = []

    def nodes(self, tag=None):
        if tag is None or tag == self.tag:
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
    """Read the WordPress markup with the Python runtime included in Kodi."""
    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link',
            'meta', 'param', 'source', 'track', 'wbr'}
    IGNORE = {'script', 'style', 'template', 'svg'}

    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.root = _Node()
        self.stack = [self.root]
        self.ids = {}
        self.skip = ''
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attrs):
        if self.skip:
            return
        if tag in self.IGNORE:
            self.skip = tag
            return
        node = _Node(tag, attrs)
        self.stack[-1].children.append(node)
        if node.attrs.get('id'):
            self.ids.setdefault(node.attrs['id'], node)
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_endtag(self, tag):
        if self.skip:
            if self.skip == tag:
                self.skip = ''
            return
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if not self.skip and data.strip():
            self.stack[-1].children.append(data)

    @property
    def main(self):
        return self.ids.get('genesis-content') or next(self.root.nodes('main'), None)


def _http_url(value, base):
    value = value.strip()
    if not value or value.startswith('#'):
        return ''
    try:
        parsed = urlsplit(urljoin(base, value))
        if parsed.scheme in ('http', 'https') and parsed.hostname and parsed.username is None:
            return urlunsplit(parsed._replace(fragment=''))
    except ValueError:
        pass
    return ''


def _site_url(value, base=BASE):
    url = _http_url(value, base)
    if urlsplit(url).hostname in SITE_HOSTS:
        return url
    return ''


def _page(url):
    if not url:
        return None
    try:
        source = utils.getHtml(url, BASE)
        if isinstance(source, bytes):
            source = source.decode('utf-8', 'replace')
        if source:
            page = _Page(source)
            if page.main is not None:
                return page
    except (OSError, ValueError, RecursionError):
        pass
    utils.notify(NAME, 'Unable to load this page.')
    return None


def _command(action, mode, url, **params):
    query = urlencode(dict(params, mode=site.get_full_mode(mode), url=url))
    return '{}({}?{})'.format(action, basics.addon_sys, query)


def _open(mode, url, **params):
    xbmc.executebuiltin(_command('Container.Update', mode, url, **params))


def _thumbnail(node, base):
    for img in node.nodes('img'):
        # Smush puts the real JPG, PNG or WebP in data-src and leaves a placeholder in src.
        for key in ('data-src', 'data-lazy-src', 'data-original', 'src'):
            value = img.attrs.get(key, '')
            if '_files/' in value:
                continue
            url = _http_url(value, base)
            if url:
                return url
    return ''


def _link(node):
    if node is None:
        return None
    return next(node.nodes('a'), None)


def _video_rows(root, base, kind):
    if root is None:
        return
    seen = set()
    for card in root.nodes():
        if not card.has_class(kind):
            continue
        title_node = card.first_class(VIDEO_TITLES[kind])
        anchor = _link(title_node) or _link(card)
        if anchor is None:
            continue
        target = _site_url(anchor.attrs.get('href', ''), base)
        label = title_node.text() if title_node else anchor.text()
        if target and target not in seen and label:
            seen.add(target)
            yield label, target, _thumbnail(card, base)


def _add_videos(rows):
    has_rows = False
    for label, url, thumb in rows:
        actions = [
            (_white('Lookup Info'), _command('RunPlugin', 'LookupInfo', url)),
            (_white('Related Porn Videos'), _command('Container.Update', 'Related', url)),
            (_white('Recent Videos'), _command('Container.Update', 'Recent', url)),
        ]
        site.add_download_link(_white(label), url, 'Playvid', thumb or site.image or '',
                               stream=True, contextm=actions)
        has_rows = True
    return has_rows


def _next_page(main, url):
    pager = main.first_class('archive-pagination')
    anchor = _link(pager.first_class('pagination-next')) if pager else None
    if not anchor:
        return ''
    target = _site_url(anchor.attrs.get('href', ''), url)
    if not target or target == url:
        return ''
    # Preserve the WordPress search term if the page links omit it.
    current_query = dict(parse_qsl(urlsplit(url).query))
    if current_query.get('s'):
        parts = urlsplit(target)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        if not query.get('s'):
            query['s'] = current_query['s']
            target = urlunsplit(parts._replace(query=urlencode(query)))
    return target if target != url else ''


def _show_archive(url):
    page = _page(url)
    if page:
        if not _add_videos(_video_rows(page.main, url, 'type-post')):
            utils.notify(NAME, 'No videos found.')
        next_url = _next_page(page.main, url)
        if next_url:
            site.add_dir(_white('Next Page'), next_url, 'Videos', site.img_next)
    basics.eod()


@site.register(default_mode=True)
def Main():
    for label, url, mode, icon in (
        ('Trending', TRENDING, 'Trending', site.img_star),
        ('Actresses', ACTRESSES, 'Actresses', site.img_models),
        ('Categories', CATEGORIES, 'Categories', site.img_cat),
        ('Search', BASE, 'Search', site.img_search),
    ):
        site.add_dir(_white(label), url, mode, icon)
    _show_archive(BASE)


@site.register()
def Videos(url):
    _show_archive(_site_url(url))


def _period(section):
    return section if section in PERIODS else PERIODS[0]


@site.register()
def Trending(url, section=None):
    period = _period(section)
    site.add_dir(_white('Period [B]' + period + '[/B]'), TRENDING, 'TrendingPeriod',
                 site.img_filters, section=period, Folder=False, list_avail=False)
    page = _page(TRENDING)
    if page:
        panel = page.ids.get('tp-' + period.lower())
        if not _add_videos(_video_rows(panel, TRENDING, 'tp-card')):
            utils.notify(NAME, 'No trending videos found for ' + period + '.')
    basics.eod()


@site.register()
def TrendingPeriod(url, section=None):
    current = _period(section)
    index = utils.dialog.select('Trending', list(PERIODS), preselect=PERIODS.index(current))
    if 0 <= index < len(PERIODS) and PERIODS[index] != current:
        _open('Trending', TRENDING, section=PERIODS[index])


def _show_terms(url, row_class, link_class, default_icon):
    page = _page(url)
    if page:
        for item in page.main.nodes():
            if not item.has_class(row_class):
                continue
            anchor = item.first_class(link_class)
            if anchor is None:
                continue
            target = _site_url(anchor.attrs.get('href', ''), url)
            label = anchor.text()
            if target and label:
                site.add_dir(_white(label), target, 'Videos', _thumbnail(item, url) or default_icon)
    basics.eod()


@site.register()
def Actresses(url):
    _show_terms(ACTRESSES, 'actress-item', 'actress-link', site.img_models)


@site.register()
def Categories(url):
    _show_terms(CATEGORIES, 'category-item', 'category-link', site.img_cat)


@site.register()
def Search(url, keyword=None):
    if keyword is None or keyword == '':
        site.search_dir(BASE, 'Search')
        return
    _show_archive(BASE + '?' + urlencode({'s': str(keyword)}))


def _details(main, url):
    groups = {'/actress/': {}, '/category/': {}}
    post = main.first_class('type-post')
    footer = post.first_class('entry-footer') if post else None
    if footer:
        for anchor in footer.nodes('a'):
            target = _site_url(anchor.attrs.get('href', ''), url)
            label = anchor.text()
            if target and label:
                path = urlsplit(target).path
                for prefix, links in groups.items():
                    if path.startswith(prefix) and path != prefix:
                        links.setdefault(target, label)
    return (
        ('Actress', groups['/actress/']),
        ('Categories', groups['/category/']),
    )


@site.register()
def LookupInfo(url):
    url = _site_url(url)
    page = _page(url)
    if page is None:
        return
    rows = []
    for heading, links in _details(page.main, url):
        rows.append(('[B]' + heading + '[/B]', None))
        rows.extend(('    ' + label, target) for target, label in links.items())
        if not links:
            rows.append(('    None listed', None))
    labels = [label for label, _ in rows]
    while True:
        index = utils.dialog.select(NAME + ' - Lookup Info', labels)
        if not 0 <= index < len(rows):
            return
        target = rows[index][1]
        if target:
            _open('Videos', target)
            return


def _post_list(url, block_class, row_class, empty_message):
    url = _site_url(url)
    page = _page(url)
    if page:
        block = page.main.first_class(block_class)
        rows = (row for row in _video_rows(block, url, row_class) if row[1] != url)
        if not _add_videos(rows):
            utils.notify(NAME, empty_message)
    basics.eod()


@site.register()
def Related(url):
    _post_list(url, 'relatedposts', 'relatedposts-item', 'No related videos found.')


@site.register()
def Recent(url):
    _post_list(url, 'recentposts', 'recentposts-item', 'No recent videos found.')


def _hosters(page, url):
    hosts = {}
    post = page.main.first_class('type-post')
    if post:
        for button in post.nodes():
            if not button.has_class('button_choice_server'):
                continue
            match = EMBED_CALL.search(button.attrs.get('onclick', ''))
            if match:
                target = _http_url(match[2].replace(r'\/', '/'), url)
                if target:
                    hosts.setdefault(target, button.text().title())
    frame = page.ids.get('main-player')
    if not hosts and frame:
        target = _http_url(frame.attrs.get('src', ''), url)
        if target:
            hosts[target] = ''
    return hosts


def _host_label(url, player):
    domain = urlsplit(url).hostname
    domain = domain[4:] if domain.startswith('www.') else domain
    name = HOST_NAMES.get(domain, domain)
    return player + ' - ' + name if player else name


def _play_host(url, name, download):
    player = utils.VideoPlayer(name, download)
    try:
        use_universal = basics.addon.getSetting('universal_resolvers') == 'true'
        source = player.resolveurl.HostedMediaFile(
            url, title=_host_label(url, ''), include_universal=use_universal)
        if not source:
            utils.notify(NAME, 'This host is unavailable in the installed ResolveURL version.')
            return False
        return player.play_from_link_to_resolve(source)
    finally:
        player.progress.close()


def _end_playback(download):
    if not download and basics.addon_handle >= 0:
        xbmcplugin.setResolvedUrl(basics.addon_handle, False, xbmcgui.ListItem())


@site.register()
def Playvid(url, name, download=None):
    url = _site_url(url)
    download = int(str(download) == '1')
    page = _page(url)
    if page is None:
        _end_playback(download)
        return
    hosts = _hosters(page, url)
    if not hosts:
        utils.notify(NAME, 'No video hosts found.')
        _end_playback(download)
        return
    targets = list(hosts)
    index = 0
    if len(targets) > 1:
        labels = [_host_label(target, hosts[target]) for target in targets]
        index = utils.dialog.select('Select video host', labels)
    if not 0 <= index < len(targets) or not _play_host(targets[index], name, download):
        _end_playback(download)
