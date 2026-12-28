# -*- coding: utf-8 -*-
"""NSFW247 custom site for CuMination. Author: EvelK. Version: 1.0.0."""
import hashlib
import json
import os
import re
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener

from kodi_six import xbmc, xbmcgui, xbmcvfs
from resources.lib import basics, utils
from resources.lib.customsite import CustomSite

BASE = 'https://nsfw247.to/'
AUTHOR = 'EvelK'
CUSTOM_NAME = 'nsfw247_evelk'
VERSION = '1.0.0'
MAX_IMAGE_BYTES = 4 * 1024 * 1024
VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link',
        'meta', 'param', 'source', 'track', 'wbr'}
POPULAR = [('Popular Day', BASE + 'popular-day/'),
           ('Popular Week', BASE + 'popular-week/'),
           ('Popular Year', BASE + 'popular-year/')]
CATEGORIES = [('OnlyFans', 'onlyfans'), ('Nudiez', 'nudiez'),
              ('Snapchat', 'snapchat'), ('iWantClips', 'iwantclips'),
              ('ManyVids', 'manyvids'), ('MyDirtyHobby', 'mydirtyhobby'),
              ('Chaturbate', 'chaturbate'), ('MyFreeCams', 'myfreecams'),
              ('Other', 'other')]


def _local(path):
    return getattr(utils, 'TRANSLATEPATH', xbmcvfs.translatePath)(path)


class _NSFW247Site(CustomSite):
    @property
    def image(self):
        # CuMination renames bundled images during custom-site import.
        return _local(os.path.join(basics.customSitesDir,
                                  AUTHOR + '_' + CUSTOM_NAME + '_img.png'))


site = _NSFW247Site(AUTHOR, CUSTOM_NAME)


class _Node:
    def __init__(self, tag='', attrs=None, parent=None):
        self.tag, self.attrs, self.parent = tag, dict(attrs or []), parent
        self.parts = []

    def get(self, key, default=''):
        return self.attrs.get(key, default) or default

    def has_class(self, name):
        return name in self.get('class').split()

    def walk(self, tag=None, cls=None):
        if (tag is None or self.tag == tag) and (cls is None or self.has_class(cls)):
            yield self
        for part in self.parts:
            if isinstance(part, _Node):
                for child in part.walk(tag, cls):
                    yield child

    def text(self, raw=False):
        if not raw and self.tag in ('script', 'style'):
            return ''
        return ' '.join(x.text(raw) if isinstance(x, _Node) else x for x in self.parts)


class _Tree(HTMLParser):
    def __init__(self, markup):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.root = _Node()
        self.stack = [self.root]
        self.feed(markup)
        self.close()

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, attrs, self.stack[-1])
        self.stack[-1].parts.append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        self.stack[-1].parts.append(data)


def _clean(value):
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]*>', '', unescape(value or ''))).strip()


def _url(value, base=BASE):
    value = unescape(value or '').strip().replace('\\/', '/')
    if not value or value.startswith(('#', 'javascript:', 'data:', 'blob:')):
        return ''
    value = urljoin(base, value)
    parsed = urlsplit(value)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        return ''
    # Firefox's saved-page paths are never live media or thumbnails.
    if re.search(r'_files(?:/|$)', unquote(parsed.path), re.I):
        return ''
    return quote(value, safe=':/%?&=+;,@!$()*[]~-._')


def _site_url(value, base=BASE):
    value = _url(value, base)
    return value if urlsplit(value).hostname in ('nsfw247.to', 'www.nsfw247.to') else ''


def _plugin(mode, url='', **kwargs):
    params = {'mode': site.get_full_mode(mode), 'url': url}
    params.update(kwargs)
    return utils.addon_sys + '?' + urlencode(params)


def _headers(referer=BASE, address=''):
    headers = {'User-Agent': getattr(utils, 'USER_AGENT', '') or
               getattr(utils, 'base_hdrs', {}).get('User-Agent', 'Mozilla/5.0'),
               'Referer': referer}
    jar = getattr(utils, 'cj', None)
    if jar is not None and address:
        req = Request(address)
        jar.add_cookie_header(req)
        if req.has_header('Cookie'):
            headers['Cookie'] = req.get_header('Cookie')
    return headers


def _notify(message):
    utils.notify('NSFW 24/7', message)


def _log(action, exc):
    # Never put cookies, media tokens or signed URLs into Kodi logs.
    utils.kodilog('NSFW247 v{}: {} failed ({})'.format(VERSION, action, type(exc).__name__))


def _fetch(url, fresh=False):
    fetch = getattr(utils, '_getHtml', None) if fresh else None
    if fetch is None:
        fetch = utils.getHtml
        if fresh:
            parts = urlsplit(url)
            query = dict(parse_qsl(parts.query, keep_blank_values=True))
            query['_'] = str(int(time.time() * 1000000))
            url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ''))
    markup = fetch(url, referer=BASE, headers={'Referer': BASE})
    if isinstance(markup, bytes):
        markup = markup.decode('utf-8', 'replace')
    if not markup or re.search(r'<(?:title|h1)[^>]*>\s*(?:Site Unavailable|Just a moment)', markup, re.I):
        raise ValueError('Page unavailable')
    return markup


def _page(url):
    try:
        return _Tree(_fetch(url)).root
    except Exception as exc:
        _log('page request', exc)
        _notify('Unable to load this page. Please try again.')
        return None


def _image(node, current):
    attributes = ['data-bttrlazyloading-md-src', 'data-bttrlazyloading-sm-src',
                  'data-bttrlazyloading-lg-src', 'data-original', 'data-lazy-src',
                  'data-src', 'src']
    for image in node.walk('img'):
        for attr in attributes:
            address = _url(image.get(attr), current)
            if address:
                return address
        for attr in ('data-srcset', 'srcset'):
            entries = image.get(attr).split(',')
            for entry in reversed(entries):
                address = _url(entry.strip().split(' ')[0], current)
                if address:
                    return address
    for script in node.walk('noscript'):
        text = unescape(script.text(raw=True))
        if '<img' in text:
            image = _image(_Tree(text).root, current)
            if image:
                return image
    return ''


def _image_type(data):
    if data.startswith(b'\xff\xd8\xff'):
        return 'jpg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'webp'
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return 'gif'
    return ''


def _thumbnail_dir():
    directory = _local(os.path.join(basics.profileDir, 'thumbnails', CUSTOM_NAME))
    os.makedirs(directory, exist_ok=True)
    return directory


def _write_image(path, data):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=os.path.dirname(path), suffix='.tmp',
                                         delete=False) as handle:
            temporary = handle.name
            handle.write(data)
        os.replace(temporary, path)
    finally:
        if temporary and os.path.isfile(temporary):
            os.unlink(temporary)


def _download_image(address, referer):
    headers = _headers(referer)
    headers['Accept'] = 'image/jpeg,image/png,image/webp,image/*;q=0.8'
    jar = getattr(utils, 'cj', None)
    opener = build_opener(HTTPCookieProcessor(jar)) if jar is not None else build_opener()
    with opener.open(Request(address, headers=headers), timeout=6) as response:
        data = response.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES or not _image_type(data):
        raise ValueError('Invalid image response')
    return data


def _cache_image(address, referer):
    try:
        directory = _thumbnail_dir()
        key = hashlib.sha256(address.encode('utf-8')).hexdigest()
        for extension in ('jpg', 'png', 'webp', 'gif'):
            path = os.path.join(directory, key + '.' + extension)
            if os.path.isfile(path) and time.time() - os.path.getmtime(path) < 7 * 86400:
                with open(path, 'rb') as handle:
                    if _image_type(handle.read(16)) == extension:
                        return path, 'cached'
        data = _download_image(address, referer)
        extension = _image_type(data)
        path = os.path.join(directory, key + '.' + extension)
        _write_image(path, data)
        if extension in ('webp', 'gif'):
            # Decode from the *real* format through Kodi's native image VFS.
            # The exported response may be WebP even when its URL says .jpg.
            # Native conversion avoids Pillow/binary add-ons on Fire TV.
            try:
                decoded = xbmcvfs.File('image://' + quote(path, safe='') + '/')
                try:
                    converted = bytes(decoded.readBytes(MAX_IMAGE_BYTES + 1))
                finally:
                    decoded.close()
                converted_type = _image_type(converted)
                if converted_type in ('jpg', 'png') and len(converted) <= MAX_IMAGE_BYTES:
                    output = os.path.join(directory, key + '.' + converted_type)
                    _write_image(output, converted)
                    os.unlink(path)
                    return output, 'converted-' + extension
            except Exception:
                # A correctly named local WebP remains usable if conversion
                # is unavailable on this Kodi build.
                pass
        return path, 'downloaded-' + extension
    except Exception as exc:
        return '', 'failed-' + type(exc).__name__


def _prepare_images(addresses, referer):
    addresses = list(dict.fromkeys(x for x in addresses if x))
    if not addresses:
        return {}
    with ThreadPoolExecutor(max_workers=min(6, len(addresses))) as pool:
        results = list(pool.map(lambda address: _cache_image(address, referer), addresses))
    counts = Counter(status for _, status in results)
    utils.kodilog('NSFW247 v{} thumbnails: {}'.format(
        VERSION, ', '.join('{}={}'.format(k, counts[k]) for k in sorted(counts))))
    try:
        directory = _thumbnail_dir()
        files = [os.path.join(directory, name) for name in os.listdir(directory)
                 if re.fullmatch(r'[0-9a-f]{64}\.(?:jpg|png|webp|gif)', name)]
        if len(files) > 2000:
            for path in sorted(files, key=os.path.getmtime)[:-2000]:
                os.unlink(path)
    except OSError:
        pass
    return {address: path for address, (path, _) in zip(addresses, results) if path}


def _art(address, prepared, referer):
    return prepared.get(address) or (address + '|' + urlencode(_headers(referer)) if address else site.image)


def _main(root):
    return next((n for n in root.walk() if n.get('id') == 'main'), root)


def _videos(root, current, related=False):
    scope = _main(root)
    if related:
        scopes = [n for n in scope.walk() if n.has_class('related-posts') or
                  'related' in n.get('id').lower() or n.has_class('related-videos')]
        if scopes:
            scope = scopes[0]
        # NSFW247's article page holds its related articles in one MIP block.
    result, seen = [], set()
    for card in scope.walk('article', 'thumb'):
        heading = next((n for n in card.walk() if n.tag in ('h2', 'h3', 'h4')), None)
        if heading is None:
            continue
        anchor = next(heading.walk('a'), None)
        if anchor is None:
            continue
        address = _site_url(anchor.get('href'), current)
        if not address or address.rstrip('/') == current.rstrip('/') or address in seen:
            continue
        seen.add(address)
        title = _clean(anchor.text()) or _clean(anchor.get('title'))
        if not title:
            continue
        category = next((_clean(n.text()) for n in card.walk('a', 'theme')), '')
        published = next((_clean(n.text()) for n in card.walk(cls='published')), '')
        result.append({'title': title, 'url': address, 'image': _image(card, current),
                       'description': '\n'.join(x for x in (title, category, published) if x)})
    return result


def _page_number(url):
    match = re.search(r'/(?:page|pages)/(\d+)(?:/|$)', urlsplit(url).path)
    if match:
        return int(match.group(1))
    params = dict(parse_qsl(urlsplit(url).query))
    for key in ('paged', 'page', 'vpage'):
        if params.get(key, '').isdigit():
            return int(params[key])
    return 1


def _next_url(root, current):
    scopes = [n for n in root.walk() if any(
        word in n.get('class').lower() for word in ('pagination', 'page-numbers', 'nav-links'))]
    anchors = [a for scope in scopes for a in scope.walk('a')]
    anchors.extend(a for a in root.walk('a') if 'next' in a.get('rel').lower().split())
    target = _page_number(current) + 1
    candidates = []
    for anchor in anchors:
        address = _site_url(anchor.get('href'), current)
        if not address or address == current:
            continue
        # Follow the site's URL, including the distinct /models/pages/N/ route.
        if _page_number(address) == target:
            return address
        if ('next' in (anchor.get('rel') + ' ' + anchor.get('class') + ' ' +
                       anchor.get('title')).lower() or _clean(anchor.text()) in ('›', '»')):
            candidates.append(address)
    for link in root.walk('link'):
        if link.get('rel').lower() == 'next':
            address = _site_url(link.get('href'), current)
            if address and address != current:
                return address
    if candidates:
        return candidates[0]
    for anchor in _main(root).walk('a'):
        if _clean(anchor.text()).lower() == 'load more':
            address = _site_url(anchor.get('href'), current)
            if address and _page_number(address) == target:
                return address
    return ''


def _add_next(root, current, mode):
    address = _next_url(root, current)
    if address:
        site.add_dir('Next Page', address, mode, site.img_next)


def _add_videos(root, current, related=False, next_mode='List'):
    items = _videos(root, current, related)
    images = _prepare_images([item['image'] for item in items], current)
    for item in items:
        context = [('Lookup Info', 'RunPlugin({})'.format(_plugin('LookupInfo', item['url']))),
                   ('Related Porn Videos', 'Container.Update({})'.format(_plugin('Related', item['url'])))]
        site.add_download_link(item['title'], item['url'], 'Playvid',
                               _art(item['image'], images, current), item['description'],
                               stream=True, contextm=context)
    if not related:
        _add_next(root, current, next_mode)
    if not items:
        _notify('No videos found on this page.')


def _categories(root):
    result, seen = [], set()
    if root is not None:
        for nav in root.walk():
            if nav.tag != 'nav':
                continue
            for anchor in nav.walk('a'):
                address = _site_url(anchor.get('href'))
                if re.fullmatch(r'/category/[^/]+/?', urlsplit(address).path) and address not in seen:
                    label = _clean(anchor.text())
                    if label:
                        seen.add(address)
                        result.append((label, address))
    return result or [(label, BASE + 'category/' + slug + '/') for label, slug in CATEGORIES]


def _model_url(value, current):
    value = _site_url(value, current)
    return value if re.fullmatch(r'/models/(?!pages?/)[^/]+/?', urlsplit(value).path) else ''


def _models(root, current):
    main = _main(root)
    headings = [n for n in main.walk() if n.tag in ('h2', 'h3', 'h4', 'h5', 'h6')]
    anchors = [a for h in headings for a in h.walk('a')] + list(main.walk('a'))
    result, seen = [], set()
    for anchor in anchors:
        address = _model_url(anchor.get('href'), current)
        if not address or address in seen:
            continue
        card = anchor
        parent = anchor.parent
        while parent is not None and parent is not main:
            model_links = {_model_url(a.get('href'), current) for a in parent.walk('a')}
            model_links.discard('')
            if len(model_links) > 1:
                break
            card = parent
            if parent.has_class('pt-cv-content-item') or parent.tag == 'article':
                break
            parent = parent.parent
        title = _clean(anchor.text()) or _clean(anchor.get('title'))
        if not title:
            title = next((_clean(n.get('alt')) for n in card.walk('img') if n.get('alt')), '')
        title = title or unquote(urlsplit(address).path.strip('/').split('/')[-1]).replace('-', ' ').title()
        seen.add(address)
        result.append((title, address, _image(card, current)))
    return result


def _tags(root, current):
    article = next(root.walk('article', 'article-post'), _main(root))
    scopes = list(article.walk(cls='tags')) or [article]
    result, seen = [], set()
    for scope in scopes:
        for anchor in scope.walk('a'):
            address = _site_url(anchor.get('href'), current)
            label = _clean(anchor.text())
            if address and urlsplit(address).path.startswith('/tag/') and address not in seen and label:
                seen.add(address)
                result.append((label, address))
    return result


def _sources(markup, current):
    root = _Tree(markup).root
    trees = [root]
    for node in root.walk('noscript'):
        text = unescape(node.text(raw=True))
        if '<video' in text.lower():
            trees.append(_Tree(text).root)
    result, seen = [], set()

    def add(value, quality=''):
        address = _url(value, current)
        if not address or address in seen or not re.search(r'\.(?:mp4|m3u8|mpd)(?:$|[?])', address, re.I):
            return
        seen.add(address)
        match = re.search(r'(\d{3,4})p?', quality or '')
        result.append((address, int(match.group(1)) if match else 0))

    for tree in trees:
        for video in tree.walk('video'):
            add(video.get('src'))
            for source in video.walk('source'):
                add(source.get('src') or source.get('data-src'),
                    source.get('label') or source.get('data-res') or source.get('size'))
    for script in root.walk('script'):
        if script.get('type') != 'application/ld+json':
            continue
        try:
            data = json.loads(script.text(raw=True))
            objects = data if isinstance(data, list) else [data]
            for obj in list(objects):
                if isinstance(obj, dict):
                    objects.extend(obj.get('@graph', []))
            for obj in objects:
                if isinstance(obj, dict) and obj.get('@type') == 'VideoObject':
                    add(obj.get('contentUrl', ''))
        except (ValueError, TypeError):
            pass
    return result


@site.register(default_mode=True)
def Main(url=None):
    site.add_dir('Categories', BASE, 'Categories', site.img_cat)
    site.add_dir('Models', BASE + 'models/', 'Models', site.img_models)
    site.add_dir('Top Models', BASE + 'top-models/', 'Models', site.img_topcams)
    site.add_dir('Popular', POPULAR[0][1], 'Popular', site.img_movies)
    site.add_dir('Search', BASE, 'Search', site.img_search)
    root = _page(BASE)
    if root is not None:
        _add_videos(root, BASE)
    utils.eod()


@site.register()
def List(url):
    root = _page(url)
    if root is not None:
        _add_videos(root, url)
    utils.eod()


@site.register()
def Categories(url=BASE):
    for label, address in _categories(_page(BASE)):
        site.add_dir(label, address, 'List', site.img_cat)
    utils.eod()


@site.register()
def Models(url):
    root = _page(url)
    if root is not None:
        items = _models(root, url)
        images = _prepare_images([item[2] for item in items], url)
        for label, address, image in items:
            site.add_dir(label, address, 'List', _art(image, images, url))
        _add_next(root, url, 'Models')
        if not items:
            _notify('No models found on this page.')
    utils.eod()


@site.register()
def Popular(url=BASE + 'popular-day/'):
    label = next((label for label, address in POPULAR if urlsplit(url).path.startswith(urlsplit(address).path)), 'Popular Day')
    site.add_dir('Filter: ' + label, url, 'PopularFilter', site.img_filters)
    root = _page(url)
    if root is not None:
        _add_videos(root, url, next_mode='Popular')
    utils.eod()


@site.register()
def PopularFilter(url=BASE + 'popular-day/'):
    selected = xbmcgui.Dialog().select('Popular - Choose period', [label for label, _ in POPULAR])
    Popular(POPULAR[selected][1] if 0 <= selected < len(POPULAR) else url)


@site.register()
def Search(url=BASE, keyword=None):
    if not keyword:
        site.search_dir(BASE, 'Search')
        return
    address = BASE + '?' + urlencode({'s': keyword})
    root = _page(address)
    if root is not None:
        _add_videos(root, address)
    utils.eod()


@site.register()
def LookupInfo(url):
    root = _page(url)
    if root is None:
        return
    items = _tags(root, url)
    if not items:
        _notify('No tags found for this video.')
        return
    selected = xbmcgui.Dialog().select('Lookup Info - Tags', [label for label, _ in items])
    if 0 <= selected < len(items):
        xbmc.executebuiltin('Container.Update({})'.format(_plugin('List', items[selected][1])))


@site.register()
def Related(url):
    root = _page(url)
    if root is not None:
        _add_videos(root, url, related=True)
    utils.eod()


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    closed = False
    try:
        player.progress.update(25, '[CR]Loading video page[CR]')
        sources = _sources(_fetch(url, fresh=True), url)
        if player.progress.iscanceled():
            return
        if not sources:
            _notify('No playable source found for this video.')
            return
        player.progress.close()
        closed = True
        qualities = {str(quality): address for address, quality in sources}
        address = utils.prefquality(qualities.copy())
        if not address:
            return
        headers = _headers(url, address)
        adaptive = bool(re.search(r'\.(?:m3u8|mpd)(?:$|[?])', address, re.I))
        utils.playvid(address + '|' + urlencode(headers), name, download,
                      IA_check='check' if adaptive else 'skip')
    except Exception as exc:
        _log('playback', exc)
        _notify('Unable to play this video. Please try again.')
    finally:
        if not closed:
            player.progress.close()
