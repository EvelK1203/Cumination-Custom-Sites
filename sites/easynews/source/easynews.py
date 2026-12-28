"""Easynews 2.0 custom site for CuMination. Author: EvelK."""

import base64
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import closing, contextmanager
from copy import copy
from datetime import date
import gzip
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
from http.cookiejar import Cookie, DefaultCookiePolicy, LWPCookieJar
from http.cookies import SimpleCookie, CookieError
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sqlite3
import ssl
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlsplit
from urllib.request import (HTTPBasicAuthHandler, HTTPCookieProcessor, HTTPPasswordMgrWithDefaultRealm,
                            HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener)
import zlib

import requests
from kodi_six import xbmc, xbmcgui, xbmcplugin, xbmcvfs
from resources.lib import basics, utils
from resources.lib.customsite import CustomSite
from requests.cookies import get_cookie_header
from requests.utils import default_user_agent

site = CustomSite('EvelK', 'easynews')
MEMBERS = 'members.easynews.com'
ORIGIN = 'https://' + MEMBERS
HOME = ORIGIN + '/2.0/'
LOGIN = ORIGIN + '/login/'
API = HOME + 'search/solr-search/advanced'
BROWSER_API = HOME + 'search/solr-search/'
MODERN_HOME = ORIGIN + '/3.0/'
MODERN_API = MODERN_HOME + 'api/search'
THUMBS = 'https://th.easynews.com/'
REMEMBERED_LOGIN_PATH = Path(basics.profileDir) / 'easynews-login.dat'
PAGE_SIZE = 50
MODERN_PAGE_SIZE = 100
MAX_SEARCH_BYTES = 8 * 1024 * 1024
HISTORY_PAGE = 25
COOKIE_IMPORT_LIMIT = 256 * 1024
DEFAULT_UA = default_user_agent('CuMination Easynews/1.0')
FORMATS = set(('3gp 3g2 asf avi divx f4v flv m2t m2ts m4v mkv mov mp4 mpe '
               'mpeg mpg mts ogm ogv qt rm rmvb ts vob webm wmv').split())
GROUP = re.compile(r'(?<![\w.-])[a-z0-9][a-z0-9_+\-]*(?:\.[a-z0-9][a-z0-9_+\-]*)+'
                   r'(?![\w.-])', re.I)
FILE_KEY = re.compile(r'[a-zA-Z0-9_-]{41,80}')
TITLE_WORD = re.compile(r'[^\W_]+')
SORT_CHOICES = (
    ('Post date newest first', 'dtime', '-'),
    ('Post date oldest first', 'dtime', '+'),
    ('Largest files first', 'dsize', '-'),
    ('Smallest files first', 'dsize', '+'),
)
RESOLUTIONS = ('All resolutions', '720p', '1080p', '2160p (4K)')
RES_TERMS = ('', '720', '1080', '2160')
HTTP_FAILURES = (requests.RequestException, OSError)


class EasynewsError(Exception):
    pass


class SignInRequired(EasynewsError):
    pass


class SearchFormatError(ValueError):
    pass


class MemberRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not trusted_url(newurl, MEMBERS):
            raise EasynewsError('Easynews sent an unexpected redirect.')
        if urlsplit(newurl).path.rstrip('/') == '/login':
            raise SignInRequired('Open Browser Access / Login to sign in again.')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@contextmanager
def database():
    with closing(sqlite3.connect(basics.favoritesdb, timeout=10)) as db:
        with db:
            db.execute('''CREATE TABLE IF NOT EXISTS easynews_search_history
                          (query TEXT COLLATE NOCASE, newsgroup TEXT, searched REAL NOT NULL,
                           PRIMARY KEY (query, newsgroup))''')
            db.execute('''CREATE TABLE IF NOT EXISTS easynews_play_history
                          (id TEXT PRIMARY KEY, video TEXT NOT NULL, played REAL NOT NULL)''')
            db.execute('''CREATE TABLE IF NOT EXISTS easynews_saved_groups
                          (name TEXT PRIMARY KEY COLLATE NOCASE)''')
            db.execute('''CREATE TABLE IF NOT EXISTS easynews_ignored_groups
                          (name TEXT PRIMARY KEY COLLATE NOCASE)''')
            db.execute('''CREATE TABLE IF NOT EXISTS easynews_preferences
                          (name TEXT PRIMARY KEY, value TEXT NOT NULL)''')
            yield db


def preference(db, name, default):
    row = db.execute('SELECT value FROM easynews_preferences WHERE name=?', (name,)).fetchone()
    return row[0] if row else default


def options():
    with database() as db:
        return (int(preference(db, 'sort', '0')), int(preference(db, 'resolution', '0')),
                filename_search_enabled(db))


def filename_search_enabled(db):
    return preference(db, 'filename_search', '1') == '1'


def set_preferences(db, values):
    db.executemany('INSERT OR REPLACE INTO easynews_preferences VALUES (?, ?)', values.items())


def tell(message):
    utils.notify('Easynews', message, icon=site.image)


def report_failure(operation, error, fallback):
    if isinstance(error, requests.exceptions.SSLError):
        failed_verification = 'CERTIFICATE_VERIFY_FAILED' in str(error)
        message = ('Kodi could not verify the Easynews HTTPS certificate.' if failed_verification
                   else 'Kodi could not establish a secure HTTPS connection to Easynews.')
    elif isinstance(error, requests.exceptions.Timeout):
        message = 'Easynews did not respond in time.'
    elif isinstance(error, requests.exceptions.ConnectionError):
        message = 'Kodi could not reach Easynews over the network.'
    elif isinstance(error, PermissionError):
        message = 'Kodi could not access the Easynews files in its local profile.'
    elif isinstance(error, EasynewsError) and str(error):
        message = str(error)
    else:
        message = fallback
    # Log only app-provided messages and exception types. Network exceptions can contain URLs.
    xbmc.log('Easynews {} failed ({}). {}'.format(operation, type(error).__name__, message), xbmc.LOGERROR)
    return message


def finish():
    basics.eod(cache=False)


def route(mode, **params):
    # JSON-valued parameters retain literal "true", "false", and "none" search strings
    # through CuMination's dispatcher coercion.
    if 'query' in params:
        params['query'] = json.dumps(params['query'], ensure_ascii=False)
    return sys.argv[0] + '?' + urlencode(dict(params, mode=site.get_full_mode(mode)))


def action(label, mode, **params):
    return label, 'RunPlugin({})'.format(route(mode, **params))


def folder(label, mode, icon=None, context=None, is_folder=True, **params):
    item = xbmcgui.ListItem(label=label)
    image = icon or site.image
    if image:
        item.setArt({'icon': image, 'thumb': image})
    if context:
        item.addContextMenuItems(context)
    xbmcplugin.addDirectoryItem(basics.addon_handle, route(mode, **params), item, is_folder)


def label_text(value):
    # Keep Usenet text from injecting Kodi markup.
    return re.sub(r'\[(/?(?:COLOR|B|I|UPPERCASE|LOWERCASE|CAPITALIZE|LIGHT|CR)\b[^\]]*)\]',
                  r'［\1］', value, flags=re.I)


def load_cookies(use_saved=True):
    jar = LWPCookieJar(policy=DefaultCookiePolicy(
        strict_ns_domain=DefaultCookiePolicy.DomainStrictNonDomain))
    if use_saved:
        if os.path.isfile(basics.cookiePath):
            jar.load(basics.cookiePath, ignore_discard=True)
        else:
            for cookie in utils.cj:
                jar.set_cookie(copy(cookie))
    return jar


def member_domain(domain):
    return domain.lower().lstrip('.') in (MEMBERS, 'easynews.com')


def member_cookies(jar):
    return [cookie for cookie in jar if member_domain(cookie.domain) and not cookie.is_expired()]


def write_session(jar, ua):
    merged = load_cookies()
    for cookie in member_cookies(merged):
        merged.clear(cookie.domain, cookie.path, cookie.name)
    for cookie in member_cookies(jar):
        merged.set_cookie(copy(cookie))
    fd, temp = tempfile.mkstemp(prefix='easynews-cookies-', dir=basics.profileDir)
    os.close(fd)
    try:
        merged.save(temp, ignore_discard=True)
        os.replace(temp, basics.cookiePath)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    for cookie in member_cookies(utils.cj):
        utils.cj.clear(cookie.domain, cookie.path, cookie.name)
    for cookie in member_cookies(jar):
        utils.cj.set_cookie(copy(cookie))
    with database() as db:
        set_preferences(db, {'user_agent': ua})
    REMEMBERED_LOGIN_PATH.unlink(missing_ok=True)


def cookie(name, value, domain=MEMBERS, path='/', expires=None, http_only=False):
    if (not isinstance(name, str) or not isinstance(value, str)
            or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name)
            or any(ord(ch) < 32 or ord(ch) >= 127 or ch == ';' for ch in value)):
        raise ValueError('Invalid cookie name or value.')
    if not isinstance(path, str) or not path.startswith('/') or not member_domain(domain):
        raise ValueError('Invalid Easynews cookie scope.')
    return Cookie(version=0, name=name, value=value, port=None, port_specified=False,
                  domain=domain.lower(), domain_specified=domain.startswith('.'),
                  domain_initial_dot=domain.startswith('.'), path=path, path_specified=True,
                  secure=True, expires=expires, discard=expires is None, comment=None,
                  comment_url=None, rest={'HttpOnly': None} if http_only else {}, rfc2109=False)


def import_cookies(text):
    lines = text.lstrip('\ufeff').splitlines()
    ua = ''
    cookie_lines = []
    for line in lines:
        match = re.match(r'^\s*#?\s*(?:user-agent|useragent|user_agent|ua)\s*[:=]\s*(.+)$',
                         line, re.I)
        if match:
            ua = match[1].strip()
        else:
            cookie_lines.append(line)
    text = '\n'.join(cookie_lines).strip()
    jar = load_cookies(False)
    if text.startswith(('[', '{')):
        data = json.loads(text)
        if isinstance(data, dict):
            ua = data.get('userAgent') or data.get('user_agent') or ua
            data = data.get('cookies', data.get('cookie', []))
        if isinstance(data, list):
            for entry in data:
                domain = entry.get('domain') or MEMBERS
                if not member_domain(domain):
                    continue
                expiry = entry.get('expirationDate') or entry.get('expires') or entry.get('expiry')
                expiry = int(float(expiry)) if expiry and float(expiry) > 0 else None
                if expiry and expiry > 100000000000:
                    expiry //= 1000
                if not entry.get('hostOnly', True) and not domain.startswith('.'):
                    domain = '.' + domain
                jar.set_cookie(cookie(entry['name'], entry['value'], domain,
                                      entry.get('path', '/'), expiry, entry.get('httpOnly', False)))
        elif isinstance(data, str):
            raw, _ = import_cookies(data)
            jar = raw
    elif any(line.count('\t') >= 6 for line in cookie_lines):
        for line in cookie_lines:
            http_only = line.startswith('#HttpOnly_')
            if http_only:
                line = line[len('#HttpOnly_'):]
            elif line.startswith('#') or not line.strip():
                continue
            if line.count('\t') < 6:
                continue
            domain, include_subdomains, path, _, expiry, name, value = line.split('\t', 6)
            if not member_domain(domain):
                continue
            domain = ('.' if include_subdomains.upper() == 'TRUE' else '') + domain.lstrip('.')
            jar.set_cookie(cookie(name, value, domain, path, int(expiry) or None, http_only))
    else:
        raw = SimpleCookie()
        raw.load(re.sub(r'^\s*Cookie:\s*', '', text, flags=re.I))
        for name, data in raw.items():
            jar.set_cookie(cookie(name, data.value))
    if not member_cookies(jar):
        raise ValueError('No unexpired Easynews cookies found.')
    if not isinstance(ua, str) or any(ord(ch) < 32 or ord(ch) >= 127 for ch in ua):
        raise ValueError('Invalid User-Agent.')
    return jar, ua


def trusted_url(url, host):
    try:
        parts = urlsplit(url)
        return (parts.scheme == 'https' and parts.hostname == host
                and parts.port in (None, 443) and not (parts.username or parts.password))
    except ValueError:
        return False


def kodi_headers(url, headers):
    return url + '|' + urlencode(headers, quote_via=quote)


def authorization(username, password):
    token = base64.b64encode((username + ':' + password).encode('utf-8')).decode('ascii')
    return 'Basic ' + token


def windows_login_protection(data, protect):
    import ctypes
    from ctypes import wintypes

    class DataBlob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.c_void_p)]

    crypt32 = ctypes.WinDLL('crypt32', use_last_error=True)
    operation = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    operation.argtypes = [ctypes.POINTER(DataBlob), ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DataBlob)]
    operation.restype = wintypes.BOOL
    local_free = ctypes.WinDLL('kernel32').LocalFree
    local_free.argtypes = [ctypes.c_void_p]
    local_free.restype = ctypes.c_void_p
    buffer = ctypes.create_string_buffer(data)
    source = DataBlob(len(data), ctypes.addressof(buffer))
    target = DataBlob()
    # Use the Windows user scope and disallow system credential prompts.
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        local_free(target.data)


def load_remembered_login():
    try:
        with REMEMBERED_LOGIN_PATH.open('rb') as saved:
            data = saved.read(65537)
        if len(data) > 65536:
            raise ValueError('Invalid saved login size.')
        if os.name == 'nt':
            data = windows_login_protection(data, protect=False)
        credentials = json.loads(data)
        if (not isinstance(credentials, list) or len(credentials) != 2
                or not all(isinstance(value, str) and value for value in credentials)):
            raise ValueError('Invalid saved login.')
        return tuple(credentials)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, ImportError) as exc:
        raise SignInRequired('Open Browser Access / Login to replace or clear your saved Easynews login.') from exc


def save_remembered_login(credentials):
    data = json.dumps(credentials).encode('utf-8')
    if os.name == 'nt':
        data = windows_login_protection(data, protect=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=REMEMBERED_LOGIN_PATH.parent,
                                         prefix='easynews-login-', delete=False) as temp:
            temp_path = Path(temp.name)
            temp.write(data)
        os.replace(temp_path, REMEMBERED_LOGIN_PATH)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


class EasynewsClient(requests.Session):
    def __init__(self, jar=None, ua=None, *, credentials=None):
        super().__init__()
        self.trust_env = False
        if jar is None and credentials is None:
            credentials = load_remembered_login()
        self.credentials = credentials
        self.account_auth = authorization(*credentials) if credentials else None
        self.cookies = jar if jar is not None else load_cookies(use_saved=not credentials)
        if credentials:
            # The members endpoints use the account cookie alongside Basic auth.
            self.cookies.set_cookie(cookie('chickenlicker', quote(':'.join(credentials), safe=''), http_only=True))
            ua = ua or DEFAULT_UA
        if ua is None:
            with database() as db:
                ua = preference(db, 'user_agent', '')
        self.headers['User-Agent'] = ua or DEFAULT_UA

    def cookie_login(self, url):
        header = get_cookie_header(self.cookies, requests.Request('GET', url).prepare()) or ''
        for part in header.split(';'):
            name, _, value = part.strip().partition('=')
            if name == 'chickenlicker':
                username, sep, password = unquote(value.strip('"')).partition(':')
                if sep and username and password:
                    return username, password
        return None

    def basic_auth(self, url):
        credentials = self.cookie_login(url)
        return authorization(*credentials) if credentials else None

    def member_request(self, url, method='GET', data=None, headers=None, playback=False):
        headers = dict(headers or {})
        for _ in range(6):
            if not trusted_url(url, MEMBERS):
                raise EasynewsError('Easynews sent an unexpected redirect.')
            if self.account_auth:
                headers['Authorization'] = self.account_auth
            response = self.request(method, url, data=data, headers=headers, allow_redirects=False,
                                    timeout=(4, 9), stream=playback)
            if response.status_code == 401 and method == 'GET' and 'Authorization' not in headers:
                basic = self.basic_auth(url)
                if basic and 'basic' in response.headers.get('WWW-Authenticate', '').lower():
                    response.close()
                    headers['Authorization'] = basic
                    response = self.request(method, url, headers=headers, allow_redirects=False,
                                            timeout=(4, 9), stream=playback)
            location = response.headers.get('Location')
            if not (response.is_redirect or (playback and location)):
                return response
            response.close()
            target = urljoin(url, location)
            if urlsplit(target).path.rstrip('/') == '/login' and url != LOGIN:
                raise SignInRequired('Open Browser Access / Login to sign in again.')
            if playback and not trusted_url(target, MEMBERS):
                return target
            if not trusted_url(target, MEMBERS) or (method == 'POST' and response.status_code in (307, 308)):
                raise EasynewsError('Easynews sent an unexpected redirect.')
            method, data, url = 'GET', None, target
        raise EasynewsError('Easynews redirected too many times.')

    def verify_session(self):
        with self.member_request(HOME, headers={'Accept': 'text/html'}) as response:
            check_response(response)
            page = read_members_page(response.text)
        if not page.signed_in:
            raise EasynewsError('Easynews did not return a verified members page.')

    def get_search(self, query='', group='', page=1, sort=0, resolution=0, count=PAGE_SIZE,
                   *, filename_search=True):
        params = search_params(query, group, page, sort, resolution, count, filename_search=filename_search)
        browser_params = dict(params, fly='2', sb='1')
        if query and not (filename_search or group):
            browser_params.update(st='basic', chxu='1', chxgx='1', vv='1')
        headers = {'Accept': 'application/json', 'Accept-Encoding': 'gzip', 'Referer': HOME}
        ajax_headers = {**headers, 'Content-Type': 'application/json; charset=utf-8',
                        'X-Requested-With': 'XMLHttpRequest'}
        endpoints = (('2.0 advanced', API, params, headers),
                     ('2.0 browser', BROWSER_API, browser_params, ajax_headers))
        for label, endpoint, search_fields, request_headers in endpoints:
            with self.member_request(endpoint + '?' + urlencode(search_fields), headers=request_headers) as response:
                if response.status_code in (404, 405, 410):
                    log_search_response(label, response)
                    continue
                check_response(response)
                try:
                    return parse_results(decode_search_payload(response.content), page)
                except SearchFormatError as exc:
                    log_search_response(label, response, str(exc))
                    read_members_page(response.text)

        # The members site also serves a conventional 2.0 search results page.
        if query or group:
            endpoint = HOME + 'index/advanced'
        else:
            endpoint = HOME + 'index/basic'
        html_params = params if query or group else dict(params, st='basic', sb='1')
        with self.member_request(endpoint + '?' + urlencode(html_params),
                                 headers={'Referer': HOME}) as response:
            check_response(response)
            try:
                return parse_html_results(response.text, page)
            except SignInRequired:
                raise
            except EasynewsError as exc:
                log_search_response('2.0 results page', response, 'no HTML results table')
                legacy_error = exc

        # The 3.0 server uses 100-result pages. Keep Kodi's existing 50-result navigation.
        if count > 0 and MODERN_PAGE_SIZE % count == 0:
            server_page, offset = divmod((page - 1) * count, MODERN_PAGE_SIZE)
            modern_params = dict(params, pno=server_page + 1, dni=MODERN_PAGE_SIZE)
            modern_params.pop('pby')
            with self.member_request(MODERN_API + '?' + urlencode(modern_params),
                                     headers={**ajax_headers, 'Referer': MODERN_HOME}) as response:
                if response.ok:
                    check_response(response)
                    try:
                        return parse_modern_results(decode_search_payload(response.content), page, offset, count)
                    except SearchFormatError as exc:
                        log_search_response('3.0 browser', response, str(exc))
                        read_members_page(response.text)
                elif response.status_code in (401, 403):
                    check_response(response)
                else:
                    log_search_response('3.0 browser', response)

        try:
            return self.compatible_search(query, group, page, sort, resolution, count, filename_search)
        except SearchFormatError as exc:
            xbmc.log('Easynews standalone-compatible search could not read results: ' + str(exc), xbmc.LOGINFO)
            raise legacy_error from exc

    def compatible_search(self, query, group, page, sort, resolution, count, filename_search):
        params = search_params(query, group, page, sort, resolution, count, filename_search=False)
        params.pop('safeO')
        url = API + '?' + urlencode(params, safe='[]') + '&safeO'
        handlers = [ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context(cafile=requests.certs.where())),
                    MemberRedirectHandler(), HTTPCookieProcessor(self.cookies)]
        credentials = self.credentials or self.cookie_login(url)
        if credentials:
            passwords = HTTPPasswordMgrWithDefaultRealm()
            passwords.add_password(None, ORIGIN + '/2.0/', *credentials)
            handlers.append(HTTPBasicAuthHandler(passwords))
        opener = build_opener(*handlers)
        request = Request(url, headers={'User-Agent': self.headers['User-Agent'], 'Accept-Encoding': 'gzip',
                                        'Connection': 'keep-alive'})
        try:
            with opener.open(request, timeout=12) as response:
                raw = response.read(MAX_SEARCH_BYTES + 1)
        except HTTPError as exc:
            with exc:
                if exc.code == 401:
                    raise SignInRequired('Open Browser Access / Login to sign in again.') from exc
                raise EasynewsError('Easynews returned HTTP {}.'.format(exc.code)) from exc
        except URLError as exc:
            if isinstance(exc.reason, ssl.SSLError):
                raise requests.exceptions.SSLError(exc.reason) from exc
            raise requests.exceptions.ConnectionError(exc.reason) from exc
        try:
            payload = decode_search_payload(raw)
        except SearchFormatError:
            read_members_page(raw.decode('utf-8', errors='replace'))
            raise
        videos, total, result_page = parse_results(payload, page)
        # The standalone request searches broadly. Preserve Filename Search locally.
        if filename_search and query:
            videos = [video for video in videos if title_matches(video['filename'], query)]
        return videos, total, result_page

    def resolve(self, video):
        for url in download_urls(video):
            response = self.member_request(url, playback=True, headers={'Range': 'bytes=0-0'})
            if isinstance(response, str):
                parts = urlsplit(response)
                if not parts.hostname or not trusted_url(response, parts.hostname) or '|' in response:
                    raise EasynewsError('Easynews returned an invalid video address.')
                return kodi_headers(response, {'User-Agent': self.headers['User-Agent']})
            with response:
                if response.status_code in (403, 404, 410):
                    continue
                check_response(response)
                mime = response.headers.get('Content-Type', '').lower()
                if mime.startswith(('text/', 'application/json')):
                    continue
                headers = {'User-Agent': self.headers['User-Agent']}
                # Use Basic for direct members URLs where the probe required it. The same
                # authorization is never sent to the CDN redirect.
                if 'Authorization' in response.request.headers:
                    headers['Authorization'] = response.request.headers['Authorization']
                sent = response.request.headers.get('Cookie')
                if sent:
                    headers['Cookie'] = sent
                return kodi_headers(response.url, headers)
        raise EasynewsError('This video is unavailable. Try another result.')


def check_response(response):
    if response.status_code == 401 or urlsplit(response.url).path.rstrip('/') == '/login':
        raise SignInRequired('Open Browser Access / Login to sign in to Easynews.')
    if not response.ok:
        raise EasynewsError('Easynews returned HTTP {}.'.format(response.status_code))


def log_search_response(label, response, reason='unexpected response'):
    mime = response.headers.get('Content-Type', '').split(';', 1)[0].lower().strip()
    if not re.fullmatch(r'[a-z0-9.+-]+/[a-z0-9.+-]+', mime):
        mime = 'unknown type'
    xbmc.log('Easynews search {} returned HTTP {} with {} ({} bytes). {}.'.format(
        label, response.status_code, mime, len(response.content), reason), xbmc.LOGINFO)


def search_params(query, group, page, sort, resolution, count, *, filename_search=True):
    resolution_term = '' if re.search(r'(?<!\d)(720|1080|2160)(?!\d)', query) else RES_TERMS[resolution]
    _, primary, order = SORT_CHOICES[sort]
    if filename_search:
        # Easynews uses the filename field for the clickable result title.
        fields = {'gps': resolution_term, 'fil': query}
    else:
        fields = {'gps': ' '.join(filter(None, (query, resolution_term))), 'sbj': ''}
    return {**fields, 'ns': group, 'pno': page, 'pby': count,
            'u': '1', 'fty[]': 'VIDEO', 'st': 'adv', 'safeO': '0',
            's1': primary, 's1d': order, 's2': 'nrfile', 's2d': order,
            's3': 'dsize', 's3d': order}


def clean_text(value):
    return re.sub(r'\s+', ' ', unescape(str(value))).strip() if value is not None else ''


def positive_int(value):
    try:
        return max(0, int(float(value)))
    except (ValueError, TypeError, OverflowError):
        return 0


def duration_seconds(value):
    if isinstance(value, str):
        parts = re.findall(r'(\d+)\s*([hms])', value, re.I)
        if parts:
            fields = {'h': 3600, 'm': 60, 's': 1}
            return sum(int(n) * fields[unit.lower()] for n, unit in parts)
        if re.fullmatch(r'\d+(?::\d{1,2}){1,2}', value):
            return sum(int(part) * 60 ** index for index, part in enumerate(reversed(value.split(':'))))
    return positive_int(value)


def groups(value):
    if isinstance(value, (list, tuple)):
        value = ' '.join(str(part) for part in value)
    return list(dict.fromkeys(group.lower() for group in GROUP.findall(str(value or ''))))


def date_string(value):
    value = clean_text(value).split(' ', 1)[0].split('T', 1)[0]
    parts = value.split('-')
    if len(parts) != 3 or not all(part.isascii() and part.isdecimal() for part in parts):
        return ''
    year, month, day = parts
    if len(day) == 4:
        year, month, day = day, year, month
    if len(year) != 4 or len(month) > 2 or len(day) > 2:
        return ''
    # Construct the date directly so Kodi does not need strptime's lazy import.
    try:
        return date(int(year), int(month), int(day)).isoformat()
    except ValueError:
        return ''


def make_video(key, ext, filename, size, date, group, subject, runtime,
               resolution, fps='', language='', farm='', port='', preview=''):
    ext = clean_text(ext).lower().lstrip('.')
    if not FILE_KEY.fullmatch(key) or ext not in FORMATS or not filename:
        return None
    language = ', '.join(map(str, language)) if isinstance(language, list) else clean_text(language)
    return {'id': key + '.' + ext, 'ext': ext, 'filename': filename, 'size': clean_text(size),
            'date': date_string(date), 'groups': groups(group), 'subject': clean_text(subject),
            'duration': duration_seconds(runtime), 'resolution': clean_text(resolution),
            'fps': positive_int(fps), 'language': '' if language.lower() in ('n/a', 'none', 'und') else language,
            'farm': farm, 'port': port, 'preview': preview}


def decode_search_payload(raw):
    if raw.startswith(b'\x1f\x8b'):
        try:
            with gzip.GzipFile(fileobj=BytesIO(raw)) as stream:
                raw = stream.read(MAX_SEARCH_BYTES + 1)
        except (OSError, EOFError, zlib.error) as exc:
            raise SearchFormatError('invalid gzip body') from exc
    if len(raw) > MAX_SEARCH_BYTES:
        raise SearchFormatError('search response exceeded the size limit')
    try:
        return json.loads(raw)
    except (ValueError, UnicodeError):
        pass

    text = raw.decode('utf-8-sig', errors='replace').lstrip()
    # Easynews can put the initial search results in the HTML bootstrap script.
    embedded = re.search(r'\b(?:window\.)?INIT_RES\s*=\s*(?=[{\[])', text)
    if embedded:
        text = text[embedded.end():]
    elif not text.startswith(('{', '[')):
        # A PHP diagnostic before a valid JSON object should not discard the results.
        leading_notice = re.search(r'(?im)^(?:<[^>]+>\s*)*(?:warning|notice|deprecated)\s*:', text)
        if leading_notice:
            object_start = re.search(r'(?m)^\s*(?=\{)', text[leading_notice.end():])
            if object_start:
                text = text[leading_notice.end() + object_start.end():]
    try:
        return json.JSONDecoder(strict=False).raw_decode(text)[0]
    except ValueError as exc:
        raise SearchFormatError('body did not contain readable search JSON') from exc


def search_payload(data):
    if not isinstance(data, dict):
        raise SearchFormatError('search JSON root is not an object')
    # Support both the members payload and the wrapped Solr result format.
    for field in ('response', 'result', 'data'):
        nested = data.get(field)
        if isinstance(nested, dict) and any(key in nested for key in ('data', 'docs', 'items', 'results')):
            data = {key: value for key, value in data.items() if key != field}
            data.update(nested)
            break
    total = next((data[field] for field in ('results', 'totalResults', 'totalCount', 'total', 'numFound', 'count')
                  if re.fullmatch(r'\d+', str(data.get(field, '')))), None)
    rows = None
    for field in ('data', 'docs', 'items', 'results'):
        candidate = data.get(field)
        if isinstance(candidate, list):
            rows = candidate
            break
        if isinstance(candidate, dict) and all(key.isascii() and key.isdigit() and len(key) < 10 for key in candidate):
            rows = [candidate[key] for key in sorted(candidate, key=int)]
            break
    if total is None:
        raise SearchFormatError('search JSON has no recognized result count')
    if rows is None and str(total) == '0':
        rows = []
    if not isinstance(rows, list):
        raise SearchFormatError('search JSON has no recognized results list')
    return {**data, 'results': total, 'data': rows}


def parse_results(data, page):
    data = search_payload(data)
    videos = []
    for row in data['data']:
        if isinstance(row, list):
            row = {str(index): value for index, value in enumerate(row)}
        if not isinstance(row, dict):
            continue
        video = make_video(clean_text(row.get('0')), row.get('11'), clean_text(row.get('10')),
                           row.get('4'), row.get('5'), row.get('9'), row.get('6'),
                           row.get('runtime', row.get('14')), row.get('fullres'), row.get('17'),
                           row.get('alangs'), clean_text(data.get('dlFarm')),
                           clean_text(data.get('dlPort')), row.get('preview', ''))
        if video:
            videos.append(video)
    return merge_crossposts(videos), positive_int(data['results']), positive_int(data.get('page')) or page


def parse_modern_results(data, page, offset, count):
    data = search_payload(data)
    rows = []
    for row in data['data'][offset:offset + count]:
        if not isinstance(row, dict) or not row.get('hash'):
            rows.append(row)
            continue
        if row.get('status') == 'MISSING':
            continue
        hash_value = clean_text(row['hash'])
        suffix = clean_text(row.get('id'))
        key = hash_value + suffix if len(hash_value) == 40 else hash_value
        preview = ''
        if re.fullmatch(r'[0-9a-fA-F]{40,41}', hash_value):
            preview = '{}thumbnails-{}/th-{}.jpg'.format(THUMBS, hash_value[:3], hash_value)
        width, height = row.get('width') or row.get('xres'), row.get('height') or row.get('yres')
        rows.append({
            '0': key, '11': row.get('extension') or row.get('ext') or row.get('11'),
            '10': row.get('prettyFn') or row.get('fn') or row.get('10'),
            '4': row.get('prettySize') or row.get('4'), '5': row.get('date') or row.get('5'),
            '9': row.get('groups') or row.get('9'),
            '6': row.get('prettySubject') or row.get('subject') or row.get('6'),
            'runtime': row.get('runtime') or row.get('prettyRuntime') or row.get('14'),
            'fullres': row.get('fullres') or ('{}x{}'.format(width, height) if width and height else ''),
            '17': row.get('fps') or row.get('17'),
            'alangs': row.get('alang') or row.get('alangs'), 'preview': preview,
        })
    return parse_results({**data, 'page': page, 'data': rows}, page)


def title_matches(filename, query):
    words = TITLE_WORD.findall(unquote(filename).casefold())
    for term in query.casefold().split():
        exclude = term.startswith('!')
        for token in TITLE_WORD.findall(term):
            matched = token in words if len(token) <= 3 else any(token in word for word in words)
            if matched == exclude:
                return False
    return True


class ResultsPage(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.capture = None
        self.row = None
        self.results = None
        self.current_page = 0
        self.preview = ''
        self.login = False
        self.signed_in = False

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        classes = (attrs.get('class') or '').split()
        if tag == 'form' and 'login' in (attrs.get('id'), attrs.get('name')):
            self.login = True
        if attrs.get('id') == 'ENAccount':
            self.signed_in = True
        if tag == 'a' and attrs.get('href'):
            target = urljoin(HOME, attrs['href'])
            if trusted_url(target, MEMBERS) and urlsplit(target).path.rstrip('/') in ('/logout', '/logout.php'):
                self.signed_in = True
        if tag == 'img' and attrs.get('alt') == 'thumb-alt':
            image = urljoin(HOME, attrs.get('src') or '')
            self.preview = image if trusted_url(image, 'th.easynews.com') else ''
        if tag == 'div' and 'resultContainer' in classes:
            self.row = {'preview': self.preview}
            self.preview = ''
        if tag == 'a' and self.row is not None and 'resultSet' in classes:
            self.row['url'] = attrs.get('href') or ''
        if tag == 'img' and self.row is not None:
            language = attrs.get('title') or ''
            if language and language not in self.row.setdefault('languages', []):
                self.row['languages'].append(language)
        if 'numberResult' in classes or 'pageNo' in classes:
            self.capture = (tag, classes[0], [])
        elif self.row is not None and tag == 'li':
            for kind in ('resultLabel', 'resultOutput'):
                if kind in classes:
                    self.capture = (tag, kind, [])
                    break

    def handle_data(self, data):
        if self.capture:
            self.capture[2].append(data)

    def handle_endtag(self, tag):
        if self.capture and self.capture[0] == tag:
            _, kind, texts = self.capture
            self.capture = None
            value = clean_text(' '.join(texts))
            if kind == 'numberResult':
                match = re.search(r'[\d,]+', value)
                self.results = int(match[0].replace(',', '')) if match else None
            elif kind == 'pageNo':
                match = re.search(r'Page\s+(\d+)', value, re.I)
                self.current_page = int(match[1]) if match else 0
            elif kind == 'resultLabel':
                self.row['last_field'] = value.rstrip(':').lower()
            elif kind == 'resultOutput':
                self.row[self.row.get('last_field', '')] = value
        if tag == 'div' and self.row is not None and self.row.get('url'):
            self.rows.append(self.row)
            self.row = None


def read_members_page(html):
    parser = ResultsPage()
    parser.feed(html)
    if parser.login or '<title>Auth Required' in html:
        raise SignInRequired('Open Browser Access / Login to sign in again.')
    return parser


def parse_html_results(html, page):
    parser = read_members_page(html)
    if parser.results is None and not re.search(r'\b(?:no results|no matches|0 results)\b', html, re.I):
        raise EasynewsError('Easynews did not return a recognizable search page.')
    videos = []
    for row in parser.rows:
        url = urljoin(HOME, row['url'])
        if not trusted_url(url, MEMBERS):
            continue
        path = urlsplit(url).path.strip('/').split('/')
        if len(path) not in (3, 5) or path[0] != 'dl':
            continue
        key, _, ext = unquote(path[-2]).rpartition('.')
        filename = unquote(path[-1]).rsplit('.', 1)[0]
        farm, port = path[1:3] if len(path) == 5 else ('', '')
        video = make_video(key, ext, filename, row.get('size'), row.get('post date'),
                           row.get('group'), row.get('subject'), row.get('runtime'),
                           row.get('resolution'), row.get('fps'), row.get('languages', ''),
                           farm, port, row['preview'])
        if video:
            videos.append(video)
    return merge_crossposts(videos), parser.results or len(videos), parser.current_page or page


def merge_crossposts(videos):
    distinct = {}
    for video in videos:
        key = video['id']
        if key in distinct:
            distinct[key]['groups'] = list(dict.fromkeys(distinct[key]['groups'] + video['groups']))
        else:
            distinct[key] = video
    return list(distinct.values())


def download_urls(video):
    item_hash = video['id']
    key, _, ext = item_hash.rpartition('.')
    if not FILE_KEY.fullmatch(key) or ext not in FORMATS:
        raise EasynewsError('Invalid Easynews video address.')
    # Solr may return already escaped filenames, whereas the HTML fallback decodes its href.
    filename = quote(unquote(video['filename']) + '.' + ext, safe="!'()+")
    if filename in ('.', '..') or any(c in video['filename'] for c in '\r\n'):
        raise EasynewsError('Invalid Easynews filename.')
    tail = item_hash + '/' + filename
    farm, port = str(video['farm']), str(video['port'])
    if re.fullmatch(r'[a-zA-Z0-9_-]+', farm) and port.isdigit():
        yield ORIGIN + '/dl/' + farm + '/' + port + '/' + tail
    yield ORIGIN + '/dl/' + tail


def safe_preview(video):
    if video.get('preview') and trusted_url(video['preview'], 'th.easynews.com'):
        return video['preview']
    key = video['id'].split('.', 1)[0]
    if not FILE_KEY.fullmatch(key):
        return ''
    return '{}thumbnails-{}/pr-{}.jpg'.format(THUMBS, key[:3], key[:41])


def image_extension(header):
    if header.startswith(b'\xff\xd8\xff'):
        return '.jpg'
    if header.startswith(b'\x89PNG\r\n\x1a\n'):
        return '.png'
    if header[:4] == b'RIFF' and header[8:12] == b'WEBP':
        return '.webp'
    if header.startswith((b'GIF89a', b'GIF87a')):
        return '.gif'
    return ''


def find_thumbnail(base):
    for extension in ('.jpg', '.png', '.webp', '.gif'):
        path = base.with_suffix(extension)
        if path.is_file():
            return str(path)
    return ''


def fetch_thumbnail(url, base, headers):
    try:
        with requests.Session() as session:
            session.trust_env = False
            with session.get(url, timeout=(2, 2), headers=headers, stream=True,
                             allow_redirects=False) as response:
                if response.status_code != 200:
                    return ''
                chunks = response.iter_content(16384)
                first = next(chunks, b'')
                extension = image_extension(first)
                if not extension:
                    return ''
                image = bytearray(first)
                deadline = time.monotonic() + 2
                for chunk in chunks:
                    image.extend(chunk)
                    if len(image) > 2 * 1024 * 1024 or time.monotonic() > deadline:
                        return ''
        with tempfile.NamedTemporaryFile(dir=base.parent, delete=False) as temp:
            temp.write(image)
        path = base.with_suffix(extension)
        try:
            os.replace(temp.name, path)
        finally:
            if os.path.exists(temp.name):
                os.unlink(temp.name)
        return str(path)
    except HTTP_FAILURES:
        return ''


def thumbnails(videos, ua):
    folder_path = Path(basics.profileDir) / 'thumbnails' / 'easynews'
    folder_path.mkdir(parents=True, exist_ok=True)
    cutoff = time.time() - (14 * 86400)
    cached = []
    for path in folder_path.glob('*.*'):
        try:
            cached.append((path.stat().st_mtime, path))
        except FileNotFoundError:
            continue
    cached.sort(key=lambda item: item[0], reverse=True)
    for index, (modified, path) in enumerate(cached):
        if index >= 800 or modified < cutoff:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
    headers = {'User-Agent': ua, 'Referer': HOME, 'Accept': 'image/jpeg,image/png,image/webp,image/*'}
    paths = {}
    futures = {}
    with ThreadPoolExecutor(max_workers=12) as workers:
        for video in videos:
            url = safe_preview(video)
            if not url or url in paths:
                continue
            base = folder_path / sha256(url.encode()).hexdigest()
            cached_path = find_thumbnail(base)
            paths[url] = cached_path or kodi_headers(url, headers)
            if not cached_path:
                futures[workers.submit(fetch_thumbnail, url, base, headers)] = url
        # Cancel the queued requests if the thumbnail host is slow. Active downloads
        # have short timeouts, and unverified images use Kodi's normal URL loading.
        completed, pending = wait(futures, timeout=3)
        for future in pending:
            future.cancel()
        for future in completed:
            corrected = future.result()
            if corrected:
                paths[futures[future]] = corrected
    # Active downloads may have finished after the deadline.
    for future in pending:
        if not future.cancelled():
            corrected = future.result()
            if corrected:
                paths[futures[future]] = corrected
    return paths


def runtime_label(seconds):
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return (str(hours) + 'h' if hours else '') + (str(minutes) + 'm' if minutes else '') + str(seconds) + 's'


def video_details(video):
    lang = video['language']
    if lang and not lang.startswith('['):
        lang = '[' + lang + ']'
    size_format = ' '.join(filter(None, (video['size'], video['ext'].upper())))
    filename = label_text(unquote(video['filename']))
    label = ' '.join(filter(None, (video['date'],
                                  '[B][{}][/B]'.format(label_text(size_format)),
                                  '[B][COLOR yellow]{}[/COLOR][/B]'.format(label_text(lang)) if lang else '',
                                  filename)))
    summary = ', '.join(video['groups'][:4])
    if len(video['groups']) > 4:
        summary += ' …'
    resolution = re.sub(r'\s*[xX×]\s*', ' x ', video['resolution'])
    fps = '{}fps'.format(video['fps']) if video['fps'] else ''
    technical = ', '.join(filter(None, (resolution, fps)))
    duration = 'Duration: ' + runtime_label(video['duration']) if video['duration'] else ''
    plot = '\n'.join(filter(None, (summary + '\n' if summary else '', video['subject'],
                                   technical, duration)))
    return label, label_text(plot)


def video_item(video, image=None, path=None):
    label, plot = video_details(video)
    item = xbmcgui.ListItem(label=label, path=path or '')
    item.setInfo('video', {'title': label, 'plot': plot, 'plotoutline': plot,
                           'duration': video['duration'], 'mediatype': 'video',
                           'dateadded': video['date'] + ' 00:00:00' if video['date'] else ''})
    image = image or site.image
    if image:
        item.setArt({'thumb': image, 'icon': image, 'poster': image})
    item.setProperty('IsPlayable', 'true')
    item.setProperty('ResumeTime', '0')
    item.setProperty('TotalTime', '0')
    return item


def list_videos(videos, ua, history=False):
    art = thumbnails(videos, ua) if videos else {}
    items = []
    for video in videos:
        if not allowed_by_cumination(video):
            continue
        image = art.get(safe_preview(video))
        item = video_item(video, image)
        context = []
        if video['groups']:
            selection = json.dumps(video['groups'])
            context.append(action('Add to Saved Newsgroups', 'SaveGroups',
                                  selection=selection))
            context.append(action('Ignore Newsgroup', 'IgnoreGroup', selection=selection))
        if history:
            context.append(action('Remove from Play History', 'RemovePlayed', video_id=video['id']))
        if context:
            item.addContextMenuItems(context)
        target = route('Play', payload=json.dumps(video, ensure_ascii=False, separators=(',', ':')))
        items.append((target, item, False))
    xbmcplugin.addDirectoryItems(basics.addon_handle, items, len(items))


def allowed_by_cumination(video):
    terms = basics.addon.getSetting('filter_listing').split(';')
    return not any(term.strip().lower() in video['filename'].lower() for term in terms if term.strip())


@site.register(default_mode=True)
def Main():
    xbmc.log('Easynews 1.0.10 menu opened.', xbmc.LOGINFO)
    folder('Search', 'Search', site.img_search,
           context=[('Browser Access / Login', 'Container.Update({})'.format(route('Access')))])
    with database() as db:
        state = 'On' if filename_search_enabled(db) else 'Off'
    folder('Filename Search: ' + state, 'ToggleFilenameSearch', site.img_filters, is_folder=False)
    folder('Search History', 'SearchHistory', site.img_search)
    folder('Play History', 'PlayHistory', site.img_player)
    folder('Saved Newsgroups', 'SavedGroups', site.img_followed)
    folder('Ignored Newsgroups', 'IgnoredGroups', site.img_cat)
    folder('Browser Access / Login', 'Access', site.img_login)
    finish()


@site.register()
def ToggleFilenameSearch():
    with database() as db:
        db.execute('BEGIN IMMEDIATE')
        set_preferences(db, {'filename_search': '0' if filename_search_enabled(db) else '1'})
    xbmc.executebuiltin('Container.Refresh')


@site.register()
def Search(url=HOME, keyword=None, group=''):
    if group:
        url = HOME + '?' + urlencode({'group': group})
    if not isinstance(keyword, str) and len(sys.argv) > 2:
        # The dispatcher coerces literal true, false and none before calling us.
        keyword = utils.parse_query(sys.argv[2]).get('keyword')
    if isinstance(keyword, str) and keyword.strip():
        group = parse_qs(urlsplit(url).query).get('group', [''])[0]
        show_results(keyword.strip(), group, 1)
        return
    site.search_dir(url, 'Search')


@site.register()
def NewSearch(group=''):
    # Keep links to the search screen from earlier versions working.
    Search(group=group)


@site.register()
def Results(query='""', group='', page=1):
    show_results(json.loads(query), group, max(1, int(page)))


def show_results(query, group, page):
    if not (query or group):
        Search()
        return
    ignored = set(ignored_groups())
    if group.lower() in ignored:
        tell(group + ' is ignored.')
        folder('Restore ' + group, 'RestoreGroup', site.img_refresh, is_folder=False, group=group)
        finish()
        return
    sort, resolution, filename_search = options()
    try:
        with EasynewsClient() as client:
            if not member_cookies(client.cookies):
                raise SignInRequired('Sign in under Browser Access / Login to search Easynews.')
            videos, total, page = client.get_search(query, group, page, sort, resolution,
                                                    filename_search=filename_search)
            ua = client.headers['User-Agent']
    except SignInRequired as exc:
        tell(report_failure('search', exc, 'Sign in under Browser Access / Login.'))
        folder('Browser Access / Login', 'Access', site.img_login)
        folder('Retry search', 'Results', site.img_refresh, query=query, group=group, page=page)
        finish()
        return
    except (EasynewsError, *HTTP_FAILURES) as exc:
        tell(report_failure('search', exc, 'Could not complete the Easynews search.'))
        folder('Retry', 'Results', site.img_refresh, query=query, group=group, page=page)
        finish()
        return
    if query and page == 1:
        with database() as db:
            db.execute('INSERT OR REPLACE INTO easynews_search_history VALUES (?, ?, ?)',
                       (query, group, time.time()))
    xbmcplugin.setContent(basics.addon_handle, 'videos')
    xbmcplugin.setPluginCategory(basics.addon_handle, group or 'Easynews Search Results')
    last_page = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    short_search = filename_search and 2 <= len(query) <= 3 and query.isalnum()
    result_count = '{} results{}'.format(total, ' before filtering' if ignored or short_search else '')
    heading = '[B]{} / Page {} of {}  ---  [COLOR yellow][New Search][/COLOR][/B]'
    folder(heading.format(result_count, page, last_page), 'Search', site.img_search, group=group,
           context=[action('Jump to Page', 'Jump', query=query, group=group, last=last_page)])
    folder('[COLOR khaki]Video size: {} · {}[/COLOR] — [COLOR yellow]tap to change[/COLOR]'
           .format(RESOLUTIONS[resolution], SORT_CHOICES[sort][0]),
           'SearchOptions', site.img_filters, is_folder=False, query=query, group=group)
    has_next_page = page < last_page
    next_page = {'query': query, 'group': group, 'page': page + 1}
    next_label = '[COLOR yellow][B]Next Page >>[/B][/COLOR]'
    if has_next_page:
        folder(next_label, 'Results', site.img_next, **next_page)
    if page > 1:
        folder('<< Previous Page', 'Results', query=query, group=group, page=page-1)
    matches = videos
    if short_search:
        token = query.casefold()
        matches = [video for video in videos
                   if token in TITLE_WORD.findall(unquote(video['filename']).casefold())]
    visible = [video for video in matches if ignored.isdisjoint(video['groups'])]
    list_videos(visible, ua)
    if has_next_page:
        folder(next_label, 'Results', site.img_next, **next_page)
    if videos and not matches:
        tell('No exact title matches on this page.')
    elif matches and not visible:
        tell('All videos on this page are from ignored newsgroups.')
    elif not videos:
        tell('No videos found on this page.')
    finish()


@site.register()
def Jump(last, query='""', group=''):
    value = utils.dialog.numeric(0, 'Page number (1–{})'.format(last))
    if value.isdigit() and 1 <= int(value) <= int(last):
        xbmc.executebuiltin('Container.Update({})'.format(
            route('Results', query=json.loads(query), group=group, page=int(value))))
    elif value:
        tell('Enter a page within the available range.')


@site.register()
def SearchOptions(query='""', group=''):
    sort, resolution, _ = options()
    choose = utils.dialog.select('Easynews Search Options', ['Video size', 'Sort order'])
    if choose == 0:
        value = utils.dialog.select('Video size', list(RESOLUTIONS), preselect=resolution)
        pref = 'resolution'
    elif choose == 1:
        value = utils.dialog.select('Sort order', [choice[0] for choice in SORT_CHOICES],
                                    preselect=sort)
        pref = 'sort'
    else:
        return
    if value < 0:
        return
    with database() as db:
        set_preferences(db, {pref: str(value)})
    xbmc.executebuiltin('Container.Update({},replace)'.format(
        route('Results', query=json.loads(query), group=group, page=1)))


@site.register()
def SearchHistory(page=1):
    page = max(1, int(page))
    with database() as db:
        rows = db.execute('SELECT query, newsgroup FROM easynews_search_history ORDER BY searched DESC '
                          'LIMIT ? OFFSET ?', (HISTORY_PAGE+1, (page-1)*HISTORY_PAGE)).fetchall()
    if not rows:
        folder('Search', 'Search', site.img_search)
        tell('No Easynews searches yet.')
    for query, group in rows[:HISTORY_PAGE]:
        label = label_text(query) + ('  ·  ' + group if group else '')
        folder(label, 'Results', site.img_search, query=query, group=group,
               context=[action('Remove from Search History', 'RemoveQuery', query=query, group=group)])
    if len(rows) > HISTORY_PAGE:
        folder('Next Page >>', 'SearchHistory', site.img_next, page=page+1)
    finish()


@site.register()
def RemoveQuery(query, group=''):
    with database() as db:
        db.execute('DELETE FROM easynews_search_history WHERE query=? AND newsgroup=?',
                   (json.loads(query), group))
    xbmc.executebuiltin('Container.Refresh')


@site.register()
def PlayHistory(page=1):
    page = max(1, int(page))
    with database() as db:
        rows = db.execute('SELECT video FROM easynews_play_history ORDER BY played DESC '
                          'LIMIT ? OFFSET ?', (HISTORY_PAGE+1, (page-1)*HISTORY_PAGE)).fetchall()
        ua = preference(db, 'user_agent', '') or DEFAULT_UA
    xbmcplugin.setContent(basics.addon_handle, 'videos')
    if not rows:
        tell('No Easynews videos played yet.')
    list_videos([json.loads(row[0]) for row in rows[:HISTORY_PAGE]], ua, history=True)
    if len(rows) > HISTORY_PAGE:
        folder('Next Page >>', 'PlayHistory', site.img_next, page=page+1)
    finish()


@site.register()
def RemovePlayed(video_id):
    with database() as db:
        db.execute('DELETE FROM easynews_play_history WHERE id=?', (video_id,))
    xbmc.executebuiltin('Container.Refresh')


@site.register()
def SavedGroups():
    with database() as db:
        rows = db.execute('SELECT name FROM easynews_saved_groups ORDER BY name').fetchall()
    if not rows:
        tell('Right-click an Easynews result to save its newsgroups.')
    for (group,) in rows:
        folder(group, 'Results', site.img_cat, group=group, context=[
            action('Remove Saved Newsgroup', 'RemoveGroup', group=group)])
    finish()


@site.register()
def SaveGroups(selection):
    available = groups(json.loads(selection))
    if not available:
        return
    if len(available) > 1:
        choice = utils.dialog.multiselect('Save newsgroups', ['Add all groups'] + available)
        if not choice:
            return
        selected = available if 0 in choice else [available[index-1] for index in choice]
    else:
        selected = available
    with database() as db:
        before = db.total_changes
        db.executemany('INSERT OR IGNORE INTO easynews_saved_groups VALUES (?)',
                       [(group,) for group in selected])
        added = db.total_changes - before
    tell('{} newsgroup{} saved.'.format(added, '' if added == 1 else 's')
         if added else 'Already saved.')


@site.register()
def RemoveGroup(group):
    with database() as db:
        db.execute('DELETE FROM easynews_saved_groups WHERE name=?', (group,))
    xbmc.executebuiltin('Container.Refresh')


def ignored_groups():
    with database() as db:
        return [name for (name,) in db.execute('SELECT name FROM easynews_ignored_groups ORDER BY name')]


@site.register()
def IgnoreGroup(selection):
    ignored = set(ignored_groups())
    available = [group for group in groups(json.loads(selection)) if group not in ignored]
    if not available:
        tell('These newsgroups are already ignored.')
        return
    index = utils.dialog.select('Ignore Newsgroup', available) if len(available) > 1 else 0
    if index < 0:
        return
    group = available[index]
    with database() as db:
        db.execute('INSERT OR IGNORE INTO easynews_ignored_groups VALUES (?)', (group,))
    tell('Now ignoring ' + group + '.')
    xbmc.executebuiltin('Container.Refresh')


@site.register()
def IgnoredGroups():
    ignored = ignored_groups()
    if not ignored:
        tell('Right-click an Easynews video to ignore a newsgroup.')
    for group in ignored:
        folder(group + '  [COLOR yellow][Restore][/COLOR]', 'RestoreGroup', site.img_refresh,
               is_folder=False, group=group)
    finish()


@site.register()
def RestoreGroup(group):
    with database() as db:
        db.execute('DELETE FROM easynews_ignored_groups WHERE name=?', (group,))
    tell('Restored ' + group + '.')
    xbmc.executebuiltin('Container.Refresh')


class PlaybackObserver(xbmc.Player):
    def __init__(self):
        super().__init__()
        self.started = False

    def onAVStarted(self):
        self.started = True


def track_playback(player, stream, original, video):
    expected = {stream.split('|', 1)[0]}
    if len(sys.argv) > 2 and sys.argv[2].startswith('?'):
        expected.add(sys.argv[0] + sys.argv[2])
    monitor = xbmc.Monitor()
    for _ in range(100):
        try:
            if player.isPlayingVideo():
                active = player.getPlayingFile().split('|', 1)[0]
                if active in expected and (player.started or original != active):
                    with database() as db:
                        db.execute('INSERT OR REPLACE INTO easynews_play_history VALUES (?, ?, ?)',
                                   (video['id'], json.dumps(video, ensure_ascii=False), time.time()))
                    return
        except RuntimeError:
            pass
        if monitor.waitForAbort(0.25):
            return


@site.register()
def Play(payload):
    try:
        video = json.loads(payload)
        with EasynewsClient() as client:
            if not member_cookies(client.cookies):
                raise SignInRequired('Sign in under Browser Access / Login to play Easynews videos.')
            stream = client.resolve(video)
    except (EasynewsError, KeyError, ValueError, *HTTP_FAILURES) as exc:
        tell(report_failure('playback', exc, 'Could not open this Easynews video.'))
        xbmcplugin.setResolvedUrl(basics.addon_handle, False, xbmcgui.ListItem())
        return
    player = PlaybackObserver()
    try:
        original = player.getPlayingFile().split('|', 1)[0] if player.isPlayingVideo() else ''
    except RuntimeError:
        original = ''
    xbmcplugin.setResolvedUrl(basics.addon_handle, True, video_item(video, path=stream))
    xbmc.log('Easynews playback stream passed to Kodi.', xbmc.LOGINFO)
    track_playback(player, stream, original, video)


@site.register()
def Access():
    configured = REMEMBERED_LOGIN_PATH.is_file()
    if not configured:
        try:
            configured = bool(member_cookies(load_cookies()))
        except (ValueError, OSError):
            pass
    folder('Sign in and stay signed in', 'Login', site.img_login, is_folder=False, remember=True)
    folder('Sign in with Easynews username and password', 'Login', site.img_login, is_folder=False)
    folder('Import Cookie + User-Agent from file', 'ImportSession', site.img_login,
           is_folder=False, source='file')
    folder('Paste Cookie + User-Agent', 'ImportSession', site.img_login,
           is_folder=False, source='paste')
    if configured:
        folder('Check saved session', 'CheckSession', site.img_refresh, is_folder=False)
        folder('Sign out of Easynews', 'ClearSession', site.img_logout, is_folder=False)
    finish()


def validate_session(jar, ua=''):
    with EasynewsClient(jar, ua) as client:
        client.verify_session()


def sign_in_with_cookies(username, password):
    candidate = load_cookies(False)
    with EasynewsClient(candidate, '') as client:
        with client.member_request(LOGIN, method='POST', data={'user': username, 'pass': password},
                                   headers={'Origin': ORIGIN, 'Referer': LOGIN}):
            pass
    try:
        if not member_cookies(candidate):
            raise SignInRequired()
        validate_session(candidate)
    except SignInRequired:
        # The 2.0 endpoints also support the legacy member cookie and HTTP Basic.
        for current in member_cookies(candidate):
            if current.name == 'chickenlicker':
                candidate.clear(current.domain, current.path, current.name)
        candidate.set_cookie(cookie('chickenlicker', quote(username + ':' + password, safe=''),
                                    http_only=True))
        validate_session(candidate)
    write_session(candidate, '')


@site.register()
def Login(remember=False):
    username = utils._get_keyboard(heading='Easynews username')
    if not username or not username.strip():
        return
    password = utils._get_keyboard(heading='Easynews password', hidden=True)
    if not password:
        return
    username = username.strip()
    try:
        if remember:
            credentials = username, password
            with EasynewsClient(credentials=credentials) as client:
                client.verify_session()
            try:
                save_remembered_login(credentials)
            except (OSError, ImportError) as exc:
                tell(report_failure('saving login', exc,
                                    'Easynews verified your account but could not save the login.'))
                return
            tell('Signed in to Easynews. Your login is remembered on this device.')
        else:
            sign_in_with_cookies(username, password)
            tell('Signed in to Easynews.')
        xbmc.executebuiltin('Container.Refresh')
    except SignInRequired:
        message = 'Easynews rejected the sign-in. Check your username and password.'
        xbmc.log('Easynews sign-in failed (SignInRequired). ' + message, xbmc.LOGERROR)
        tell(message)
    except (EasynewsError, ValueError, *HTTP_FAILURES) as exc:
        tell(report_failure('sign-in', exc, 'Could not sign in to Easynews.'))


@site.register()
def ImportSession(source):
    try:
        if source == 'file':
            filename = utils.dialog.browseSingle(1, 'Choose an Easynews cookie export', 'files',
                                                 '.txt|.json|.cookies')
            if not filename:
                return
            with closing(xbmcvfs.File(filename)) as opened:
                data = opened.readBytes(COOKIE_IMPORT_LIMIT + 1)
            if len(data) > COOKIE_IMPORT_LIMIT:
                raise ValueError('The cookie export is too large.')
            data = data.decode('utf-8-sig')
        else:
            data = utils._get_keyboard(heading='Paste Easynews Cookie or JSON export', hidden=True)
            if not data:
                return
        jar, ua = import_cookies(data)
        if not ua:
            ua = utils._get_keyboard(heading='Paste the User-Agent from the same browser')
        if ua is None:
            return
        ua = ua.strip()
        if len(ua) > 1024 or any(ord(ch) < 32 or ord(ch) >= 127 for ch in ua):
            raise ValueError('Invalid User-Agent.')
        if not ua:
            raise ValueError('Enter the User-Agent from the browser that supplied the cookies.')
        validate_session(jar, ua)
        write_session(jar, ua)
        tell('Easynews browser session imported.')
        xbmc.executebuiltin('Container.Refresh')
    except SignInRequired:
        xbmc.log('Easynews cookie import failed (SignInRequired).', xbmc.LOGERROR)
        tell('Easynews rejected the session. Export fresh cookies from a signed-in browser.')
    except (ValueError, CookieError, TypeError, KeyError):
        tell('Check the cookie export and its User-Agent.')
    except (EasynewsError, *HTTP_FAILURES) as exc:
        tell(report_failure('cookie import', exc, 'Could not verify the Easynews session.'))


@site.register()
def CheckSession():
    try:
        with EasynewsClient() as client:
            client.verify_session()
        tell('Easynews session is active.')
    except (EasynewsError, *HTTP_FAILURES) as exc:
        tell(report_failure('checking saved session', exc, 'Could not verify the Easynews session.'))


@site.register()
def ClearSession():
    try:
        write_session(load_cookies(False), '')
        tell('Signed out of Easynews.')
        xbmc.executebuiltin('Container.Refresh')
    except OSError:
        tell('Could not clear the Easynews session.')
