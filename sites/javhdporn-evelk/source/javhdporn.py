# -*- coding: utf-8 -*-
"""CuMination custom site for JavHD Porn. GPL-3.0-or-later."""

import base64
import hashlib
import json
import os
import re
import threading
import time
from html import unescape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from six.moves import urllib_parse
from kodi_six import xbmc
import requests
from resources.lib import utils
from resources.lib.customsite import CustomSite

AUTHOR = 'EvelK'
NAME = 'javhdporn_evelk'
VERSION = '1.0.11'
site = CustomSite(AUTHOR, NAME)

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:156.0) '
      'Gecko/20100101 Firefox/156.0')


def _attr(fragment, name):
    match = re.search(r'(?<![\w:-]){}\s*=\s*(["\'])(.*?)\1'.format(re.escape(name)),
                      fragment or '', re.I | re.S)
    return unescape(match.group(2)).strip() if match else ''


def _absolute(value, base=None):
    return urllib_parse.urljoin(base or site.url, unescape(value or '').strip())


def _plain(value):
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', unescape(value or ''))).strip()


def _texture_rpc(method, params):
    message = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params})
    reply = json.loads(xbmc.executeJSONRPC(message))
    if 'result' not in reply:
        raise ValueError('Kodi did not complete {}'.format(method))
    return reply['result']


def _refresh_logo():
    """Forget the old thumbnail once per change to the installed logo."""
    path = site.image
    if not path or not os.path.isfile(path):
        return
    marker = path + '.sha256'
    try:
        with open(path, 'rb') as image:
            digest = hashlib.sha256(image.read()).hexdigest()
        try:
            with open(marker, encoding='ascii') as previous:
                if previous.read() == digest:
                    return
        except FileNotFoundError:
            pass
        result = _texture_rpc('Textures.GetTextures', {
            'properties': ['url'],
            'filter': {'field': 'url', 'operator': 'is', 'value': path},
        })
        for texture in result.get('textures', []):
            url = texture.get('url', '')
            if url.startswith('image://'):
                url = urllib_parse.unquote(urllib_parse.urlsplit(url).netloc)
            if os.path.normcase(os.path.normpath(url)) == os.path.normcase(os.path.normpath(path)):
                _texture_rpc('Textures.RemoveTexture', {'textureid': texture['textureid']})
        with open(marker, 'w', encoding='ascii') as refreshed:
            refreshed.write(digest)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        xbmc.log('[JavHD Porn Custom] Logo refresh: {}'.format(exc), xbmc.LOGWARNING)


def _fetch(url, referer=None):
    headers = {'User-Agent': UA, 'Accept-Language': 'en-US,en;q=0.9'}
    if referer:
        headers['Referer'] = referer
    page = utils.getHtml(url, headers=headers)
    if not page or 'Site Unavailable' in page[:400]:
        raise ValueError('Website did not return a video page')
    return page


def _decode64(value):
    raw = value.encode('latin-1') if isinstance(value, str) else value
    return base64.b64decode(raw + b'=' * (-len(raw) % 4))


def _encode64(value):
    raw = value.encode('latin-1') if isinstance(value, str) else value
    return base64.b64encode(raw).decode('ascii')


def _crypt64(payload, key):
    """Decode the site's base64/RC4/base64 envelope."""
    state = list(range(256))
    key = key.encode('latin-1')
    j = 0
    for i in range(256):
        j = (j + state[i] + key[i % len(key)]) % 256
        state[i], state[j] = state[j], state[i]
    i = j = 0
    result = bytearray()
    for byte in _decode64(payload):
        i = (i + 1) % 256
        j = (j + state[i]) % 256
        state[i], state[j] = state[j], state[i]
        result.append(byte ^ state[(state[i] + state[j]) % 256])
    return _decode64(bytes(result)).decode('utf-8')


def _site_decode(video_id, payload, version, request=False):
    salt = ('SyntaxError' if version == '2' else 'QxLUF1bgIAdeQX') if request else '_0x58fe15'
    return _crypt64(payload, _encode64(video_id + salt)[::-1])


def _player_sources(player_html, player_url):
    tag = next((tag for tag in re.findall(r'<[^>]+>', player_html, re.I | re.S)
                if _attr(tag, 'id') == 'jwplayer' and _attr(tag, 'data-config')), '')
    if tag:
        parsed = urllib_parse.urlsplit(player_url)
        seed = parsed.path + ('?' + parsed.query if parsed.query else '')
        encoded_seed = _encode64(seed)
        config = None
        last_error = None
        # The player has used both key windows. A wrong window decrypts to
        # non-base64 bytes and surfaces as an unhelpful "Incorrect padding".
        for start, end in ((6, 22), (4, 20)):
            key = _encode64(encoded_seed[start:end] + '_0x59a0e4')[::-1]
            try:
                config = json.loads(_crypt64(_attr(tag, 'data-config'), key))
                break
            except (ValueError, UnicodeError) as exc:
                last_error = exc
        if config is None:
            raise ValueError('Player config could not be decrypted: {}'.format(last_error))
        sources = config.get('sources') or []
        if not sources and config.get('src'):
            sources = json.loads(_decode64(config['src']).decode('utf-8'))
        if isinstance(sources, dict):
            sources = [sources]
        return sources

    # Older videos use a separate encrypted list rather than JW Player config.
    old = re.search(r'data-fb5c9\s*=\s*["\']([^"\']+)', player_html, re.I)
    if old:
        parsed = urllib_parse.urlsplit(player_url)
        seed = parsed.path + '?' + parsed.query
        key = _encode64(seed)[8:24]
        return json.loads(_crypt64(old.group(1), _encode64(key + '_0x58a0e3')[::-1]))
    raise ValueError('Player config not found')


def _resolve(url):
    page = _fetch(url, site.url)
    video_id = _attr(page, 'data-video-id') or _attr(page, 'video-id')
    encoded = _attr(page, 'data-mpu') or _attr(page, 'mpu-data')
    version = _attr(page, 'data-ver') or '2'
    if not video_id or not encoded:
        raise ValueError('Video token missing from page')
    try:
        request_token = _site_decode(video_id, encoded, version, request=True)
    except (ValueError, UnicodeError) as exc:
        raise ValueError('Video page token could not be decrypted: {}'.format(exc))
    origin = urllib_parse.urlsplit(url).scheme + '://' + urllib_parse.urlsplit(url).netloc
    headers = {'User-Agent': UA, 'Origin': origin, 'Referer': url,
               'X-Requested-With': 'XMLHttpRequest',
               'Accept': 'application/json, text/javascript, */*; q=0.01'}
    payload = {'sources': request_token, 'ver': '2'}
    response = ''
    for endpoint in (_absolute('/api/play/', url), 'https://video.javhdporn.net/api/play/'):
        try:
            response = utils.postHtml(endpoint, form_data=payload, headers=dict(headers))
            data = json.loads(response)
            if data.get('data'):
                break
        except (ValueError, TypeError):
            continue
    else:
        raise ValueError('Playback API returned no player')
    try:
        player_path = _site_decode(video_id, data['data'], str(data.get('ver', version)))
    except (ValueError, UnicodeError) as exc:
        raise ValueError('Playback API token could not be decrypted: {}'.format(exc))
    player_url = _absolute(player_path, url)
    player_page = _fetch(player_url, url)
    sources = _player_sources(player_page, player_url)
    candidates = [s for s in sources if isinstance(s, dict) and s.get('file')]
    if not candidates:
        raise ValueError('Player returned no streams')
    streams = []
    seen = set()
    for source in candidates:
        stream = _absolute(source['file'], player_url)
        if stream.startswith(('http://', 'https://')) and stream not in seen:
            seen.add(stream)
            streams.append(stream)
    # A direct file is usually less fragile than a signed HLS playlist.
    streams.sort(key=lambda stream: 1 if '.m3u8' in stream.lower() else 0)
    if not streams:
        raise ValueError('Player returned no supported streams')
    return streams, player_url


def _transport_stream_offset(prefix):
    """Find MPEG-TS after an image header used by some HLS hosts."""
    limit = max(0, len(prefix) - 376)
    for offset in range(limit):
        if (prefix[offset] == 0x47 and prefix[offset + 188] == 0x47
                and prefix[offset + 376] == 0x47):
            return offset
    return -1


class _HLSProxy(object):
    """Keep CDN requests in one Kodi-side session and relay streams."""

    MEDIA_EXTENSIONS = {'ts', 'mpegts', 'mp4', 'm4s', 'm4a', 'm4v', 'fmp4', 'cmfa',
                        'cmfv', 'aac', 'mp3', 'ac3', 'ec3', 'vtt', 'webvtt'}

    def __init__(self, stream, player_url):
        self.session = requests.Session()
        self.session.headers.update({'User-Agent': UA, 'Accept': '*/*'})
        for cookie in utils.cj:
            try:
                self.session.cookies.set_cookie(cookie)
            except Exception:
                pass
        self.referers = (player_url, 'https://video.javhdporn.net/', site.url)
        self.urls = {'0': (stream, player_url, 'file')}
        self.counter = 0
        self.lock = threading.Lock()
        self.server = None
        self.playlist_root = '.m3u8' in stream.lower()

    def _get(self, url, referer, byte_range=None):
        refs = (referer,) + tuple(r for r in self.referers if r != referer)
        options = [(ref, origin) for ref in refs for origin in (False, True)]
        last = None
        # The working Firefox player sends Origin on Maxstream media requests,
        # but its no-referrer policy omits Referer entirely.
        if urllib_parse.urlsplit(url).netloc.lower().endswith('.maxstream.org'):
            browser_headers = {
                'User-Agent': UA,
                'Accept': '*/*',
                'Accept-Language': 'en-US,en;q=0.9',
                'Origin': 'https://video.javhdporn.net',
                'Sec-Fetch-Dest': 'empty',
                'Sec-Fetch-Mode': 'cors',
                'Sec-Fetch-Site': 'cross-site',
            }
            if byte_range:
                browser_headers['Range'] = byte_range
            try:
                reply = self.session.get(url, headers=browser_headers, stream=True, timeout=20)
                if reply.status_code not in (401, 403):
                    reply.raise_for_status()
                    return reply, 'https://video.javhdporn.net/'
                last = ValueError('HTTP {} from {}'.format(reply.status_code, urllib_parse.urlsplit(url).netloc))
                reply.close()
            except requests.RequestException as exc:
                last = exc
        for ref, origin in options:
            headers = {'Referer': ref}
            if origin:
                headers['Origin'] = urllib_parse.urlsplit(ref).scheme + '://' + urllib_parse.urlsplit(ref).netloc
            if byte_range:
                headers['Range'] = byte_range
            try:
                reply = self.session.get(url, headers=headers, stream=True, timeout=20)
            except requests.RequestException as exc:
                last = exc
                continue
            if reply.status_code not in (403, 401):
                reply.raise_for_status()
                return reply, ref
            last = ValueError('HTTP {} from {}'.format(reply.status_code, urllib_parse.urlsplit(url).netloc))
            reply.close()
        raise last or ValueError('CDN request failed')

    def _route(self, url, referer, kind='asset'):
        extension = urllib_parse.urlsplit(url).path.rpartition('.')[2].lower()
        if extension == 'm3u8':
            kind = 'playlist'
        if kind == 'playlist':
            suffix = '.m3u8'
        elif extension in self.MEDIA_EXTENSIONS:
            suffix = '.' + extension
        elif kind in ('segment', 'byte_range'):
            suffix = '.ts'
        else:
            suffix = ''
        with self.lock:
            self.counter += 1
            key = str(self.counter)
            self.urls[key] = (url, referer, kind)
        return 'http://127.0.0.1:{}/{}{}'.format(self.server.server_port, key, suffix)

    def _playlist(self, body, base, referer):
        lines = []
        kind = 'segment'
        for line in body.decode('utf-8-sig', errors='replace').splitlines():
            line = line.strip()
            if 'URI="' in line:
                uri_kind = ('playlist' if line.startswith(('#EXT-X-MEDIA:', '#EXT-X-I-FRAME-STREAM-INF:'))
                            else 'asset')
                line = re.sub(r'URI="([^"]+)"', lambda m: 'URI="{}"'.format(
                    self._route(_absolute(m.group(1), base), referer, uri_kind)), line)
            if line and not line.startswith('#'):
                line = self._route(_absolute(line, base), referer, kind)
                kind = 'segment'
            elif line.startswith('#EXT-X-STREAM-INF:'):
                kind = 'playlist'
            elif line.startswith('#EXT-X-BYTERANGE:'):
                kind = 'byte_range'
            lines.append(line)
        return ('\n'.join(lines) + '\n').encode('utf-8')

    def start(self):
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_GET(self):
                key = self.path.split('?', 1)[0].strip('/').split('.', 1)[0]
                with proxy.lock:
                    route = proxy.urls.get(key)
                if not route:
                    self.send_error(404)
                    return
                url, referer, kind = route
                byte_range = self.headers.get('Range')
                # FFmpeg probes regular segments with bytes=0-. The wrapped
                # file's offsets do not apply once the image has been removed.
                if kind == 'playlist' or (kind == 'segment' and byte_range == 'bytes=0-'):
                    byte_range = None
                headers_sent = False
                try:
                    reply, actual_referer = proxy._get(url, referer, byte_range)
                    with reply:
                        is_playlist = (kind == 'playlist' or
                                       'mpegurl' in reply.headers.get('Content-Type', '').lower())
                        if is_playlist:
                            original = reply.content
                            if not original.lstrip(b'\xef\xbb\xbf').startswith(b'#EXTM3U'):
                                raise ValueError('CDN returned non-playlist content for {}'.format(
                                    urllib_parse.urlsplit(url).netloc))
                            data = proxy._playlist(original, reply.url or url, actual_referer)
                            self.send_response(200)
                            self.send_header('Content-Type', 'application/vnd.apple.mpegurl')
                            self.send_header('Content-Length', str(len(data)))
                            self.end_headers()
                            headers_sent = True
                            self.wfile.write(data)
                        else:
                            iterator = reply.iter_content(32768)
                            prefix = next(iterator, b'')
                            content_type = reply.headers.get('Content-Type', 'application/octet-stream')
                            # Some hosts prefix TS media with a PNG or GIF header.
                            # The CDN URL need not have an image extension.
                            wrapped_image = (content_type.lower().startswith('image/') or
                                             prefix.startswith((b'\x89PNG\r\n\x1a\n', b'GIF87a', b'GIF89a', b'\xff\xd8')))
                            offset = 0
                            if not byte_range and wrapped_image:
                                while len(prefix) < 262144:
                                    offset = _transport_stream_offset(prefix)
                                    if offset >= 0:
                                        break
                                    chunk = next(iterator, b'')
                                    if not chunk:
                                        break
                                    prefix += chunk
                                offset = _transport_stream_offset(prefix)
                                if offset >= 0:
                                    prefix = prefix[offset:]
                                    content_type = 'video/mp2t'
                                else:
                                    raise ValueError('CDN returned an image without MPEG-TS video from {}'.format(
                                        urllib_parse.urlsplit(url).netloc))
                            self.send_response(reply.status_code)
                            self.send_header('Content-Type', content_type)
                            if not offset and reply.headers.get('Content-Range'):
                                self.send_header('Content-Range', reply.headers['Content-Range'])
                            length = reply.headers.get('Content-Length', '')
                            if length.isdigit() and reply.headers.get('Content-Encoding', 'identity').lower() == 'identity':
                                self.send_header('Content-Length', str(int(length) - offset))
                            self.end_headers()
                            headers_sent = True
                            if prefix:
                                self.wfile.write(prefix)
                            for chunk in iterator:
                                if chunk:
                                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    # Kodi closes probe and seek requests as soon as it has enough data.
                    pass
                except Exception as exc:
                    xbmc.log('[JavHD Porn Custom] HLS relay failed for {}: {}'.format(
                        urllib_parse.urlsplit(url).netloc, exc), xbmc.LOGERROR)
                    if not headers_sent:
                        try:
                            self.send_error(502)
                        except OSError:
                            pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        suffix = 'm3u8' if self.playlist_root else 'mp4'
        return 'http://127.0.0.1:{}/0.{}'.format(self.server.server_port, suffix)

    def check(self):
        """Fail before starting Kodi if the playlist itself is inaccessible."""
        reply, referer = self._get(self.urls['0'][0], self.urls['0'][1])
        with reply:
            path = urllib_parse.urlsplit(self.urls['0'][0]).path.lower()
            content_type = reply.headers.get('Content-Type', '').lower()
            if '.m3u8' in path or path.endswith('.txt') or 'mpegurl' in content_type:
                if not reply.content.lstrip(b'\xef\xbb\xbf').startswith(b'#EXTM3U'):
                    raise ValueError('CDN did not return an HLS playlist')
                self.playlist_root = True
            elif 'text/html' in content_type:
                raise ValueError('CDN returned a web page instead of video')
        self.urls['0'] = (self.urls['0'][0], referer, 'playlist' if self.playlist_root else 'file')

    def wait_and_close(self):
        player = xbmc.Player()
        monitor = xbmc.Monitor()
        try:
            started = False
            deadline = time.time() + 30
            while not monitor.abortRequested():
                if player.isPlayingVideo():
                    started = True
                elif started or time.time() > deadline:
                    break
                if monitor.waitForAbort(0.5):
                    break
        finally:
            self.server.shutdown()
            self.server.server_close()


def _items(page):
    seen = set()
    for block in re.findall(r'<article\b[^>]*>.*?</article>', page, re.I | re.S):
        matches = re.findall(r'<a\b[^>]*>', block, re.I | re.S)
        link = next((_attr(a, 'href') for a in matches if '/video/' in _attr(a, 'href')), '')
        if not link:
            continue
        link = _absolute(link)
        if link in seen:
            continue
        seen.add(link)
        title = next((_attr(a, 'title') for a in matches if _attr(a, 'href') and
                      '/video/' in _attr(a, 'href') and _attr(a, 'title')), '')
        if not title:
            title = _plain(re.search(r'<header\b[^>]*>(.*?)</header>', block, re.I | re.S).group(1)) if re.search(r'<header\b[^>]*>(.*?)</header>', block, re.I | re.S) else ''
        if not title:
            title = link.rstrip('/').split('/')[-1]
        image = ''
        for tag in re.findall(r'<img\b[^>]*>', block, re.I | re.S):
            for field in ('data-lazy-src', 'data-wpsrc', 'data-src', 'data-original', 'src'):
                candidate = _attr(tag, field)
                if candidate and not candidate.startswith('data:'):
                    image = _absolute(candidate)
                    break
            if image:
                break
        duration = re.search(r'class\s*=\s*["\'][^"\']*duration[^"\']*["\'][^>]*>([^<]+)', block, re.I)
        yield _plain(title), link, image, _plain(duration.group(1)) if duration else ''


def _next_url(page, url):
    for tag, label in re.findall(r'(<a\b[^>]*>)(.*?)</a>', page, re.I | re.S):
        href = _attr(tag, 'href')
        if not href:
            continue
        classes = _attr(tag, 'class').lower().split()
        text = _plain(label).lower()
        if 'next' in classes or text in ('next', 'next »', '»', '›'):
            target = _absolute(href, url)
            if target != url:
                return target
    return ''


def _pornstar_items(page, url):
    seen = set()
    for block in re.findall(r'<article\b[^>]*class=["\'][^"\']*\bstar\b[^"\']*["\'][^>]*>.*?</article>',
                            page, re.I | re.S):
        anchor = next((tag for tag in re.findall(r'<a\b[^>]*>', block, re.I | re.S)
                       if '/pornstar/' in _attr(tag, 'href')), '')
        if not anchor:
            continue
        target = _absolute(_attr(anchor, 'href'), url)
        if target in seen or urllib_parse.urlsplit(target).netloc != urllib_parse.urlsplit(site.url).netloc:
            continue
        seen.add(target)
        heading = re.search(r'<span\b[^>]*class=["\'][^"\']*\bcat-title\b[^"\']*["\'][^>]*>(.*?)</span>',
                            block, re.I | re.S)
        name = _plain(heading.group(1)) if heading else (_attr(anchor, 'data-title') or _attr(anchor, 'title'))
        picture = next((tag for tag in re.findall(r'<img\b[^>]*>', block, re.I | re.S)
                        if _attr(tag, 'data-lazy-src') or _attr(tag, 'src')), '')
        image = _absolute(_attr(picture, 'data-lazy-src') or _attr(picture, 'src'), url) if picture else site.img_models
        if name:
            yield name, target, image


def _plugin_url(mode, url):
    return '{}?mode={}&url={}'.format(utils.addon_sys,
                                     urllib_parse.quote_plus(site.get_full_mode(mode)),
                                     urllib_parse.quote_plus(url))


def _lookup_links(page, page_url):
    """Find the actual taxonomy links on a video page, without guessing slugs."""
    groups = {'Pornstars': [], 'Studio': [], 'Tags': []}
    seen = set()
    # Stop at recommendations: their tags and performers belong to other videos.
    related_heading = _related_heading(page)
    details = page[:related_heading.start()] if related_heading else page
    for tag, label in re.findall(r'(<a\b[^>]*>)(.*?)</a>', details, re.I | re.S):
        target = _attr(tag, 'href')
        if not target:
            continue
        path = urllib_parse.urlsplit(_absolute(target, page_url)).path.lower().strip('/')
        group = next((key for prefix, key in (
            ('pornstar/', 'Pornstars'), ('pornstars/', 'Pornstars'),
            ('actress/', 'Pornstars'), ('actor/', 'Pornstars'),
            ('studio/', 'Studio'), ('studios/', 'Studio'),
            ('maker/', 'Studio'), ('label/', 'Studio'),
            ('tag/', 'Tags'), ('tags/', 'Tags'))
            if path.startswith(prefix)), None)
        if not group or path in ('pornstars', 'studios', 'tags'):
            continue
        name = _plain(label) or _attr(tag, 'title')
        absolute = _absolute(target, page_url)
        if name and urllib_parse.urlsplit(absolute).netloc == urllib_parse.urlsplit(site.url).netloc:
            if (group, absolute) not in seen:
                seen.add((group, absolute))
                groups[group].append((name, absolute))
    return groups


def _related_items(page, url):
    heading = _related_heading(page)
    if not heading:
        return []
    section = page[heading.end():]
    footer = re.search(r'<footer\b', section, re.I)
    if footer:
        section = section[:footer.start()]
    return [item for item in _items(section) if item[1].rstrip('/') != url.rstrip('/')]


def _related_heading(page):
    return (re.search(r'<h[1-6]\b[^>]*>(?:(?!</h[1-6]>).)*'
                      r'\b(?:related(?:\s+videos?)?|similar(?:\s+videos?)?|you\s+may\s+also\s+like)\b'
                      r'(?:(?!</h[1-6]>).)*</h[1-6]>', page, re.I | re.S)
            or re.search(r'<(?:section|div)\b[^>]*class=["\'][^"\']*related[^"\']*["\'][^>]*>',
                         page, re.I))


@site.register(default_mode=True)
def Main():
    _refresh_logo()
    site.add_dir('[COLOR white]Categories[/COLOR]', _absolute('/categories/'), 'Categories', site.img_cat)
    site.add_dir('[COLOR white]Pornstars:[/COLOR]', _absolute('/pornstars/'), 'Categories', site.img_models)
    site.add_dir('[COLOR white]Search[/COLOR]', _absolute('/?s='), 'Search', site.img_search)
    List(_absolute('/v3/category/censored/'))


@site.register()
def List(url):
    try:
        page = _fetch(url)
        for title, link, image, duration in _items(page):
            context = ('[COLOR white]Lookup Info[/COLOR]',
                       'RunPlugin({})'.format(_plugin_url('LookupInfo', link)))
            site.add_download_link(title, link, 'Play', image, title,
                                   duration=duration, contextm=context)
        next_url = _next_url(page, url)
        if next_url:
            site.add_dir('[COLOR white]Next Page...[/COLOR]', next_url, 'List', site.img_next)
    except Exception as exc:
        utils.notify('JavHD Porn', 'Listing failed: {}'.format(exc))
    utils.eod()


@site.register()
def Categories(url):
    try:
        page = _fetch(url)
        seen = set()
        is_pornstars = '/pornstars/' in urllib_parse.urlsplit(url).path
        if is_pornstars:
            for name, target, image in _pornstar_items(page, url):
                site.add_dir(name, target, 'List', image)
        else:
            for block in re.findall(r'<article\b[^>]*>.*?</article>', page, re.I | re.S):
                anchors = [a for a in re.findall(r'<a\b[^>]*>', block, re.I | re.S)
                           if _attr(a, 'href')]
                anchor = anchors[0] if anchors else ''
                target = _absolute(_attr(anchor, 'href'), url)
                if target in seen or not anchor:
                    continue
                seen.add(target)
                heading = re.search(r'<h[1-6][^>]*>(.*?)</h[1-6]>', block, re.I | re.S)
                name = _plain(heading.group(1)) if heading else _attr(anchor, 'title')
                if not name:
                    label = re.search(re.escape(anchor) + r'(.*?)</a>', block, re.I | re.S)
                    name = _plain(label.group(1)) if label else ''
                if name:
                    site.add_dir(name, target, 'List', site.img_cat)
        next_url = _next_url(page, url)
        if next_url:
            site.add_dir('[COLOR white]Next Page...[/COLOR]', next_url, 'Categories', site.img_next)
    except Exception as exc:
        utils.notify('JavHD Porn', 'Categories failed: {}'.format(exc))
    utils.eod()


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(url, 'Search')
    else:
        List(_absolute('/?s=' + urllib_parse.quote_plus(keyword), site.url))


@site.register()
def LookupInfo(url):
    try:
        page = _fetch(url, site.url)
        links = _lookup_links(page, url)
        choices = []
        for group, prefix in (('Pornstars', 'Pornstar'), ('Studio', 'Studio'), ('Tags', 'Tag')):
            choices.extend(('{} - {}'.format(prefix, name), target)
                           for name, target in links[group])
        if _related_items(page, url):
            choices.append(('Related videos', url))
        if not choices:
            utils.notify('JavHD Porn', 'No lookup information found for this video')
            return
        selected = utils.dialog.select('Lookup Info', [label for label, _ in choices])
        if selected < 0:
            return
        label, target = choices[selected]
        mode = 'Related' if label == 'Related videos' else 'List'
        xbmc.executebuiltin('Container.Update({})'.format(_plugin_url(mode, target)))
    except Exception as exc:
        utils.notify('JavHD Porn', 'Lookup failed: {}'.format(exc))


@site.register()
def Related(url):
    try:
        for title, link, image, duration in _related_items(_fetch(url, site.url), url):
            context = ('[COLOR white]Lookup Info[/COLOR]',
                       'RunPlugin({})'.format(_plugin_url('LookupInfo', link)))
            site.add_download_link(title, link, 'Play', image, title,
                                   duration=duration, contextm=context)
    except Exception as exc:
        utils.notify('JavHD Porn', 'Related videos failed: {}'.format(exc))
    utils.eod()


@site.register()
def Play(url, name, download=None):
    xbmc.log('[JavHD Porn Custom] v{} playback requested for {}'.format(
        VERSION, urllib_parse.urlsplit(url).path), xbmc.LOGINFO)
    player = utils.VideoPlayer(name, download=download, IA_check='skip')
    proxy = None
    try:
        player.progress.update(30, '[CR]Resolving video[CR]')
        streams, referer = _resolve(url)
        player.progress.update(80, '[CR]Starting stream[CR]')
        if download:
            stream = streams[0]
            player.play_from_direct_link('{}|{}'.format(stream, urllib_parse.urlencode({
                'Referer': referer, 'User-Agent': UA})))
            return
        failures = []
        for stream in streams:
            candidate = _HLSProxy(stream, referer)
            try:
                candidate.check()
                proxy = candidate
                break
            except Exception as exc:
                host = urllib_parse.urlsplit(stream).netloc
                failures.append('{}: {}'.format(host, exc))
                xbmc.log('[JavHD Porn Custom] Candidate {} failed: {}'.format(host, exc), xbmc.LOGWARNING)
        if not proxy:
            raise ValueError('All {} player sources failed ({})'.format(len(streams), '; '.join(failures)))
        xbmc.log('[JavHD Porn Custom] v{} handing {} to Kodi from {}'.format(
            VERSION, 'HLS' if proxy.playlist_root else 'video',
            urllib_parse.urlsplit(proxy.urls['0'][0]).netloc), xbmc.LOGINFO)
        player.play_from_direct_link(proxy.start())
        proxy.wait_and_close()
    except Exception as exc:
        player.progress.close()
        xbmc.log('[JavHD Porn Custom] Playback failed for {}: {}'.format(url, exc), xbmc.LOGERROR)
        utils.notify('JavHD Porn', 'Playback failed: {}'.format(exc))
        if proxy and proxy.server:
            proxy.server.shutdown()
            proxy.server.server_close()
