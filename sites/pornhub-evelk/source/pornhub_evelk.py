# -*- coding: utf-8 -*-
"""Pornhub custom site for Cumination. Author: EvelK. Version: 1.1.8.

Based on Cumination's Pornhub integration (Whitecream, anton40 and Team
Cumination). Distributed under GPL-3.0-or-later; see LICENSE.txt.
"""

import hashlib
import json
import os
import re
import secrets
import sqlite3
import ssl
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from html import unescape
from html.parser import HTMLParser
from http.client import HTTPException, HTTPSConnection
from http.cookiejar import Cookie, CookieJar, DefaultCookiePolicy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socket import timeout as SocketTimeout
from urllib.error import HTTPError
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen, build_opener, HTTPCookieProcessor, HTTPSHandler
from urllib.request import HTTPRedirectHandler

import xbmc
import xbmcgui


def _browser_domain(domain):
    host = domain.lower().lstrip('.')
    return bool(re.fullmatch(r'(?:[a-z0-9-]+\.)*(?:pornhub|phncdn)\.com', host))


class _BrowserCookiePolicy(DefaultCookiePolicy):
    def __init__(self):
        super().__init__(strict_ns_domain=self.DomainStrictNonDomain)

    def set_ok(self, cookie, request):
        return (request.type == 'https' and _browser_domain(cookie.domain)
                and super().set_ok(cookie, request))

    def return_ok(self, cookie, request):
        return request.type == 'https' and super().return_ok(cookie, request)


class _RelayHandler(BaseHTTPRequestHandler):
    """Loopback transport for HLS, using the validated Python HTTP identity."""
    protocol_version = 'HTTP/1.0'

    def log_message(self, *arguments):
        pass

    def _allowed(self, url):
        parts = urlsplit(url)
        host = parts.hostname or ''
        return parts.scheme == 'https' and (host == self.server.origin_host or
                                            host == 'phncdn.com' or host.endswith('.phncdn.com'))

    def _route(self, url):
        return self.server.local_base + 'fetch?u=' + quote(url, safe='')

    def _rewrite(self, data, base):
        lines = []
        for line in data.decode('utf-8', 'replace').splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith('#'):
                target = urljoin(base, stripped)
                line = self._route(target) if self._allowed(target) else line
            elif 'URI="' in line:
                def replace(match):
                    target = urljoin(base, match.group(1))
                    return 'URI="{}"'.format(self._route(target) if self._allowed(target) else match.group(1))
                line = re.sub(r'URI="([^"]+)"', replace, line)
            lines.append(line)
        return ('\n'.join(lines) + '\n').encode('utf-8')

    def _send_manifest(self, data, base, head):
        payload = self._rewrite(data, base)
        self.send_response(200)
        self.send_header('Content-Type', 'application/vnd.apple.mpegurl')
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        if not head:
            self.wfile.write(payload)

    def _serve(self, head=False):
        parts = urlsplit(self.path)
        prefix = '/' + self.server.nonce + '/'
        if not parts.path.startswith(prefix):
            self.send_error(404)
            return
        if parts.path == prefix + 'master.m3u8':
            target = self.server.origin
        elif parts.path == prefix + 'fetch':
            target = dict(parse_qsl(parts.query)).get('u', '')
        else:
            self.send_error(404)
            return
        if not self._allowed(target):
            self.send_error(403)
            return
        self.server.last_activity = time.monotonic()
        self.server.requested = True
        cached = self.server.manifests.get(target)
        if cached:
            try:
                self._send_manifest(cached[0], cached[1], head)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        headers = dict(self.server.headers)
        headers['Accept-Encoding'] = 'identity'
        if self.headers.get('Range'):
            headers['Range'] = self.headers['Range']
        for attempt in (1, 2):
            response = None
            started = False
            try:
                response = self.server.opener.open(Request(target, headers=headers), timeout=12)
                final = response.geturl()
                content_type = response.headers.get('Content-Type', '').lower()
                if '.m3u8' in urlsplit(final).path.lower() or 'mpegurl' in content_type:
                    data = response.read(2 * 1024 * 1024)
                    if not data.lstrip().startswith(b'#EXTM3U'):
                        raise ValueError('Invalid HLS response')
                    if len(self.server.manifests) < 24:
                        self.server.manifests[target] = (data, final)
                    self._send_manifest(data, final, head)
                    return
                self.send_response(response.getcode())
                for name in ('Content-Type', 'Content-Length', 'Content-Range', 'Accept-Ranges'):
                    value = response.headers.get(name)
                    if value is not None:
                        self.send_header(name, value)
                self.end_headers()
                started = True
                if not head:
                    while True:
                        chunk = response.read(65536)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        self.server.last_activity = time.monotonic()
                return
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as error:
                if started:
                    return
                status = getattr(error, 'code', 0)
                if attempt == 2 or status in (401, 403, 404):
                    getattr(xbmc, 'log', lambda *args: None)(
                        'Pornhub HLS relay: upstream failed status={} host={} error={}'.format(
                            status or 502, urlsplit(target).hostname, type(error).__name__),
                        getattr(xbmc, 'LOGINFO', 1))
                    self.send_error(status if 400 <= status <= 599 else 502)
                    return
            finally:
                if response is not None:
                    response.close()

    def do_GET(self):
        self._serve()

    def do_HEAD(self):
        self._serve(head=True)


def _relay_server(config):
    server = ThreadingHTTPServer(('127.0.0.1', 0), _RelayHandler)
    server.daemon_threads = True
    server.nonce = config['nonce']
    server.origin = config['url']
    server.origin_host = urlsplit(config['url']).hostname
    server.headers = config['headers']
    server.local_base = 'http://127.0.0.1:{}/{}/'.format(server.server_port, server.nonce)
    server.last_activity = time.monotonic()
    server.requested = False
    server.manifests = {url: (value.encode('utf-8'), url)
                        for url, value in config.get('manifests', {}).items()}
    jar = CookieJar(_BrowserCookiePolicy()) if config.get('browser_session') else CookieJar()
    for value in config.get('cookies', []):
        try:
            jar.set_cookie(Cookie(0, value['name'], value['value'], None, False,
                                  value['domain'], value.get('domain_specified', True),
                                  value['domain'].startswith('.'), value.get('path', '/'), True,
                                  value.get('secure', True), value.get('expires'), False,
                                  None, None, {}, False))
        except (ValueError, KeyError, TypeError):
            continue
    context = ssl.create_default_context() if config.get('verify_ssl', True) else ssl._create_unverified_context()
    server.opener = build_opener(HTTPCookieProcessor(jar), HTTPSHandler(context=context))
    return server


def _run_relay(config_path):
    ready_path = config_path + '.ready'
    server = None
    try:
        with open(config_path, encoding='utf-8') as handle:
            config = json.load(handle)
        server = _relay_server(config)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        with open(ready_path + '.tmp', 'w', encoding='utf-8') as handle:
            json.dump({'url': server.local_base + 'master.m3u8'}, handle)
        os.replace(ready_path + '.tmp', ready_path)
        monitor, player = xbmc.Monitor(), xbmc.Player()
        began, played = time.monotonic(), False
        while not monitor.abortRequested() and time.monotonic() - began < 21600:
            try:
                playing = player.isPlaying() and player.getPlayingFile().startswith(server.local_base)
            except Exception:
                playing = False
            played = played or playing
            idle = time.monotonic() - server.last_activity
            if not playing and idle > (8 if played else 60):
                break
            monitor.waitForAbort(0.5)
    except Exception as error:
        getattr(xbmc, 'log', lambda *args: None)(
            'Pornhub HLS relay: service failed error=' + type(error).__name__,
            getattr(xbmc, 'LOGERROR', 3))
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        for path in (ready_path, ready_path + '.tmp', config_path):
            try:
                os.remove(path)
            except OSError:
                pass


# RunScript starts an independent Kodi invoker. It must enter the relay before
# importing Cumination's addon-context-dependent modules.
if __name__ == '__main__' and len(sys.argv) > 2 and sys.argv[1] == '--pornhub-relay':
    _run_relay(sys.argv[2])
    raise SystemExit(0)

from resources.lib import utils
from resources.lib.customsite import CustomSite


site = CustomSite('EvelK', 'pornhub_evelk')
BASE = 'https://www.pornhub.com/'
VERSION = '1.1.8'
COOKIE = 'accessAgeDisclaimerPH=1; accessAgeDisclaimerUK=1'
PREFIX = 'pornhub_evelk'
_STATE = None
_LOCK = threading.Lock()
_SESSION_CACHE = (None, None)
_SESSION_LIMIT = 256 * 1024
_VOID = frozenset(('area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
                   'link', 'meta', 'param', 'source', 'track', 'wbr'))

ORIENTATIONS = [('Straight', ''), ('Trans', 'transgender'),
                ('Gay', 'gayporn'), ('Sapphic (Beta)', 'lesbian')]
PRODUCTIONS = [('All', ''), ('Professional', 'professional'), ('Homemade', 'homemade')]
SORTS = [('Most Relevant', ''), ('Most Recent', 'cm'), ('Most Viewed', 'mv'),
         ('Top Rated', 'tr'), ('Longest', 'lg')]
POPULAR_SORTS = [('Top Rated', 'tr'), ('Most Viewed', 'mv'), ('Hottest', 'ht'),
                 ('Most Recent', 'cm'), ('Longest', 'lg'), ('Featured Recently', '')]
TIMES = [('All Time', 'a'), ('Daily', 't'), ('Weekly', 'w'), ('Monthly', 'm'), ('Yearly', 'y')]
CATEGORY_ORIENTATIONS = [('Straight', ''), ('Gay', 'gay/'), ('Sapphic', 'lesbian/')]
LANGUAGES = [('English', 'www'), ('Deutsch', 'de'), ('Français', 'fr'),
             ('Italiano', 'it'), ('Português', 'pt'), ('Español', 'es'),
             ('Русский', 'rt'), ('Polski', 'pl'), ('日本語', 'jp'),
             ('Nederlands', 'nl'), ('Filipino', 'fil'), ('العربية', 'ar'),
             ('Čeština', 'cz'), ('简体中文', 'cn')]
PERFORMER_SORTS = [('Most Popular', ''), ('Most Viewed', 'mv'), ('Top Trending', 't'),
                   ('Most Subscribed', 'ms'), ('Alphabetical', 'a'),
                   ('No. Of Videos', 'nv'), ('Random', 'r')]
PERFORMER_KINDS = [('Pornstars and Models', ''), ('Amateur Models', 'amateur'), ('Pornstars', 'pornstar')]
PERFORMER_TIMES = [('Weekly', 'w'), ('Monthly', ''), ('Yearly', 'a')]
ETHNICITIES = [('All', ''), ('Asian', 'asian'), ('Black', 'black'), ('Indian', 'indian'),
               ('Latin', 'latin'), ('Middle Eastern', 'middle eastern'), ('Mixed', 'mixed'),
               ('White', 'white'), ('Other', 'other')]
PERFORMER_TYPES = [('All', ''), ('Male', 'male'), ('Female', 'female'),
                   ('Trans Woman', 'm2f'), ('Trans Man', 'f2m')]
CHANNEL_SORTS = [('Most Popular', 'rk'), ('Trending', 'tr'), ('Most Recent', 'mr')]
LETTERS = [('All', '')] + [(c, c) for c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'] + [('0–9', '0-9')]
PLAYLIST_ORIENTATIONS = [('Straight', ''), ('Gay', 'gay/'), ('Sapphic', 'lesbian/'), ('Trans', 'transgender/')]
PLAYLIST_SORTS = [('Most Viewed', 'mv'), ('Top Rated', 'tr'), ('Most Recent', 'mr')]
PLAYLIST_TIMES = [('Daily', 't'), ('Weekly', 'w'), ('Monthly', 'm'), ('All Time', 'a')]

FILTERS = {
    'orientation': ('Orientation', ORIENTATIONS, 'Straight'),
    'production': ('Production', PRODUCTIONS, 'All'),
    'sort': ('Sort by', SORTS, 'Most Relevant'),
    'category_orientation': ('Orientation', CATEGORY_ORIENTATIONS, 'Straight'),
    'language': ('Language', LANGUAGES, 'English'),
    'performer_sort': ('Popularity', PERFORMER_SORTS, 'Most Popular'),
    'performer_kind': ('Pornstars and Models', PERFORMER_KINDS, 'Pornstars and Models'),
    'performer_time': ('Timeframe', PERFORMER_TIMES, 'Monthly'),
    'ethnicity': ('Ethnicity', ETHNICITIES, 'All'),
    'performer_type': ('Type', PERFORMER_TYPES, 'All'),
    'channel_sort': ('Popularity', CHANNEL_SORTS, 'Most Popular'),
    'channel_letter': ('A–Z', LETTERS, 'All'),
    'playlist_orientation': ('Orientation', PLAYLIST_ORIENTATIONS, 'Straight'),
    'playlist_sort': ('Popularity', PLAYLIST_SORTS, 'Most Viewed'),
    'playlist_time': ('Timeframe', PLAYLIST_TIMES, 'Monthly'),
    'homemade_sort': ('Popularity', POPULAR_SORTS, 'Top Rated'),
    'homemade_time': ('Timeframe', TIMES, 'Monthly'),
}

# Populated from the supplied page's category checkboxes at build time.
INCLUDED_CATEGORIES = [{'id': '37', 'label': '18-25', 'slug': '18-25'}, {'id': '105', 'label': '60FPS', 'slug': '60fps-1'}, {'id': '3', 'label': 'Amateur', 'slug': 'amateur'}, {'id': '35', 'label': 'Anal', 'slug': 'anal'}, {'id': '98', 'label': 'Arab', 'slug': 'arab'}, {'id': '1', 'label': 'Asian', 'slug': 'asian'}, {'id': '6', 'label': 'BBW', 'slug': 'bbw'}, {'id': '5', 'label': 'Babe', 'slug': 'babe'}, {'id': '89', 'label': 'Babysitter (18+)', 'slug': 'babysitter-18'}, {'id': '141', 'label': 'Behind The Scenes', 'slug': 'behind-the-scenes'}, {'id': '4', 'label': 'Big Ass', 'slug': 'big-ass'}, {'id': '7', 'label': 'Big Dick', 'slug': 'big-dick'}, {'id': '8', 'label': 'Big Tits', 'slug': 'big-tits'}, {'id': '76', 'label': 'Bisexual Male', 'slug': 'bisexual-male'}, {'id': '9', 'label': 'Blonde', 'slug': 'blonde'}, {'id': '13', 'label': 'Blowjob', 'slug': 'blowjob'}, {'id': '10', 'label': 'Bondage', 'slug': 'bondage'}, {'id': '102', 'label': 'Brazilian', 'slug': 'brazilian'}, {'id': '96', 'label': 'British', 'slug': 'british'}, {'id': '11', 'label': 'Brunette', 'slug': 'brunette'}, {'id': '14', 'label': 'Bukkake', 'slug': 'bukkake'}, {'id': '86', 'label': 'Cartoon', 'slug': 'cartoon'}, {'id': '712', 'label': 'Uncensored', 'slug': 'uncensored'}, {'id': '90', 'label': 'Casting', 'slug': 'casting'}, {'id': '12', 'label': 'Celebrity', 'slug': 'celebrity'}, {'id': '732', 'label': 'Closed Captions', 'slug': 'closed-captions'}, {'id': '79', 'label': 'College (18+)', 'slug': 'college-18-1'}, {'id': '57', 'label': 'Compilation', 'slug': 'compilation'}, {'id': '241', 'label': 'Cosplay', 'slug': 'cosplay'}, {'id': '15', 'label': 'Creampie', 'slug': 'creampie'}, {'id': '242', 'label': 'Cuckold', 'slug': 'cuckold'}, {'id': '16', 'label': 'Cumshot', 'slug': 'cumshot'}, {'id': '100', 'label': 'Czech', 'slug': 'czech'}, {'id': '231', 'label': 'Described Video', 'slug': 'described-video'}, {'id': '72', 'label': 'Double Penetration', 'slug': 'double-penetration'}, {'id': '17', 'label': 'Ebony', 'slug': 'ebony'}, {'id': '55', 'label': 'Euro', 'slug': 'euro'}, {'id': '115', 'label': 'Exclusive', 'slug': 'exclusive'}, {'id': '93', 'label': 'Feet', 'slug': 'feet'}, {'id': '502', 'label': 'Female Orgasm', 'slug': 'female-orgasm'}, {'id': '18', 'label': 'Fetish', 'slug': 'fetish'}, {'id': '592', 'label': 'Fingering', 'slug': 'fingering'}, {'id': '19', 'label': 'Fisting', 'slug': 'fisting'}, {'id': '94', 'label': 'French', 'slug': 'french'}, {'id': '32', 'label': 'Funny', 'slug': 'funny'}, {'id': '881', 'label': 'Gaming', 'slug': 'gaming'}, {'id': '80', 'label': 'Gangbang', 'slug': 'gangbang'}, {'id': '63', 'label': 'Gay', 'slug': 'gay'}, {'id': '95', 'label': 'German', 'slug': 'german'}, {'id': '38', 'label': 'HD Porn', 'slug': 'hd-porn'}, {'id': '20', 'label': 'Handjob', 'slug': 'handjob'}, {'id': '21', 'label': 'Hardcore', 'slug': 'hardcore'}, {'id': '36', 'label': 'Hentai', 'slug': 'hentai'}, {'id': '722', 'label': 'Uncensored', 'slug': 'uncensored-1'}, {'id': '101', 'label': 'Indian', 'slug': 'indian'}, {'id': '108', 'label': 'Interactive', 'slug': 'interactive'}, {'id': '25', 'label': 'Interracial', 'slug': 'interracial'}, {'id': '97', 'label': 'Italian', 'slug': 'italian'}, {'id': '111', 'label': 'Japanese', 'slug': 'japanese'}, {'id': '103', 'label': 'Korean', 'slug': 'korean'}, {'id': '26', 'label': 'Latina', 'slug': 'latina'}, {'id': '27', 'label': 'Lesbian', 'slug': 'lesbian'}, {'id': '532', 'label': 'Scissoring', 'slug': 'scissoring'}, {'id': '29', 'label': 'MILF', 'slug': 'milf'}, {'id': '78', 'label': 'Massage', 'slug': 'massage'}, {'id': '22', 'label': 'Masturbation', 'slug': 'masturbation'}, {'id': '28', 'label': 'Mature', 'slug': 'mature'}, {'id': '512', 'label': 'Muscular Men', 'slug': 'muscular-men'}, {'id': '121', 'label': 'Music', 'slug': 'music'}, {'id': '181', 'label': 'Old/Young (18+)', 'slug': 'old-young-18'}, {'id': '2', 'label': 'Orgy', 'slug': 'orgy'}, {'id': '41', 'label': 'POV', 'slug': 'pov'}, {'id': '201', 'label': 'Parody', 'slug': 'parody'}, {'id': '53', 'label': 'Party', 'slug': 'party'}, {'id': '211', 'label': 'Pissing', 'slug': 'pissing'}, {'id': '891', 'label': 'Podcast', 'slug': 'podcast'}, {'id': '73', 'label': 'Popular With Women', 'slug': 'popular-with-women'}, {'id': '30', 'label': 'Pornstar', 'slug': 'pornstar'}, {'id': '24', 'label': 'Public', 'slug': 'public'}, {'id': '131', 'label': 'Pussy Licking', 'slug': 'pussy-licking'}, {'id': '31', 'label': 'Reality', 'slug': 'reality'}, {'id': '42', 'label': 'Red Head', 'slug': 'red-head'}, {'id': '81', 'label': 'Role Play', 'slug': 'role-play'}, {'id': '522', 'label': 'Romantic', 'slug': 'romantic'}, {'id': '67', 'label': 'Rough Sex', 'slug': 'rough-sex'}, {'id': '99', 'label': 'Russian', 'slug': 'russian'}, {'id': '221', 'label': 'SFW', 'slug': 'sfw'}, {'id': '88', 'label': 'School (18+)', 'slug': 'school-18'}, {'id': '59', 'label': 'Small Tits', 'slug': 'small-tits'}, {'id': '91', 'label': 'Smoking', 'slug': 'smoking'}, {'id': '492', 'label': 'Solo Female', 'slug': 'solo-female'}, {'id': '92', 'label': 'Solo Male', 'slug': 'solo-male'}, {'id': '69', 'label': 'Squirt', 'slug': 'squirt'}, {'id': '444', 'label': 'Step Fantasy', 'slug': 'step-fantasy'}, {'id': '542', 'label': 'Strap On', 'slug': 'strap-on'}, {'id': '33', 'label': 'Striptease', 'slug': 'striptease'}, {'id': '562', 'label': 'Tattooed Women', 'slug': 'tattooed-women'}, {'id': '65', 'label': 'Threesome', 'slug': 'threesome'}, {'id': '761', 'label': 'FFM', 'slug': 'ffm'}, {'id': '771', 'label': 'FMM', 'slug': 'fmm'}, {'id': '23', 'label': 'Toys', 'slug': 'toys'}, {'id': '83', 'label': 'Transgender', 'slug': 'transgender'}, {'id': '602', 'label': 'Trans Male', 'slug': 'trans-male'}, {'id': '572', 'label': 'Trans With Girl', 'slug': 'trans-with-girl'}, {'id': '582', 'label': 'Trans With Guy', 'slug': 'trans-with-guy'}, {'id': '138', 'label': 'Verified Amateurs', 'slug': 'verified-amateurs'}, {'id': '482', 'label': 'Verified Couples', 'slug': 'verified-couples'}, {'id': '139', 'label': 'Verified Models', 'slug': 'verified-models'}, {'id': '43', 'label': 'Vintage', 'slug': 'vintage'}, {'id': '104', 'label': 'Virtual Reality', 'slug': 'vr'}, {'id': '622', 'label': '180°', 'slug': '180-1'}, {'id': '632', 'label': '2D', 'slug': '2d'}, {'id': '612', 'label': '360°', 'slug': '360-1'}, {'id': '642', 'label': '3D', 'slug': '3d'}, {'id': '702', 'label': 'POV', 'slug': 'pov-1'}, {'id': '61', 'label': 'Webcam', 'slug': 'webcam'}]
SPOKEN_LANGUAGES = [('French', '/language/french'), ('Spanish', '/language/spanish'), ('German', '/language/german'), ('Italian', '/language/italian'), ('Russian', '/language/russian'), ('Japanese', '/language/japanese'), ('Arabic', '/language/arabic'), ('Portuguese', '/language/portuguese'), ('Czech', '/language/czech'), ('Filipino', '/language/filipino'), ('Thai', '/language/thai'), ('Ukrainian', '/language/ukrainian'), ('Polish', '/language/polish'), ('Dutch', '/language/dutch'), ('Hindi', '/language/hindi'), ('Chinese', '/language/chinese'), ('Persian', '/language/persian')]


def _directory():
    path = os.path.join(utils.profileDir, PREFIX)
    if not os.path.isdir(path):
        os.makedirs(path, exist_ok=True)
    return path


def _state():
    global _STATE
    if _STATE is None:
        try:
            with open(os.path.join(_directory(), 'settings.json'), encoding='utf-8') as handle:
                value = json.load(handle)
            _STATE = value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            _STATE = {}
    return _STATE


def _save(changes):
    with _LOCK:
        value = dict(_state())
        value.update(changes)
        path = os.path.join(_directory(), 'settings.json')
        temporary = path + '.tmp'
        with open(temporary, 'w', encoding='utf-8') as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
        os.replace(temporary, path)
        _state().clear()
        _state().update(value)


def _setting(key):
    default = FILTERS[key][2]
    result = _state().get(key, default)
    return result if result in dict(FILTERS[key][1]) else default


def _value(key):
    return dict(FILTERS[key][1])[_setting(key)]


def _plugin(mode, **arguments):
    arguments['mode'] = site.get_full_mode(mode)
    return utils.addon_sys + '?' + urlencode(arguments)


def _open(mode, **arguments):
    xbmc.executebuiltin('Container.Update({})'.format(_plugin(mode, **arguments)))


def _notify(message):
    utils.notify('Pornhub', message)


def _finish():
    utils.eod(cache=False)


def _filter_row(key):
    title = '{}: {}'.format(FILTERS[key][0], _setting(key))
    site.add_dir(title, key, 'ChooseFilter', site.img_filters, Folder=False)


def _filter_stamp(mode):
    if mode == 'PlaylistVideos':
        mode = 'List'
    keys = {
        'List': ('orientation', 'production', 'sort', 'homemade_sort', 'homemade_time'),
        'Pornstars': ('performer_sort', 'performer_kind', 'performer_time', 'ethnicity', 'performer_type'),
        'Channels': ('channel_sort', 'channel_letter'),
        'Playlists': ('playlist_orientation', 'playlist_sort', 'playlist_time'),
    }.get(mode, ())
    values = {key: _setting(key) for key in keys}
    if mode == 'List':
        values['included'] = _selected_categories()
        values['included_namespace'] = _state().get('included_namespace', 'filter_category')
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode('utf-8')).hexdigest()[:16]


def _page_state(url, mode, keyword):
    if keyword and keyword != _filter_stamp(mode):
        return _query(url, {'page': None})
    return url


@site.register()
def ChooseFilter(url):
    if url not in FILTERS:
        return
    heading, options, unused = FILTERS[url]
    labels = [item[0] for item in options]
    choice = xbmcgui.Dialog().select(heading, labels, preselect=labels.index(_setting(url)))
    if choice < 0:
        return
    changes = {url: labels[choice]}
    # Popularity and a letter are independent controls. Selecting a popularity
    # sort returns to the full ranked list; choosing a letter uses the A–Z index.
    if url == 'channel_sort':
        changes['channel_letter'] = 'All'
    _save(changes)
    utils.refresh()


@site.register()
def ResetFilters():
    _save(dict([(key, data[2]) for key, data in FILTERS.items()] + [('included', [])]))
    utils.refresh()


def _query(url, changes, reset_if_changed=False):
    parts = urlsplit(unescape(url))
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    old = dict(pairs)
    changed = any(old.get(key, '') != (str(value) if value is not None else '')
                  for key, value in changes.items())
    keys = set(changes)
    if changed and reset_if_changed:
        keys.add('page')
    pairs = [(key, value) for key, value in pairs if key not in keys]
    pairs.extend((key, str(value)) for key, value in changes.items() if value is not None and value != '')
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(pairs), ''))


def _is_site(url):
    parts = urlsplit(url)
    return parts.scheme == 'https' and (parts.hostname == 'pornhub.com' or
                                       (parts.hostname or '').endswith('.pornhub.com'))


def _absolute(url, base=BASE):
    return urljoin(base, unescape(url or ''))


def _account_origin(url):
    try:
        parts = urlsplit(url)
        if _is_site(url) and parts.port in (None, 443) and parts.username is None:
            return 'https://' + parts.hostname
    except (TypeError, ValueError):
        pass
    return ''


def _profile_url(url):
    origin = _account_origin(url)
    path = urlsplit(url).path.rstrip('/') if origin else ''
    if re.fullmatch(r'/(?:users|model|pornstar)/[A-Za-z0-9_-][A-Za-z0-9_.~-]*', path):
        return origin + path
    return ''


def _age_cookies(jar):
    for name in ('accessAgeDisclaimerPH', 'accessAgeDisclaimerUK'):
        jar.set_cookie(Cookie(0, name, '1', None, False, '.pornhub.com', True, True,
                              '/', True, True, int(time.time()) + 86400 * 365, False,
                              None, None, {}, False))


def _cookie_record(cookie):
    return {'name': cookie.name, 'value': cookie.value, 'domain': cookie.domain,
            'domain_specified': cookie.domain_specified, 'path': cookie.path,
            'secure': cookie.secure, 'expires': cookie.expires}


def _browser_cookie(record):
    name, value = record['name'], record['value']
    domain = record['domain'].lower()
    path = record.get('path') or '/'
    if (not _browser_domain(domain) or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name)
            or not isinstance(value, str) or re.search(r'[\x00-\x1f\x7f;]', value)
            or not path.startswith('/') or re.search(r'[\x00-\x1f\x7f]', path)):
        raise ValueError('Invalid browser cookie')
    specified = record.get('domain_specified', not record.get('hostOnly', not domain.startswith('.')))
    expires = int(float(record.get('expirationDate', record.get('expires')) or 0))
    return Cookie(0, name, value, None, False, domain if specified else domain.lstrip('.'),
                  bool(specified), bool(specified and domain.startswith('.')), path, True,
                  bool(record.get('secure', True)), expires if expires > 0 else None,
                  expires <= 0, None, None, {}, False)


class _AccountRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if req.get_method() != 'GET' or not _account_origin(newurl):
            raise HTTPError(req.full_url, code, 'Unexpected account redirect', headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _BrowserSession:
    def __init__(self, user_agent, cookies=(), account=None):
        if (not isinstance(user_agent, str) or not user_agent.strip() or len(user_agent) > 1024
                or not re.fullmatch(r'[ -~]+', user_agent)):
            raise ValueError('Invalid browser User-Agent')
        self.user_agent = user_agent.strip()
        self.account = account
        self.jar = CookieJar(_BrowserCookiePolicy())
        _age_cookies(self.jar)
        for record in cookies:
            try:
                self.jar.set_cookie(_browser_cookie(record))
            except (AttributeError, KeyError, OverflowError, TypeError, ValueError):
                continue
        # The stock client can use a shared cookie jar, a page cache and an
        # unverified TLS context. Keep authenticated traffic separate.
        context = ssl.create_default_context()
        self.opener = build_opener(_AccountRedirect(), HTTPCookieProcessor(self.jar),
                                   HTTPSHandler(context=context))
        self.media_opener = build_opener(HTTPCookieProcessor(self.jar), HTTPSHandler(context=context))

    def request(self, url, referer=BASE, headers=None, data=None):
        if not _account_origin(url):
            raise ValueError('Invalid account destination')
        request_headers = {'User-Agent': self.user_agent, 'Referer': referer,
                           'Cache-Control': 'no-cache', 'Pragma': 'no-cache',
                           'Accept-Encoding': 'identity'}
        request_headers.update(headers or {})
        with self.opener.open(Request(url, headers=request_headers, data=data), timeout=15) as response:
            return response.read(8 * 1024 * 1024).decode('utf-8', 'replace'), response.geturl()


def _session_path():
    return os.path.join(_directory(), 'browser-session.json')


def _session():
    global _SESSION_CACHE
    try:
        path = _session_path()
        info = os.stat(path)
        stamp = (path, info.st_ino, info.st_mtime_ns, info.st_size)
        if stamp == _SESSION_CACHE[0]:
            return _SESSION_CACHE[1]
        with open(path, encoding='utf-8') as handle:
            saved = json.load(handle)
        account = saved['account']
        if not _profile_url(account['url']) or not re.fullmatch(r'[1-9]\d*', account['member']):
            return None
        session = _BrowserSession(saved['user_agent'], saved['cookies'], account)
        _SESSION_CACHE = (stamp, session)
        return session
    except (OSError, KeyError, TypeError, ValueError):
        _SESSION_CACHE = (None, None)
        return None


def _write_private_json(path, data):
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=os.path.dirname(path),
                                         prefix='private-', delete=False) as temporary:
            name = temporary.name
            json.dump(data, temporary)
        os.replace(name, path)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)


def _save_session(session):
    data = {'user_agent': session.user_agent, 'account': session.account,
            'cookies': [_cookie_record(cookie) for cookie in session.jar if not cookie.is_expired()]}
    _write_private_json(_session_path(), data)


def _headers(url=BASE, images=False):
    session = _session()
    identity = session.user_agent if session else _state().get('user_agent')
    if not identity:
        identity = utils.USER_AGENT
        _save({'user_agent': identity})
    headers = {'User-Agent': identity, 'Referer': BASE}
    if not session and _is_site(url):
        jar = getattr(utils, 'cj', None)
        if jar is not None:
            _age_cookies(jar)
        else:
            headers['Cookie'] = COOKIE
    if images:
        # Do not advertise AVIF/JPEG XL to the newer extensionless image CDN.
        headers['Accept'] = 'image/jpeg,image/png,image/webp;q=0.8,image/gif;q=0.5'
    return headers


def _log(event, **fields):
    values = ' '.join('{}={}'.format(key, str(value)[:100]) for key, value in fields.items())
    utils.kodilog('Pornhub {}: {} {}'.format(VERSION, event, values).strip())


def _request_text(url, referer=BASE, headers=None, fresh=False):
    try:
        session = _session()
        if session:
            return session.request(url, referer, headers)[0]
        request_headers = _headers(url)
        request_headers.update(headers or {})
        request_headers['Referer'] = referer
        if fresh:
            request_headers.update({'Cache-Control': 'no-cache', 'Pragma': 'no-cache'})
        # getHtml is cache.cacheFunction(_getHtml, ...) in Cumination. Signed
        # playback pages and their media API responses must use _getHtml itself.
        getter = getattr(utils, '_getHtml', None) if fresh else utils.getHtml
        if callable(getter):
            page = getter(url, referer, request_headers)
        else:
            with urlopen(Request(url, headers=request_headers), timeout=15) as response:
                page = response.read(8 * 1024 * 1024)
        if isinstance(page, bytes):
            page = page.decode('utf-8', 'replace')
        return page or ''
    except Exception as error:
        _log('request failed', host=urlsplit(url).hostname, status=getattr(error, 'code', ''),
             error=type(error).__name__)
        return ''


def _fetch(url, fresh=False, referer=BASE, ajax=False, extra_headers=None):
    if not _is_site(url):
        return ''
    headers = {'X-Requested-With': 'XMLHttpRequest'} if ajax else {}
    headers.update(extra_headers or {})
    return _request_text(url, referer, headers, fresh)


def _media_open(request, timeout):
    session = _session()
    if session:
        request.add_header('User-Agent', session.user_agent)
        return session.media_opener.open(request, timeout=timeout)
    return urlopen(request, timeout=timeout)


class _Node:
    __slots__ = ('tag', 'attrs', 'children', 'parent')

    def __init__(self, tag='', attrs=None, parent=None):
        self.tag, self.attrs, self.parent = tag, dict(attrs or []), parent
        self.children = []

    def get(self, key, default=''):
        return self.attrs.get(key, default)

    def has(self, name):
        return name in self.get('class').split()

    def walk(self, tag=None, cls=None, ident=None):
        pending = [self]
        while pending:
            node = pending.pop()
            if ((not tag or node.tag == tag) and (not cls or node.has(cls)) and
                    (not ident or node.get('id') == ident)):
                yield node
            pending.extend(child for child in reversed(node.children) if isinstance(child, _Node))

    def first(self, tag=None, cls=None, ident=None):
        return next(self.walk(tag, cls, ident), None)

    def text(self):
        result = []

        def collect(node):
            if node.tag in ('script', 'style'):
                return
            for child in node.children:
                if isinstance(child, _Node):
                    collect(child)
                else:
                    result.append(child)
        collect(self)
        return ' '.join(' '.join(result).split())


class _Document(HTMLParser):
    def __init__(self, source):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.root = _Node('document')
        self.stack = [self.root]
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, attrs, self.stack[-1])
        self.stack[-1].children.append(node)
        if tag not in _VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data):
        if self.stack[-1].tag not in ('script', 'style'):
            self.stack[-1].children.append(data)


def _document(source):
    return _Document(source or '').root


def _in_header(node):
    while node:
        ident = node.get('id').lower()
        if (node.tag == 'header' or 'submenu' in ident or ident in
                ('hottestmenusection', 'recommmenusection', 'playlistheadersection') or
                node.has('headerSubMenu')):
            return True
        node = node.parent
    return False


def _image(node):
    for attribute in ('data-mediumthumb', 'data-thumb_url', 'data-src', 'data-original', 'data-path', 'src'):
        for image in node.walk('img'):
            value = unescape(image.get(attribute))
            if value.startswith(('https://', '//', '/')) and not value.startswith('data:'):
                return _absolute(value)
    return ''


def _label(node, cls):
    found = node.first(cls=cls)
    return found.text() if found else ''


def _video_items(root, scoped=False):
    if not scoped:
        for ident in ('videoCategory', 'singleFeedSection', 'videoSearchResult', 'videoPlaylist'):
            found = root.first(ident=ident)
            if found:
                root = found
                break
    items, seen = [], set()
    for card in root.walk():
        if not (card.has('pcVideoListItem') or card.has('videoblock')) or _in_header(card):
            continue
        anchors = [link for link in card.walk('a') if 'view_video.php?' in link.get('href')]
        if anchors:
            url = _absolute(anchors[0].get('href'))
        else:
            key = card.get('data-video-vkey') or card.get('data-vkey')
            blocked = card.get('data-status') in ('hidden', 'private', 'deleted', 'unavailable')
            if not re.fullmatch(r'[A-Za-z0-9]+', key or '') or blocked:
                continue
            url = BASE + 'view_video.php?' + urlencode({'viewkey': key})
        key = dict(parse_qsl(urlsplit(url).query)).get('viewkey', url)
        if key in seen or not _is_site(url):
            continue
        seen.add(key)
        title_node = card.first(cls='title')
        title = title_node.text() if title_node else ''
        if not title:
            title = next((a.get('data-title') or a.get('title') for a in anchors
                          if a.get('data-title') or a.get('title')), '')
        if not title:
            title = next((i.get('alt') for i in card.walk('img') if i.get('alt')), 'Video')
        duration = _label(card, 'duration')
        quality = _label(card, 'hd-thumbnail') or _label(card, 'hd')
        items.append({'title': unescape(title), 'url': url, 'image': _image(card),
                      'duration': duration, 'quality': quality,
                      'production': card.get('data-production')})
    return items


def _image_extension(data):
    if data.startswith(b'\xff\xd8\xff'):
        return '.jpg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return '.png'
    if data.startswith(b'RIFF') and data[8:12] == b'WEBP':
        return '.webp'
    if data.startswith((b'GIF87a', b'GIF89a')):
        return '.gif'
    return ''


def _thumbnail_key(url):
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query) if k not in ('hdnea', 'cache')]
    return hashlib.sha256(urlunsplit((parts.scheme, parts.netloc, parts.path,
                                     urlencode(query), '')).encode('utf-8')).hexdigest()


def _thumbnail(url, deadline):
    if not url:
        return site.image or ''
    fallback = url + '|' + urlencode(_headers(url, images=True))
    path = os.path.join(_directory(), 'thumbnails')
    os.makedirs(path, exist_ok=True)
    stem = os.path.join(path, _thumbnail_key(url))
    for extension in ('.jpg', '.png', '.webp', '.gif'):
        target = stem + extension
        if os.path.isfile(target) and time.time() - os.path.getmtime(target) < 7 * 86400:
            return target
    if time.monotonic() >= deadline:
        return fallback
    temporary = '{}.{}.tmp'.format(stem, threading.get_ident())
    try:
        with _media_open(Request(url, headers=_headers(url, images=True)), timeout=3) as response:
            data = response.read(3 * 1024 * 1024 + 1)
        extension = _image_extension(data)
        if not extension or len(data) > 3 * 1024 * 1024:
            return fallback
        target = stem + extension
        with open(temporary, 'wb') as handle:
            handle.write(data)
        os.replace(temporary, target)
        return target
    except (OSError, ValueError):
        return fallback
    finally:
        try:
            if os.path.isfile(temporary):
                os.remove(temporary)
        except OSError:
            pass


def _prune_images():
    path = os.path.join(_directory(), 'thumbnails')
    os.makedirs(path, exist_ok=True)
    marker = os.path.join(path, 'last_clean')
    try:
        if os.path.exists(marker) and time.time() - os.path.getmtime(marker) < 86400:
            return
        entries = []
        for filename in os.listdir(path):
            if filename.endswith(('.jpg', '.png', '.webp', '.gif')):
                target = os.path.join(path, filename)
                info = os.stat(target)
                entries.append((info.st_mtime, target, info.st_size))
        total, count = sum(item[2] for item in entries), len(entries)
        for modified, target, size in sorted(entries):
            if time.time() - modified > 7 * 86400 or total > 64 * 1024 * 1024 or count > 600:
                os.remove(target)
                total, count = total - size, count - 1
        with open(marker, 'w'):
            pass
    except OSError:
        pass


def _prepare_images(items):
    # A short batch budget prevents a slow CDN from holding up the directory.
    # Correct the extension from the bytes, never by guessing from a .jpg URL.
    _prune_images()
    deadline = time.monotonic() + 3.5
    with ThreadPoolExecutor(max_workers=6) as pool:
        return list(pool.map(lambda item: _thumbnail(item.get('image', ''), deadline), items))


def _render_videos(items, url='', section='browse'):
    images = _prepare_images(items)
    for item, image in zip(items, images):
        context = [
            ('Lookup Info', 'RunPlugin({})'.format(_plugin('LookupInfo', url=item['url']))),
            ('Related / Recommended / Playlists', 'RunPlugin({})'.format(_plugin('RelatedMenu', url=item['url']))),
        ]
        if url:
            context.append(('Jump to page', 'RunPlugin({})'.format(
                _plugin('JumpToPage', url=url, section=section,
                        channel='PlaylistVideos' if section == 'playlist' else 'List'))))
        site.add_download_link(item['title'], item['url'], 'Playvid', image,
                               contextm=context, duration=item.get('duration', ''),
                               quality=item.get('quality', ''))


def _notice(root, count, kind='videos'):
    if count:
        return
    message = 'No {} found with the current filters.'.format(kind)
    text = root.text().lower()
    if any(word in text for word in ('site unavailable', 'access denied', 'verify you are human',
                                     'checking your browser', 'age verification required')):
        message = 'The site returned an access or verification page.'
    site.add_dir(message, '', 'ResetFilters', site.img_filters, Folder=False)


def _pagination(root, url, mode, section='browse'):
    candidate = None
    for node in root.walk():
        if node.has('page_next'):
            candidate = node.first('a')
            if candidate:
                break
        if node.tag == 'a' and node.get('rel') == 'next':
            candidate = node
            break
    if not candidate:
        return
    next_url = _absolute(candidate.get('href'), url)
    if not _is_site(next_url) or next_url == url:
        return
    if mode == 'AccountList' and (_account_origin(next_url) != _account_origin(url)
                                  or urlsplit(next_url).path != urlsplit(url).path):
        return
    page = dict(parse_qsl(urlsplit(next_url).query)).get('page', '')
    label = 'Next Page' + (' ({})'.format(page) if page else '')
    context = [('Jump to page', 'RunPlugin({})'.format(
        _plugin('JumpToPage', url=url, section=section, channel=mode)))]
    site.add_dir(label, next_url, mode, site.img_next, section=section,
                 keyword=_filter_stamp(mode), contextm=context)


@site.register()
def JumpToPage(url, section='browse', channel='List'):
    if channel not in ('List', 'Pornstars', 'Channels', 'Playlists', 'PlaylistVideos', 'AccountList'):
        return
    value = xbmcgui.Dialog().numeric(0, 'Jump to page', '1')
    if value and str(value).isdigit() and int(value) > 0:
        _open(channel, url=_query(url, {'page': int(value)}), section=section,
              keyword=_filter_stamp(channel))


def _front_url():
    return BASE + _value('orientation')


def _selected_categories():
    value = _state().get('included', [])
    if not isinstance(value, list):
        return []
    return [x for x in value if isinstance(x, dict) and str(x.get('id', '')).isdigit()][:2]


def _video_url(url, section='browse'):
    parts = urlsplit(url)
    changes = {'p': _value('production'), 'o': _value('sort')}
    if section == 'front':
        # Preserve the requested orientation landing page until a video filter
        # needs the complete browse endpoint.
        path = urlsplit(_front_url()).path
        if not path or path == '/':
            has_page = bool(dict(parse_qsl(parts.query)).get('page'))
            path = '/video' if any(changes.values()) or parts.path == '/video' or has_page else '/'
        elif path == '/gayporn' and (any(changes.values()) or parts.path != '/gayporn'):
            path = '/gay/video'
        url = urlunsplit((parts.scheme, parts.netloc, path, parts.query, ''))
    if section == 'homemade':
        changes = {'p': 'homemade', 'o': _value('homemade_sort'), 't': _value('homemade_time')}
    if '/search' in parts.path:
        # Pornhub search uses mr for Most Recent; cm is the browse value.
        changes['o'] = 'mr' if _value('sort') == 'cm' else _value('sort')
        chosen = _selected_categories()
        changes.update({'filter_category': None, 'c': None, 'name1': None, 'name2': None})
        namespace = _state().get('included_namespace', 'filter_category')
        if namespace not in ('c', 'filter_category'):
            namespace = 'filter_category'
        if len(chosen) == 1:
            changes[namespace] = chosen[0]['id']
        elif len(chosen) == 2:
            changes[namespace] = '{}-{}'.format(chosen[0]['id'], chosen[1]['id'])
        if namespace != 'c' or not chosen:
            if _setting('orientation') == 'Trans':
                changes['c'] = '14'
            elif _setting('orientation') == 'Sapphic (Beta)':
                changes['c'] = '27'
    return _query(url, changes)


def _video_controls(url, section):
    if section == 'front':
        _filter_row('orientation')
    if section == 'homemade':
        _filter_row('homemade_sort')
        _filter_row('homemade_time')
    else:
        _filter_row('production')
        _filter_row('sort')
    if '/search' in urlsplit(url).path:
        chosen = _selected_categories()
        title = 'Add Included Categories'
        if chosen:
            title += ': ' + ', '.join(x.get('label', x['id']) for x in chosen)
        site.add_dir(title, url, 'IncludedCategories', site.img_cat, Folder=False)
    reset = _plugin('ResetFilters')
    site.add_dir('Reset Filters', '', 'ResetFilters', site.img_refresh, Folder=False,
                 contextm=[('Reset Filters', 'RunPlugin({})'.format(reset))])


class _AccountError(ValueError):
    pass


def _enabled(value):
    return str(value).lower() in ('true', '1', 'pass')


def _member_id(source):
    member = _inline_value(source, 'liuIdOrNull')
    return str(member) if re.fullmatch(r'[1-9]\d*', str(member)) else ''


def _current_account(source, url):
    member = _member_id(source)
    if not member:
        return None
    root = _document(source)
    menu = root.first(ident='profileMenuDropdown')
    name = menu.first('a', cls='username') if menu else None
    profile = _profile_url(_absolute(name.get('href'), url)) if name else ''
    return {'member': member, 'url': profile} if profile else None


def _browser_export(text):
    user_agent = ''
    text = text.strip()
    if text.startswith(('{', '[')):
        export = json.loads(text)
        if isinstance(export, dict):
            user_agent = export.get('userAgent') or export.get('user_agent') or ''
            export = export.get('cookies')
        if not isinstance(export, list) or not export:
            raise _AccountError('The browser export contains no cookies.')
        return user_agent, export
    cookies = []
    for line in text.splitlines():
        line = line.strip()
        label, _, value = line.lstrip('# ').partition(':')
        if label.lower().replace('_', '-') == 'user-agent':
            user_agent = value.strip()
            continue
        if line.startswith('#HttpOnly_'):
            line = line[len('#HttpOnly_'):]
        if not line or line.startswith('#'):
            continue
        fields = line.split('\t')
        if len(fields) == 7:
            domain, subdomains, path, secure, expires, name, value = fields
            cookies.append({'name': name, 'value': value, 'domain': domain, 'path': path,
                            'hostOnly': subdomains.upper() != 'TRUE', 'expires': expires,
                            'secure': secure.upper() == 'TRUE'})
        elif len(fields) == 1:
            pairs = value if label.lower() == 'cookie' else line
            for pair in pairs.split(';'):
                name, separator, value = pair.strip().partition('=')
                if separator:
                    cookies.append({'name': name, 'value': value, 'domain': urlsplit(BASE).hostname,
                                    'hostOnly': True})
    if not cookies:
        raise _AccountError('The browser export contains no cookies.')
    return user_agent, cookies


def _read_vfs_text(path, limit):
    import xbmcvfs

    handle = xbmcvfs.File(path)
    try:
        return handle.read(limit)
    finally:
        handle.close()


def _import_session(dialog, from_file):
    if from_file:
        path = dialog.browseSingle(1, 'Select browser session file', '', '.txt|.json')
        if not path:
            return None
        text = _read_vfs_text(path, _SESSION_LIMIT + 1)
        if len(text) > _SESSION_LIMIT:
            raise _AccountError('The browser session file is too large.')
    else:
        text = dialog.input('Paste browser cookies or session export', type=xbmcgui.INPUT_ALPHANUM,
                            option=xbmcgui.ALPHANUM_HIDE_INPUT)
        if not text:
            return None
    user_agent, cookies = _browser_export(text.lstrip('\ufeff'))
    if not user_agent:
        user_agent = dialog.input('Paste the User-Agent from the same browser')
    return _BrowserSession(user_agent, cookies) if user_agent else None


def _password_session(dialog):
    email = dialog.input('Pornhub email or username').strip()
    if not email:
        return None
    password = dialog.input('Pornhub password', type=xbmcgui.INPUT_ALPHANUM,
                            option=xbmcgui.ALPHANUM_HIDE_INPUT)
    if not password:
        return None
    session = _BrowserSession(_headers()['User-Agent'])
    source, login_url = session.request(BASE + 'login')
    config = next(_json_after(source, r'\bconnectionModalData\s*=\s*'), {})
    config = config.get('configs', {}) if isinstance(config, dict) else {}
    endpoint = _absolute(config.get('loginUrl'), login_url)
    if (_enabled(config.get('showCaptcha')) or _account_origin(endpoint) != _account_origin(login_url)
            or urlsplit(endpoint).path != '/front/authenticate'):
        raise _AccountError('Sign in on the website, then import your browser session.')
    form = _document(source).first('form', cls='js-loginForm')
    fields = {}
    if form:
        for field in form.walk('input'):
            name = field.get('name')
            if field.get('type') == 'hidden' and name in ('redirect', 'user_id', 'intended_action', 'token', 'from'):
                fields[name] = field.get('value')
    if not fields.get('token'):
        raise _AccountError('The login form could not be read. You can import a browser session.')
    fields.update({'email': email, 'password': password})
    headers = {'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json',
               'Origin': _account_origin(login_url)}
    reply = json.loads(session.request(endpoint, login_url, headers, urlencode(fields).encode('utf-8'))[0])
    if isinstance(reply, dict):
        if any(_enabled(reply.get(flag)) for flag in
               ('requireCaptcha', 'twoStepVerification', 'twoStepVerificationSetupRequired')):
            raise _AccountError('Complete verification in your browser, then import its session.')
        if _enabled(reply.get('success')):
            return session
    raise _AccountError('The site rejected the sign-in. Check your details or import a browser session.')


@site.register()
def Login():
    dialog = xbmcgui.Dialog()
    options = ['Sign in with email and password', 'Import browser session file', 'Paste browser session']
    if _session():
        options.append('Sign out of Kodi')
    selection = dialog.select('Browser Access / Login', options)
    if selection < 0:
        return
    try:
        if selection == 3:
            try:
                os.remove(_session_path())
            except FileNotFoundError:
                pass
            _notify('Signed out of Kodi.')
        else:
            session = _password_session(dialog) if selection == 0 else _import_session(dialog, selection == 1)
            if not session:
                return
            source, url = session.request(BASE)
            session.account = _current_account(source, url)
            if not session.account:
                raise _AccountError('The site did not recognize this session. Sign in and export fresh cookies and User-Agent.')
            _save_session(session)
            _notify('Signed in. Profile is now available.')
        utils.refresh()
    except _AccountError as error:
        _notify(str(error))
    except Exception as error:
        _log('account login failed', status=getattr(error, 'code', ''), error=type(error).__name__)
        _notify('The session could not be opened. Try signing in on the website and importing its session.')


@site.register(default_mode=True)
def Main():
    for title, mode, image in [('Categories', 'Categories', site.img_cat),
                                ('Pornstars', 'Pornstars', site.img_models),
                                ('Channels', 'Channels', site.img_channels),
                                ('Playlists', 'Playlists', site.img_movies),
                                ('Popular Homemade', 'PopularHomemade', site.img_star),
                                ('Search', 'Search', site.img_search)]:
        site.add_dir(title, '', mode, image)
    site.add_dir('Browser Access / Login', '', 'Login', site.img_filters, Folder=False)
    if _session():
        site.add_dir('Profile', '', 'AccountProfile', site.img_models)
    List(_front_url(), section='front')


@site.register()
def List(url, section='browse', keyword=''):
    if re.search(r'/playlist/\d+(?:/|$)', urlsplit(url).path):
        PlaylistVideos(url, keyword=keyword)
        return
    url = _video_url(_page_state(_absolute(url), 'List', keyword), section)
    _video_controls(url, section)
    root = _document(_fetch(url))
    items = _video_items(root)
    _render_videos(items, url, section)
    _notice(root, len(items))
    _pagination(root, url, 'List', section)
    _finish()


def _inline_value(source, name):
    pattern = r'(?:\b' + re.escape(name) + r'\s*=|["\']' + re.escape(name) + r'["\']\s*:)\s*'
    for match in re.finditer(pattern, source):
        try:
            return _StaticJS(source, {}, match.end()).value()
        except (ValueError, IndexError, TypeError):
            continue
    return None


def _playlist_target(url, playlist_id):
    if not _is_site(url):
        return False
    parts = urlsplit(url)
    if re.search(r'/playlist/' + re.escape(playlist_id) + r'(?:/|$)', parts.path):
        return True
    return (parts.path.rstrip('/').lower() == '/playlist/viewchunked' and
            dict(parse_qsl(parts.query)).get('id') == playlist_id)


def _playlist_page_count(source):
    count = _inline_value(source, 'itemsCount')
    if isinstance(count, int) and count > 0:
        # The first batch has 36 items; viewChunked uses batches of 40.
        return min(10000, 1 + (max(0, count - 36) + 39) // 40)
    return 0


def _playlist_lazy_url(source, playlist_url):
    playlist_id = re.search(r'/playlist/(\d+)', playlist_url)
    if not playlist_id:
        return ''
    for name in ('lazyloadUrl', 'lazyLoadUrl'):
        value = _inline_value(source, name)
        if isinstance(value, str):
            target = _absolute(value.replace('\\/', '/'), playlist_url)
            if _playlist_target(target, playlist_id.group(1)):
                return target
    token = _inline_value(source, 'token')
    declared_id = _inline_value(source, 'playlistId')
    if isinstance(token, str) and token and (declared_id is None or str(declared_id) == playlist_id.group(1)):
        parts = urlsplit(playlist_url)
        target = urlunsplit((parts.scheme, parts.netloc, '/playlist/viewChunked', '', ''))
        return _query(target, {'id': playlist_id.group(1), 'token': token})
    return ''


def _html_fragment(source):
    if not source.lstrip().startswith(('{', '[', '"')):
        return source
    try:
        data = json.loads(source)
    except (TypeError, ValueError):
        return source

    def find(value):
        if isinstance(value, str) and '<' in value:
            return value
        if isinstance(value, dict):
            for key in ('html', 'content', 'data', 'markup'):
                result = find(value.get(key))
                if result:
                    return result
        if isinstance(value, list):
            fragments = [find(item) for item in value]
            return ''.join(item for item in fragments if item)
        return ''
    return find(data) or source


def _playlist_response_items(source):
    root = _document(_html_fragment(source))
    scope = root.first(ident='videoPlaylist') or root
    items = _video_items(scope, scoped=scope is not root)
    if items:
        return root, items
    # Fragment layouts can omit the outer li/class used on the first page.
    seen, items = set(), []
    for anchor in scope.walk('a'):
        target = _absolute(anchor.get('href'))
        key = dict(parse_qsl(urlsplit(target).query)).get('viewkey')
        if not key or key in seen or not _is_site(target) or _in_header(anchor):
            continue
        seen.add(key)
        parent = anchor.parent or anchor
        image = parent.first('img')
        title = (anchor.get('title') or anchor.get('data-title') or anchor.text() or
                 (image.get('alt') if image else '') or 'Video')
        items.append({'title': title, 'url': target, 'image': _image(parent),
                      'duration': _label(parent, 'duration'), 'quality': ''})
    return root, items


@site.register()
def PlaylistVideos(url, page='1', channel='', keyword='', section='playlist'):
    match = re.search(r'/playlist/(\d+)', urlsplit(url).path)
    if not match:
        _notify('The playlist link is invalid.')
        _finish()
        return
    requested = dict(parse_qsl(urlsplit(url).query)).get('page', page) if str(page) == '1' else page
    number = max(1, min(10000, int(requested))) if str(requested).isdigit() else 1
    parts = urlsplit(url)
    canonical = urlunsplit((parts.scheme, parts.netloc, '/playlist/' + match.group(1), '', ''))
    stamp = _filter_stamp('PlaylistVideos')
    previous = ''
    try:
        navigation = json.loads(keyword) if keyword.startswith('{') else {}
    except (TypeError, ValueError):
        navigation = {}
    if navigation.get('stamp') and navigation['stamp'] != stamp:
        number, channel = 1, ''
    else:
        previous = navigation.get('last', '')
    max_page = navigation.get('pages', 0)
    max_page = max_page if isinstance(max_page, int) and 0 < max_page <= 10000 else 0
    lazy_url = channel if _playlist_target(channel, match.group(1)) else ''
    source = ''
    page_headers = {}
    # Refresh the page token in the current HTTP session before chunk requests.
    if number == 1 or not lazy_url or urlsplit(lazy_url).path.lower().endswith('/viewchunked'):
        source = _fetch(_video_url(canonical), fresh=True)
        lazy_url = _playlist_lazy_url(source, canonical)
        max_page = _playlist_page_count(source)
        member = _inline_value(source, 'liuIdOrNull')
        if isinstance(member, (str, int)) and member:
            page_headers['__m'] = str(member)
    if number > 1:
        if lazy_url:
            source = _fetch(_query(lazy_url, {'page': number}), fresh=True,
                            referer=canonical, ajax=True, extra_headers=page_headers)
        else:
            source = _fetch(_query(canonical, {'page': number}), fresh=True, referer=canonical)
    root, items = _playlist_response_items(source)
    fingerprint = hashlib.sha256('\n'.join(item['url'] for item in items).encode('utf-8')).hexdigest()[:20]
    if number > 1 and previous and fingerprint == previous:
        _log('playlist pagination stopped', page=number, reason='repeated page')
        site.add_dir('The site returned the previous page again.', '', 'ResetFilters', Folder=False)
        _finish()
        return
    _video_controls(canonical, 'playlist')
    _render_videos(items, canonical, 'playlist')
    if not items:
        site.add_dir('Playlist page {} did not return any available videos.'.format(number),
                     '', 'NoAction', Folder=False)
    _log('playlist page', page=number, videos=len(items), lazy=bool(lazy_url), pages=max_page,
         endpoint=urlsplit(lazy_url).path if lazy_url else '', response_bytes=len(source),
         link_markers=len(re.findall(r'viewkey|video-vkey|data-vkey', source)))
    if items and lazy_url and (not max_page or number < max_page):
        navigation = json.dumps({'stamp': stamp, 'last': fingerprint, 'pages': max_page}, separators=(',', ':'))
        context = [('Jump to page', 'RunPlugin({})'.format(
            _plugin('JumpToPage', url=canonical, section='playlist', channel='PlaylistVideos')))]
        site.add_dir('Next Page ({})'.format(number + 1), canonical, 'PlaylistVideos', site.img_next,
                     page=str(number + 1), channel=lazy_url, keyword=navigation,
                     section='playlist', contextm=context)
    elif items and not lazy_url:
        current = _query(canonical, {'page': number}) if number > 1 else canonical
        _pagination(root, current, 'PlaylistVideos', 'playlist')
    _finish()


@site.register()
def NoAction():
    return


@site.register()
def PopularHomemade(url=''):
    List(url or BASE + 'video?p=homemade&o=tr', section='homemade')


@site.register()
def Search(url='', keyword=None):
    prefix = 'gay/' if _setting('orientation') == 'Gay' else ''
    search_url = BASE + prefix + 'video/search?search='
    if keyword is None:
        site.search_dir(search_url, 'Search')
        return
    target = _query(search_url, {'search': str(keyword)})
    if _setting('orientation') == 'Trans':
        target = _query(target, {'c': '14'})
    elif _setting('orientation') == 'Sapphic (Beta)':
        target = _query(target, {'c': '27'})
    List(target)


def _category_options(root):
    options, seen = [], set()
    for node in root.walk('input'):
        if not node.get('id').startswith('includedCats_'):
            continue
        ident = node.get('value')
        if not ident.isdigit() or ident in seen:
            continue
        seen.add(ident)
        label = node.get('name') or node.get('data-name')
        options.append({'id': ident, 'label': label, 'slug': node.get('data-name') or label.lower().replace(' ', '-')})
    return options


@site.register()
def IncludedCategories(url):
    root = _document(_fetch(url))
    options = _category_options(root) or INCLUDED_CATEGORIES
    options = sorted(options, key=lambda item: item['label'].casefold())
    if not options:
        _notify('Category filters are unavailable on this page.')
        return
    selected_ids = {x['id'] for x in _selected_categories()}
    labels = ['All Categories (clear selection)'] + [x['label'] for x in options]
    preselect = [i + 1 for i, item in enumerate(options) if item['id'] in selected_ids]
    chosen = xbmcgui.Dialog().multiselect('Add Included Categories (up to 2)', labels, preselect=preselect)
    if chosen is None:
        return
    if 0 in chosen:
        chosen = []
    if len(chosen) > 2:
        _notify('Pornhub supports up to two included categories.')
        return
    namespace = 'filter_category'
    checkbox = next((node for node in root.walk('input') if node.get('id').startswith('includedCats_')), None)
    while checkbox:
        if checkbox.get('data-filter') in ('c', 'filter_category'):
            namespace = checkbox.get('data-filter')
            break
        checkbox = checkbox.parent
    _save({'included': [options[i - 1] for i in chosen if 0 < i <= len(options)],
           'included_namespace': namespace})
    utils.refresh()


def _category_items(root):
    result, seen = [], set()
    for card in root.walk(cls='category-wrapper'):
        anchor = card.first('a')
        if not anchor or _in_header(card):
            continue
        url = _absolute(anchor.get('href'))
        if url in seen or not _is_site(url):
            continue
        seen.add(url)
        strong = card.first('strong')
        title = strong.text() if strong else anchor.get('alt')
        count = card.first('var')
        result.append({'title': title, 'url': url, 'image': _image(card),
                       'description': '{} videos'.format(count.text()) if count else ''})
    return result


def _render_directories(items, mode='List'):
    actions = _PLAYLIST_ACTIONS if mode == 'PlaylistVideos' and _session() else {}
    images = _prepare_images(items)
    for item, image in zip(items, images):
        context = [(title, 'RunPlugin({})'.format(_plugin('PlaylistAction', url=item['url'], action=action)))
                   for action, title in actions.items()]
        site.add_dir(item['title'], item['url'], mode, image, contextm=context or None,
                     desc=item.get('description', ''))


@site.register()
def Categories(url='', section=''):
    _filter_row('category_orientation')
    _filter_row('language')
    site.add_dir('Spoken Languages', '', 'SpokenLanguages', site.img_cat)
    url = 'https://{}.pornhub.com/{}categories'.format(_value('language'), _value('category_orientation'))
    root = _document(_fetch(url))
    items = _category_items(root)
    _render_directories(items)
    _notice(root, len(items), 'categories')
    _finish()


@site.register()
def SpokenLanguages():
    for label, path in SPOKEN_LANGUAGES:
        site.add_dir(label, BASE.rstrip('/') + path, 'List', site.img_cat)
    _finish()


def _performer_items(root):
    scope = root.first(ident='popularPornstars') or root
    result, seen = [], set()
    for card in scope.walk('li'):
        if not (card.has('pornstarLi') or card.has('modelLi') or card.has('performerCard')) or _in_header(card):
            continue
        anchors = [a for a in card.walk('a') if re.search(r'/(?:model|pornstar)/[^/?]+', a.get('href'))]
        if not anchors:
            continue
        anchor = next((a for a in anchors if a.has('title') or a.has('performerName')), anchors[0])
        url = _absolute(anchor.get('href'))
        if url in seen:
            continue
        seen.add(url)
        image = card.first('img')
        title = anchor.text() or (image.get('alt') if image else '')
        result.append({'title': title, 'url': url, 'image': _image(card),
                       'description': _label(card, 'performerVideosViewsCount')})
    return result


@site.register()
def Pornstars(url='', section='', keyword=''):
    for key in ('performer_sort', 'performer_kind', 'performer_time', 'ethnicity', 'performer_type'):
        _filter_row(key)
    url = _query(_page_state(url or BASE + 'pornstars', 'Pornstars', keyword), {'o': _value('performer_sort'),
                 'performerType': _value('performer_kind'), 't': _value('performer_time'),
                 'ethnicity': _value('ethnicity'), 'gender': _value('performer_type')})
    root = _document(_fetch(url))
    items = _performer_items(root)
    _render_directories(items, 'Profile')
    _notice(root, len(items), 'performers')
    _pagination(root, url, 'Pornstars')
    _finish()


@site.register()
def Profile(url, section=''):
    parts = urlsplit(url)
    path = parts.path.rstrip('/')
    if not path.endswith('/videos'):
        path += '/videos'
    List(urlunsplit((parts.scheme, parts.netloc, path, parts.query, '')))


def _channel_items(root):
    scopes = [root.first(ident=ident) for ident in ('filterChannelsSection', 'alphabeticChannelSection',
                'allChannelsSection', 'trendingChannelsSection', 'mostRecentChannelsSection')]
    scopes = [item for item in scopes if item]
    if not scopes:
        scopes = [root]
    result, seen = [], set()
    for scope in scopes:
        for anchor in scope.walk('a'):
            href = _absolute(anchor.get('href'))
            if not re.search(r'/channels/[^/?]+/?$', urlsplit(href).path) or _in_header(anchor):
                continue
            if not anchor.text() or anchor.text().startswith('Rank') or href in seen:
                continue
            seen.add(href)
            card = anchor.parent
            while card.parent and card is not scope and not (card.has('mainChannels') or card.has('channelsWrapper')):
                if card.tag == 'li' and card.parent is scope:
                    break
                card = card.parent
            result.append({'title': anchor.text(), 'url': href, 'image': _image(card)})
    return result


def _letter_matches(title, letter):
    title = title.lstrip().casefold()
    return (not letter or (letter == '0-9' and bool(title) and title[0].isdigit()) or title.startswith(letter.casefold()))


@site.register()
def Channels(url='', section='', keyword=''):
    _filter_row('channel_sort')
    _filter_row('channel_letter')
    letter = _value('channel_letter')
    sort = 'al' if letter else _value('channel_sort')
    url = _query(_page_state(url or BASE + 'channels', 'Channels', keyword), {'o': sort})
    root = _document(_fetch(url))
    # Some site layouts publish a separate URL per initial. Follow their actual
    # link when present; other layouts include the entire alphabet in one page.
    if letter:
        for anchor in root.walk('a'):
            target = _absolute(anchor.get('href'), url)
            if anchor.text().upper() == letter and _is_site(target) and target != url and 'channels' in target:
                root = _document(_fetch(target))
                url = target
                break
    items = [item for item in _channel_items(root) if _letter_matches(item['title'], letter)]
    _render_directories(items, 'Profile')
    _notice(root, len(items), 'channels')
    _pagination(root, url, 'Channels')
    _finish()


def _playlist_items(root, scoped=False):
    if not scoped:
        root = root.first(ident='playListSection') or root
    result, seen = [], set()
    for card in root.walk('li'):
        if not card.get('id').startswith('playlist_') or _in_header(card):
            continue
        anchors = [a for a in card.walk('a') if re.search(r'/playlist/\d+', a.get('href'))]
        if not anchors:
            continue
        anchor = next((a for a in anchors if a.has('title')), anchors[0])
        url = _absolute(anchor.get('href'))
        if url in seen:
            continue
        seen.add(url)
        title = anchor.get('title') or anchor.text()
        result.append({'title': title, 'url': url, 'image': _image(card),
                       'description': _label(card, 'playlist-videos')})
    return result


@site.register()
def Playlists(url='', section='', keyword=''):
    site.add_dir('Search Playlists', '', 'SearchPlaylists', site.img_search)
    for key in ('playlist_orientation', 'playlist_sort', 'playlist_time'):
        _filter_row(key)
    original = _page_state(url or BASE + 'playlists', 'Playlists', keyword)
    parts = urlsplit(original)
    path = '/' + _value('playlist_orientation') + 'playlists'
    target = urlunsplit((parts.scheme, parts.netloc, path, parts.query, ''))
    changes = {'o': _value('playlist_sort'), 't': _value('playlist_time')}
    if parts.path != path:
        changes['page'] = None
    url = _query(target, changes)
    root = _document(_fetch(url))
    items = _playlist_items(root)
    _render_directories(items, 'PlaylistVideos')
    _notice(root, len(items), 'playlists')
    _pagination(root, url, 'Playlists')
    _finish()


def _playlist_link(url):
    if not isinstance(url, str):
        return ''
    origin = _account_origin(url)
    path = urlsplit(url).path.rstrip('/') if origin else ''
    return origin + path if re.fullmatch(r'/playlist/[1-9]\d*', path) else ''


_SERPAPI_KEY_PATTERN = re.compile(r'[A-Za-z0-9_-]{1,256}')
_GOOGLE_SEARCH_URL = 'https://www.google.com/search'
_GOOGLE_SEARCH_HOSTS = ('google.com', 'www.google.com', 'google.ca', 'www.google.ca')
_DUCKDUCKGO_SEARCH_URL = 'https://duckduckgo.com/'


def _search_key_path():
    return os.path.join(_directory(), 'playlist-search-key.json')


def _search_key():
    try:
        with open(_search_key_path(), encoding='utf-8') as handle:
            key = json.load(handle)
        if isinstance(key, str) and _SERPAPI_KEY_PATTERN.fullmatch(key):
            return key
    except (OSError, ValueError):
        pass
    return ''


@site.register()
def SetPlaylistSearchKey():
    dialog = xbmcgui.Dialog()
    try:
        options = ['Paste key', 'Import key from text file']
        if _search_key():
            options.append('Remove saved key')
        choice = dialog.select('SerpApi Key', options)
        if choice < 0:
            return
        if choice == 2:
            os.unlink(_search_key_path())
            _notify('SerpApi key removed.')
            return
        if choice == 1:
            path = dialog.browseSingle(1, 'Select SerpApi key text file', '', '.txt')
            if not path:
                return
            text = _read_vfs_text(path, 1025)
            if len(text) > 1024:
                _notify('The SerpApi key file is too large.')
                return
            key = text.lstrip('\ufeff').strip()
        else:
            key = (dialog.input('SerpApi key (serpapi.com/manage-api-key)', type=xbmcgui.INPUT_ALPHANUM,
                                option=xbmcgui.ALPHANUM_HIDE_INPUT) or '').strip()
            if not key:
                return
        if not _SERPAPI_KEY_PATTERN.fullmatch(key):
            _notify('Enter only your SerpApi key.')
            return
        _write_private_json(_search_key_path(), key)
        _notify('SerpApi key saved.')
    except (OSError, UnicodeError):
        _notify('The SerpApi key could not be updated.')


def _playlist_search_query(keyword, *, engine='google', by_url=False):
    keyword = re.sub(r'^site:(?:https?://)?(?:www\.)?pornhub\.com(?:/playlist/?)?(?:\s+|$)',
                     '', keyword, flags=re.IGNORECASE).strip()
    if engine == 'duckduckgo':
        return 'site:pornhub.com/playlist ' + keyword
    prefix = 'site:pornhub.com inurl:playlist ' if by_url else 'site:pornhub.com/playlist/ '
    return prefix + keyword


class _PlaylistSearchError(ValueError):
    pass


def _playlist_search_next_start(data, start):
    # The provider's offsets account for results that were filtered out.
    for field in ('pagination', 'serpapi_pagination'):
        pagination = data.get(field)
        if not isinstance(pagination, dict):
            continue
        links = [pagination.get('next'), pagination.get('next_link')]
        other_pages = pagination.get('other_pages')
        if isinstance(other_pages, dict):
            links.extend(other_pages.values())
        offsets = []
        for link in links:
            if not isinstance(link, str):
                continue
            try:
                offset = dict(parse_qsl(urlsplit(link).query)).get('start', '')
            except ValueError:
                continue
            if re.fullmatch(r'[0-9]{1,3}', offset) and int(offset) > start:
                offsets.append(int(offset))
        if offsets:
            return min(offsets)
    return None


def _playlist_search_result_link(link):
    if not isinstance(link, str):
        return ''
    link = unescape(link).strip()
    try:
        parts = urlsplit(link)
        if parts.path == '/url' and parts.hostname in (None, *_GOOGLE_SEARCH_HOSTS):
            target = dict(parse_qsl(parts.query))
            link = target.get('url') or target.get('q') or ''
            parts = urlsplit(link)
        if link.startswith('//'):
            link = 'https:' + link
        elif parts.scheme == 'http' and parts.username is None and parts.port in (None, 80):
            link = urlunsplit(('https', parts.hostname or '', parts.path, '', ''))
        return _playlist_link(link)
    except ValueError:
        return ''


def _google_goto_target(link):
    if not isinstance(link, str):
        return None
    try:
        parts = urlsplit(urljoin(_GOOGLE_SEARCH_URL, unescape(link).strip()))
        if (parts.path == '/goto' and parts.scheme == 'https'
                and parts.hostname in _GOOGLE_SEARCH_HOSTS
                and parts.username is None and parts.port in (None, 443)):
            token = dict(parse_qsl(parts.query)).get('url', '')
            if re.fullmatch(r'[A-Za-z0-9_-]{16,2048}={0,2}', token):
                return parts.hostname, token
    except ValueError:
        pass
    return None


def _google_goto_location(target, context):
    host, token = target
    try:
        # Read Google's redirect header without fetching the destination or sending credentials.
        with closing(HTTPSConnection(host, timeout=3, context=context)) as connection:
            connection.request('GET', '/goto?' + urlencode({'url': token}))
            with connection.getresponse() as response:
                if response.status in (301, 302, 303, 307, 308):
                    return response.getheader('Location') or ''
    except (OSError, HTTPException):
        pass
    return ''


def _playlist_search_results(key, keyword, start, *, engine='google', by_url=False):
    google = engine == 'google'
    params = {'engine': engine, 'q': _playlist_search_query(keyword, engine=engine, by_url=by_url),
              'safe': 'off' if google else '-1', 'start': start, 'api_key': key}
    if not google:
        params['kl'] = 'ca-en'
    # Keep the API key on this HTTPS connection. Pornhub session cookies and
    # the stock shared HTTP opener are never used for search engine requests.
    context = ssl.create_default_context()
    with closing(HTTPSConnection('serpapi.com', timeout=25, context=context)) as connection:
        connection.request('GET', '/search.json?' + urlencode(params), headers={'Accept': 'application/json'})
        with connection.getresponse() as response:
            if response.status in (401, 403, 429):
                raise _PlaylistSearchError('SerpApi rejected the key or search quota. Check your SerpApi account.')
            if response.status != 200:
                raise _PlaylistSearchError('SerpApi returned HTTP {}.'.format(response.status))
            data = json.loads(response.read(2 * 1024 * 1024))
    if not isinstance(data, dict):
        raise ValueError('Invalid search response')
    status = data.get('search_metadata') or {}
    if data.get('error') and status.get('status') != 'Success':
        raise _PlaylistSearchError('SerpApi could not complete the playlist search.')

    organic = data.get('organic_results') or []
    if not isinstance(organic, list):
        raise ValueError('Invalid organic results')
    entries = []
    for result in organic:
        if not isinstance(result, dict):
            continue
        entries.append(result)
        sitelinks = result.get('sitelinks')
        if isinstance(sitelinks, dict):
            for field in ('inline', 'expanded'):
                links = sitelinks.get(field)
                if isinstance(links, list):
                    entries.extend(link for link in links if isinstance(link, dict))

    candidates = []
    for result in entries:
        link, redirect = result.get('link'), result.get('redirect_link')
        url = _playlist_search_result_link(link) or _playlist_search_result_link(redirect)
        target = None
        if google and not url:
            target = _google_goto_target(link) or _google_goto_target(redirect)
        candidates.append((url, target, result.get('title')))

    # Limit extra lookups to a page of results and share replies for duplicate tokens.
    targets = list(dict.fromkeys(target for _, target, _ in candidates if target))[:10]
    locations = {}
    if targets:
        with ThreadPoolExecutor(max_workers=5) as pool:
            locations = dict(zip(targets, pool.map(lambda target: _google_goto_location(target, context), targets)))
    playlists = {target: _playlist_search_result_link(location) for target, location in locations.items()}

    items, seen = [], set()
    for url, target, title in candidates:
        url = url or playlists.get(target, '')
        if not url:
            continue
        pid = url.rsplit('/', 1)[-1]
        if pid in seen:
            continue
        seen.add(pid)
        title = unescape(title).strip() if isinstance(title, str) else ''
        items.append({'title': title or 'Playlist ' + pid, 'url': url, 'image': ''})
    # Keep offsets only. A provider's page URL can contain the API key.
    next_start = _playlist_search_next_start(data, start)
    _log('playlist search results', engine=engine, start=start,
         query_type='url' if by_url else 'prefix',
         organic=len(organic), examined=len(entries), matched=len(items),
         goto_checked=len(targets), goto_resolved=sum(bool(location) for location in locations.values()),
         goto_playlists=sum(bool(url) for url in playlists.values()),
         next_start=next_start if next_start is not None else 'none')
    return items, next_start


@site.register()
def SearchPlaylists():
    site.add_dir('Search DuckDuckGo in Kodi', '', 'DuckDuckGoPlaylistSearch', site.img_search)
    site.add_dir('Search Google in Kodi', '', 'GooglePlaylistSearch', site.img_search)
    site.add_dir('Search Google in Browser', '', 'GooglePlaylistBrowser', site.img_search)
    site.add_dir('Open Playlist Link', '', 'OpenPlaylistLink', site.img_movies, Folder=False)
    site.add_dir('SerpApi Key', '', 'SetPlaylistSearchKey', site.img_filters, Folder=False)
    _finish()


@site.register()
def GooglePlaylistSearch(keyword='', page='0', section=''):
    _search_playlists_in_kodi(keyword, page, section, 'google')


@site.register()
def DuckDuckGoPlaylistSearch(keyword='', page='0'):
    _search_playlists_in_kodi(keyword, page, '', 'duckduckgo')


def _search_playlists_in_kodi(keyword, page, section, engine):
    google = engine == 'google'
    mode = 'GooglePlaylistSearch' if google else 'DuckDuckGoPlaylistSearch'
    if keyword == '':
        site.search_dir(_GOOGLE_SEARCH_URL if google else _DUCKDUCKGO_SEARCH_URL, mode)
        return
    key = _search_key()
    if not key:
        site.add_dir('Set a SerpApi key to search playlists in Kodi', '', 'SetPlaylistSearchKey',
                     site.img_filters, Folder=False)
        site.add_dir('Search Google in Browser', '', 'GooglePlaylistBrowser', site.img_search)
        _finish()
        return
    keyword = str(keyword).strip()
    if not keyword:
        _finish()
        return
    start = int(page) if re.fullmatch(r'\d{1,3}', str(page)) else 0
    by_url = section == 'playlist-url'
    try:
        items, next_start = _playlist_search_results(key, keyword, start, engine=engine, by_url=by_url)
        _render_directories(items, 'PlaylistVideos')
        if not items:
            site.add_dir('No playlist links on this results page.', '', 'NoAction', Folder=False)
        if google and not by_url and (not items or (start == 0 and len(items) < 10)):
            site.add_dir('Try Broader Playlist Search', '', mode, site.img_search,
                         page='0', keyword=keyword, section='playlist-url')
        if next_start is not None:
            site.add_dir('Next Page', '', mode, site.img_next,
                         page=str(next_start), keyword=keyword, section=section)
        elif google and start == 0 and 0 < len(items) < 10:
            site.add_dir('Try Next Results Page', '', mode, site.img_next,
                         page='10', keyword=keyword, section=section)
    except _PlaylistSearchError as error:
        site.add_dir(str(error), '', 'NoAction', Folder=False)
    except (TimeoutError, SocketTimeout):
        _log('playlist search timed out', engine=engine, start=start)
        site.add_dir('SerpApi timed out. Try the search again.', '', 'NoAction', Folder=False)
    except Exception as error:
        _log('playlist search failed', engine=engine, error=type(error).__name__)
        site.add_dir('Playlist search could not be loaded.', '', 'NoAction', Folder=False)
    _finish()


@site.register()
def GooglePlaylistBrowser(keyword=''):
    if keyword == '':
        site.search_dir(_GOOGLE_SEARCH_URL, 'GooglePlaylistBrowser')
        return
    keyword = str(keyword).strip()
    if not keyword:
        _finish()
        return
    query = _playlist_search_query(keyword)
    url = _GOOGLE_SEARCH_URL + '?' + urlencode({'q': query})
    if xbmc.getCondVisibility('System.Platform.Android'):
        xbmc.executebuiltin('StartAndroidActivity("",android.intent.action.VIEW,,"{}")'.format(url))
    else:
        import webbrowser

        if not webbrowser.open(url, new=2):
            utils.textBox('Google Playlist Search', query)
    site.add_dir('Open Playlist Link', '', 'OpenPlaylistLink', site.img_movies, Folder=False)
    _finish()


@site.register()
def OpenPlaylistLink():
    value = (xbmcgui.Dialog().input('Paste a Pornhub playlist URL or enter its ID') or '').strip()
    if not value:
        return
    if re.fullmatch(r'[1-9]\d*', value):
        value = BASE + 'playlist/' + value
    elif '://' not in value:
        value = 'https://' + value
    target = _playlist_link(value)
    if not target:
        _notify('Enter a Pornhub playlist URL ending in /playlist/ID.')
        return
    _open('PlaylistVideos', url=target)


_PLAYLIST_ACTIONS = {'favourite': 'Add to Favourites (Pornhub)', 'like': 'Like'}


def _playlist_account_page(session, url, pid):
    source, final = session.request(url)
    if _member_id(source) != session.account['member']:
        raise _AccountError('The site did not recognize this session. Sign in again.')
    if urlsplit(final).path.rstrip('/') != '/playlist/' + pid or str(_inline_value(source, 'playlistId')) != pid:
        raise _AccountError('The site did not return this playlist.')
    return source, final


def _playlist_action_done(source, action):
    if action == 'favourite' and _enabled(_inline_value(source, 'alreadyAddedToFav')):
        return True
    votes = _document(source).first(cls='js-voteThumbsWrapper')
    if not votes:
        return False
    button = votes.first(cls='js-thumbUp' if action == 'like' else 'favPlaylist')
    return bool(button and button.has('active' if action == 'like' else 'favorited'))


def _submit_playlist_action(session, url, pid, source, action):
    token = _inline_value(source, 'token')
    if not isinstance(token, str) or not token:
        raise _AccountError('The playlist action token is unavailable.')
    payload = {'pid': int(pid), 'token': token}
    if action == 'like':
        name, path = 'playlistRateUrl', '/api/v1/playlist/rate'
        payload['value'] = True
        rating = _inline_value(source, 'ratingData')
        current = rating.get('upVotes') if isinstance(rating, dict) else None
        if re.fullmatch(r'[1-9]\d*', str(current)):
            payload['current'] = int(current)
    else:
        name, path = 'playlistFavouriteAddUrl', '/api/v1/playlist/favourite_add'
    origin = _account_origin(url)
    target = _inline_value(source, name)
    endpoint = _absolute(target, url) if isinstance(target, str) else ''
    if not origin or _account_origin(endpoint) != origin or urlsplit(endpoint).path != path:
        raise _AccountError('The playlist action endpoint could not be verified.')
    if _session() is not session:
        raise _AccountError('The session changed. Reopen the playlist menu.')
    headers = {'Accept': 'application/json', 'Content-Type': 'application/json', 'Origin': origin,
               '__m': session.account['member']}
    body, _ = session.request(endpoint, url, headers, json.dumps(payload).encode('utf-8'))
    try:
        reply = json.loads(body)
    except ValueError:
        reply = None
    if isinstance(reply, dict):
        if 'success' in reply and not _enabled(reply['success']):
            raise _AccountError('The site declined this playlist action.')
        if action == 'like' and str(reply.get('id')) == pid and _enabled(reply.get('value')):
            return
        if action == 'favourite' and _enabled(reply.get('success')):
            return
    # An empty or unfamiliar response may have applied the change. Check the
    # page again without sending another potentially toggling vote.
    refreshed, _ = _playlist_account_page(session, url, pid)
    if not _playlist_action_done(refreshed, action):
        raise _AccountError('The site did not confirm this action. Check the playlist before retrying.')


@site.register()
def PlaylistAction(url, action):
    if action not in _PLAYLIST_ACTIONS:
        return
    session = _session()
    if not session:
        _notify('Sign in through Browser Access / Login to use playlist actions.')
        return
    like = action == 'like'
    already = 'You already liked this playlist.' if like else 'Playlist is already in Favourites.'
    try:
        canonical = _playlist_link(url)
        if not canonical:
            raise _AccountError('The playlist link is invalid.')
        pid = canonical.rsplit('/', 1)[-1]
        source, url = _playlist_account_page(session, canonical, pid)
        if _playlist_action_done(source, action):
            _notify(already)
            return
        if like:
            # The website remembers playlist votes in browser local storage.
            # Serialize Kodi votes and keep only confirmed likes per account.
            path = os.path.join(_directory(), 'playlist-likes.db')
            with closing(sqlite3.connect(path)) as votes, votes:
                votes.execute('CREATE TABLE IF NOT EXISTS likes '
                              '(member TEXT, pid TEXT, PRIMARY KEY (member, pid))')
                added = votes.execute('INSERT OR IGNORE INTO likes (member, pid) VALUES (?, ?)',
                                      (session.account['member'], pid))
                if not added.rowcount:
                    _notify(already)
                    return
                _submit_playlist_action(session, url, pid, source, action)
        else:
            _submit_playlist_action(session, url, pid, source, action)
        _notify('Playlist liked.' if like else 'Playlist added to Favourites.')
        utils.refresh()
    except _AccountError as error:
        _notify(str(error))
    except Exception as error:
        _log('playlist action failed', action=action, status=getattr(error, 'code', ''),
             error=type(error).__name__)
        _notify('The action could not be confirmed. Check the playlist before retrying.')


_ACCOUNT_SECTIONS = {
    'playlists': ('Playlists', ('/playlists/favorites', '/playlists')),
    'subscriptions': ('Subscriptions', ('/subscriptions', '/pornstar_subscriptions', '/channel_subscriptions')),
    'favorites': ('Favourites', ('/videos/favorites',)),
    'liked': ('Liked', ('/likedvideos',)),
}


@site.register()
def AccountProfile():
    if _session():
        images = (site.img_movies, site.img_models, site.img_star, site.img_star)
        for (section, (title, _)), image in zip(_ACCOUNT_SECTIONS.items(), images):
            site.add_dir(title, '', 'AccountList', image, section=section)
    else:
        site.add_dir('Sign in to open Profile', '', 'Login', site.img_filters, Folder=False)
    _finish()


def _account_section_url(profile, section, url=''):
    origin = _account_origin(profile)
    prefix = urlsplit(profile).path if section != 'liked' else ''
    paths = [prefix + suffix for suffix in _ACCOUNT_SECTIONS[section][1]]
    if not url:
        return origin + paths[0]
    if _account_origin(url) != origin or urlsplit(url).path.rstrip('/') not in paths:
        return ''
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip('/'), parts.query, ''))


def _account_page(section, url):
    session = _session()
    if not session:
        raise _AccountError('Sign in to open Profile.')
    target = _account_section_url(session.account['url'], section, url)
    if not target:
        raise _AccountError('This link does not belong to the signed-in profile.')
    source, final = session.request(target)
    if _member_id(source) != session.account['member']:
        raise _AccountError('The site did not recognize this session. Sign in again.')
    if not _account_section_url(session.account['url'], section, final):
        raise _AccountError('The site did not return this profile page.')
    return session.account['url'], final, _document(source)


def _account_sorts(root, url):
    parts = urlsplit(url)
    for menu in root.walk('ul', cls='filterListItem'):
        choices, active, native_sort = [], 0, False
        for row in menu.children:
            if not isinstance(row, _Node) or row.tag != 'li':
                continue
            link = row.first('a')
            if not link or not link.text():
                continue
            target = _absolute(link.get('href'), url)
            params = dict(parse_qsl(urlsplit(target).query, keep_blank_values=True))
            if (_account_origin(target) == _account_origin(url) and urlsplit(target).path == parts.path
                    and ('o' in params or 'orderby' in params)):
                native_sort = True
            elif row.has('active'):
                target = url
            else:
                continue
            if row.has('active'):
                active = len(choices)
            choices.append((link.text(), _query(target, {'page': None})))
        if native_sort and len(choices) > 1:
            return choices, active
    return [], 0


def _subscription_items(root):
    items, seen = [], set()
    for link in root.walk('a'):
        url = _absolute(link.get('href'))
        path = urlsplit(url).path
        title = link.text()
        if (not _account_origin(url) or not title or url in seen or not re.fullmatch(
                r'/(?:users|model|pornstar|channels)/[^/?]+/?', path)):
            continue
        card = link.parent
        while card is not root and card.tag != 'li':
            card = card.parent
        items.append({'title': title, 'url': url, 'image': _image(card)})
        seen.add(url)
    return items


@site.register()
def AccountSort(url, section=''):
    if section not in _ACCOUNT_SECTIONS:
        return
    try:
        _, url, root = _account_page(section, url)
        choices, active = _account_sorts(root, url)
        if choices:
            selected = xbmcgui.Dialog().select('Sort by', [label for label, _ in choices], preselect=active)
            if selected >= 0:
                _open('AccountList', url=choices[selected][1], section=section)
    except _AccountError as error:
        _notify(str(error))
    except Exception as error:
        _log('profile sort unavailable', error=type(error).__name__)
        _notify('The profile sort options could not be loaded.')


@site.register()
def AccountList(url='', section='', keyword=''):
    if section not in _ACCOUNT_SECTIONS:
        _finish()
        return
    try:
        profile, url, root = _account_page(section, url)
    except Exception as error:
        _log('profile page unavailable', status=getattr(error, 'code', ''), error=type(error).__name__)
        message = str(error) if isinstance(error, _AccountError) else 'The profile page could not be loaded.'
        _notify(message)
        site.add_dir('Browser Access / Login', '', 'Login', site.img_filters, Folder=False)
        _finish()
        return

    choices, active = _account_sorts(root, url)
    if choices:
        site.add_dir('Sort by: ' + choices[active][0], url, 'AccountSort', site.img_filters,
                     section=section, Folder=False)
    nav = root.first(cls='profileSubNav')
    if nav and section in ('playlists', 'subscriptions'):
        for anchor in nav.walk('a'):
            target = _account_section_url(profile, section, _absolute(anchor.get('href'), url))
            if (target and anchor.text() and not urlsplit(target).query
                    and urlsplit(target).path != urlsplit(url).path):
                site.add_dir(anchor.text(), target, 'AccountList', site.img_cat, section=section)
    if section == 'playlists':
        scope = root.first(cls='profileContentLeft') or root.first(ident='favPlaylistSection')
        items = _playlist_items(scope, scoped=True) if scope else []
        _render_directories(items, 'PlaylistVideos')
    elif section == 'subscriptions':
        scope = root.first(ident='moreData') or root.first(cls='profileContentLeft')
        items = _subscription_items(scope) if scope else []
        _render_directories(items, 'Profile')
    else:
        scope = root.first(ident='likedVideosSection' if section == 'liked' else 'moreData')
        items = _video_items(scope, scoped=True) if scope else []
        _render_videos(items)
    if not items:
        title = _ACCOUNT_SECTIONS[section][0]
        site.add_dir('No {} found on this page.'.format('liked videos' if section == 'liked' else title.lower()),
                     '', 'NoAction', Folder=False)
    _pagination(root, url, 'AccountList', section)
    _finish()


def _lookup_groups(root):
    models, categories, tags = [], [], []
    info = root.first(cls='video-detailed-info') or root.first(cls='videoInfo') or root
    for anchor in info.walk('a'):
        href = _absolute(anchor.get('href'))
        title = anchor.text()
        if not title or not _is_site(href):
            continue
        if re.search(r'/(?:model|pornstar)/[^/?]+', href):
            models.append((title, href, 'Profile'))
    for cls, target in [('categoriesWrapper', categories), ('tagsWrapper', tags)]:
        for container in info.walk(cls=cls):
            for anchor in container.walk('a'):
                href = _absolute(anchor.get('href'))
                if anchor.text() and _is_site(href):
                    target.append((anchor.text(), href, 'List'))
    groups = []
    for heading, entries in [('Model', models), ('Categories', categories), ('Tags', tags)]:
        groups.append((heading, list(dict.fromkeys(entries))))
    return groups


_ACCOUNT_ACTIONS = {
    'favourite': ('Add to Favourites', 'Added to Favourites.', 'Already in Favourites.'),
    'like': ('Like', 'Video liked.', 'You already liked this video.'),
    'dislike': ('Dislike', 'Video disliked.', 'You already disliked this video.'),
    'subscribe': ('Subscribe', 'Subscribed.', 'You already subscribe to this uploader.'),
}


def _watch_subscribe_button(root):
    scope = root.first(cls='videoSubscribeButton')
    return next((button for button in scope.walk('button') if button.get('data-subscribe-url')),
                None) if scope else None


def _watch_action_request(source, root, url, action, member):
    headers = {'Accept': 'application/json', 'Origin': _account_origin(url),
               'X-Requested-With': 'XMLHttpRequest', '__m': member}
    if action == 'subscribe':
        button = _watch_subscribe_button(root)
        if not button or button.get('data-hidden') == '1' or button.get('data-login') == '1':
            raise _AccountError('This uploader is unavailable for subscriptions.')
        if button.get('data-subscribed') == '1':
            return None
        endpoint = _absolute(button.get('data-subscribe-url'), url)
        query = dict(parse_qsl(urlsplit(endpoint).query))
        if not query.get('token') or not query.get('id') or query['id'] != button.get('data-id'):
            raise _AccountError('The uploader subscription could not be verified.')
        path, data = '/user/subscribe_add_json', b''
    else:
        config = next(_json_after(source, r'\bWIDGET_RATINGS_LIKE_FAV\s*=\s*'), {})
        if not isinstance(config, dict) or config.get('controller') != 'video' or not _enabled(config.get('loggedIn')):
            raise _AccountError('Video actions are unavailable on this page.')
        key = dict(parse_qsl(urlsplit(url).query)).get('viewkey')
        token = config.get('token')
        if not key or key != config.get('vkey') or not isinstance(token, str) or not token:
            raise _AccountError('The video action could not be verified.')
        if action == 'favourite':
            if _enabled(config.get('isFavourite')):
                return None
            endpoint = _absolute(config.get('favouriteUrl'), url)
            path = '/video/favourite'
            data = {'id': config.get('itemIdNum'), 'token': token, 'toggle': '1'}
        else:
            like = action == 'like'
            if config.get('canVote') is False or (not like and config.get('canDownVoteBlocker') is False):
                raise _AccountError('Voting is unavailable for this video.')
            if str(config.get('userVotedVideoDetail')) == str(int(like)):
                return None
            endpoint = _absolute(config.get('voteUrl'), url)
            path = '/api/v1/video/rate'
            if _enabled(config.get('useFetch')):
                data = {'item_id': config.get('itemId'), 'token': token, 'type': 'video', 'value': like}
            else:
                data = {'id': config.get('itemId'), 'vkey': key, 'token': token, 'value': int(like),
                        'current': config.get('currentUp' if like else 'currentDown')}
        if not re.fullmatch(r'[1-9]\d*', str(data.get('id', data.get('item_id')))):
            raise _AccountError('The video ID is unavailable.')
        if action == 'favourite' and not root.first(cls='js-favoriteBtn'):
            headers['Content-Type'] = 'application/x-www-form-urlencoded'
            data = urlencode(data).encode('utf-8')
        else:
            headers['Content-Type'] = 'application/json; charset=UTF-8'
            data = json.dumps(data).encode('utf-8')
    if _account_origin(endpoint) != _account_origin(url) or urlsplit(endpoint).path != path:
        raise _AccountError('The video action endpoint could not be verified.')
    return endpoint, headers, data


def _account_video_action(url, action, session):
    _, success, already = _ACCOUNT_ACTIONS[action]
    try:
        if _session() is not session:
            raise _AccountError('The session changed. Open Lookup Info again.')
        source, watch_url = session.request(url)
        if _member_id(source) != session.account['member']:
            raise _AccountError('The site did not recognize this session. Sign in again.')
        key = dict(parse_qsl(urlsplit(url).query)).get('viewkey')
        if (urlsplit(watch_url).path != '/view_video.php' or not key
                or dict(parse_qsl(urlsplit(watch_url).query)).get('viewkey') != key):
            raise _AccountError('The site did not return this video.')
        root = _document(source)
        request = _watch_action_request(source, root, watch_url, action, session.account['member'])
        if request is None:
            _notify(already)
            return
        if action == 'subscribe':
            button = _watch_subscribe_button(root)
            if (button.get('data-content-partner') == '1' and button.get('data-is-pornhub') != '1'
                    and not xbmcgui.Dialog().yesno('Subscribe', 'Subscribe to this partner and all of its channels?')):
                return
        if _session() is not session:
            raise _AccountError('The session changed. Open Lookup Info again.')
        endpoint, headers, data = request
        body, _ = session.request(endpoint, watch_url, headers, data)
        try:
            reply = json.loads(body)
        except ValueError:
            reply = None
        if isinstance(reply, dict) and 'success' in reply and not _enabled(reply['success']):
            raise _AccountError('The site declined this action.')
        confirmed = isinstance(reply, dict) and _enabled(reply.get('success'))
        if action == 'favourite' and isinstance(reply, dict) and 'action' in reply:
            confirmed = reply['action'] == 'remove'
        if not confirmed:
            # Some versions return an empty JSON array for a vote. Verify the
            # new state with a GET and never repeat a potentially toggling POST.
            refreshed, _ = session.request(watch_url)
            confirmed = (_member_id(refreshed) == session.account['member']
                         and _watch_action_request(refreshed, _document(refreshed), watch_url,
                                                   action, session.account['member']) is None)
        _notify(success if confirmed else 'The site did not confirm this action.')
        if confirmed:
            utils.refresh()
    except _AccountError as error:
        _notify(str(error))
    except Exception as error:
        _log('video action failed', action=action, status=getattr(error, 'code', ''),
             error=type(error).__name__)
        _notify('The action could not be confirmed. Check the video before retrying.')


@site.register()
def LookupInfo(url):
    session = _session()
    source = _fetch(url, fresh=bool(session))
    groups = _lookup_groups(_document(source))
    labels, targets = [], []
    for heading, entries in groups:
        if entries:
            labels.append('[B]{}[/B]'.format(heading))
            targets.append(None)
            for title, target, mode in entries:
                labels.append('    ' + title)
                targets.append((target, mode))
    if session and _member_id(source) == session.account['member']:
        labels.append('[B]Account[/B]')
        targets.append(None)
        for action, (title, _, _) in _ACCOUNT_ACTIONS.items():
            labels.append('    ' + title)
            targets.append((url, action))
    if not targets:
        _notify('No model, categories or tags were found.')
        return
    selected = 0
    while True:
        selected = xbmcgui.Dialog().select('Lookup Info', labels, preselect=selected)
        if selected < 0:
            return
        if targets[selected]:
            target, mode = targets[selected]
            if mode in _ACCOUNT_ACTIONS:
                _account_video_action(target, mode, session)
            else:
                _open(mode, url=target)
            return


@site.register()
def RelatedMenu(url):
    selected = xbmcgui.Dialog().select('Related / Recommended / Playlists',
                                     ['Related Videos', 'Recommended Videos', 'Playlists'])
    if selected >= 0:
        _open('Related', url=url, section=('related', 'recommended', 'playlists')[selected])


@site.register()
def Related(url, section='related'):
    root = _document(_fetch(url))
    if section == 'playlists':
        scope = root.first(ident='under-player-playlists') or root.first(ident='videoPlayList')
        items = _playlist_items(scope, scoped=True) if scope else []
        _render_directories(items, 'PlaylistVideos')
        _notice(root, len(items), 'playlists')
    else:
        ident = 'recommendedVideosListing' if section == 'recommended' else 'relatedVideosListing'
        scope = root.first(ident=ident)
        items = _video_items(scope, scoped=True) if scope else []
        _render_videos(items)
        _notice(root, len(items))
    _finish()


def _json_after(source, pattern):
    decoder = json.JSONDecoder()
    for match in re.finditer(pattern, source):
        try:
            yield decoder.raw_decode(source[match.end():].lstrip())[0]
        except (ValueError, TypeError):
            continue


def _media_definitions(source):
    for data in _json_after(source, r'\b(?:var\s+)?flashvars_\d+\s*=\s*'):
        if isinstance(data, dict) and isinstance(data.get('mediaDefinitions'), list) and data['mediaDefinitions']:
            return data['mediaDefinitions']
    for data in _json_after(source, r'[\"\']mediaDefinitions[\"\']\s*:\s*'):
        if isinstance(data, list) and data:
            return data
    return _legacy_definitions(source)


class _StaticJS:
    """Read literal data and string concatenations, without executing JavaScript."""
    def __init__(self, source, variables, start=0):
        self.source, self.variables, self.position = source, variables, start
        self.depth = 0

    def whitespace(self):
        while self.position < len(self.source):
            if self.source[self.position].isspace():
                self.position += 1
            elif self.source.startswith('/*', self.position):
                end = self.source.find('*/', self.position + 2)
                if end < 0:
                    raise ValueError('Unclosed comment')
                self.position = end + 2
            else:
                break

    def string(self):
        quote_character = self.source[self.position]
        self.position += 1
        result = []
        while self.position < len(self.source):
            char = self.source[self.position]
            self.position += 1
            if char == quote_character:
                return ''.join(result)
            if char != '\\':
                result.append(char)
                continue
            escaped = self.source[self.position]
            self.position += 1
            if escaped in ('u', 'x'):
                length = 4 if escaped == 'u' else 2
                result.append(chr(int(self.source[self.position:self.position + length], 16)))
                self.position += length
            elif escaped not in ('\n', '\r'):
                result.append({'n': '\n', 'r': '\r', 't': '\t', 'b': '\b', 'f': '\f',
                               'v': '\v', '0': '\0'}.get(escaped, escaped))
        raise ValueError('Unclosed string')

    def value(self):
        result = self.primary()
        self.whitespace()
        while self.source[self.position:self.position + 1] == '+':
            self.position += 1
            right = self.primary()
            if isinstance(result, str) and isinstance(right, str):
                result += right
            elif isinstance(result, (int, float)) and isinstance(right, (int, float)):
                result += right
            else:
                raise ValueError('Unsupported concatenation')
            self.whitespace()
        return result

    def primary(self):
        self.whitespace()
        self.depth += 1
        if self.depth > 40 or self.position >= len(self.source):
            raise ValueError('Invalid literal')
        try:
            char = self.source[self.position]
            if char in ('"', "'"):
                return self.string()
            if char in ('[', '{'):
                mapping = char == '{'
                closing = '}' if mapping else ']'
                result = {} if mapping else []
                self.position += 1
                self.whitespace()
                while self.source[self.position:self.position + 1] != closing:
                    if mapping:
                        self.whitespace()
                        if self.source[self.position] in ('"', "'"):
                            key = self.string()
                        else:
                            match = re.match(r'[A-Za-z_$][\w$]*', self.source[self.position:])
                            if not match:
                                raise ValueError('Unsupported key')
                            key = match.group(0)
                            self.position += len(key)
                        self.whitespace()
                        if self.source[self.position:self.position + 1] != ':':
                            raise ValueError('Expected colon')
                        self.position += 1
                        result[key] = self.value()
                    else:
                        result.append(self.value())
                    self.whitespace()
                    if self.source[self.position:self.position + 1] == ',':
                        self.position += 1
                        self.whitespace()
                    elif self.source[self.position:self.position + 1] != closing:
                        raise ValueError('Unsupported expression')
                self.position += 1
                return result
            match = re.match(r'-?\d+(?:\.\d+)?|[A-Za-z_$][\w$]*', self.source[self.position:])
            if not match:
                raise ValueError('Unsupported expression')
            token = match.group(0)
            self.position += len(token)
            if token in ('true', 'false', 'null', 'undefined'):
                return {'true': True, 'false': False, 'null': None, 'undefined': None}[token]
            if token in self.variables:
                return self.variables[token]
            if re.fullmatch(r'-?\d+(?:\.\d+)?', token):
                return float(token) if '.' in token else int(token)
            raise ValueError('Unresolved variable')
        finally:
            self.depth -= 1


def _legacy_definitions(source):
    assignments = list(re.finditer(r'\b(?:var|let|const)\s+([A-Za-z_$][\w$]*)\s*=', source))[:400]
    variables = {}
    for unused in range(3):
        for match in assignments:
            name = match.group(1)
            if name in variables:
                continue
            try:
                reader = _StaticJS(source, variables, match.end())
                value = reader.value()
                reader.whitespace()
                if source[reader.position:reader.position + 1] not in (';', ',', '<', ''):
                    continue
                variables[name] = value
            except (ValueError, IndexError, TypeError, RecursionError):
                continue
    definitions = []
    for name, value in variables.items():
        if name.startswith('flashvars') and isinstance(value, dict):
            media = value.get('mediaDefinitions')
            if isinstance(media, list):
                definitions.extend(x for x in media if isinstance(x, dict))
        elif name.startswith('qualityItems') and isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    definitions.append({'videoUrl': item.get('url'), 'quality': item.get('quality')})
        elif name.startswith(('quality_', 'media_')) and isinstance(value, str) and value.startswith(('http://', 'https://')):
            definitions.append({'videoUrl': value, 'quality': _quality(name, value)})
    return definitions


def _quality(value, url=''):
    text = str(value) if not isinstance(value, (list, dict)) else ''
    match = re.search(r'(\d{3,4})', text) or re.search(r'(\d{3,4})[pP](?:_|/|\.)', url)
    return match.group(1) if match else ''


def _stream_candidates(source, page_url):
    candidates, seen = [], set()
    definitions = _media_definitions(source)

    def add(media):
        if not isinstance(media, dict):
            return
        url = media.get('videoUrl') or ''
        if not isinstance(url, str):
            return
        url = unescape(url).replace('\\/', '/')
        if not url.startswith(('https://', 'http://')):
            return
        if media.get('drm') or media.get('encrypted'):
            return
        quality = _quality(media.get('quality'), url)
        extension = urlsplit(url).path.lower()
        format_name = str(media.get('format') or '').lower()
        if extension.endswith('.m3u8') or format_name == 'hls':
            format_name = 'hls'
        elif extension.endswith('.mpd') or format_name == 'dash':
            format_name = 'dash'
        else:
            format_name = 'mp4'
        if url not in seen:
            seen.add(url)
            candidates.append({'quality': quality or '0', 'url': url, 'format': format_name})

    for media in definitions:
        if not isinstance(media, dict):
            continue
        url = media.get('videoUrl') or ''
        if not isinstance(url, str):
            continue
        url = unescape(url).replace('\\/', '/')
        if '/get_media' in url or media.get('remote'):
            if not _is_site(url):
                continue
            try:
                raw = _request_text(url, BASE, _media_headers(url), fresh=True)
                data = json.loads(raw)
            except (ValueError, TypeError):
                continue
            if isinstance(data, dict):
                data = data.get('mediaDefinitions') or data.get('data') or data.get('sources') or []
            if isinstance(data, list):
                for entry in data:
                    add(entry)
            continue
        add(media)
    if not candidates and not definitions:
        # Older pages expose the same ordinary media records without flashvars.
        for url, quality in re.findall(r'"videoUrl"\s*:\s*"([^"]+)"\s*,\s*"quality"\s*:\s*"(\d+)"', source):
            add({'videoUrl': url, 'quality': quality})
    return candidates


def _streams(source, page_url):
    candidates = _stream_candidates(source, page_url)
    direct = {x['quality']: x['url'] for x in candidates if x['format'] == 'mp4'}
    return direct or {x['quality']: x['url'] for x in candidates}


def _media_headers(url):
    headers = _headers(url)
    headers['Referer'] = BASE
    headers['Origin'] = BASE.rstrip('/')
    return headers


def _hls_children(data, base, quality):
    lines = data.decode('utf-8', 'replace').splitlines()
    variants, audio = [], []
    for index, raw in enumerate(lines):
        line = raw.strip()
        if line.startswith('#EXT-X-STREAM-INF:'):
            uri = next((value.strip() for value in lines[index + 1:]
                        if value.strip() and not value.lstrip().startswith('#')), '')
            resolution = re.search(r'RESOLUTION=(\d+)x(\d+)', line)
            group = re.search(r'AUDIO="([^"]+)"', line)
            if uri:
                height = min(int(resolution.group(1)), int(resolution.group(2))) if resolution else 0
                variants.append((_absolute(uri, base), height, group.group(1) if group else ''))
        elif line.startswith('#EXT-X-MEDIA:') and 'TYPE=AUDIO' in line:
            uri = re.search(r'URI="([^"]+)"', line)
            group = re.search(r'GROUP-ID="([^"]+)"', line)
            if uri:
                audio.append((_absolute(uri.group(1), base), group.group(1) if group else ''))
    if not variants:
        return [audio[0][0]] if audio else []
    goal = int(quality or 0)
    chosen = min(variants, key=lambda value: abs(value[1] - goal)) if goal else variants[0]
    result = [chosen[0]]
    if chosen[2]:
        matching_audio = next((uri for uri, group in audio if group == chosen[2]), '')
        if matching_audio:
            result.append(matching_audio)
    return list(dict.fromkeys(result))


def _hls_ready(data, base, quality, deadline, depth=0, manifests=None):
    if manifests is not None:
        manifests[base] = data
    children = _hls_children(data, base, quality)
    if not children:
        return any(line.strip() and not line.lstrip().startswith(b'#') for line in data.splitlines())
    if depth >= 2:
        return False
    for url in children:
        if url == base:
            return False
        ready = False
        for attempt in (1, 2):
            if time.monotonic() >= deadline:
                break
            try:
                timeout = max(1, min(5, deadline - time.monotonic()))
                with _media_open(Request(url, headers=_media_headers(url)), timeout=timeout) as response:
                    child = response.read(262144)
                    final = response.geturl() if hasattr(response, 'geturl') else url
                if child.lstrip().startswith(b'#EXTM3U'):
                    ready = _hls_ready(child, final, quality, deadline, depth + 1, manifests)
                if ready:
                    break
            except Exception as error:
                status = getattr(error, 'code', '')
                _log('HLS child request failed', attempt=attempt, status=status,
                     error=type(error).__name__, host=urlsplit(url).hostname)
                if status and status not in (408, 429, 500, 502, 503, 504):
                    break
        if not ready:
            return False
    return True


def _probe_stream(candidate, deadline=None):
    deadline = deadline or time.monotonic() + 15
    headers = _media_headers(candidate['url'])
    headers.update({'Accept-Encoding': 'identity', 'Cache-Control': 'no-cache'})
    if candidate['format'] == 'mp4':
        # Some CDNs reject HEAD. Read only the start of the file with GET.
        headers['Range'] = 'bytes=0-2047'
    try:
        timeout = max(1, min(6, deadline - time.monotonic()))
        with _media_open(Request(candidate['url'], headers=headers), timeout=timeout) as response:
            content_type = response.headers.get('Content-Type', '').lower()
            data = response.read(262144 if candidate['format'] != 'mp4' else 2048)
            final = response.geturl() if hasattr(response, 'geturl') else candidate['url']
        if candidate['format'] == 'hls':
            manifests = {}
            valid = data.lstrip().startswith(b'#EXTM3U') and _hls_ready(
                data, final, candidate['quality'], deadline, manifests=manifests)
            if valid:
                candidate['_manifests'] = manifests
        elif candidate['format'] == 'dash':
            valid = b'<MPD' in data and b'ContentProtection' not in data
        else:
            valid = bool(data) and not data.lstrip().startswith((b'<', b'{', b'[')) and (
                'video/' in content_type or 'octet-stream' in content_type or b'ftyp' in data[:64])
        if valid:
            # urllib follows CDN redirects. Give Kodi the destination that was
            # actually validated, including its replacement signature parameters.
            if final != candidate['url']:
                _log('using CDN redirect', source_host=urlsplit(candidate['url']).hostname,
                     destination_host=urlsplit(final).hostname)
            candidate['url'] = final
        return valid
    except Exception as error:
        _log('stream request failed', format=candidate['format'], quality=candidate['quality'],
             host=urlsplit(candidate['url']).hostname, status=getattr(error, 'code', ''),
             error=type(error).__name__)
        return False


def _select_playable(candidates, selection=None):
    if selection is None:
        selection = {}
    numeric = {x['quality']: x['url'] for x in candidates if x['quality'] != '0'}
    if 'quality' in selection:
        selected = selection['quality']
    else:
        picked = utils.prefquality(numeric, sort_by=lambda value: int(value), reverse=True) if numeric else None
        if numeric and not picked:
            selection['cancelled'] = True
            return None
        selected = next((x['quality'] for x in candidates if x['url'] == picked), '0')
        selection['quality'] = selected
    order = {'mp4': 0, 'hls': 1, 'dash': 2}
    options = sorted(candidates, key=lambda item: (
        item['quality'] != selected, item['quality'] == '0',
        abs(int(item['quality']) - int(selected)), order[item['format']]))
    deadline = time.monotonic() + 18
    for candidate in options[:6]:
        if time.monotonic() >= deadline:
            break
        if _probe_stream(candidate, deadline):
            return candidate
    return None


def _start_relay(candidate):
    folder = os.path.join(_directory(), 'playback')
    os.makedirs(folder, exist_ok=True)
    nonce = secrets.token_hex(20)
    path = os.path.join(folder, nonce + '.json')
    ready_path = path + '.ready'
    session = _session()
    jar = session.jar if session else getattr(utils, 'cj', [])
    cookies = []
    origin_host = urlsplit(candidate['url']).hostname or ''
    for cookie in jar or []:
        domain = cookie.domain.lstrip('.')
        if domain == origin_host or domain == 'phncdn.com' or domain.endswith('.phncdn.com'):
            cookies.append(_cookie_record(cookie))
    context = getattr(utils, 'ssl_context', None)
    config = {'nonce': nonce, 'url': candidate['url'], 'headers': _media_headers(candidate['url']),
              'verify_ssl': bool(session) or context is None or context.verify_mode != ssl.CERT_NONE,
              'browser_session': bool(session),
              'manifests': {url: data.decode('utf-8', 'replace')
                            for url, data in candidate.get('_manifests', {}).items()},
              'cookies': cookies}
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
        json.dump(config, handle)
    script = os.path.abspath(__file__).replace('"', '')
    xbmc.executebuiltin('RunScript("{}",--pornhub-relay,"{}")'.format(script, path.replace('"', '')))
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        try:
            with open(ready_path, encoding='utf-8') as handle:
                result = json.load(handle)
            if result.get('url', '').startswith('http://127.0.0.1:'):
                _log('HLS relay ready')
                return result['url']
        except (OSError, ValueError):
            pass
        xbmc.sleep(100)
    _log('HLS relay startup failed')
    try:
        os.remove(path)
    except OSError:
        pass
    raise RuntimeError('HLS relay did not start')


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    try:
        selected, selection, candidates = None, {}, []
        for attempt in (1, 2):
            source = _fetch(url, fresh=True)
            candidates = _stream_candidates(source, url)
            _log('resolved streams', attempt=attempt, candidates=len(candidates),
                 formats=','.join(sorted({x['format'] for x in candidates})))
            selected = _select_playable(candidates, selection) if candidates else None
            if selected or selection.get('cancelled'):
                break
            if attempt == 1:
                _log('retrying with fresh playback URLs')
        if selection.get('cancelled'):
            return
        if not selected:
            _notify('No reachable stream was found after retrying. Please check the Kodi log.')
            return
        _log('starting playback', format=selected['format'], quality=selected['quality'])
        link = _start_relay(selected) if selected['format'] == 'hls' and not download else selected['url']
        player.play_from_direct_link(link + '|' + urlencode(_media_headers(selected['url']), quote_via=quote))
    except Exception as error:
        _log('stream resolution failed', error=type(error).__name__)
        _notify('The stream could not be opened. Please try again.')
    finally:
        player.progress.close()
