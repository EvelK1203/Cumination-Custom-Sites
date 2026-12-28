# -*- coding: utf-8 -*-
"""Indian Kama Tube custom site for Cumination / Kodi 19+.

Author: EvelK
Version: 1.0.0
Only Python's standard library and Cumination's existing APIs are required.
"""

import hashlib
import json
import os
import re
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, wait
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

import xbmc
import xbmcvfs
from resources.lib import utils
from resources.lib.customsite import CustomSite


site = CustomSite('EvelK', 'indiankamatube')
BASE_URL = 'https://indian.kama.tube/'
TITLE = 'Indian Kama Tube'
VERSION = '1.0.0'
FILTERS = (
    ('Newest', ''),
    ('Most Viewed - Today', 'most-viewed/today'),
    ('Most Viewed - This Week', 'most-viewed/this-week'),
    ('Most Viewed - This Month', 'most-viewed/this-month'),
    ('Most Viewed - All Time', 'most-viewed'),
    ('Recently Viewed', 'recent'),
    ('Top Rated', 'top-rated'),
    ('Most Commented', 'most-commented'),
    ('Longest', 'longest'),
)
IMAGE_EXTENSIONS = ('.jpg', '.png', '.webp', '.gif')


def _white(text):
    return '[COLOR white]{}[/COLOR]'.format(text)


def _log(message):
    utils.kodilog('{} {}: {}'.format(TITLE, VERSION, message))


def _profile_dir():
    path = os.path.join(xbmcvfs.translatePath(utils.profileDir), 'custom_indiankamatube')
    os.makedirs(path, exist_ok=True)
    return path


def _read_filter():
    try:
        with open(os.path.join(_profile_dir(), 'preferences.json'), encoding='utf-8') as stream:
            chosen = json.load(stream).get('filter', '')
        if chosen in dict(FILTERS).values():
            return chosen
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return ''


def _save_filter(chosen):
    path = os.path.join(_profile_dir(), 'preferences.json')
    descriptor, temporary = tempfile.mkstemp(prefix='preferences-', suffix='.tmp', dir=os.path.dirname(path))
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            json.dump({'filter': chosen}, stream)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


class _Element:
    def __init__(self, tag='', attrs=None):
        self.tag = tag
        self.attrs = dict(attrs or ())
        self.children = []

    def has_class(self, name):
        return name in (self.attrs.get('class') or '').split()

    def elements(self, tag=None):
        for child in self.children:
            if isinstance(child, _Element):
                if tag is None or child.tag == tag:
                    yield child
                yield from child.elements(tag)

    def find(self, tag=None, cls=None, attribute=None):
        return next((item for item in self.elements(tag)
                     if (cls is None or item.has_class(cls))
                     and (attribute is None or attribute in item.attrs)), None)

    def text(self):
        return ' '.join(' '.join(child.text() if isinstance(child, _Element) else child
                                 for child in self.children).split())


class _PageParser(HTMLParser):
    VOID_TAGS = frozenset(('area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
                           'link', 'meta', 'param', 'source', 'track', 'wbr'))

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.root = _Element()
        self.stack = [self.root]
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        element = _Element(tag, attrs)
        self.stack[-1].children.append(element)
        if tag not in self.VOID_TAGS:
            self.stack.append(element)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def _document(html):
    return _PageParser(html).root


def _url(value, base=BASE_URL):
    value = unescape(value or '').strip().replace('\\/', '/')
    if not value or value.startswith(('data:', 'blob:', 'javascript:')):
        return ''
    absolute = urljoin(base, value)
    parsed = urlsplit(absolute)
    return absolute if parsed.scheme in ('http', 'https') and parsed.hostname else ''


def _site_url(value, base=BASE_URL):
    absolute = _url(value, base)
    return absolute if urlsplit(absolute).hostname == 'indian.kama.tube' else ''


def _headers(referer=BASE_URL):
    headers = dict(getattr(utils, 'base_hdrs', {}))
    headers['Referer'] = referer
    headers.setdefault('User-Agent', 'Mozilla/5.0')
    # Credentials from other sites must never accompany CDN image requests.
    headers.pop('Cookie', None)
    headers.pop('Authorization', None)
    return headers


def _get_page(url):
    html = utils.getHtml(url, BASE_URL)
    if isinstance(html, bytes):
        html = html.decode('utf-8', 'replace')
    if not isinstance(html, str) or not html.strip():
        raise ValueError('The site returned an empty page.')
    title = re.search(r'<title[^>]*>(.*?)</title>', html, re.I | re.S)
    if title and re.search(r'just a moment|attention required|site unavailable', title.group(1), re.I):
        raise ValueError('The site returned an access or availability page.')
    return _document(html)


def _saved_resource(value):
    return '_files/' in (value or '')


def _image_for(element, page_url):
    image = element.find('img')
    if image:
        for attr in ('data-src', 'data-original', 'src'):
            raw = image.attrs.get(attr, '')
            if raw and not _saved_resource(raw):
                result = _url(raw, page_url)
                if result:
                    return result
        srcset = image.attrs.get('data-srcset') or image.attrs.get('srcset', '')
        if srcset and not _saved_resource(srcset):
            result = _url(srcset.split(',')[-1].strip().split()[0], page_url)
            if result:
                return result
    # Browser Save Page rewrites img URLs; the preview CDN path is preserved.
    # poster.jpg is a single image, unlike the hover-preview sprite sheet.
    thumb = element.find(cls='thumb')
    if thumb:
        preview = _url(thumb.attrs.get('data-preview'), page_url)
        if preview:
            return urljoin(preview, 'poster.jpg')
    return ''


def _parse_videos(document, page_url, related=False):
    main = document.find('main') or document
    if related:
        root = main.find('aside') or main
    else:
        # The homepage also contains teaser and site-wide recently-watched
        # strips. The catalogue itself is the data-recent-target container.
        root = main.find(attribute='data-recent-target') or main
    result, seen = [], set()
    for card in root.elements('article'):
        if not card.has_class('card') or card.has_class('card-soon'):
            continue
        link = next((a for a in card.elements('a')
                     if urlsplit(_site_url(a.attrs.get('href'), page_url)).path.startswith('/v/')), None)
        if link is None:
            continue
        url = _site_url(link.attrs.get('href'), page_url)
        if not url or url in seen:
            continue
        heading, image = card.find('h3'), card.find('img')
        name = heading.text() if heading else (image.attrs.get('alt', '') if image else '')
        if not name:
            continue
        seen.add(url)
        duration = next((span.text() for span in card.elements('span')
                         if span.has_class('badge') and re.fullmatch(r'\d+(?::\d{2}){1,2}', span.text())), '')
        quality = card.find(cls='quality')
        meta = card.find(cls='meta')
        result.append({'name': name, 'url': url, 'image': _image_for(card, page_url),
                       'duration': duration, 'quality': quality.text() if quality else '',
                       'description': '{}[CR]{}'.format(name, meta.text()) if meta else name})
    return result


def _parse_tags(document, page_url, lookup=False):
    main = document.find('main') or document
    root = main.find(cls='taglist') if lookup else main
    if root is None:
        return []
    result, seen = [], set()
    for link in root.elements('a'):
        if not lookup and not link.has_class('tagcard'):
            continue
        url = _site_url(link.attrs.get('href'), page_url)
        if not url or not urlsplit(url).path.startswith('/tag/') or url in seen:
            continue
        label = link.find('strong')
        name = label.text() if label else link.text()
        if not name:
            continue
        seen.add(url)
        count = link.find(cls='n')
        result.append({'name': name, 'url': url, 'count': count.text() if count else '',
                       'image': '' if lookup else _image_for(link, page_url)})
    return sorted(result, key=lambda item: item['name'].casefold())


def _next_page(document, page_url):
    pager = document.find(cls='pager') or document
    candidates = [a.attrs.get('href') for a in pager.elements('a')
                  if 'next' in (a.attrs.get('rel') or '').lower().split()]
    candidates += [link.attrs.get('href') for link in document.elements('link')
                   if 'next' in (link.attrs.get('rel') or '').lower().split()]
    if 'data-next' in pager.attrs:
        candidates.append(pager.attrs['data-next'])
    for raw in candidates:
        url = _site_url(raw, page_url)
        if url and url.rstrip('/') != page_url.rstrip('/'):
            return url
    return ''


def _image_extension(data):
    # Inspect magic bytes. Neither the HTTP Content-Type nor '.jpg' is proof.
    if data.startswith(b'\xff\xd8\xff'):
        return '.jpg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return '.png'
    if len(data) >= 12 and data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return '.webp'
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return '.gif'
    return ''


def _download_thumbnail(url, cache_dir):
    stem = os.path.join(cache_dir, hashlib.sha256(url.encode('utf-8')).hexdigest())
    for extension in IMAGE_EXTENSIONS:
        path = stem + extension
        if os.path.isfile(path):
            return path
    headers = _headers()
    headers['Accept'] = 'image/jpeg,image/png,image/webp,image/*;q=0.8'
    # No browser cookies are required for these public CDN images.
    with urlopen(Request(url, headers=headers), timeout=5) as response:
        data = response.read(3 * 1024 * 1024 + 1)
    extension = _image_extension(data)
    if not extension or len(data) > 3 * 1024 * 1024:
        return ''
    descriptor, temporary = tempfile.mkstemp(prefix='image-', suffix='.tmp', dir=cache_dir)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(data)
        path = stem + extension
        os.replace(temporary, path)
        return path
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


def _thumbnails(items):
    urls = list(dict.fromkeys(item['image'] for item in items if item.get('image')))
    fallback = {url: url + '|' + urlencode(_headers()) for url in urls}
    if not urls:
        return fallback
    try:
        cache_dir = os.path.join(_profile_dir(), 'thumbnails')
        os.makedirs(cache_dir, exist_ok=True)
        cutoff = time.time() - 14 * 86400
        for entry in os.scandir(cache_dir):
            try:
                if entry.is_file() and entry.stat().st_mtime < cutoff:
                    os.remove(entry.path)
            except OSError:
                pass
        pending = []
        for url in urls:
            stem = os.path.join(cache_dir, hashlib.sha256(url.encode('utf-8')).hexdigest())
            cached = next((stem + ext for ext in IMAGE_EXTENSIONS if os.path.isfile(stem + ext)), '')
            if cached:
                fallback[url] = cached
            else:
                pending.append(url)
        if not pending:
            return fallback
        pool = ThreadPoolExecutor(max_workers=8)
        jobs = {pool.submit(_download_thumbnail, url, cache_dir): url for url in pending}
        try:
            complete, unfinished = wait(jobs, timeout=8)
            for job in complete:
                try:
                    path = job.result()
                    if path:
                        fallback[jobs[job]] = path
                except Exception:
                    pass
            for job in unfinished:
                job.cancel()
        finally:
            pool.shutdown(wait=False)
    except Exception as error:
        _log('Thumbnail cache unavailable: {}'.format(type(error).__name__))
    return fallback


def _plugin_url(mode, **parameters):
    parameters['mode'] = site.get_full_mode(mode)
    return sys.argv[0] + '?' + urlencode(parameters)


def _context_menu(url):
    return [(_white('Lookup Info'), 'RunPlugin({})'.format(_plugin_url('LookupInfo', url=url))),
            (_white('Related Porn Videos'), 'Container.Update({})'.format(_plugin_url('Related', url=url)))]


def _show_videos(url, related=False):
    document = _get_page(url)
    videos = _parse_videos(document, url, related)
    thumbnails = _thumbnails(videos)
    for video in videos:
        site.add_download_link(_white(video['name']), video['url'], 'PlayVideo',
                               thumbnails.get(video['image']) or site.image,
                               video['description'], contextm=_context_menu(video['url']),
                               duration=video['duration'], quality=video['quality'])
    next_url = _next_page(document, url) if not related else ''
    if next_url:
        number = re.search(r'/page/(\d+)', next_url)
        label = 'Next Page ({})'.format(number.group(1)) if number else 'Next Page'
        site.add_dir(_white(label), next_url, 'List', site.img_next)
    if not videos:
        utils.notify(TITLE, 'No related videos found.' if related else 'No videos found on this page.')


def _failure(error):
    _log('{}: {}'.format(type(error).__name__, error))
    utils.notify(TITLE, str(error) if isinstance(error, ValueError) else 'Unable to load this page. See the Kodi log.')


@site.register(default_mode=True)
def Main(url=None):
    chosen = _read_filter()
    label = next(name for name, path in FILTERS if path == chosen)
    site.add_dir(_white('Tags'), urljoin(BASE_URL, 'tags'), 'Tags', site.img_tags)
    site.add_dir(_white('Search'), urljoin(BASE_URL, 'search'), 'Search', site.img_search)
    site.add_dir(_white('Filter: ' + label), BASE_URL, 'Filters', site.img_filters, Folder=False)
    try:
        _show_videos(urljoin(BASE_URL, chosen))
    except Exception as error:
        _failure(error)
    utils.eod(cache=False)


@site.register()
def Filters():
    choices = ['Newest', 'Most Viewed', 'Recently Viewed', 'Top Rated', 'Most Commented', 'Longest']
    selected = utils.dialog.select('Front page filter', choices)
    if selected < 0:
        return
    if selected == 1:
        periods = ['Today', 'This Week', 'This Month', 'All Time']
        period = utils.dialog.select('Most Viewed', periods)
        if period < 0:
            return
        label = 'Most Viewed - ' + periods[period]
    else:
        label = choices[selected]
    try:
        _save_filter(dict(FILTERS)[label])
    except OSError as error:
        _failure(error)
        return
    xbmc.executebuiltin('Container.Refresh')


@site.register()
def List(url):
    try:
        _show_videos(url)
    except Exception as error:
        _failure(error)
    utils.eod()


@site.register()
def Tags(url):
    try:
        tags = _parse_tags(_get_page(url), url)
        thumbnails = _thumbnails(tags)
        for tag in tags:
            label = tag['name'] + (' ({})'.format(tag['count']) if tag['count'] else '')
            site.add_dir(_white(label), tag['url'], 'List', thumbnails.get(tag['image']) or site.image)
        if not tags:
            utils.notify(TITLE, 'No tags found on this page.')
    except Exception as error:
        _failure(error)
    utils.eod()


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(url, 'Search')
        return
    List(urljoin(BASE_URL, 'search') + '?' + urlencode({'q': keyword.strip()}))


@site.register()
def LookupInfo(url):
    try:
        tags = _parse_tags(_get_page(url), url, lookup=True)
        if not tags:
            utils.notify(TITLE, 'No tags found for this video.')
            return
        selected = utils.selector('Tags', {tag['name']: tag['url'] for tag in tags}, show_on_one=True)
        if selected:
            xbmc.executebuiltin('Container.Update({})'.format(_plugin_url('List', url=selected)))
    except Exception as error:
        _failure(error)


@site.register()
def Related(url):
    try:
        _show_videos(url, related=True)
    except Exception as error:
        _failure(error)
    utils.eod()


def _stream_sources(document, page_url):
    result = []

    def add(raw):
        if not raw or _saved_resource(raw):
            return
        value = _url(raw, page_url)
        if value and re.search(r'\.(?:m3u8|mp4|mpd)(?:[?#]|$)', value, re.I) and value not in result:
            result.append(value)

    def structured(value):
        if isinstance(value, list):
            for item in value:
                structured(item)
        elif isinstance(value, dict):
            kind = value.get('@type')
            if kind == 'VideoObject' or isinstance(kind, list) and 'VideoObject' in kind:
                add(value.get('contentUrl'))
            if '@graph' in value:
                structured(value['@graph'])

    # JSON-LD survives browser exports and contains the canonical full stream.
    for script in document.elements('script'):
        if (script.attrs.get('type') or '').lower() == 'application/ld+json':
            try:
                raw = ''.join(child for child in script.children if isinstance(child, str))
                structured(json.loads(raw))
            except (ValueError, TypeError):
                continue
    for video in document.elements('video'):
        if video.attrs.get('id') not in (None, 'player'):
            continue
        for source in video.elements('source'):
            add(source.attrs.get('src'))
        add(video.attrs.get('src'))
    return result


@site.register()
def PlayVideo(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    try:
        player.progress.update(25, '[CR]Loading video[CR]')
        sources = _stream_sources(_get_page(url), url)
        if not sources:
            utils.notify(TITLE, 'No playable stream found for this video.')
            return
        # Retain the HLS MASTER, including its audio renditions and seek data.
        # Do not replace it with a muted preview or a video-only child playlist.
        stream = next((source for source in sources if '.m3u8' in urlsplit(source).path), sources[0])
        headers = {'User-Agent': _headers(url)['User-Agent'], 'Referer': url,
                   'Origin': BASE_URL.rstrip('/')}
        player.play_from_direct_link(stream + '|' + urlencode(headers))
    except Exception as error:
        _failure(error)
    finally:
        player.progress.close()
