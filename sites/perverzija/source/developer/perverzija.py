'''
    Cumination
    Copyright (C) 2021 Team Cumination

    This program is free software: you can redistribute it and/or modify
    it under the terms of the GNU General Public License as published by
    the Free Software Foundation, either version 3 of the License, or
    (at your option) any later version.

    This program is distributed in the hope that it will be useful,
    but WITHOUT ANY WARRANTY; without even the implied warranty of
    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
    GNU General Public License for more details.

    You should have received a copy of the GNU General Public License
    along with this program.  If not, see <http://www.gnu.org/licenses/>.
'''

import json
import re
import time
from html import unescape
from html.parser import HTMLParser
from urllib import parse as urllib_parse

from resources.lib import utils
from resources.lib.adultsite import AdultSite


site = AdultSite('perverzija', '[COLOR hotpink]Perverzija[/COLOR]', 'https://tube.perverzija.com/', 'https://tube.perverzija.com/wp-content/uploads/2018/12/favico2.ico', 'perverzija')
site1 = AdultSite('pervtube', '[COLOR hotpink]PervTube[/COLOR]', 'https://pervtube.net/', 'https://pervtube.net/wp-content/uploads/2018/12/cropped-perverzija-usne-192x192.jpg', 'pervtube')
NAME = 'Perverzija'
BASE = 'https://tube.perverzija.com/'
SOLVER_COOLDOWN = 75
LOOKUP_CACHE_TTL = 1800
LIST_CACHE_TTL = 300
PLAYER_CACHE_TTL = 1200
TERMS = {'stars': 'Stars', 'studio': 'Studios', 'tag': 'Tags'}
REST_TERMS = {'stars': 'stars', 'studio': 'categories', 'tag': 'tags'}
RELATED = {'related': 'Related Porn Videos', 'stars': 'Latest Videos With These Stars',
           'studio': 'Latest Videos From This Studio'}
DURATION = re.compile(r'(?<!\d)(?:\d{1,2}:)?\d{1,3}:[0-5]\d(?!\d)')
PAGE_NUMBER = re.compile(r'/page/(\d+)(?:/|$)')
NON_VIDEO = {'studio', 'studios', 'tag', 'tags', 'stars', 'category', 'page', 'author',
             'home', 'advanced-search', 'feed', 'wp-json', 'wp-content', 'wp-admin',
             'your-favourite-videos', 'full-movie', 'featured-scenes', 'vr', 'search'}


def _base(url):
    if urllib_parse.urlsplit(url).hostname in ('pervtube.net', 'www.pervtube.net'):
        return site1.url
    return site.url


def _white(text):
    return '[COLOR white]' + text + '[/COLOR]'


def _icon(*names):
    for name in names:
        icon = getattr(site, name, None)
        if icon:
            return icon
    return getattr(site, 'image', '') or ''


def _link(value, base=BASE, image=False):
    if not isinstance(value, str):
        return ''
    value = (value or '').strip()
    if not value or value.startswith('#') or any(c in value for c in '|\r\n\\'):
        return ''
    try:
        target = urllib_parse.urlsplit(urllib_parse.urljoin(base, value))
        if target.scheme not in ('http', 'https') or not target.hostname or target.username is not None:
            return ''
        if not image:
            if target.hostname not in ('tube.perverzija.com', 'perverzija.com', 'www.perverzija.com',
                                       'pervtube.net', 'www.pervtube.net'):
                return ''
            query = '&'.join(p for p in target.query.split('&') if not p.lower().startswith('utm_'))
            target = target._replace(scheme='https', netloc=urllib_parse.urlsplit(_base(target.geturl())).netloc, query=query)
        return target._replace(fragment='').geturl()
    except ValueError:
        return ''


def _video_url(value, base):
    url = _link(value, base)
    parts = urllib_parse.urlsplit(url)
    path = parts.path.strip('/')
    if not path:
        return url if 'p' in urllib_parse.parse_qs(parts.query) else ''
    if path.split('/')[0].lower() in NON_VIDEO or path.endswith(('.jpg', '.webp', '.png', '.gif')):
        return ''
    return url


def _label(text):
    return ' '.join(utils.cleantext(text).split()) if isinstance(text, str) else ''


class _Node:
    __slots__ = ('tag', 'attrs', 'classes', 'children')

    def __init__(self, tag='', attrs=()):
        self.tag = tag
        self.attrs = {k: v or '' for k, v in attrs}
        self.classes = self.attrs.get('class', '').lower().split()
        self.children = []

    def has(self, *classes):
        return any(c in self.classes for c in classes)

    def nodes(self, tag=None):
        if tag is None or self.tag == tag:
            yield self
        for child in self.children:
            if isinstance(child, _Node):
                yield from child.nodes(tag)

    def first(self, *classes):
        return next((n for n in self.nodes() if n.has(*classes)), None)

    def text(self):
        return ' '.join(' '.join(c.text() if isinstance(c, _Node) else c
                                 for c in self.children).split())


class _Page(HTMLParser):
    """Parse browser-rendered and original markup without depending on class order."""
    VOID = set('area base br col embed hr img input link meta param source track wbr'.split())
    IGNORE = {'style', 'script', 'svg', 'template', 'footer', 'aside'}
    SKIP_IDS = {'sidebar', 'top-nav', 'top-carousel', 'head-carousel', 'metro-carousel',
                'footer', 'comments', 'wp-calendar'}

    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.root = _Node()
        self.stack = [self.root]
        self.skipping = []
        self.main = None
        self.index = None
        self.player = None
        self.feed(source)
        self.close()
        self.main = self.main or self.root

    def handle_starttag(self, tag, attrs):
        if self.skipping:
            if tag == self.skipping[-1]:
                self.skipping.append(tag)
            return
        node = _Node(tag, attrs)
        identity = node.attrs.get('id')
        if (tag in self.IGNORE or identity in self.SKIP_IDS or
                node.has('navbar', 'main-menu', 'menu-item', 'tag-cloud-link', 'widget_tag_cloud',
                         'carousel-content', 'is-carousel', 'sidebar', 'widget-area')):
            if tag not in self.VOID:
                self.skipping.append(tag)
            return
        self.stack[-1].children.append(node)
        if identity == 'content' or (not self.main and (tag == 'main' or node.attrs.get('role') == 'main')):
            self.main = node
        if identity == 'az-slider':
            self.index = node
        if identity == 'player-embed' or node.has('player-embed'):
            self.player = node
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_endtag(self, tag):
        if self.skipping:
            if tag == self.skipping[-1]:
                self.skipping.pop()
            return
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if not self.skipping and data.strip():
            self.stack[-1].children.append(data)


def _origin(url):
    return _base(url)


class _Request:
    """Share one solver allowance across the HTML and API requests for an action."""
    def __init__(self, playback=False, lookup=False):
        self.direct = getattr(utils, '_cf_direct_fetch', None)
        self.identity = getattr(utils, '_cf_get_identity', None)
        self.solver = getattr(utils, 'flaresolve', None)
        self.enabled = getattr(utils, '_cf_enabled', None)
        self.shared = not all((self.direct, self.identity, self.solver, self.enabled))
        self.spent = False
        self.responses = {}
        self.denied = set()
        self.paused = False
        self.purpose = 'play' if playback else 'lookup' if lookup else 'browse'

    def read(self, url, kind, solve=False):
        try:
            if url not in self.responses:
                if self.shared:
                    # Older Cumination builds own their request policy.
                    data = utils.getHtml(url, _origin(url))
                else:
                    host = urllib_parse.urlsplit(url).hostname
                    saved = self.identity(host) or {}
                    state, data = self.direct(url, saved.get('user_agent') or utils.USER_AGENT, _origin(url))
                    self.denied.discard(url)
                    if state == 'challenge':
                        self.denied.add(url)
                self.responses[url] = _unwrap(data)
            if solve and url in self.denied:
                self._solve(url, kind)
            return self.responses[url]
        except Exception as exc:
            utils.kodilog('Perverzija: {} request failed ({})'.format(kind, type(exc).__name__))
            return self.responses.setdefault(url, '')

    def _solve(self, url, kind):
        if self.spent or not self.enabled():
            return
        # Kodi window properties persist between plugin invocations. Reserve the
        # slot before calling the solver, including when it times out.
        try:
            window = utils.xbmcgui.Window(10000)
            key = 'EvelK.perverzija.solver.{}.{}'.format(self.purpose, urllib_parse.urlsplit(url).hostname)
            now = int(time.time())
            if int(window.getProperty(key) or '0') > now:
                self.paused = True
                utils.kodilog('Perverzija: {} solver cooldown; direct access rejected'.format(kind))
                return
            window.setProperty(key, str(now + SOLVER_COOLDOWN))
        except (AttributeError, RuntimeError, ValueError):
            pass
        self.spent = True
        utils.kodilog('Perverzija: {} solver fallback (once for this action)'.format(kind))
        self.responses[url] = _unwrap(self.solver(url, _origin(url)))
        # Previously rejected URLs can be tried once with the refreshed session.
        for rejected in self.denied - {url}:
            self.responses.pop(rejected, None)


def _unwrap(data):
    if isinstance(data, bytes):
        data = data.decode('utf-8', 'replace')
    if not isinstance(data, str):
        return ''
    # A browser may serialize JSON or text/plain as a single HTML PRE.
    pre = re.search(r'<pre\b[^>]*>\s*((?:&lt;|\[|\{).*?)</pre>', data, re.I | re.S)
    if pre and not re.search(r'<(?:main|article)\b|id=["\']content["\']', data, re.I):
        return unescape(pre.group(1))
    if data.lstrip().lower().startswith(('&lt;!doctype', '&lt;html', '&lt;div')):
        return unescape(data)
    return data


def _parse(source):
    try:
        page = _Page(source)
    except (ValueError, AssertionError, RecursionError):
        page = _Page('')
    page.size = len(source)
    page.embed = ''
    embedded = re.search(r'"embedUrl"\s*:\s*("(?:[^"\\]|\\.)*")', source, re.I)
    if embedded:
        try:
            page.embed = json.loads(embedded.group(1))
        except ValueError:
            pass
    page.issue = 'unrecognized layout'
    if not source.strip():
        page.issue = 'empty response'
    elif re.search(r'<title[^>]*>\s*(?:just a moment|access denied|attention required|site unavailable|'
                   r'security check|please wait|checking your browser|verification required)|'
                   r'cf-challenge-running|cf-error-details|cf-chl-|_cf_chl_opt|verify you are human|'
                   r'enable javascript and cookies|checking your browser|you have been blocked',
                   source[:24000], re.I):
        page.issue = 'access check'
    elif re.search(r'\b(?:no (?:posts|videos|results) (?:were )?found|nothing found|'
                   r'no results for|no posts to display|sorry,? no results)\b', source, re.I):
        page.issue = 'no results'
    return page


def _load(request, url, kind, extract, solve=False):
    page = _parse(request.read(url, kind, solve=solve))
    result = extract(page)
    if not result:
        if url in request.denied and page.issue == 'empty response':
            page.issue = 'access check'
        if page.issue != 'no results' and not (kind in RELATED and page.main.first('item-tax-list')):
            _miss(page, kind)
    return page, result


def _miss(page, kind):
    utils.kodilog('Perverzija: {}: {} (chars={}, links={}, thumbs={}, headings={})'.format(
        kind, page.issue, page.size, sum(1 for _ in page.main.nodes('a')),
        sum(1 for n in page.main.nodes() if n.has('item-thumbnail')),
        sum(1 for _ in page.main.nodes('h2'))))


def _failed(page, request):
    if page.issue == 'access check':
        msg = ('The saved session was rejected. Try again in about a minute.' if request.paused
               else 'The site returned an access check. Please try again later.')
        utils.notify(NAME, msg)
    elif page.issue == 'empty response':
        utils.notify(NAME, 'The site did not return a page. Please retry.')
    else:
        utils.notify(NAME, 'Could not read the listing. See the Kodi log.')
    utils.eod(cache=False)


def _image(node, url):
    for img in node.nodes('img'):
        for field in ('data-src', 'data-lazy-src', 'data-original', 'data-thumb', 'src',
                      'data-srcset', 'srcset'):
            value = img.attrs.get(field, '').strip()
            if field.endswith('srcset') and value:
                first = value.partition(',')[0].split()
                value = first[0] if first else ''
            target = _link(value, url, image=True)
            if target and not re.search(r'/(?:placeholder|blank|spacer|transparent|lazy)\.', target, re.I):
                return target
    return ''


def _row(card, base):
    # Related image alt text can be the title of the *current* post.
    # Prefer the actual headline and its URL, then the thumbnail's link.
    headline = card.first('xs-related-title', 'entry-title', 'item-title', 'video-title', 'item-head',
                          'wp-block-post-title')
    if not headline:
        headline = next((n for n in card.nodes() if n.tag in ('h2', 'h3')), None)
    anchors = list(card.nodes('a'))
    if headline:
        anchors = list(headline.nodes('a')) + anchors
    url, title, post_id = '', '', ''
    for a in anchors:
        target = _video_url(a.attrs.get('href'), base)
        if not target or (url and url != target):
            continue
        url = target
        post_id = _post_id(a.attrs.get('rel'))
        title = a.attrs.get('title') or a.text()
        if title:
            break
    if not url:
        return
    if not title and headline:
        title = headline.text()
    if not title:
        image = next(card.nodes('img'), None)
        if image:
            title = image.attrs.get('alt') or image.attrs.get('title')
    title = _label(title)
    if not title:
        return
    stamp = card.first('time_dur', 'time-dur', 'duration', 'video-duration', 'video-time')
    duration = DURATION.search(stamp.text()) if stamp else None
    if not post_id:
        match = re.search(r'\bpost-(\d+)\b', card.attrs.get('id', ''))
        post_id = _post_id(match.group(1)) if match else ''
    return title, url, _image(card, base), duration.group() if duration else '', post_id


def _cards(root, url, skip=''):
    seen = {skip.rstrip('/')}

    def visit(node):
        if (node.tag == 'article' or node.has('video-item', 'item-thumbnail', 'xs-related-item',
                'video-card', 'video-block', 'type-post', 'format-video', 'post-item', 'wp-block-post',
                'entry-title', 'video-title', 'xs-related-title') or node.tag in ('h2', 'h3')):
            row = _row(node, url)
            if row:
                key = row[1].rstrip('/')
                if key not in seen:
                    seen.add(key)
                    yield row
                return
        for child in node.children:
            if isinstance(child, _Node):
                yield from visit(child)
    yield from visit(root)


def _term_rows(root, base, key, details=False):
    links = {}
    for a in root.nodes('a'):
        target = _link(a.attrs.get('href'), base)
        path = urllib_parse.urlsplit(target).path.strip('/')
        if not path.startswith(key + '/') or a.has('menu-link'):
            continue
        if details and 'tag' not in a.attrs.get('rel', '').lower().split():
            continue
        name = _label(a.text() or a.attrs.get('title'))
        if name:
            links.setdefault(target, name)
    return links


def _number(url):
    parts = urllib_parse.urlsplit(url)
    match = PAGE_NUMBER.search(parts.path)
    page = match.group(1) if match else urllib_parse.parse_qs(parts.query).get('paged', ['1'])[0]
    return int(page) if page.isdigit() and len(page) <= 8 else 1


def _next(page, url):
    next_url = ''
    label = page.main.first('pages')
    pager = page.main.first('wp-pagenavi', 'pagination', 'nav-links', 'page-numbers')
    number = _number(url) + 1
    for a in page.root.nodes():
        if a.tag not in ('a', 'link'):
            continue
        rel = a.attrs.get('rel', '').lower().split()
        if a.tag == 'link' and 'next' not in rel:
            continue
        tip = a.attrs.get('aria-label') or a.attrs.get('title') or a.attrs.get('label') or a.text()
        if not ('next' in rel or a.has('next', 'nextpostslink', 'next-page') or
                re.fullmatch(r'\s*(?:next(?:\s*page)?|[»›→]+)\s*', tip, re.I)):
            continue
        target = _link(a.attrs.get('href'), url)
        if target and target.rstrip('/') != url.rstrip('/'):
            next_url = target
            break
    if not next_url and pager:
        for a in pager.nodes('a'):
            target = _link(a.attrs.get('href'), url)
            if target and _number(target) == number:
                next_url = target
                break
    if next_url:
        # Some WordPress pagers omit the active search on their next link.
        params = urllib_parse.parse_qs(urllib_parse.urlsplit(url).query)
        if 's' in params and 's' not in urllib_parse.parse_qs(urllib_parse.urlsplit(next_url).query):
            next_url += ('&' if '?' in next_url else '?') + urllib_parse.urlencode({'s': params['s'][0]})
        _next_dir(next_url, 'List', label.text() if label else '')


def _next_dir(url, mode, label='', **kwargs):
    text = 'Next Page...'
    if label:
        text += ' (Currently in {})'.format(label)
    site.add_dir(_white(text), url, mode, _icon('img_next', 'img_cat'), **kwargs)


# This installation advertises wp-json/wp/v2/posts/<id> on its video pages.
# Use its own public collections only when the normal page yields no entries.
# Ask for one extra row: getHtml returns the body without the X-WP-Total header.
def _collection(request, url, route, solve=False, **params):
    path = _origin(url) + 'wp-json/wp/v2/' + route + '?' + urllib_parse.urlencode(params)
    response = request.read(path, 'WordPress ' + route, solve=solve)
    try:
        items = json.loads(response.lstrip('\ufeff \t\r\n'))
    except (TypeError, ValueError):
        return None
    if isinstance(items, list) and all(isinstance(item, dict) for item in items):
        return items


def _post_filter(request, url, solve):
    parsed = urllib_parse.urlsplit(url)
    path = PAGE_NUMBER.sub('/', parsed.path).strip('/')
    search = urllib_parse.parse_qs(parsed.query).get('s')
    if search:
        return {'search': search[0]}
    if not path:
        return {}
    key = path.split('/')[0]
    if path == 'full-movie':
        route = 'categories'
    elif key in REST_TERMS and '/' in path:
        route = REST_TERMS[key]
    else:
        return None
    slug = urllib_parse.unquote(path.split('/')[-1])
    terms = _collection(request, url, route, solve=solve, slug=slug, _fields='id,link')
    for term in terms or []:
        if term.get('id') and _link(term.get('link'), _origin(url)).rstrip('/') == _origin(url).rstrip('/') + '/' + path:
            return {route: term['id']}
    return None


def _wp_listing(request, url, key='', offset=0, solve=True):
    if key:
        route = REST_TERMS[key]
        count = 90
        params = {'hide_empty': 1, 'orderby': 'name', '_fields': 'name,link,count'}
    else:
        route = 'posts'
        count = 64
        params = _post_filter(request, url, solve)
        if params is None:
            return False
        if not offset:
            offset = max(0, _number(url) - 1) * count
        params.update(_embed='wp:featuredmedia,wp:term', _fields='id,link,title,_links,_embedded')
    cache_key = 'listing.' + route + '.' + str(offset) + '.' + url
    records = _recent(url, cache_key, LIST_CACHE_TTL) if not key else None
    if records is None:
        records = _collection(request, url, route, solve=solve, offset=offset, per_page=count + 1, **params)
        if not key and records:
            _remember(url, cache_key, _compact_listing(records), limit=4)
    if records is None:
        utils.kodilog('Perverzija: WordPress {} unavailable'.format(route))
        return False
    seen = set()
    posts = {}
    lookups = {}
    for item in records[:count]:
        target = _link(item.get('link'), _origin(url)) if key else _video_url(item.get('link'), _origin(url))
        if not target or target in seen:
            continue
        if key:
            title = _label(item.get('name'))
            if not title or not urllib_parse.urlsplit(target).path.startswith('/' + key + '/'):
                continue
            if isinstance(item.get('count'), int):
                title += ' ({})'.format(item['count'])
            site.add_dir(_white(title), target, 'List', '')
        else:
            title = item.get('title')
            if isinstance(title, dict):
                title = title.get('rendered')
            if not isinstance(title, str) or not title.strip():
                continue
            embedded = item.get('_embedded')
            media = embedded.get('wp:featuredmedia') if isinstance(embedded, dict) else None
            first = media[0] if isinstance(media, list) and media else None
            image = _link(first.get('source_url'), image=True) if isinstance(first, dict) else ''
            _add_video(_label(title), target, image)
            post_id = _post_id(item.get('id'))
            if post_id:
                posts[target] = post_id
            groups = _embedded_terms(item, target)
            if not groups.get('stars'):
                groups['star_search'] = _star_search(title)
            if groups:
                lookups[target] = groups
        seen.add(target)
    if not seen:
        if not records and 'search' in params:
            utils.notify(NAME, 'No matching videos.')
            return True
        return False
    if len(records) > count:
        _next_dir(url, 'More', section=key or 'posts', page=offset + count)
    _save_posts(url, posts)
    _save_lookups(url, lookups)
    utils.kodilog('Perverzija: WordPress {} returned {} entries'.format(route, len(seen)))
    return True


@site.register()
def More(url, section, page):
    if section not in ('posts', 'stars', 'tag', 'studio') or not _link(url) or not str(page).isdigit():
        utils.eod(cache=False)
        return
    ok = _wp_listing(_Request(), url, '' if section == 'posts' else section, int(page))
    if not ok:
        utils.notify(NAME, 'Unable to load the next page.')
    utils.eod(cache=ok)


def _command(action, mode, url, **params):
    params.update(mode=site.get_full_mode(mode), url=url)
    return '{}({}?{})'.format(action, utils.addon_sys, urllib_parse.urlencode(params))


def _recent_window(url, key):
    window = utils.xbmcgui.Window(10000)
    bucket = 'player' if key == 'player' else 'listing'
    prop = 'EvelK.perverzija.recent.' + bucket + '.' + urllib_parse.urlsplit(_origin(url)).hostname
    values = json.loads(window.getProperty(prop) or '{}')
    return window, prop, values if isinstance(values, dict) else {}


def _recent(url, key, ttl):
    try:
        item = _recent_window(url, key)[2].get(url if key == 'player' else key)
        if item and 0 <= time.time() - item[0] < ttl:
            return item[1]
    except (ValueError, AttributeError, TypeError, RuntimeError, IndexError):
        pass


def _remember(url, key, value, limit):
    try:
        window, prop, values = _recent_window(url, key)
        key = url if key == 'player' else key
        values.pop(key, None)
        if value:
            values[key] = [int(time.time()), value]
        window.setProperty(prop, json.dumps(dict(list(values.items())[-limit:])))
    except (ValueError, AttributeError, TypeError, RuntimeError):
        pass


def _compact_listing(records):
    result = []
    for record in records:
        item = {key: record.get(key) for key in ('id', 'link', 'title')}
        data = record.get('_embedded')
        if isinstance(data, dict):
            media = data.get('wp:featuredmedia')
            terms = data.get('wp:term')
            item['_embedded'] = {
                'wp:featuredmedia': [{'source_url': media[0].get('source_url')}] if
                    isinstance(media, list) and media and isinstance(media[0], dict) else [],
                'wp:term': [[{key: term.get(key) for key in ('link', 'name')}
                             for term in (batch if isinstance(batch, list) else [batch])
                             if isinstance(term, dict)] for batch in terms] if isinstance(terms, list) else [],
            }
        result.append(item)
    return result


def _post_id(value):
    value = str(value)
    return value if re.fullmatch(r'[1-9][0-9]{0,19}', value) else ''


def _post_index(url):
    window = utils.xbmcgui.Window(10000)
    key = 'EvelK.perverzija.posts.' + urllib_parse.urlsplit(url).hostname
    posts = json.loads(window.getProperty(key) or '{}')
    return window, key, posts if isinstance(posts, dict) else {}


def _save_posts(url, updates):
    if updates:
        try:
            window, key, posts = _post_index(url)
            for link, post_id in updates.items():
                posts.pop(link, None)
                posts[link] = post_id
            window.setProperty(key, json.dumps(dict(list(posts.items())[-150:])))
        except (ValueError, RuntimeError, AttributeError):
            pass


def _saved_post(url):
    try:
        return _post_id(_post_index(url)[2].get(url))
    except (ValueError, RuntimeError, AttributeError):
        return ''


def _add_video(title, url, image='', duration=''):
    actions = [
        (_white('Lookup Info'), _command('RunPlugin', 'LookupInfo', url)),
        (_white(RELATED['related']), _command('Container.Update', 'Related', url)),
    ]
    site.add_download_link(_white(title), url, 'Play', image or _icon(), title,
                           noDownload=True, contextm=actions, duration=duration)


@site.register(default_mode=True)
@site1.register(default_mode=True)
def Main(url):
    origin = _base(url)
    site.add_dir(_white('Tags'), origin + 'tags/', 'Tag', _icon('img_tags', 'img_cat'))
    site.add_dir(_white('Studios'), origin + 'studios/', 'Studios', _icon('img_cat'))
    site.add_dir(_white('Stars'), origin + 'stars/', 'Stars', _icon('img_star', 'img_models', 'img_cat'))
    site.add_dir(_white('Full Movies'), origin + 'full-movie/', 'List', _icon('img_movies', 'img_cat'))
    site.add_dir(_white('Search'), origin + '?s=', 'Search', _icon('img_search', 'img_cat'))
    List(origin)


@site.register()
def List(url):
    url = _link(url)
    origin = _base(url)
    if not url:
        utils.eod(cache=False)
        return
    if url == origin + 'page/1/':
        url = origin

    def videos(page):
        root = page.main.first('video-listing-content') or page.main
        return list(_cards(root, url))

    request = _Request()
    cache_key = 'listing.posts.' + str(max(0, _number(url) - 1) * 64) + '.' + url
    if _recent(url, cache_key, LIST_CACHE_TTL) is not None and _wp_listing(request, url):
        utils.eod()
        return
    page, rows = _load(request, url, 'videos', videos)
    if not rows and page.issue != 'no results' and not _wp_listing(request, url):
        if url in request.denied:
            page, rows = _load(request, url, 'videos', videos, solve=not request.spent)
        if not rows and page.issue != 'no results':
            return _failed(page, request)
    if rows:
        utils.kodilog('Perverzija: {} videos'.format(len(rows)))
        for title, target, image, duration, _ in rows:
            _add_video(title, target, image, duration)
        _save_posts(url, {row[1]: row[4] for row in rows if row[4]})
        _next(page, url)
    elif page.issue == 'no results':
        utils.notify(NAME, 'No matching videos.')
    utils.eod()


def _terms(url, key, letter=''):
    url = _link(url)
    if not url:
        return utils.eod(cache=False)
    def directory(page):
        # Studios repeats the same links in a network tree and the A-Z index.
        root = page.index or page.main
        if key == 'stars' and page.index:
            # Use the site's groups rather than create ~13,000 Kodi ListItems at once.
            for group in root.nodes():
                if not group.has('letter-section'):
                    continue
                code = group.attrs.get('id', '').replace('letter-', '')
                if not re.fullmatch('[A-Z_]', code):
                    continue
                if not letter:
                    count = sum(1 for a in group.nodes('a') if '/stars/' in a.attrs.get('href', ''))
                    if count:
                        groups[code] = count
                elif letter == code:
                    return _term_rows(group, url, key)
            if groups:
                return groups
        return _term_rows(root, url, key)

    groups = {}
    request = _Request()
    page, links = _load(request, url, TERMS[key], directory, solve=True)
    if groups:
        for code, count in groups.items():
            title = '{} ({:,})'.format('#' if code == '_' else code, count)
            site.add_dir(_white(title), url, 'Stars', _icon('img_star', 'img_models', 'img_cat'), section=code)
        utils.kodilog('Perverzija: {} Stars in {} groups'.format(sum(groups.values()), len(groups)))
        return utils.eod()
    if not links:
        if not _wp_listing(request, url, key):
            return _failed(page, request)
    else:
        utils.kodilog('Perverzija: {} {}'.format(len(links), TERMS[key]))
    for target, title in links.items():
        site.add_dir(_white(title), target, 'List', '')
    utils.eod()


@site.register()
def Tag(url):
    _terms(url, 'tag')


@site.register()
def Studios(url):
    _terms(url, 'studio')


@site.register()
def Stars(url, section=None):
    _terms(url, 'stars', section or '')


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(_base(url) + '?s=', 'Search')
    else:
        List(_base(url) + '?' + urllib_parse.urlencode({'s': keyword.strip()}))


def _lookup_rows(groups):
    rows = []
    for key, label in TERMS.items():
        links = groups.get(key)
        if links:
            rows.append(('[B]' + label + '[/B]', '', ''))
            rows.extend(('    ' + name, target, '') for target, name in links.items())
        elif key == 'stars' and groups.get('star_search'):
            rows.append(('[B]Stars (search)[/B]', '', ''))
            rows.extend(('    ' + name, name, 'star-search') for name in groups['star_search'])
    return rows


def _star_search(title):
    # The site uses "Studio – Performer(s) – Video". These are search
    # suggestions only; actual star terms take precedence.
    parts = re.split(r'\s+[-–—]\s+', _label(title), maxsplit=2)
    if len(parts) != 3 or not parts[0] or not parts[2]:
        return []
    names = []
    for name in re.split(r'\s+(?:and|&)\s+|,\s*', parts[1], flags=re.I):
        name = name.strip()
        if (2 <= len(name) <= 48 and len(name.split()) <= 5 and
                all(c.isalpha() or c in " .'’-‐" for c in name) and name not in names):
            names.append(name)
    return names[:6]


def _lookup_index(url):
    window = utils.xbmcgui.Window(10000)
    key = 'EvelK.perverzija.lookup.' + urllib_parse.urlsplit(url).hostname
    entries = json.loads(window.getProperty(key) or '{}')
    return window, key, entries if isinstance(entries, dict) else {}


def _save_lookups(url, updates):
    if not updates:
        return
    try:
        window, key, entries = _lookup_index(url)
        now = int(time.time())
        for target, groups in updates.items():
            entries.pop(target, None)
            entries[target] = [now, groups]
        # Keep just over one page of recent entries, without any player URLs.
        window.setProperty(key, json.dumps(dict(list(entries.items())[-80:])))
    except (ValueError, AttributeError, RuntimeError):
        pass


def _cached_lookup(url):
    try:
        item = _lookup_index(url)[2].get(url)
        if item and item[0] + LOOKUP_CACHE_TTL > time.time():
            return _lookup_rows(item[1])
    except (ValueError, TypeError, IndexError, AttributeError, RuntimeError):
        pass
    return []


def _embedded_terms(record, url):
    groups = {}
    data = record.get('_embedded')
    batches = data.get('wp:term') if isinstance(data, dict) else None
    if not isinstance(batches, list):
        return groups
    for batch in batches:
        for term in batch if isinstance(batch, list) else [batch]:
            if not isinstance(term, dict):
                continue
            target = _link(term.get('link'), url)
            parts = urllib_parse.urlsplit(target)
            key, _, term_path = parts.path.strip('/').partition('/')
            name = _label(term.get('name'))
            if key in TERMS and term_path and name and _origin(target) == _origin(url):
                groups.setdefault(key, {})[target] = name
    return groups


def _post_lookup(request, url, solve=False):
    origin = _origin(url)
    parts = urllib_parse.urlsplit(url)
    query_id = _post_id(urllib_parse.parse_qs(parts.query).get('p', [''])[0])
    post_id = query_id or _saved_post(url)
    path = origin + 'wp-json/wp/v2/posts'
    params = {'_embed': 'wp:term', '_fields': 'id,link,title,content.protected,_links,_embedded'}
    if post_id:
        path += '/' + post_id
    else:
        slug = urllib_parse.unquote(parts.path.rstrip('/').rsplit('/', 1)[-1])
        if not slug:
            return [], ''
        params.update(slug=slug, per_page=1)
    endpoint = path + '?' + urllib_parse.urlencode(params)
    try:
        response = json.loads(request.read(endpoint, 'lookup terms', solve=solve).lstrip('\ufeff \t\r\n'))
    except ValueError:
        return [], endpoint
    for record in response if isinstance(response, list) else [response]:
        if not isinstance(record, dict):
            continue
        link = _link(record.get('link'), origin)
        if not link or (post_id and post_id != _post_id(record.get('id'))):
            continue
        if _origin(link) != origin or (not query_id and not _same_post(link, url)):
            continue
        content = record.get('content')
        if isinstance(content, dict) and content.get('protected'):
            continue
        groups = _embedded_terms(record, url)
        title = record.get('title')
        if not groups.get('stars') and isinstance(title, dict):
            groups['star_search'] = _star_search(title.get('rendered'))
            if not groups['star_search']:
                del groups['star_search']
        if groups:
            _save_lookups(url, {url: groups})
            utils.kodilog('Perverzija: Lookup Info loaded {} terms from WordPress'.format(
                sum(len(groups.get(key, ())) for key in TERMS)))
            return _lookup_rows(groups), endpoint
    utils.kodilog('Perverzija: WordPress returned no matching Lookup Info terms')
    return [], endpoint


def _details(page, url):
    tax = page.main.first('item-tax-list', 'video-tax-list')
    groups = {key: _term_rows(tax or page.main, url, key, details=not tax) for key in TERMS}
    rows = _lookup_rows(groups)
    extra = [key for key in ('stars', 'studio') if _related(page.main, key)]
    if extra:
        rows.append(('[B]More Videos[/B]', '', ''))
        rows.extend(('    ' + RELATED[key], url, key) for key in extra)
    return rows


@site.register()
def LookupInfo(url):
    url = _link(url)
    if not url:
        return
    rows = _cached_lookup(url)
    if not rows:
        request = _Request(lookup=True)

        def extract(page):
            return _details(page, url)

        page, rows = _load(request, url, 'lookup', extract)
        if not rows:
            rows, endpoint = _post_lookup(request, url)
            if not rows and endpoint in request.denied:
                rows, _ = _post_lookup(request, url, solve=True)
            elif not rows and url in request.denied:
                page, rows = _load(request, url, 'lookup', extract, solve=True)
            if not rows:
                if request.paused:
                    utils.notify(NAME, 'Lookup Info was blocked. Try again in about a minute.')
                elif page.issue == 'access check' or endpoint in request.denied:
                    utils.notify(NAME, 'The site did not provide video details after the access check.')
                else:
                    utils.notify(NAME, 'No video information available.')
                return
    labels = [row[0] for row in rows]
    while True:
        index = utils.dialog.select(NAME + ' - Lookup Info', labels)
        if not 0 <= index < len(rows):
            return
        _, target, section = rows[index]
        if target:
            if section == 'star-search':
                command = _command('Container.Update', 'Search', _origin(url), keyword=target)
            elif section:
                command = _command('Container.Update', 'Related', target, section=section)
            else:
                command = _command('Container.Update', 'List', target)
            utils.xbmc.executebuiltin(command)
            return


@site.register()
def Lookupinfo(url):
    # Preserve the context action from older cached listings.
    LookupInfo(url)


def _related(root, section):
    groups = False
    for block in root.nodes():
        if not block.has('xs-related-section', 'related-videos', 'related-posts'):
            continue
        groups = True
        heading = next((n.text().lower() for n in block.nodes() if n.tag in ('h2', 'h3', 'h4')), '')
        key = 'studio' if 'studio' in heading else 'stars' if 'star' in heading else 'related'
        if key == section:
            return block.first('xs-related-grid') or block
    if section == 'related' and not groups:
        return root.first('xs-related-grid', 'related-single')


@site.register()
def Related(url, section='related'):
    url = _link(url)
    if not url or section not in RELATED:
        return utils.eod(cache=False)
    _, block = _load(_Request(), url, section, lambda p: _related(p.main, section), solve=True)
    rows = list(_cards(block, url, skip=url)) if block else []
    if not rows:
        utils.notify(NAME, 'No videos available in this section.')
    for title, target, image, duration, _ in rows:
        _add_video(title, target, image, duration)
    _save_posts(url, {row[1]: row[4] for row in rows if row[4]})
    utils.eod(cache=bool(rows))


def _player_link(page, url):
    def frame_url(frame):
        for key in ('data-src', 'data-lazy-src', 'src'):
            value = frame.attrs.get(key, '')
            if '_files/' not in value:
                target = _link(value, url, image=True)
                if target:
                    return target
        return ''

    if page.player:
        for frame in page.player.nodes('iframe'):
            target = frame_url(frame)
            if target:
                return target
    # The site's VideoObject may provide the original URL without a player div.
    return _link(page.embed, url, image=True)


def _is_xtremestream(url):
    host = urllib_parse.urlsplit(url).hostname or ''
    return any(host == domain or host.endswith('.' + domain)
               for domain in ('xtremestream.xyz', 'xtremestream.co'))


def _post_player(request, url, known_id='', solve=False):
    params = {'_fields': 'id,link,content'}
    parts = urllib_parse.urlsplit(url)
    query_id = _post_id(urllib_parse.parse_qs(parts.query).get('p', [''])[0])
    post_id = query_id or known_id
    root = _origin(url) + 'wp-json/wp/v2/posts'
    if post_id:
        api = root + '/' + post_id
    else:
        slug = urllib_parse.unquote(parts.path.rstrip('/').rsplit('/', 1)[-1])
        if not slug:
            return '', '', ''
        api = root
        params.update(slug=slug, per_page=1)
    api += '?' + urllib_parse.urlencode(params)
    try:
        records = json.loads(request.read(api, 'WordPress video', solve=solve).lstrip('\ufeff \t\r\n'))
    except (TypeError, ValueError):
        return '', api, ''
    for record in (records if isinstance(records, list) else [records]):
        if not isinstance(record, dict):
            continue
        link = _link(record.get('link'), _origin(url))
        actual_id = _post_id(record.get('id'))
        if not link or (post_id and actual_id != post_id):
            continue
        if not query_id and not _same_post(link, url):
            continue
        content = record.get('content')
        if isinstance(content, dict) and content.get('protected'):
            continue
        body = _unwrap(content.get('rendered')) if isinstance(content, dict) else ''
        page = _parse(body)
        target = _player_link(page, link)
        if target:
            utils.kodilog('Perverzija: player found in WordPress post')
            return target, api, actual_id
        # WordPress post content may contain the video iframe without theme chrome.
        for frame in page.main.nodes('iframe'):
            target = _link(frame.attrs.get('src') or frame.attrs.get('data-src'), link, image=True)
            if _is_xtremestream(target):
                utils.kodilog('Perverzija: player iframe found in WordPress post')
                return target, api, actual_id
        utils.kodilog('Perverzija: WordPress post returned without a player')
        return '', api, actual_id
    return '', api, ''


def _same_post(left, right):
    a, b = map(urllib_parse.urlsplit, (left, right))
    return a.netloc == b.netloc and a.path.rstrip('/') == b.path.rstrip('/')


def _schema_player(request, url, post_id, solve=False):
    # The site's pages advertise SASWP VideoObject metadata. Its documented
    # REST route can return that metadata if the site has enabled it.
    if not _post_id(post_id):
        return '', ''
    endpoint = _origin(url) + 'wp-json/saswp-output/posts/' + post_id
    source = request.read(endpoint, 'video metadata', solve=solve)
    try:
        data = json.loads(source.lstrip('\ufeff \t\r\n'))
    except ValueError:
        return '', endpoint
    if not isinstance(data, dict) or data.get('status') != 't':
        utils.kodilog('Perverzija: video metadata endpoint did not return a result')
        return '', endpoint
    stack = [data.get('json_ld')]
    while stack:
        entry = stack.pop()
        if isinstance(entry, list):
            stack.extend(entry)
        if not isinstance(entry, dict):
            continue
        if '@graph' in entry:
            stack.append(entry['@graph'])
        kind = entry.get('@type')
        if not (kind == 'VideoObject' or isinstance(kind, list) and 'VideoObject' in kind):
            continue
        canonical = _link(entry.get('url') or entry.get('@id'), _origin(url))
        if not canonical or not _same_post(canonical, url):
            continue
        target = _link(entry.get('embedUrl'), _origin(url), image=True)
        if _is_xtremestream(target):
            utils.kodilog('Perverzija: player found in public video metadata')
            return target, endpoint
    utils.kodilog('Perverzija: public video metadata contained no matching player')
    return '', endpoint


def _find_player(request, url):
    cached = _recent(url, 'player', PLAYER_CACHE_TTL)
    if isinstance(cached, str) and cached and _is_xtremestream(cached):
        utils.kodilog('Perverzija: reusing recent player link')
        return None, cached

    def extract(page):
        return _player_link(page, url)

    page, target = _load(request, url, 'video', extract)
    if target:
        return page, target
    post_id = _saved_post(url)
    target, schema = _schema_player(request, url, post_id)
    if target:
        return page, target
    target, api, actual_id = _post_player(request, url, post_id)
    if target:
        return page, target
    if not schema and actual_id:
        target, schema = _schema_player(request, url, actual_id)
        if target:
            return page, target
    if schema in request.denied:
        target, _ = _schema_player(request, url, post_id or actual_id, solve=True)
    elif url in request.denied:
        # The plain post API may contain only text. If metadata isn't an
        # option, spend the fallback on the page that normally has the player.
        page, target = _load(request, url, 'video', extract, solve=True)
    elif api in request.denied:
        target, _, actual_id = _post_player(request, url, post_id, solve=True)
        if not target and not schema and actual_id:
            target, _ = _schema_player(request, url, actual_id)
    if not target and request.spent and url not in request.responses:
        page, target = _load(request, url, 'video', extract)
    return page, target


@site.register()
def Play(url, name, download=None):
    vp = utils.VideoPlayer(name, download=download, IA_check='skip')
    try:
        url = _link(url)
        if not url:
            raise _PlaybackError('Invalid video link')
        request = _Request(playback=True)
        page, iframeurl = _find_player(request, url)
        if not iframeurl:
            if request.paused:
                raise _PlaybackError('The playback request was denied. Wait about a minute before retrying.')
            if page.issue == 'access check' or url in request.denied:
                raise _PlaybackError('Perverzija denied the video page and no public player was available.')
            raise _PlaybackError('No video player found in the page or public video data')
        if _is_xtremestream(iframeurl):
            vp.progress.update(25, "[CR]Loading video page[CR]")
            iframehtml = _fresh_player_text(iframeurl, url)
            vp.progress.update(50, "[CR]Looking for qualities[CR]")
            videourl = _xtremestream_hls(iframeurl, iframehtml)
            if not videourl or vp.progress.iscanceled():
                return
            vp.progress.update(75, "[CR]Loading selected quality[CR]")
            # These are standard AES-128 HLS playlists supplied by the site's
            # Chromecast API. InputStream Adaptive handles PHP segment/key URLs,
            # decryption, audio and the complete VOD seek timeline directly.
            # A native enabled-state check preserves clear prerequisite errors;
            # Cumination performs the full InputStream Helper setup once below.
            if not utils.xbmc.getCondVisibility('System.AddonIsEnabled(inputstream.adaptive)'):
                raise _PlaybackError('Install and enable InputStream Adaptive for XtremeStream playback')
            vp.IA_check = 'IA'
            _remember(url, 'player', iframeurl, limit=30)
            vp.play_from_direct_link(_hls_play_url(videourl, iframeurl))
        elif vp.resolveurl.HostedMediaFile(iframeurl).valid_url():
            vp.play_from_link_to_resolve(iframeurl)
        else:
            utils.notify('Perverzija', 'This video host is not supported')
    except _PlaybackError as exc:
        _remember(url, 'player', None, limit=30)
        utils.kodilog('Perverzija: ' + str(exc))
        utils.notify('Perverzija', str(exc))
    except Exception as exc:
        _remember(url, 'player', None, limit=30)
        # Do not include live player/signing tokens in the log or notification.
        utils.kodilog('Perverzija playback failed ({})'.format(type(exc).__name__))
        utils.notify('Perverzija', 'Could not load the video stream. Please retry.')
    finally:
        vp.progress.close()


class _PlaybackError(Exception):
    pass


def _fresh_player_text(url, referer, api=False):
    headers = {'User-Agent': utils.USER_AGENT, 'Accept-Encoding': 'identity',
               'Cache-Control': 'no-cache'}
    if api:
        headers['X-XS-P'] = '1'
    # getHtml caches responses; player and cast tokens must be fetched afresh.
    result = utils._getHtml(url, referer, headers=headers)
    # Session initialization can return a binary 16-byte response.
    if isinstance(result, bytes):
        if urllib_parse.parse_qs(urllib_parse.urlsplit(url).query).get('op') == ['key']:
            return result
        return result.decode('utf-8')
    return result


def _xtremestream_hls(iframeurl, iframehtml):
    boot = re.search(r'''\bXSFTK\s*\.\s*boot\s*\(\s*['"]([^'"]+)['"]\s*,\s*['"]([^'"]+)['"]''', iframehtml)
    if boot:
        video_id, video_token = boot.groups()
        api_url = urllib_parse.urljoin(iframeurl, '/player/proto_api.php')
        # XtremeStream only issues a cast playlist after its normal player
        # key and manifest requests establish the playback proof.
        query = {'data': video_id, 'vt': video_token, 'op': 'key'}
        player_key = _fresh_player_text(api_url + '?' + urllib_parse.urlencode(query), iframeurl, api=True)
        if len(player_key) != 16:
            raise _PlaybackError('Unable to initialize the XtremeStream playback session')
        query.update(op='manifest')
        if not _fresh_player_text(api_url + '?' + urllib_parse.urlencode(query), iframeurl):
            raise _PlaybackError('Unable to initialize the XtremeStream playback session')
        query = {'data': video_id, 'vt': video_token, 'op': 'castsign'}
        cast_token = _fresh_player_text(api_url + '?' + urllib_parse.urlencode(query), iframeurl, api=True).strip()
        if not re.fullmatch(r'[A-Za-z0-9_+./=-]{16,512}(?:~(?:\d{1,3}\.){2,3}\d{1,3})?', cast_token):
            raise _PlaybackError('Unable to create the XtremeStream playback session')
        query.update(op='castmaster', ct=cast_token)
        playlist_url = api_url + '?' + urllib_parse.urlencode(query)
    else:
        # Keep older XtremeStream player pages working without indexing an
        # unchecked regex result (the cause of the original IndexError).
        video_id = re.search(r'''\bvar\s+video_id\s*=\s*[`'"]([^`'"]+)''', iframehtml, re.IGNORECASE)
        loader = re.search(r'''\bvar\s+m3u8_loader_url\s*=\s*[`'"]([^`'"]+)''', iframehtml, re.IGNORECASE)
        if not video_id or not loader:
            raise _PlaybackError('Unsupported XtremeStream player layout')
        playlist_url = urllib_parse.urljoin(iframeurl, loader.group(1)) + video_id.group(1)

    playlist = _fresh_player_text(playlist_url, iframeurl)
    if not playlist.lstrip('\ufeff \t\r\n').startswith('#EXTM3U'):
        raise _PlaybackError('XtremeStream did not return a playable HLS playlist')

    # Retain the complete master when it declares separate audio renditions.
    # Selecting only a video child in that case would discard its audio group.
    if re.search(r'^#EXT-X-MEDIA:.*TYPE=AUDIO', playlist, re.IGNORECASE | re.MULTILINE):
        return playlist_url

    links = {}
    stream_info = None
    for line in playlist.splitlines():
        line = line.strip()
        if line.upper().startswith('#EXT-X-STREAM-INF:'):
            stream_info = line
        elif line and not line.startswith('#') and stream_info:
            resolution = re.search(r'RESOLUTION=\d+x(\d+)', stream_info, re.IGNORECASE)
            if resolution:
                links[resolution.group(1)] = urllib_parse.urljoin(playlist_url, line)
            stream_info = None
    if links:
        return utils.prefquality(links, sort_by=lambda x: int(x), reverse=True)
    if '#EXTINF:' in playlist:
        return playlist_url
    raise _PlaybackError('No playable XtremeStream qualities found')


def _hls_play_url(url, referer):
    if urllib_parse.urlsplit(url).scheme not in ('http', 'https') or any(c in url for c in '|\r\n'):
        raise _PlaybackError('Invalid XtremeStream stream URL')
    # The PHP API accepts this filename hint. Cumination uses the .m3u8 marker
    # to configure InputStream Adaptive with the HLS MIME type and headers.
    if '.m3u8' not in url.lower():
        url += ('&' if '?' in url else '?') + 'filename=stream.m3u8'
    headers = {'User-Agent': utils.USER_AGENT, 'Referer': referer}
    return url + '|' + urllib_parse.urlencode(headers)
