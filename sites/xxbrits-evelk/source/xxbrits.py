# -*- coding: utf-8 -*-
"""XXBrits custom provider for Cumination. Author: EvelK. GPL-3.0-or-later."""

import hashlib
import io
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from html.parser import HTMLParser
from urllib import parse, request

import xbmc
import xbmcgui
from resources.lib import utils
from resources.lib.customsite import CustomSite

AUTHOR = 'EvelK'
VERSION = '1.0.1'
SITE_NAME = 'xxbrits_evelk'
BASE = 'https://www.xxbrits.com/'
site = CustomSite(AUTHOR, SITE_NAME)
SORTS = [('Latest', 'post_date'), ('Most Viewed', 'video_viewed'),
         ('Top Rated', 'rating'), ('Longest', 'duration'),
         ('Most Commented', 'most_commented'),
         ('Most Favourited', 'most_favourited')]
VOID = set('area base br col embed hr img input link meta param source track wbr'.split())


class Node:
    def __init__(self, tag='', attrs=()):
        self.tag, self.attrs, self.children = tag, dict(attrs), []

    def has(self, cls):
        return cls in (self.attrs.get('class') or '').split()

    def walk(self, tag=None, cls=None):
        for child in self.children:
            if isinstance(child, Node):
                if (tag is None or child.tag == tag) and (cls is None or child.has(cls)):
                    yield child
                yield from child.walk(tag, cls)

    def first(self, tag=None, cls=None, ident=None):
        return next((n for n in self.walk(tag, cls)
                     if ident is None or n.attrs.get('id') == ident), None)

    def text(self):
        def parts(node):
            for c in node.children:
                if isinstance(c, str):
                    yield c
                elif c.tag not in ('script', 'style'):
                    yield from parts(c)
        return re.sub(r'\s+', ' ', ''.join(parts(self))).strip()


class Document(HTMLParser):
    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.root = Node()
        self.stack = [self.root]
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs)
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


def _url(value, base=BASE):
    value = unescape(value or '').strip().replace('\\/', '/')
    if not value or value.startswith(('#', 'data:', 'javascript:')):
        return ''
    result = parse.urljoin(base, value)
    parts = parse.urlsplit(result)
    if parts.scheme not in ('http', 'https'):
        return ''
    # urllib and Kodi both require non-ASCII image filenames to be escaped.
    path = parse.quote(parts.path, safe="/%:@!$&'()*+,;=-._~")
    query = parse.quote(parts.query, safe="%=&/:?+@!$'()*,-._~;")
    return parse.urlunsplit((parts.scheme, parts.netloc, path, query, parts.fragment))


def _same_site(url):
    return (parse.urlsplit(url).hostname or '').lower() in ('xxbrits.com', 'www.xxbrits.com')


def _headers(referer=BASE, image=False):
    headers = dict(getattr(utils, 'base_hdrs', {}))
    headers['Referer'] = referer
    if image:
        headers['Accept'] = 'image/jpeg,image/png,image/*;q=0.8,*/*;q=0.5'
        # urllib does not decode compressed response bodies automatically.
        headers['Accept-Encoding'] = 'identity'
    return headers


def _notify(message):
    xbmcgui.Dialog().notification('XXBrits', message)


def _html(url):
    try:
        headers = _headers()
        if dict(parse.parse_qsl(parse.urlsplit(url).query)).get('mode') == 'async':
            headers['X-Requested-With'] = 'XMLHttpRequest'
        result = utils.getHtml(url, BASE, headers=headers)
        if isinstance(result, bytes):
            result = result.decode('utf-8', 'replace')
        if not result or ('Site Unavailable' in result and len(result) < 2000):
            raise ValueError('Page unavailable')
        return result
    except Exception as exc:
        utils.kodilog('XXBrits: page request failed ({})'.format(type(exc).__name__))
        _notify('The page could not be loaded. Please try again later.')
        return ''


def _video_block(root, related=False, base=BASE):
    if related:
        preferred = ['list_videos_related_videos_items']
    else:
        parts = parse.urlsplit(base)
        requested = dict(parse.parse_qsl(parts.query)).get('block_id', '')
        preferred = [requested + '_items'] if requested.startswith('list_videos_') else []
        if parts.path in ('', '/'):
            preferred.append('list_videos_most_recent_videos_items')
        elif parts.path.startswith('/latest/'):
            preferred.append('list_videos_latest_videos_list_items')
        else:
            preferred.append('list_videos_common_videos_list_items')
    for ident in preferred:
        block = root.first(ident=ident)
        if block is not None:
            return block, ident[:-6]
    if related:
        return None, ''
    for node in root.walk():
        ident = node.attrs.get('id', '')
        if ident.startswith('list_videos_') and ident.endswith('_items'):
            if 'watched_right_now' not in ident and 'related' not in ident:
                return node, ident[:-6]
    return root, ''


def _image(node, base):
    # The JS WebP variant uses 322x182. The original JPEG variant is 320x180.
    for image in node.walk('img'):
        for attr in ('data-src', 'data-original', 'src', 'data-webp'):
            raw = image.attrs.get(attr) or ''
            if not raw or raw.startswith('data:') or '_files/' in raw:
                continue
            result = _url(raw, base)
            if result:
                return result.replace('/322x182/', '/320x180/')
    return ''


def _videos(root, base, related=False):
    block, block_id = _video_block(root, related, base)
    if block is None:
        return [], ''
    rows, seen = [], set()
    for card in block.walk(cls='th'):
        anchor = card.first('a', 'card-image')
        if anchor is None:
            continue
        url = _url(anchor.attrs.get('href'), base)
        if not _same_site(url) or not re.match(r'^/videos/\d+/', parse.urlsplit(url).path) or url in seen:
            continue
        title = card.first('a', 'title')
        name = (title.text() if title is not None else '') or anchor.attrs.get('title', '')
        if not name:
            continue
        bottom = anchor.first(cls='bottom-panel')
        spans = [n.text() for n in bottom.walk('span')] if bottom is not None else []
        duration = next((s for s in spans if re.fullmatch(r'\d{1,3}:\d{2}(?::\d{2})?', s)), '')
        quality = next((s for s in spans if re.fullmatch(r'(?:HD|FHD|4K|8K|\d{3,4}p)', s, re.I)), '')
        rows.append((name, url, _image(anchor, base), duration, quality))
        seen.add(url)
    return rows, block_id


def _terms(root, base, models=False):
    ident = 'list_models_models_list' if models else 'list_categories_categories_list'
    block = root.first(ident=ident + '_items')
    if block is None:
        return [], ident
    rows, seen = [], set()
    for child in block.children:
        if not isinstance(child, Node):
            continue
        anchor = child if child.tag == 'a' else child.first('a')
        if anchor is None:
            continue
        url = _url(anchor.attrs.get('href'), base)
        path = parse.urlsplit(url).path
        pattern = r'^/(?:pornsstar|pornstar|models|p)/[^/]+/?$' if models else r'^/ct/[^/]+/?$'
        if not _same_site(url) or not re.match(pattern, path) or url in seen:
            continue
        title = anchor.first(cls='title')
        name = anchor.attrs.get('title') or (title.text() if title is not None else '')
        if not name:
            continue
        count = ''
        if models:
            for wrap in anchor.walk(cls='wrap'):
                if any('#icon-video' in (u.attrs.get('xlink:href') or u.attrs.get('href') or '')
                       for u in wrap.walk('use')):
                    span = wrap.first('span')
                    count = span.text() if span is not None else ''
                    break
        else:
            bottom = anchor.first(cls='bottom-panel')
            span = bottom.first('span') if bottom is not None else None
            count = span.text() if span is not None else ''
        rows.append((name, url, _image(anchor, base), count))
        seen.add(url)
    return rows, ident


def _parameters(value):
    return dict(part.split(':', 1) for part in unescape(value or '').split(';') if ':' in part)


def _ajax_url(url, block_id, parameters):
    parts = parse.urlsplit(url)
    query = dict(parse.parse_qsl(parts.query, keep_blank_values=True))
    # Remove pagination from the old state before applying the new state.
    for key in list(query):
        if key in ('mode', 'function', 'block_id', '_') or key.startswith('from'):
            query.pop(key, None)
    query.update({'mode': 'async', 'function': 'get_block', 'block_id': block_id})
    query.update(parameters)
    query['_'] = str(int(time.time() * 1000))
    return parse.urlunsplit((parts.scheme, parts.netloc, parts.path, parse.urlencode(query), ''))


def _page_number(url, block_id=''):
    query = dict(parse.parse_qsl(parse.urlsplit(url).query))
    kind = 'videos' if block_id.startswith('list_videos_') else ('models' if block_id.startswith('list_models_') else 'categories')
    for key in ('from_' + kind, 'from'):
        if query.get(key, '').isdigit():
            return int(query[key])
    for key, value in query.items():
        if key.startswith('from') and value.isdigit():
            return int(value)
    match = re.search(r'/(\d+)/?$', parse.urlsplit(url).path)
    return int(match.group(1)) if match else 1


def _page_target(anchor, url, block_id, parameters):
    native = _url(anchor.attrs.get('href'), url)
    if native and _same_site(native):
        parts = parse.urlsplit(native)
        state = dict(parse.parse_qsl(parse.urlsplit(url).query, keep_blank_values=True))
        for key in list(state):
            if key in ('mode', 'function', 'block_id', '_') or key.startswith('from'):
                state.pop(key, None)
        state.update({key: value for key, value in parse.parse_qsl(parts.query, keep_blank_values=True)
                      if key not in ('mode', 'function', 'block_id', '_')})
        state.update(parameters)
        target = parse.urlunsplit((parts.scheme, parts.netloc, parts.path, parse.urlencode(state), ''))
        default_sort = ('model_viewed' if block_id.startswith('list_models_') else
                        'title' if block_id.startswith('list_categories_') else 'post_date')
        if not state.get('sort_by') or state['sort_by'] == default_sort:
            # Follow the real numbered page for ordinary lists. Some routes
            # return page one when only the async `from` argument changes.
            return target
        # Sorting needs a block request, still sent to the numbered page URL.
        return _ajax_url(target, block_id, state)
    return _ajax_url(url, block_id, parameters)


def _next_page(root, url, block_id):
    candidates = []
    current = _page_number(url, block_id)
    for anchor in root.walk('a'):
        if anchor.attrs.get('data-block-id') != block_id or anchor.has('disabled'):
            continue
        params = _parameters(anchor.attrs.get('data-parameters'))
        pages = [v for k, v in params.items() if k.startswith('from') and v.isdigit()]
        if not pages:
            continue
        number = _page_number('?' + parse.urlencode(params), block_id)
        if number <= current:
            continue
        if 'next' in anchor.text().lower():
            return _page_target(anchor, url, block_id, params), number
        candidates.append((number, anchor, params))
    if candidates:
        number, anchor, params = min(candidates, key=lambda x: x[0])
        return _page_target(anchor, url, block_id, params), number
    # Non-AJAX themes can expose a normal rel=next link instead.
    for anchor in root.walk('a'):
        if 'next' in (anchor.attrs.get('rel') or '').split():
            target = _url(anchor.attrs.get('href'), url)
            if _same_site(target):
                return _page_target(anchor, url, block_id, {}), _page_number(target, block_id)
    return '', 0


def _tags(root, base):
    rows, seen = [], set()
    for block in root.walk(cls='tags-list'):
        for anchor in block.walk('a'):
            url = _url(anchor.attrs.get('href'), base)
            if not _same_site(url) or not re.match(r'^/(?:t|ct)/[^/]+/?$', parse.urlsplit(url).path):
                continue
            name = anchor.text()
            if name and url not in seen:
                rows.append((name, url))
                seen.add(url)
    return sorted(rows, key=lambda row: row[0].casefold())


def _models(root, base):
    rows, seen = [], set()
    for block in root.walk(cls='models-list_video'):
        for anchor in block.walk('a'):
            url = _url(anchor.attrs.get('href'), base)
            if not _same_site(url) or not re.match(r'^/(?:pornsstar|pornstar|models|p)/[^/]+/?$', parse.urlsplit(url).path):
                continue
            name = anchor.text() or anchor.attrs.get('title', '')
            if name and url not in seen:
                rows.append((name, url))
                seen.add(url)
    return sorted(rows, key=lambda row: row[0].casefold())


def _lookup(root, base):
    return ([('Model - ' + name, url) for name, url in _models(root, base)] +
            [('Tag - ' + name, url) for name, url in _tags(root, base)])


def _image_type(data):
    if data.startswith(b'\xff\xd8\xff'):
        return '.jpg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return '.png'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return '.webp'
    if data.startswith((b'GIF87a', b'GIF89a')):
        return '.gif'
    return ''


class ThumbnailCache:
    """Only return a local path after a valid, complete image is on disk."""
    max_age = 7 * 86400

    def __init__(self):
        self.path = os.path.join(utils.profileDir, 'thumbnails', 'xxbrits_evelk')
        try:
            os.makedirs(self.path, exist_ok=True)
            marker = os.path.join(self.path, '.cleaned')
            if not os.path.exists(marker) or time.time() - os.path.getmtime(marker) > 21600:
                for name in os.listdir(self.path):
                    if not re.fullmatch(r'[0-9a-f]{32}\.(?:jpg|png|webp|gif)', name):
                        continue
                    target = os.path.join(self.path, name)
                    if time.time() - os.path.getmtime(target) > self.max_age:
                        try:
                            os.remove(target)
                        except OSError:
                            pass
                with open(marker, 'w'):
                    pass
        except OSError:
            self.path = ''

    def get(self, url):
        if not url:
            return site.image or ''
        fallback = url + '|' + parse.urlencode(_headers(image=True))
        if not self.path:
            return fallback
        stem = os.path.join(self.path, hashlib.sha256(url.encode('utf-8')).hexdigest()[:32])
        for suffix in ('.jpg', '.png', '.webp', '.gif'):
            path = stem + suffix
            try:
                if os.path.getsize(path) and time.time() - os.path.getmtime(path) < self.max_age:
                    return path
            except OSError:
                pass
        temporary = ''
        try:
            with request.urlopen(request.Request(url, headers=_headers(image=True)), timeout=5) as response:
                data = response.read(5 * 1024 * 1024 + 1)
            suffix = _image_type(data)
            if not suffix or len(data) > 5 * 1024 * 1024:
                return fallback
            if suffix == '.webp':
                # Pillow is optional. Correctly named WebP works in Kodi 21 too.
                try:
                    from PIL import Image
                    with Image.open(io.BytesIO(data)) as image:
                        output = io.BytesIO()
                        image.convert('RGB').save(output, 'JPEG', quality=90)
                        data, suffix = output.getvalue(), '.jpg'
                except (ImportError, OSError, ValueError):
                    pass
            path = stem + suffix
            import tempfile
            fd, temporary = tempfile.mkstemp(prefix='thumb-', dir=self.path)
            with os.fdopen(fd, 'wb') as output:
                output.write(data)
            os.replace(temporary, path)
            return path
        except Exception:
            return fallback
        finally:
            if temporary and os.path.exists(temporary):
                try:
                    os.remove(temporary)
                except OSError:
                    pass


def _thumbnails(urls):
    if not urls:
        return []
    cache = ThumbnailCache()
    unique = list(dict.fromkeys(urls))
    with ThreadPoolExecutor(max_workers=6) as pool:
        images = dict(zip(unique, pool.map(cache.get, unique)))
    return [images[url] for url in urls]


def _plugin(mode, url):
    return utils.addon_sys + '?' + parse.urlencode({'mode': site.get_full_mode(mode), 'url': url})


def _context(url):
    return [('Lookup Info', 'RunPlugin({})'.format(_plugin('LookupInfo', url))),
            ('Related Porn Videos', 'RunPlugin({})'.format(_plugin('OpenRelated', url)))]


def _add_videos(rows):
    images = _thumbnails([r[2] for r in rows])
    for row, image in zip(rows, images):
        name, url, _, duration, quality = row
        site.add_download_link(name, url, 'Playvid', image, name,
                               duration=duration, quality=quality, contextm=_context(url))


def _show_videos(url, related=False, filters=False):
    source = _html(url)
    if not source:
        return
    root = Document(source).root
    rows, block_id = _videos(root, url, related)
    if filters and block_id:
        current = dict(parse.parse_qsl(parse.urlsplit(url).query)).get('sort_by', 'post_date')
        label = dict((value, label) for label, value in SORTS).get(current, 'Latest')
        site.add_dir('Filter: ' + label, url, 'Filters', site.img_filters, Folder=False)
    _add_videos(rows)
    if not rows:
        _notify('No related videos found.' if related else 'No videos found on this page.')
    if block_id:
        next_url, number = _next_page(root, url, block_id)
        if next_url:
            site.add_dir('Next Page ({})'.format(number), next_url,
                         'Related' if related else 'List', site.img_next)


@site.register(default_mode=True)
def Main():
    site.add_dir('Videos', BASE + 'latest/', 'List', site.img_movies)
    site.add_dir('Categories', BASE + 'ct/', 'Categories', site.img_cat)
    site.add_dir('Pornstars', BASE + 'p/', 'Pornstars', site.img_models)
    site.add_dir('Search', BASE + 'search/', 'Search', site.img_search)
    _show_videos(BASE)
    utils.eod()


@site.register()
def List(url):
    _show_videos(url, filters=parse.urlsplit(url).path.startswith('/latest/'))
    utils.eod()


@site.register()
def Filters(url):
    current = dict(parse.parse_qsl(parse.urlsplit(url).query)).get('sort_by', 'post_date')
    selected = xbmcgui.Dialog().select('Videos - sort by',
                                      [label for label, _ in SORTS],
                                      preselect=next((i for i, s in enumerate(SORTS) if s[1] == current), 0))
    if selected < 0:
        return
    target = _ajax_url(BASE + 'latest/', 'list_videos_latest_videos_list',
                       {'sort_by': SORTS[selected][1], 'from': '1'})
    xbmc.executebuiltin('Container.Update({})'.format(_plugin('List', target)))


def _show_terms(url, models):
    source = _html(url)
    if source:
        root = Document(source).root
        rows, block_id = _terms(root, url, models)
        images = _thumbnails([row[2] for row in rows])
        for (name, target, _, count), image in zip(rows, images):
            label = '{} ({} videos)'.format(name, count) if count else name
            site.add_dir(label, target, 'List', image)
        if not rows:
            _notify('No pornstars found.' if models else 'No categories found.')
        next_url, number = _next_page(root, url, block_id)
        if next_url:
            site.add_dir('Next Page ({})'.format(number), next_url,
                         'Pornstars' if models else 'Categories', site.img_next)
    utils.eod()


@site.register()
def Categories(url):
    _show_terms(url, False)


@site.register()
def Pornstars(url):
    _show_terms(url, True)


@site.register()
def Search(url, keyword=None):
    if keyword is None:
        site.search_dir(url, 'Search')
    elif keyword.strip():
        List(_search_url(keyword))
    else:
        utils.eod()


def _search_url(keyword):
    # Match the site's KVS form, including doubled literal hyphens and
    # its extra escaping of ampersands and slashes.
    slug = keyword.strip().replace('-', '[dash]')
    slug = re.sub(r' +', '-', slug).replace('?', '')
    slug = slug.replace('&', '%26').replace('/', '%2F').replace('[dash]', '--')
    return BASE + 'search/' + parse.quote(slug, safe="-_.!~*'()") + '/'


@site.register()
def LookupInfo(url):
    source = _html(url)
    if not source:
        return
    rows = _lookup(Document(source).root, url)
    if not rows:
        _notify('No models or tags found for this video.')
        return
    selected = xbmcgui.Dialog().select('Lookup Info', [name for name, _ in rows])
    if selected >= 0:
        xbmc.executebuiltin('Container.Update({})'.format(_plugin('List', rows[selected][1])))


@site.register()
def OpenRelated(url):
    xbmc.executebuiltin('Container.Update({})'.format(_plugin('Related', url)))


@site.register()
def Related(url):
    _show_videos(url, related=True)
    utils.eod()


def _player_sources(source, base):
    block = re.search(r'\b(?:var\s+)?flashvars\s*=\s*\{(.*?)\}\s*;', source, re.S)
    scope = block.group(1) if block else source
    fields = {}
    for match in re.finditer(r'''\b([A-Za-z_$][\w$]*)\s*:\s*(?:'((?:\\.|[^'\\])*)'|"((?:\\.|[^"\\])*)")''', scope, re.S):
        value = match.group(2) if match.group(2) is not None else match.group(3)
        fields[match.group(1)] = unescape(value.replace('\\/', '/').replace('\\\'', "'").replace('\\"', '"'))
    sources = {}
    for key, value in fields.items():
        if not re.fullmatch(r'video(?:_alt)?_url\d*', key):
            continue
        if re.search(r'(?:[?&]login(?:[=&]|$)|/login(?:/|$))', value, re.I):
            continue
        if fields.get(key + '_redirect') == '1':
            continue
        target = value if value.startswith('function/0/') else _url(value, base)
        if not target:
            continue
        label = fields.get(key + '_text', '')
        height = re.search(r'(\d{3,4})', label or fields.get('postfix', ''))
        sources[height.group(1) + 'p' if height else '480p'] = target
    return sources, fields.get('license_code', '')


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    try:
        player.progress.update(20, 'Loading video page')
        source = _html(url)
        if not source:
            return
        sources, license_code = _player_sources(source, url)
        if not sources:
            _notify('No playable video source found.')
            return
        target = utils.prefquality(dict(sources), sort_by=lambda key: int(re.search(r'\d+', key).group()), reverse=True)
        if not target or player.progress.iscanceled():
            return
        if target.startswith('function/0/'):
            if not license_code:
                _notify('The player license code was not found.')
                return
            from resources.lib.decrypters.kvsplayer import kvs_decode
            target = kvs_decode(target, license_code)
        player.progress.update(90, 'Opening video')
        headers = _headers(url)
        media_headers = {key: headers[key] for key in ('User-Agent', 'Referer') if key in headers}
        player.play_from_direct_link(target + '|' + parse.urlencode(media_headers))
    except Exception as exc:
        utils.kodilog('XXBrits: playback failed ({})'.format(type(exc).__name__))
        _notify('The video could not be opened.')
    finally:
        player.progress.close()
