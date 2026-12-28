# -*- coding: utf-8 -*-
"""Erome for CuMination: browser session import and legacy email login.

Based on CuMination's Erome module, copyright (C) 2020 Whitecream.
Copyright (C) 2026 EvelK. Licensed under GPL version 3 or later.
This program is distributed without any warranty.
"""

import gzip
import html
import json
import math
import os
import re
import ssl
import struct
import tempfile
import time
import zlib
from html.parser import HTMLParser
from http.cookiejar import Cookie, DefaultCookiePolicy, LWPCookieJar
from urllib import error, parse, request

from kodi_six import xbmc, xbmcgui, xbmcvfs
from resources.lib import basics, utils
from resources.lib.customsite import CustomSite


BASE = 'https://www.erome.com/'
LOGIN_URL = BASE + 'user/login'
FOLLOWING_URL = BASE + 'user/following'
FEED_URL = BASE + 'user/feed'
AUTHOR = 'EvelK'
VERSION = '1.0.14'
site = CustomSite(AUTHOR, 'erome_evelk')
STATE_DIR = os.path.join(basics.profileDir, 'erome_evelk')
COOKIE_FILE = os.path.join(STATE_DIR, 'session.lwp')
STATE_FILE = os.path.join(STATE_DIR, 'account.json')
MAX_PAGE = 8 * 1024 * 1024
MAX_CAPTCHA = 2 * 1024 * 1024
MAX_SESSION_IMPORT = 512 * 1024
PROFILE_VIEW_PROPERTY = 'EvelK.Erome.ProfileView.v1'
FOLLOWING_VIEW_PROPERTY = 'EvelK.Erome.FollowingView.v1'
FEED_VIEW_PROPERTY = 'EvelK.Erome.FeedView.v1'
PROFILE_VIEW_TTL = 900
MAX_PROFILE_VIEW = 1024 * 1024
VOID_TAGS = set('area base br col embed hr img input link meta param source track wbr'.split())


class EromeError(Exception):
    pass


class Node:
    def __init__(self, tag, attrs=None, parent=None):
        self.tag = tag
        self.attrs = dict(attrs or [])
        self.parent = parent
        self.children = []

    def walk(self, tag=None):
        for child in self.children:
            if isinstance(child, Node):
                if tag is None or child.tag == tag:
                    yield child
                for descendant in child.walk(tag):
                    yield descendant

    def has_class(self, name):
        return name in self.attrs.get('class', '').split()

    def text(self):
        pieces = [c.text() if isinstance(c, Node) else c for c in self.children]
        return ' '.join(html.unescape(' '.join(pieces)).split())


class Page(HTMLParser):
    def __init__(self, source):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.root = Node('root')
        self.stack = [self.root]
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.stack[-1])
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
                del self.stack[index:]
                return

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def _is_erome_host(host):
    host = (host or '').lower().rstrip('.')
    return host == 'erome.com' or host.endswith('.erome.com')


def _page_url(url, base=BASE):
    absolute = parse.urljoin(base, html.unescape(str(url)).strip())
    parts = parse.urlsplit(absolute)
    try:
        port = parts.port
    except ValueError:
        raise EromeError('Please use a valid HTTPS page address on erome.com.')
    if (parts.scheme != 'https' or parts.hostname not in ('www.erome.com', 'erome.com')
            or parts.username or parts.password or port not in (None, 443)):
        raise EromeError('Please use an HTTPS page address on erome.com.')
    return parse.urlunsplit((parts.scheme, parts.netloc, parts.path or '/', parts.query, ''))


def _media_url(url, base=BASE):
    if not url:
        return ''
    absolute = parse.urljoin(base, html.unescape(str(url)).strip())
    parts = parse.urlsplit(absolute)
    if parts.scheme != 'https' or not parts.hostname or parts.username or parts.password:
        return ''
    return absolute


class EromeCookiePolicy(DefaultCookiePolicy):
    def __init__(self):
        super().__init__(strict_ns_domain=DefaultCookiePolicy.DomainStrictNonDomain)

    def set_ok(self, cookie, req):
        return (_is_erome_host(cookie.domain.lstrip('.'))
                and _is_erome_host(parse.urlsplit(req.full_url).hostname)
                and DefaultCookiePolicy.set_ok(self, cookie, req))

    def return_ok(self, cookie, req):
        return (parse.urlsplit(req.full_url).scheme == 'https'
                and _is_erome_host(parse.urlsplit(req.full_url).hostname)
                and DefaultCookiePolicy.return_ok(self, cookie, req))


class EromeRedirect(request.HTTPRedirectHandler):
    def __init__(self):
        self.history = []

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _page_url(newurl)
        self.history.append((code, _page_kind(req.full_url), _page_kind(newurl)))
        return request.HTTPRedirectHandler.redirect_request(
            self, req, fp, code, msg, headers, newurl)


def _secure_context():
    # CuMination changes urllib's global HTTPS default; login uses its own
    # certificate-verifying context. Kodi's requests dependency may supply certifi.
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def _mkdir():
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)


def _private_file(path):
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _state():
    try:
        with open(STATE_FILE, 'r', encoding='utf-8') as handle:
            value = json.load(handle)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(value):
    _mkdir()
    fd, path = tempfile.mkstemp(prefix='state-', dir=STATE_DIR)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(value, handle, ensure_ascii=True)
        _private_file(path)
        os.replace(path, STATE_FILE)
    finally:
        if os.path.exists(path):
            os.remove(path)


def _saved_account():
    state = _state()
    return bool(state.get('account_confirmed') if state.get('login_method') == 'browser'
                else state.get('email'))


def _clear_profile_view(property_name=PROFILE_VIEW_PROPERTY):
    try:
        xbmcgui.Window(10000).clearProperty(property_name)
    except (AttributeError, RuntimeError):
        pass


def _clear_navigation_views():
    _clear_profile_view()
    _clear_profile_view(FOLLOWING_VIEW_PROPERTY)
    _clear_profile_view(FEED_VIEW_PROPERTY)


def _view_scope(session):
    # The account file changes when login/import/logout is performed but not
    # when a normal page rotates session cookies. Never store cookie values.
    try:
        revision = os.stat(STATE_FILE).st_mtime_ns
    except OSError:
        revision = None
    return [STATE_DIR, revision, session.browser_session, _saved_account(), VERSION,
            any(not c.is_expired() for c in session.cookies)]


def _read_profile_view(session, property_name=PROFILE_VIEW_PROPERTY):
    try:
        raw = xbmcgui.Window(10000).getProperty(property_name)
        if not raw or len(raw) > MAX_PROFILE_VIEW:
            return None
        view = json.loads(raw)
        session.require_identity()
        if (not isinstance(view, dict) or view.get('scope') != _view_scope(session)
                or not 0 <= time.time() - view['created'] <= PROFILE_VIEW_TTL
                or (_saved_account() and not any(not c.is_expired() for c in session.cookies))):
            _clear_profile_view(property_name)
            return None
        return view
    except (AttributeError, RuntimeError, ValueError, TypeError, KeyError, EromeError):
        _clear_profile_view(property_name)
        return None


def _write_profile_view(view, property_name=PROFILE_VIEW_PROPERTY):
    try:
        raw = json.dumps(view, ensure_ascii=True, separators=(',', ':'))
        if len(raw) <= MAX_PROFILE_VIEW:
            xbmcgui.Window(10000).setProperty(property_name, raw)
        else:
            _clear_profile_view(property_name)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        _clear_profile_view(property_name)


def _remember_profile(url, rows, session, property_name=PROFILE_VIEW_PROPERTY):
    # Only the directory items already shown to the user, in Kodi memory.
    # No HTML, playback URLs or authentication cookies are stored.
    albums = [args[1] for args, kwargs in rows if args[2] == 'List2']
    if albums and not any('cookie=' in json.dumps(row).lower() for row in rows):
        _write_profile_view({'url': url, 'rows': rows, 'albums': albums,
                             'scope': _view_scope(session), 'created': time.time(), 'returning': False},
                            property_name)


def _mark_album_opened(url, session):
    for property_name in (PROFILE_VIEW_PROPERTY, FEED_VIEW_PROPERTY):
        view = _read_profile_view(session, property_name)
        if view and url in view.get('albums', []):
            view['returning'] = True
            view['created'] = time.time()
            _write_profile_view(view, property_name)
        else:
            _clear_profile_view(property_name)


def _restore_profile_view(url, session, property_name=PROFILE_VIEW_PROPERTY):
    view = _read_profile_view(session, property_name)
    if not view or not view.get('returning') or view.get('url') != url:
        return False
    # Consume the return flag, so a second direct request is always fresh.
    view['returning'] = False
    _write_profile_view(view, property_name)
    for args, kwargs in view['rows']:
        if 'contextm' in kwargs:
            kwargs['contextm'] = [tuple(item) for item in kwargs['contextm']]
        site.add_dir(*args, **kwargs)
    kind = {FOLLOWING_VIEW_PROPERTY: 'following', FEED_VIEW_PROPERTY: 'feed'}.get(property_name, 'profile')
    utils.kodilog('Erome {0} {1}-navigation: restored displayed directory'.format(VERSION, kind))
    return True


def _remember_following(url, rows, session):
    profiles = [args[1] for args, kwargs in rows if args[2] == 'List']
    if profiles and not any('cookie=' in json.dumps(row).lower() for row in rows):
        _write_profile_view({'url': url, 'rows': rows, 'profiles': profiles,
                             'scope': _view_scope(session), 'created': time.time(), 'returning': False},
                            FOLLOWING_VIEW_PROPERTY)


def _mark_following_profile_opened(url, session):
    view = _read_profile_view(session, FOLLOWING_VIEW_PROPERTY)
    if view and url in view.get('profiles', []):
        view['returning'] = True
        _write_profile_view(view, FOLLOWING_VIEW_PROPERTY)
    else:
        _clear_profile_view(FOLLOWING_VIEW_PROPERTY)


def _valid_user_agent(value):
    return isinstance(value, str) and bool(re.fullmatch(r'[ -~]{1,2048}', value)) and bool(value.strip())


def _import_cookie(name, value, domain='www.erome.com', host_only=True, path='/',
                   secure=True, expires=None, http_only=False):
    if not isinstance(domain, str):
        raise EromeError('A cookie has an invalid domain.')
    domain = domain.lower().strip().lstrip('.')
    if not _is_erome_host(domain):
        return None
    if not re.fullmatch(r'(?:[a-z0-9-]+\.)*erome\.com', domain):
        raise EromeError('A cookie has an invalid Erome domain.')
    if (not isinstance(name, str) or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name)
            or not isinstance(value, str) or not re.fullmatch(r'[\x21-\x3a\x3c-\x7e]*', value)
            or not isinstance(path, str) or not path.startswith('/')
            or any(ord(c) < 32 or ord(c) >= 127 or c == ';' for c in path)):
        raise EromeError('A cookie has an invalid name, value or path. Export it again from your browser.')
    try:
        if expires not in (None, '', 0, -1, '0', '-1'):
            expires = float(expires)
            if not math.isfinite(expires) or expires < 0 or expires > 253402300799:
                raise ValueError()
            expires = int(expires)
        else:
            expires = None
    except (ValueError, TypeError, OverflowError):
        raise EromeError('A cookie has an invalid expiry date. Export it again from your browser.')
    # LWP persistence uses a leading dot to retain domain-cookie semantics.
    domain = domain if host_only else '.' + domain
    return Cookie(0, name, value, None, False, domain, not host_only, not host_only,
                  path, True, secure, expires, expires is None, None, None,
                  {'HttpOnly': None} if http_only else {}, False)


def _parse_browser_import(source):
    """Accept combined Netscape/UA, JSON exports, or a pasted Cookie header."""
    source = source.strip(' \r\n').lstrip('\ufeff').strip(' \r\n')
    if not source or len(source) > MAX_SESSION_IMPORT:
        raise EromeError('The session file is empty or too large.')
    ua, cookies = '', []
    payload = source
    if source.startswith(('{', '[')):
        try:
            payload = json.loads(source)
        except ValueError:
            raise EromeError('The session JSON is invalid. Check your export file.')
        if isinstance(payload, dict):
            ua = next((v for k, v in payload.items() if k.lower().replace('-', '').replace('_', '') == 'useragent'), '')
            payload = payload.get('cookies', payload.get('cookie', payload.get('Cookie')))
    if isinstance(payload, list):
        for row in payload:
            if not isinstance(row, dict):
                raise EromeError('The JSON must contain browser cookie objects.')
            domain = row.get('domain', '')
            if not domain:
                raise EromeError('A JSON cookie is missing its domain. Export cookies with their metadata.')
            # Partitioned cookies cannot be reproduced faithfully by this client.
            if row.get('partitionKey') or row.get('partitioned') or row.get('firstPartyDomain'):
                continue
            expires = row.get('expirationDate', row.get('expires', row.get('expiry', row.get('expiration'))))
            if row.get('session') is True:
                expires = None
            host_only = row.get('hostOnly', not str(domain).startswith('.'))
            secure = row.get('secure', True)
            if not isinstance(host_only, bool) or not isinstance(secure, bool):
                raise EromeError('A JSON cookie has invalid scope metadata.')
            cookies.append(_import_cookie(row.get('name'), row.get('value'), domain, host_only,
                                          row.get('path', '/'), secure,
                                          expires, row.get('httpOnly', False) is True))
    elif isinstance(payload, str):
        header_lines = []
        for line in payload.splitlines():
            line = line.strip(' \r\n')
            agent = re.match(r'^(?:#\s*)?user[-_ ]?agent\s*[:=\t]\s*(.+)$', line, re.I)
            if agent:
                ua = agent.group(1).strip()
                continue
            http_only = line.startswith('#HttpOnly_')
            if http_only:
                line = line[len('#HttpOnly_'):]
            elif not line or line.startswith('#'):
                continue
            if '\t' in line:
                fields = line.split('\t')
                if len(fields) != 7 or fields[1].upper() not in ('TRUE', 'FALSE') or fields[3].upper() not in ('TRUE', 'FALSE'):
                    raise EromeError('A Netscape cookie row is invalid. Export the original cookies.txt file.')
                domain, include_subdomains, path, secure, expires, name, value = fields
                cookies.append(_import_cookie(name, value, domain, include_subdomains.upper() == 'FALSE',
                                              path, secure.upper() == 'TRUE', expires, http_only))
            else:
                header_lines.append(re.sub(r'^cookie\s*[:=]\s*', '', line, flags=re.I))
        if header_lines:
            if len(header_lines) != 1 or cookies:
                raise EromeError('Use a single Cookie header, Netscape cookie rows, or JSON.')
            for pair in header_lines[0].split(';'):
                if not pair.strip():
                    continue
                name, sep, value = pair.strip().partition('=')
                if not sep:
                    raise EromeError('The pasted Cookie header is invalid.')
                # A raw header carries no scope/expiry metadata. Keep it host-only.
                cookies.append(_import_cookie(name.strip(), value.strip()))
    else:
        raise EromeError('Use a Netscape TXT export, a JSON cookie export, or a Cookie header.')
    if ua and not _valid_user_agent(ua):
        raise EromeError('The browser User-Agent is invalid.')
    cookies = [c for c in cookies if c is not None and not c.is_expired()]
    if not cookies:
        raise EromeError('No unexpired Erome cookies were found. Log in in your browser and export again.')
    return ua, cookies


class EromeSession:
    def __init__(self, load=True):
        state = _state() if load else {}
        self.browser_session = state.get('login_method') == 'browser'
        self.user_agent = state.get('user_agent', '') if self.browser_session else (state.get('user_agent') or utils.USER_AGENT)
        self.cookies = LWPCookieJar(COOKIE_FILE, policy=EromeCookiePolicy())
        if load and os.path.exists(COOKIE_FILE):
            try:
                # Keep persistent and remembered session cookies; discard expired ones.
                self.cookies.load(ignore_discard=True, ignore_expires=False)
                for cookie in list(self.cookies):
                    if not _is_erome_host(cookie.domain.lstrip('.')):
                        self.cookies.clear(cookie.domain, cookie.path, cookie.name)
            except (OSError, ValueError):
                self.cookies.clear()
        self.redirect = EromeRedirect()
        self.last_response = {}
        self.opener = request.build_opener(
            request.HTTPSHandler(context=_secure_context()),
            request.HTTPCookieProcessor(self.cookies), self.redirect)

    def require_identity(self):
        if self.browser_session and (not _valid_user_agent(self.user_agent)
                                     or not any(not c.is_expired() for c in self.cookies)):
            raise EromeError('Your saved browser session is incomplete or expired. Open Browser Access / Login to reimport it, or log out.')

    def fetch(self, url, data=None, binary=False, referer=BASE, ajax=False, csrf_token=None):
        self.require_identity()
        url = _page_url(url)
        headers = {'User-Agent': self.user_agent, 'Referer': _page_url(referer),
                   'Accept-Encoding': 'gzip', 'Accept-Language': 'en-US,en;q=0.9',
                   'Cache-Control': 'no-cache, no-store', 'Pragma': 'no-cache',
                   'Accept': 'image/*' if binary else 'text/html,application/xhtml+xml,*/*;q=0.8'}
        payload = None
        if data is not None:
            payload = parse.urlencode(data).encode('utf-8')
            headers.update({'Content-Type': 'application/x-www-form-urlencoded',
                            'Origin': parse.urlunsplit((*parse.urlsplit(url)[:2], '', '', ''))})
        if ajax:
            headers.update({'X-Requested-With': 'XMLHttpRequest',
                            'Accept': 'application/json, text/javascript, */*;q=0.01'})
        if csrf_token is not None:
            if not ajax or data is None or not re.fullmatch(r'[!-~]{1,512}', csrf_token):
                raise EromeError('The Erome follow token is invalid. Open the profile again.')
            headers['X-CSRF-TOKEN'] = csrf_token
        req = request.Request(url, data=payload, headers=headers)
        redirect_start = len(self.redirect.history)
        try:
            try:
                response = self.opener.open(req, timeout=25)
            except error.HTTPError as exc:
                response = exc
            with response:
                final_url = _page_url(response.geturl())
                status = response.getcode()
                retry_after = response.headers.get('Retry-After', '').strip()
                self.last_response = {
                    'method': req.get_method(), 'http': status, 'requested_page': _page_kind(url),
                    'page': _page_kind(final_url),
                    'redirects': self.redirect.history[redirect_start:],
                    'cookies': len(list(self.cookies)),
                    'sent_cookies': len([part for part in (req.get_header('Cookie') or '').split(';') if part]),
                    'content_type': response.headers.get_content_type(),
                    'challenge_header': response.headers.get('cf-mitigated', '').lower() == 'challenge',
                    'cloudflare_server': response.headers.get('Server', '').strip().lower() == 'cloudflare',
                    'cf_ray_present': bool(response.headers.get('CF-Ray')),
                    'retry_after_present': bool(retry_after),
                    'retry_after_seconds': int(retry_after) if re.fullmatch(r'[0-9]{1,9}', retry_after) else None,
                }
                limit = MAX_CAPTCHA if binary else MAX_PAGE
                body = response.read(limit + 1)
                if len(body) > limit:
                    raise EromeError('Erome returned a response that is too large.')
                if response.headers.get('Content-Encoding', '').lower() == 'gzip':
                    body = gzip.decompress(body)
                    if len(body) > limit:
                        raise EromeError('Erome returned a response that is too large.')
                if binary:
                    if status != 200 or not body.startswith((b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff', b'GIF87a', b'GIF89a')):
                        raise EromeError('The CAPTCHA image could not be loaded. Try login again.')
                    return body, final_url, status
                charset = response.headers.get_content_charset() or 'utf-8'
                return body.decode(charset, errors='replace'), final_url, status
        except (error.URLError, OSError, ValueError, EOFError) as exc:
            utils.kodilog('Erome request failed ({0}).'.format(type(exc).__name__))
            raise EromeError('Unable to connect to Erome. Check your connection and try again.')

    def save(self):
        _mkdir()
        fd, path = tempfile.mkstemp(prefix='session-', dir=STATE_DIR)
        os.close(fd)
        try:
            self.cookies.save(path, ignore_discard=True, ignore_expires=False)
            _private_file(path)
            os.replace(path, COOKIE_FILE)
        finally:
            if os.path.exists(path):
                os.remove(path)

    def media(self, url, referer, include_cookies=True):
        self.require_identity()
        url = _media_url(url, referer)
        if not url:
            return ''
        headers = {'Referer': _page_url(referer), 'User-Agent': self.user_agent}
        req = request.Request(url)
        # CookieJar applies domain, path, expiry and Secure rules to media too.
        self.cookies.add_cookie_header(req)
        if include_cookies and req.get_header('Cookie'):
            headers['Cookie'] = req.get_header('Cookie')
        return url + '|' + parse.urlencode(headers, quote_via=parse.quote)


def _parse_login(source, page_url=LOGIN_URL):
    if _turnstile_login(source):
        raise EromeError('Erome now uses Cloudflare Turnstile. Log in in your browser and import your session under Browser Access / Login.')
    page = Page(source)
    for form in page.root.walk('form'):
        inputs = list(form.walk('input'))
        names = {node.attrs.get('name') for node in inputs}
        if not {'email', 'password', 'captcha'}.issubset(names):
            continue
        if form.attrs.get('method', 'get').lower() != 'post':
            raise EromeError('Erome changed its login form. Please report this to EvelK.')
        action = _page_url(form.attrs.get('action') or page_url, page_url)
        fields = {node.attrs['name']: node.attrs.get('value', '') for node in inputs
                  if node.attrs.get('name') and node.attrs.get('type', '').lower() == 'hidden'}
        if not fields.get('_token'):
            for node in page.root.walk('meta'):
                if node.attrs.get('name') == 'csrf-token':
                    fields['_token'] = node.attrs.get('content', '')
        images = list(form.walk('img'))
        captcha = next((node for node in images if 'captcha' in node.attrs.get('src', '').lower()
                        or 'inverse' in node.attrs.get('src', '').lower()), images[0] if images else None)
        if not fields.get('_token') or captcha is None or not captcha.attrs.get('src'):
            raise EromeError('The Erome login token or CAPTCHA is missing. Try login again.')
        for node in inputs:
            if node.attrs.get('name') == 'remember':
                fields['remember'] = node.attrs.get('value', 'on')
        return action, fields, _page_url(captcha.attrs['src'], page_url)
    raise EromeError('The legacy Erome CAPTCHA form could not be found. Complete login in your browser, then use Browser Access / Login.')


def _has_login_form(source):
    return any({'email', 'password'}.issubset(
        {node.attrs.get('name') for node in form.walk('input')})
        for form in Page(source).root.walk('form'))


def _page_features(source):
    # Public pages may include hidden login dialogs, Turnstile widgets and
    # Cloudflare scripts. Only genuine full-page responses require sign-in.
    page = Page(source)
    profile = albums = media = guest = login_form = False
    challenge_form = False
    challenge_heading = False
    for node in page.root.walk():
        ident = node.attrs.get('id', '')
        profile |= ident == 'user' and any(n.has_class('username') for n in node.walk('h1'))
        albums |= ident.startswith('album-') and any(n.has_class('album-title') for n in node.walk('a'))
        media |= node.has_class('media-group')
        guest |= ident == 'nav-sign-in'
        challenge_form |= node.tag == 'form' and ident == 'challenge-form'
        if node.tag in ('title', 'h1', 'h2'):
            label = node.text().casefold()
            challenge_heading |= any(marker in label for marker in (
                'just a moment', 'checking your browser', 'verify you are human',
                'verify that you are human', 'attention required', 'enable javascript and cookies to continue'))
        if node.tag == 'form':
            login_form |= {'email', 'password'}.issubset(n.attrs.get('name') for n in node.walk('input'))
    content = profile or albums or media
    lowered = source.lower()
    challenge = not content and (challenge_form or challenge_heading or '_cf_chl_opt' in lowered)
    return {'profile': profile, 'albums': albums, 'media': media, 'guest': guest,
            'login_form': login_form, 'challenge': challenge}


def _turnstile_login(source):
    lowered = source.lower()
    return _has_login_form(source) and any(marker in lowered for marker in (
        'cf-turnstile', 'challenges.cloudflare.com/turnstile', 'turnstile.render'))


def _page_kind(url):
    # Categories keep profile paths, query parameters and redirect tokens out of logs.
    path = parse.urlsplit(url).path.rstrip('/')
    if path == '/user/login':
        return 'login'
    if path.startswith('/captcha/'):
        return 'captcha'
    if not path:
        return 'home'
    if path.startswith('/explore'):
        return 'explore'
    if path == '/user/following':
        return 'following'
    if path == '/user/feed':
        return 'feed'
    if path.startswith('/user/'):
        return 'account'
    if path.startswith('/a/'):
        return 'album'
    if path == '/search':
        return 'search'
    if path.count('/') == 1 and path:
        return 'profile'
    return 'other'


def _challenge_page(source):
    return _page_features(source)['challenge']


def _logged_in(source):
    page = Page(source)
    for node in page.root.walk():
        if node.tag not in ('a', 'form'):
            continue
        target = node.attrs.get('href') or node.attrs.get('action') or ''
        if not target or target.startswith(('#', 'javascript:')):
            continue
        path = parse.urlsplit(html.unescape(target)).path.rstrip('/').lower()
        if path.endswith('/logout') or path.endswith('/signout') or path.endswith('/sign-out'):
            try:
                _page_url(target)
                return True
            except EromeError:
                pass
        if node.tag == 'a' and node.text().lower() in ('logout', 'log out', 'sign out'):
            try:
                _page_url(target)
                return True
            except EromeError:
                pass
    return False


def _login_redirect_proof(session, source):
    # A second GET of the guest-only login route must actually redirect to the
    # site's home/explore page. An HTTP 200, or cookies alone, proves nothing.
    response_info = session.last_response
    if (response_info.get('http') != 200
            or response_info.get('page') not in ('home', 'explore')
            or response_info.get('challenge_header') or _challenge_page(source)
            or _has_login_form(source)
            or not any(not cookie.is_expired() for cookie in session.cookies)
            or not any(code in (302, 303, 307, 308) and old == 'login' and new in ('home', 'explore')
                       for code, old, new in response_info.get('redirects', []))):
        return False
    page = Page(source)
    if any(node.attrs.get('id') == 'nav-sign-in' for node in page.root.walk()):
        return False
    for node in page.root.walk('a'):
        if not node.has_class('navbar-logo') or not node.attrs.get('href'):
            continue
        try:
            _page_url(node.attrs['href'])
            return True
        except EromeError:
            pass
    return False


def _login_diagnostic(session, step, source=None):
    details = dict(session.last_response)
    if source is not None:
        details.update({'login_form': _has_login_form(source),
                        'turnstile': _turnstile_login(source),
                        'logout_link': _logged_in(source),
                        'failure_kind': _login_failure_kind(source, details.get('http', 0),
                                                            details.get('challenge_header', False))})
    # Only fixed labels, flags, HTTP codes and counts: never response bodies,
    # credentials, CAPTCHA answers, CSRF values, cookies, or complete URLs.
    utils.kodilog('Erome {0} {1}: {2}'.format(VERSION, step, json.dumps(details, sort_keys=True)))


def _confirm_session(session, source, status):
    if status >= 400 or _challenge_page(source) or session.last_response.get('challenge_header'):
        return False, source, status
    if _has_login_form(source):
        return False, source, status
    if _logged_in(source):
        return True, source, status
    if _login_failure_kind(source, status) != 'unknown':
        return False, source, status
    if not list(session.cookies):
        return False, source, status
    verification, _, verify_status = session.fetch(LOGIN_URL)
    _login_diagnostic(session, 'verify-login-route', verification)
    confirmed = (verify_status < 400 and not _challenge_page(verification)
                 and not session.last_response.get('challenge_header')
                 and (_logged_in(verification) or _login_redirect_proof(session, verification)))
    return confirmed, verification, verify_status


def _login_check_error(session, source, status):
    if _challenge_page(source) or session.last_response.get('challenge_header'):
        return 'Erome requires a browser security check. Complete it on the website before importing your session again.'
    if status >= 400 and status != 401:
        message = 'Erome returned HTTP {0}. Login status could not be checked.'.format(status)
        if os.path.exists(COOKIE_FILE):
            message += ' Your saved session has been kept.'
        if status == 403:
            message += ' Check the website in your browser.'
        return message
    return 'You are not logged in, or your session expired. Use Browser Access / Login to import a fresh session.'


def _account_links(source):
    results, seen = [], set()
    accepted = {'following', 'followed', 'feed', 'user feed', 'liked', 'likes', 'favorites', 'favourites',
                'my albums', 'my profile', 'my posts', 'my feed', 'saved albums', 'saved'}
    for node in Page(source).root.walk('a'):
        label = node.text()
        if label.lower() not in accepted or not node.attrs.get('href') or node.attrs['href'].startswith('#'):
            continue
        try:
            target = _page_url(node.attrs.get('href', ''))
        except EromeError:
            continue
        if target not in seen:
            results.append({'label': label, 'url': target})
            seen.add(target)
    return results


def _login_failure_kind(source, status, challenge=False):
    texts = []
    if status == 429:
        return 'rate_limit'
    if challenge or _challenge_page(source):
        return 'blocked'
    try:
        data = json.loads(source)
        if isinstance(data, dict):
            for key in ('errors', 'message', 'error'):
                value = data.get(key)
                if value:
                    texts.append(json.dumps(value, ensure_ascii=False).lower())
    except (ValueError, TypeError):
        pass
    error_classes = {'help-block', 'alert-danger', 'invalid-feedback', 'text-danger',
                     'error-message', 'validation-error', 'form-error', 'error-summary'}
    for node in Page(source).root.walk():
        if (error_classes.intersection(node.attrs.get('class', '').split())
                or node.has_class('has-error')
                or (node.attrs.get('role') == 'alert' and not node.has_class('alert-success'))):
            texts.append(node.text().lower())
    combined = ' '.join(texts)
    if status == 419 or 'token' in combined or 'expired' in combined:
        return 'token'
    if 'captcha' in combined:
        return 'captcha'
    if any(word in combined for word in ('credentials', 'password', 'email', 'match')):
        return 'credentials'
    if status == 403:
        return 'blocked'
    if status >= 500:
        return 'server'
    if status >= 400:
        return 'http_error'
    return 'unknown'


def _login_error(source, status, challenge=False):
    messages = {
        'token': 'The login form expired. Retry with a fresh CAPTCHA.',
        'captcha': 'Erome rejected the CAPTCHA. Retry with a fresh image.',
        'credentials': 'Erome rejected the email or password. Check your Erome account details.',
        'rate_limit': 'Erome has temporarily limited login attempts. Please try later.',
        'blocked': 'Erome refused the request or returned a browser security check (HTTP {0}).'.format(status),
        'server': 'Erome is currently unable to process the login (HTTP {0}). Please try later.'.format(status),
        'http_error': 'Erome rejected the login request (HTTP {0}). See the Erome details in Kodi\'s log.'.format(status),
        'unknown': 'Erome did not confirm the login (HTTP {0}). See the Erome response details in Kodi\'s log.'.format(status),
    }
    return messages[_login_failure_kind(source, status, challenge)]


def _keyboard(heading, default='', hidden=False):
    keyboard = xbmc.Keyboard(default, heading, hidden)
    keyboard.doModal()
    return keyboard.getText() if keyboard.isConfirmed() else None


def _captcha_texture(path, rgb):
    """Write a solid PNG without relying on textures from the user's skin."""
    def chunk(kind, data):
        return (struct.pack('!I', len(data)) + kind + data
                + struct.pack('!I', zlib.crc32(kind + data) & 0xffffffff))
    data = (b'\x89PNG\r\n\x1a\n'
            + chunk(b'IHDR', struct.pack('!2I5B', 1, 1, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(b'\0' + bytes(rgb)))
            + chunk(b'IEND', b''))
    with open(path, 'wb') as handle:
        handle.write(data)


class CaptchaDialog(xbmcgui.WindowDialog):
    """One modal window owns the challenge, answer and remote-friendly keys."""

    def __init__(self, image_path, textures):
        xbmcgui.WindowDialog.__init__(self)
        self.answer = ''
        self.result = None
        self.upper = False
        self.key_controls = {}
        self.commands = {}
        width, height = self.getWidth(), self.getHeight()

        def rect(x, y, w, h):
            return [int(x * width), int(y * height), int(w * width), int(h * height)]

        self.captcha_image = xbmcgui.ControlImage(
            *rect(.30, .145, .40, .215), image_path, aspectRatio=2)
        self.answer_label = xbmcgui.ControlLabel(
            *rect(.10, .395, .80, .065), 'Answer: _',
            font='font13', textColor='FFFFFFFF', alignment=6)
        controls = [
            xbmcgui.ControlImage(0, 0, width, height, textures['background']),
            xbmcgui.ControlLabel(*rect(.08, .06, .84, .065),
                                 'Erome — enter the characters in this image',
                                 font='font13', textColor='FFFFFFFF', alignment=6),
            self.captcha_image,
            xbmcgui.ControlImage(*rect(.08, .385, .84, .085), textures['key']),
            self.answer_label,
            xbmcgui.ControlLabel(*rect(.08, .90, .84, .05),
                                 'Arrows + Select or mouse. Choose Submit to finish.',
                                 font='font13', textColor='FFFFFFFF', alignment=6),
        ]

        def button(x, y, w, h, label):
            control = xbmcgui.ControlButton(
                *rect(x, y, w, h), label, focusTexture=textures['focus'],
                noFocusTexture=textures['key'], textOffsetX=0, textOffsetY=0,
                alignment=6, font='font13', textColor='FFFFFFFF', focusedColor='FFFFFFFF')
            controls.append(control)
            return control

        self.rows = []
        characters = []
        for row_index, letters in enumerate(('1234567890', 'qwertyuiop', 'asdfghjkl', 'zxcvbnm')):
            row = []
            cell = .84 / len(letters)
            for column, letter in enumerate(letters):
                control = button(.08 + column * cell, .495 + row_index * .065,
                                 cell - .006, .058, letter)
                row.append(control)
                characters.append((control, letter))
            self.rows.append(row)

        footer = []
        for column, (command, label) in enumerate((('case', 'ABC / abc'),
                ('backspace', 'Backspace'), ('clear', 'Clear'),
                ('submit', 'Submit'), ('cancel', 'Cancel'))):
            control = button(.08 + column * .168, .79, .162, .075, label)
            footer.append(control)
            self.commands[command] = control
        self.rows.append(footer)
        self.addControls(controls)
        self.key_controls = {control.getId(): letter for control, letter in characters}
        self.command_ids = {control.getId(): name for name, control in self.commands.items()}

        # Adjacent rows have different key counts: choose the nearest column.
        for row_index, row in enumerate(self.rows):
            for column, control in enumerate(row):
                up = self.rows[(row_index - 1) % len(self.rows)]
                down = self.rows[(row_index + 1) % len(self.rows)]
                position = (column + .5) / len(row)
                control.setNavigation(up[min(len(up) - 1, int(position * len(up)))],
                                      down[min(len(down) - 1, int(position * len(down)))],
                                      row[(column - 1) % len(row)], row[(column + 1) % len(row)])
        self.setFocus(self.rows[1][0])

    def _set_answer(self, value):
        self.answer = value[:64]
        self.answer_label.setLabel('Answer: ' + (self.answer or '_'))

    def _submit(self):
        if self.answer:
            self.result = self.answer
            self.close()

    def onControl(self, control):
        # Programmatically added controls use onControl, not XML's onClick.
        control_id = control.getId()
        if control_id in self.key_controls:
            letter = self.key_controls[control_id]
            self._set_answer(self.answer + (letter.upper() if self.upper else letter))
            return
        command = self.command_ids.get(control_id)
        if command == 'case':
            self.upper = not self.upper
            for row in self.rows[:-1]:
                for key in row:
                    letter = self.key_controls[key.getId()]
                    key.setLabel(letter.upper() if self.upper else letter)
        elif command == 'backspace':
            self._set_answer(self.answer[:-1])
        elif command == 'clear':
            self._set_answer('')
        elif command == 'submit':
            self._submit()
        elif command == 'cancel':
            self.result = None
            self.close()

    def onAction(self, action):
        action_id = action.getId()
        if action_id in (9, 10, 92):
            self.result = None
            self.close()
        elif action_id == 110:
            self._set_answer(self.answer[:-1])
        elif action_id == 135:
            self._submit()
        elif 58 <= action_id <= 67:
            self._set_answer(self.answer + str(action_id - 58))


def _captcha_answer(image_data):
    _mkdir()
    suffix = '.png' if image_data.startswith(b'\x89PNG') else '.jpg' if image_data.startswith(b'\xff\xd8') else '.gif'
    # The standard Kodi keyboard is a separate modal overlay. Keeping all input
    # controls here prevents its background, heading and edit field hiding the image.
    with tempfile.TemporaryDirectory(prefix='captcha-', dir=STATE_DIR) as folder:
        path = os.path.join(folder, 'image' + suffix)
        with open(path, 'wb') as handle:
            handle.write(image_data)
        _private_file(path)
        textures = {}
        for name, rgb in (('background', (21, 26, 36)), ('key', (46, 56, 71)),
                          ('focus', (194, 50, 108))):
            textures[name] = os.path.join(folder, name + '.png')
            _captcha_texture(textures[name], rgb)
        window = None
        try:
            window = CaptchaDialog(path, textures)
            window.doModal()
            return window.result
        finally:
            if window is not None:
                window.close()


def _get_page(url, session=None, account_path=None):
    session = session or EromeSession()
    url = _page_url(url)
    try:
        source, final_url, status = session.fetch(url)
    except EromeError:
        _clear_navigation_views()
        raise
    features = _page_features(source)
    challenge = features['challenge'] or session.last_response.get('challenge_header')
    path = parse.urlsplit(final_url).path.rstrip('/')
    # Distinguish a genuine denied request from a generic 403 or a normal
    # page containing an embedded sign-in form. Never replace the saved
    # session as a result of a rejected page request.
    reason = None
    if challenge:
        reason = 'security-check'
    elif status == 401:
        reason = 'login-required'
    elif status >= 400:
        reason = 'http-error'
    elif path == '/user/login':
        reason = 'login-required'
    elif account_path and (path != account_path or features['guest'] or
                           (features['login_form'] and not (features['albums'] or features['media']))):
        reason = 'account-unconfirmed'
    if reason or _page_kind(url) in ('profile', 'following', 'feed'):
        # Preserve privacy: no profile names, URLs, form fields or cookie values.
        details = dict(session.last_response, reason=reason or 'accepted', browser_session=session.browser_session, **features)
        utils.kodilog('Erome {0} page-check: {1}'.format(VERSION, json.dumps(details, sort_keys=True)))
    if reason:
        _clear_navigation_views()
    if reason == 'security-check':
        if session.browser_session or account_path:
            raise EromeError('Erome returned a browser security check. Open Browser Access / Login to update your session.')
        raise EromeError('Erome returned a browser security check for this page. Try again later.')
    if reason == 'login-required':
        raise EromeError('This page requires a valid Erome login. Open Browser Access / Login first.')
    if status >= 400:
        if status == 403:
            label = {'following': 'Following', 'feed': 'User Feed', 'profile': 'this profile'}.get(_page_kind(url), 'this page')
            message = 'Erome refused {0} (HTTP 403). Try opening the same page in your browser.'.format(label)
            if _saved_account():
                message += ' Saved login kept. Use Browser Access / Login > Check Login.'
            raise EromeError(message)
        raise EromeError('Erome returned HTTP {0}. Try again later.'.format(status))
    if reason == 'account-unconfirmed':
        raise EromeError('Your Erome login could not be confirmed. Open Browser Access / Login to update your session.')
    if os.path.exists(COOKIE_FILE):
        session.save()
    return source, final_url, session


def _action_url(mode, **params):
    params['mode'] = site.get_full_mode(mode)
    return utils.addon_sys + '?' + parse.urlencode(params)


def _report(message):
    xbmcgui.Dialog().ok('Erome', str(message))


def _refresh():
    xbmc.executebuiltin('Container.Refresh')


@site.register(default_mode=True)
def Main(sort='hot'):
    _clear_navigation_views()
    sort = 'new' if str(sort).lower() == 'new' else 'hot'
    front_page = BASE + ('explore/new' if sort == 'new' else 'explore')
    session = EromeSession()
    site.add_dir('Browser Access / Login', BASE, 'Account', site.img_login)
    if (any(not c.is_expired() for c in session.cookies) and _saved_account()
            and (not session.browser_session or _valid_user_agent(session.user_agent))):
        site.add_dir('Following', FOLLOWING_URL, 'Following', site.img_followed)
        site.add_dir('User Feed', FEED_URL, 'UserFeed', site.img_followed)
    site.add_dir('[COLOR hotpink]Search[/COLOR]', BASE + 'search?o=new&q=', 'Search', site.img_search)
    site.add_dir('[COLOR hotpink]Filter:[/COLOR] [COLOR white]{0}[/COLOR]'.format(sort.title()),
                 front_page, 'ToggleFrontPage', site.img_filters, Folder=False)
    _list(front_page, session=session)
    utils.eod(cache=False)


@site.register()
def ToggleFrontPage(url):
    try:
        path = parse.urlsplit(_page_url(url)).path.rstrip('/')
        if path not in ('/explore', '/explore/new'):
            raise EromeError('Unknown Erome front page filter.')
        sort = 'hot' if path == '/explore/new' else 'new'
        xbmc.executebuiltin('Container.Update({0})'.format(_action_url('Main', sort=sort)))
    except EromeError as exc:
        _report(exc)


@site.register()
def Account():
    _clear_navigation_views()
    site.add_dir('Import Cookie + User-Agent from File', LOGIN_URL, 'ImportBrowserFile', site.img_login, Folder=False)
    site.add_dir('Paste Cookie + User-Agent', LOGIN_URL, 'PasteBrowserSession', site.img_login, Folder=False)
    site.add_dir('Browser Login Help / File Format', LOGIN_URL, 'BrowserLoginHelp', site.img_login, Folder=False)
    if os.path.exists(COOKIE_FILE):
        site.add_dir('Check Login', BASE, 'CheckLogin', site.img_refresh, Folder=False)
        site.add_dir('My Erome', BASE, 'MyAccount', site.img_followed)
        site.add_dir('Log out', BASE, 'Logout', site.img_logout, Folder=False)
    site.add_dir('Login with Email (legacy CAPTCHA)', LOGIN_URL, 'Login', site.img_login, Folder=False)
    site.add_dir('Open Album / Profile', BASE, 'OpenPage', site.img_models, Folder=False)
    utils.eod(cache=False)


@site.register()
def BrowserLoginHelp():
    xbmcgui.Dialog().textviewer('Erome browser login',
                  '1. Open https://www.erome.com/user/login in your normal browser and complete the Cloudflare check and sign-in.[CR][CR]'
                  '2. Export your Erome cookies with a browser cookie exporter. In the same browser, get your User-Agent using navigator.userAgent in the developer console.[CR][CR]'
                  '3. For a combined TXT file, add a line such as:[CR]# User-Agent: YOUR_BROWSER_USER_AGENT[CR]'
                  'to your Netscape cookies.txt export. A JSON object containing userAgent and a cookies array is also accepted. A cookie-only file will prompt for the User-Agent.[CR][CR]'
                  '4. Choose Import Cookie + User-Agent from File. Kodi can read files from configured network sources as well as local storage. On Windows you can instead paste a Cookie header and User-Agent.[CR][CR]'
                  'Keep the export private. It grants access to your account. If Erome expires the session or requires a new browser check, sign in again and import a fresh export.')


def _save_imported_session(session, source):
    # Keep the previous session available if writing its matching identity fails.
    previous = None
    if os.path.exists(COOKIE_FILE):
        with open(COOKIE_FILE, 'rb') as handle:
            previous = handle.read()
    session.save()
    try:
        _save_state({'login_method': 'browser', 'account_confirmed': True,
                     'user_agent': session.user_agent, 'account_links': _account_links(source)})
    except (OSError, ValueError):
        if previous is None:
            os.remove(COOKIE_FILE)
        else:
            fd, path = tempfile.mkstemp(prefix='session-restore-', dir=STATE_DIR)
            try:
                with os.fdopen(fd, 'wb') as handle:
                    handle.write(previous)
                _private_file(path)
                os.replace(path, COOKIE_FILE)
            finally:
                if os.path.exists(path):
                    os.remove(path)
        raise
    _clear_navigation_views()


def _validate_browser_import(source):
    agent, cookies = _parse_browser_import(source)
    if not agent:
        agent = _keyboard('User-Agent from the same browser')
        if agent is None:
            return
    if not _valid_user_agent(agent):
        raise EromeError('A matching browser User-Agent is required. Export it from the browser you logged in with.')
    session = EromeSession(load=False)
    session.user_agent = agent
    session.browser_session = True
    for cookie in cookies:
        session.cookies.set_cookie(cookie)
    probe = request.Request(LOGIN_URL)
    session.cookies.add_cookie_header(probe)
    if not probe.get_header('Cookie'):
        raise EromeError('The exported cookies do not apply to the Erome website login. Export cookies for www.erome.com.')
    source, final_url, status = session.fetch(LOGIN_URL)
    _login_diagnostic(session, 'browser-session-check', source)
    if _challenge_page(source) or session.last_response.get('challenge_header'):
        raise EromeError('Erome still requires a browser check. Complete it in your browser and export a fresh session. Your previous login has been kept.')
    if status >= 400:
        raise EromeError('Erome returned HTTP {0} while checking the session. Your previous login has been kept.'.format(status))
    if (_page_kind(final_url) == 'login' or _has_login_form(source)
            or not (_logged_in(source) or _login_redirect_proof(session, source))
            or not any(not cookie.is_expired() for cookie in session.cookies)):
        raise EromeError('Erome did not confirm this browser login. Sign in on the website and export again. Your previous login has been kept.')
    _save_imported_session(session, source)
    _report('Browser login confirmed. Your Erome session has been saved.')
    _refresh()


@site.register()
def ImportBrowserFile():
    try:
        path = xbmcgui.Dialog().browse(1, 'Select Erome session TXT or JSON', '', '.txt|.json')
        if not path:
            return
        handle = xbmcvfs.File(path)
        try:
            if handle.size() > MAX_SESSION_IMPORT:
                raise EromeError('The session file is too large.')
            raw = handle.readBytes(MAX_SESSION_IMPORT + 1)
        finally:
            handle.close()
        if len(raw) > MAX_SESSION_IMPORT:
            raise EromeError('The session file is too large.')
        try:
            source = bytes(raw).decode('utf-8-sig')
        except UnicodeError:
            raise EromeError('Save the session export as UTF-8 TXT or JSON.')
        _validate_browser_import(source)
    except EromeError as exc:
        _report(exc)
    except (OSError, RuntimeError, ValueError):
        _report('Unable to read or save the session. Check the file and Kodi profile storage.')


@site.register()
def PasteBrowserSession():
    try:
        source = _keyboard('Paste Erome Cookie header or JSON export', hidden=True)
        if source is None or not source.strip():
            return
        _validate_browser_import(source)
    except EromeError as exc:
        _report(exc)
    except OSError:
        _report('Unable to save the Erome session. Check Kodi profile storage.')


@site.register()
def Login():
    password = None
    try:
        session = EromeSession(load=False)
        for attempt in range(3):
            source, page_url, status = session.fetch(LOGIN_URL)
            _login_diagnostic(session, 'login-form', source)
            if _challenge_page(source) or session.last_response.get('challenge_header') or status == 403:
                raise EromeError('Erome requires a browser security check. Use Browser Access / Login to import a signed-in browser session.')
            if status >= 400:
                raise EromeError('Erome returned HTTP {0} while opening login.'.format(status))
            action, fields, captcha_url = _parse_login(source, page_url)
            if password is None:
                email = _keyboard('Erome email address', _state().get('email', ''))
                if not email or not email.strip():
                    return
                password = _keyboard('Erome account password', hidden=True)
                if not password:
                    return
            image_data, _, _ = session.fetch(captcha_url, binary=True, referer=page_url)
            _login_diagnostic(session, 'captcha-image')
            answer = _captcha_answer(image_data)
            if answer is None or not answer.strip():
                return
            fields.update({'email': email.strip(), 'password': password, 'captcha': answer.strip()})
            result, final_url, status = session.fetch(action, data=fields, referer=page_url)
            # Do not retain transient answers or the password in request dictionaries.
            fields.clear()
            _login_diagnostic(session, 'login-submit', result)
            if (status < 400 and not _logged_in(result) and not _has_login_form(result)
                    and _login_failure_kind(result, status) == 'unknown'
                    and not session.last_response.get('challenge_header')):
                result, final_url, status = session.fetch(BASE)
                _login_diagnostic(session, 'verify-home', result)
            confirmed, result, status = _confirm_session(session, result, status)
            if confirmed:
                session.save()
                _save_state({'email': email.strip(), 'user_agent': session.user_agent,
                             'account_links': _account_links(result)})
                utils.kodilog('Erome {0}: login confirmed; session saved.'.format(VERSION))
                xbmcgui.Dialog().ok('Erome', 'Login successful. Your Erome session has been saved.')
                _refresh()
                return
            challenge = session.last_response.get('challenge_header', False)
            message = _login_error(result, status, challenge)
            # A new image helps only an actual CAPTCHA or expired form rejection.
            retryable = _login_failure_kind(result, status, challenge) in ('captcha', 'token')
            if attempt == 2 or not retryable or not xbmcgui.Dialog().yesno(
                    'Erome', message + '[CR][CR]Retry with a new CAPTCHA?',
                    nolabel='Cancel', yeslabel='Retry'):
                if attempt == 2 or not retryable:
                    _report(message)
                return
        _report('Login was not completed. Try again later.')
    except EromeError as exc:
        _report(exc)
    except OSError:
        _report('Unable to save the Erome session. Check Kodi profile storage and try again.')
    finally:
        password = None


@site.register()
def CheckLogin():
    _clear_navigation_views()
    try:
        session = EromeSession()
        source, _, status = session.fetch(BASE)
        _login_diagnostic(session, 'check-home', source)
        confirmed, source, status = _confirm_session(session, source, status)
        if confirmed:
            session.save()
            state = _state()
            state.update({'user_agent': session.user_agent, 'account_links': _account_links(source)})
            _save_state(state)
            _report('Your Erome login is active.')
        else:
            _report(_login_check_error(session, source, status))
    except EromeError as exc:
        _report(exc)


@site.register()
def Logout():
    _clear_navigation_views()
    try:
        for path in (COOKIE_FILE, STATE_FILE):
            if os.path.exists(path):
                os.remove(path)
        _report('The saved Erome session and email address have been removed from this addon.')
        _refresh()
    except OSError:
        _report('The saved Erome session could not be removed. Check Kodi profile storage.')


@site.register()
def MyAccount():
    _clear_navigation_views()
    try:
        session = EromeSession()
        source, _, status = session.fetch(BASE)
        _login_diagnostic(session, 'account-check', source)
        confirmed, source, status = _confirm_session(session, source, status)
        if not confirmed:
            raise EromeError(_login_check_error(session, source, status))
        session.save()
        links = _account_links(source)
        state = _state()
        state.update({'user_agent': session.user_agent, 'account_links': links})
        _save_state(state)
        for item in links:
            mode = {'/user/following': 'Following', '/user/feed': 'UserFeed'}.get(
                parse.urlsplit(item['url']).path.rstrip('/'), 'List')
            site.add_dir(item['label'], item['url'], mode, site.img_followed)
        site.add_dir('Open Album / Profile', BASE, 'OpenPage', site.img_models, Folder=False)
        if not links:
            utils.notify('Erome', 'No account catalogue links found. Open your album or profile address.')
    except EromeError as exc:
        _report(exc)
    utils.eod(cache=False)


@site.register()
def OpenPage():
    _clear_navigation_views()
    address = _keyboard('Erome album or profile address')
    if not address:
        return
    try:
        address = _page_url(address)
        mode = 'List2' if parse.urlsplit(address).path.startswith('/a/') else 'List'
        xbmc.executebuiltin('Container.Update({0})'.format(_action_url(mode, url=address)))
    except EromeError as exc:
        _report(exc)


def _following_users(page, page_url):
    # Erome uses user-list-name for the name column and user-list for each row.
    groups = [node for node in page.root.walk() if node.has_class('user-list-name')]
    if not groups:
        groups = [node for node in page.root.walk() if node.has_class('user-list')]
    users, seen = [], set()
    reserved = {'a', 'explore', 'user', 'search', 's', 'upload', 'login', 'logout',
                'register', 'settings', 'account', 'following', 'followers',
                'notifications', 'messages', 'chat', 'api', 'img', 'css', 'js'}
    for group in groups:
        card = group if group.has_class('user-list') else group.parent or group
        ancestor = group
        while ancestor is not None:
            if ancestor.has_class('user-list'):
                card = ancestor
                break
            ancestor = ancestor.parent
        candidates = []
        for link in group.walk('a'):
            href = link.attrs.get('href', '').strip()
            if not href or href.startswith('#'):
                continue
            try:
                target = _page_url(href, page_url)
            except EromeError:
                continue
            username = parse.unquote(parse.urlsplit(target).path).strip('/')
            if not username or '/' in username or username.casefold() in reserved:
                continue
            candidates.append((link, target, username))
        if not candidates:
            continue
        named = [item for item in candidates if item[0].text() and not any(
            node.tag == 'img' or node.has_class('default-avatar') for node in item[0].walk())]
        link, target, username = named[0] if named else candidates[0]
        key = username.casefold()
        if key in seen:
            continue
        seen.add(key)
        label = (link.text() if named else '') or link.attrs.get('title') or username
        image = next(card.walk('img'), None)
        avatar = (image.attrs.get('data-src') or image.attrs.get('src', '')) if image else ''
        users.append({'label': label, 'url': target, 'image': avatar})
    return users


def _search_sort(url):
    parts = parse.urlsplit(url)
    if parts.path.rstrip('/') != '/search':
        return None
    query = parse.parse_qs(parts.query)
    if query.get('q'):
        return 'new' if query.get('o', [''])[0] == 'new' else 'hot'


def _search_results_url(url, sort, page=None):
    parts = parse.urlsplit(url)
    query = [(key, value) for key, value in parse.parse_qsl(parts.query, keep_blank_values=True)
             if key not in ('o', 'page')]
    if sort == 'new':
        query.append(('o', 'new'))
    if page:
        query.append(('page', page))
    return parse.urlunsplit((parts.scheme, parts.netloc, parts.path, parse.urlencode(query), ''))


def _feed_type(url):
    value = parse.parse_qs(parse.urlsplit(url).query).get('t', [''])[0]
    return value if value in ('posts', 'reposts') else 'all'


def _feed_url(url, feed_type, page=None):
    parts = parse.urlsplit(_page_url(url))
    query = [(key, value) for key, value in parse.parse_qsl(parts.query, keep_blank_values=True)
             if key not in ('t', 'page')]
    if feed_type in ('posts', 'reposts'):
        query.append(('t', feed_type))
    if page:
        query.append(('page', page))
    return parse.urlunsplit((parts.scheme, parts.netloc, '/user/feed', parse.urlencode(query), ''))


def _next_page(page, page_url, list_mode='List', add_dir=None):
    next_link = next((node for node in page.root.walk('a')
                      if 'next' in node.attrs.get('rel', '').split()), None)
    if next_link is None:
        active = next((n for n in page.root.walk('li') if n.has_class('page-item') and n.has_class('active')), None)
        if active and active.text().isdigit() and active.parent:
            number = int(active.text()) + 1
            next_link = next((n for n in active.parent.walk('a') if n.text() == str(number)), None)
    if next_link is None or not next_link.attrs.get('href'):
        return False
    target = _page_url(next_link.attrs['href'], page_url)
    parts = parse.urlsplit(target)
    if list_mode == 'Following' and parts.path.rstrip('/') != '/user/following':
        return False
    number = parse.parse_qs(parts.query).get('page', [''])[0]
    if list_mode == 'UserFeed':
        if parts.path.rstrip('/') != '/user/feed':
            return False
        if number:
            target = _feed_url(page_url, _feed_type(page_url), page=number)
    search_sort = _search_sort(page_url)
    if search_sort:
        if parts.path.rstrip('/') != '/search':
            return False
        if number:
            target = _search_results_url(page_url, search_sort, page=number)
    params = {'url': target, 'np': number or '2'}
    if list_mode != 'List':
        params['list_mode'] = list_mode
    context = [('Go to Page', 'RunPlugin({0})'.format(_action_url('GotoPage', **params)))]
    (add_dir or site.add_dir)('Next Page' + (' ({0})'.format(number) if number else ''), target, list_mode, site.img_next, contextm=context)
    return True


@site.register()
def Following(url=FOLLOWING_URL):
    _clear_profile_view()
    _clear_profile_view(FEED_VIEW_PROPERTY)
    try:
        url = _page_url(url)
        if parse.urlsplit(url).path.rstrip('/') != '/user/following':
            raise EromeError('Unknown Erome Following page address.')
        session = EromeSession()
        if not session.cookies or not _saved_account():
            raise EromeError('Following requires a valid Erome login. Open Browser Access / Login first.')
        if _restore_profile_view(url, session, FOLLOWING_VIEW_PROPERTY):
            utils.eod(cache=False)
            return
        _clear_profile_view(FOLLOWING_VIEW_PROPERTY)
        source, page_url, session = _get_page(url, session=session, account_path='/user/following')
        if _has_login_form(source):
            raise EromeError('Your Erome login expired. Sign in in your browser and import your session again.')
        if _challenge_page(source) or session.last_response.get('challenge_header'):
            raise EromeError('Erome is requesting a browser security check. Try again later.')
        page = Page(source)
        users = _following_users(page, page_url)
        rows = []

        def add_dir(*args, **kwargs):
            site.add_dir(*args, **kwargs)
            rows.append((args, kwargs))

        context = [('Refresh Following', 'RunPlugin({0})'.format(_action_url('RefreshFollowing')))]
        for user in users:
            image = session.media(user['image'], page_url, include_cookies=False) or site.img_models
            add_dir(user['label'], user['url'], 'List', image, desc=user['label'], contextm=list(context))
        has_next = _next_page(page, page_url, 'Following', add_dir=add_dir)
        _remember_following(url, rows, session)
        if not users and not has_next:
            utils.notify('Erome', 'No followed users found on this page.')
    except EromeError as exc:
        _clear_navigation_views()
        _report(exc)
    utils.eod(cache=False)


def _list(url, session=None):
    try:
        url = _page_url(url)
        session = session or EromeSession()
        is_profile = _page_kind(url) == 'profile'
        is_feed = parse.urlsplit(url).path.rstrip('/') == '/user/feed'
        if not is_feed:
            _clear_profile_view(FEED_VIEW_PROPERTY)
        if is_profile and _restore_profile_view(url, session):
            return
        _clear_profile_view()
        if not is_profile:
            _clear_profile_view(FOLLOWING_VIEW_PROPERTY)
        if is_feed:
            if not any(not c.is_expired() for c in session.cookies) or not _saved_account():
                raise EromeError('User Feed requires a valid Erome login. Open Browser Access / Login first.')
            if _restore_profile_view(url, session, FEED_VIEW_PROPERTY):
                return
            _clear_profile_view(FEED_VIEW_PROPERTY)
        rows = []

        def add_dir(*args, **kwargs):
            site.add_dir(*args, **kwargs)
            if is_profile or is_feed:
                rows.append((args, kwargs))

        source, page_url, session = _get_page(url, session=session,
                                              account_path='/user/feed' if is_feed else None)
        sort = _search_sort(page_url)
        if sort:
            site.add_dir('[COLOR hotpink]Filter:[/COLOR] [COLOR white]{0}[/COLOR]'.format(sort.title()),
                         page_url, 'ToggleSearchSort', site.img_filters, Folder=False)
        if is_feed:
            feed_context = [('Refresh User Feed', 'RunPlugin({0})'.format(_action_url('RefreshUserFeed')))]
            add_dir('[COLOR hotpink]Filter:[/COLOR] [COLOR white]{0}[/COLOR]'.format(_feed_type(page_url).title()),
                    page_url, 'ToggleFeedType', site.img_filters, Folder=False, contextm=list(feed_context))
        page = Page(source)
        album_count = 0
        photo_only_count = 0
        for card in page.root.walk():
            if not card.attrs.get('id', '').startswith('album-'):
                continue
            links = list(card.walk('a'))
            link = next((n for n in links if n.has_class('album-title')), None)
            if link is None:
                link = next((n for n in links if '/a/' in n.attrs.get('href', '')), None)
            if link is None:
                continue
            try:
                album_url = _page_url(link.attrs.get('href', ''), page_url)
            except EromeError:
                continue
            counts = {}
            for node in card.walk():
                for media, class_name in (('vids', 'album-videos'), ('pics', 'album-images')):
                    if node.has_class(class_name):
                        found = re.search(r'\d+', node.text())
                        counts[media] = int(found.group()) if found else 1
            # A photo count without a positive video count identifies a
            # photo-only album. Leave albums with no counts available for
            # inspection without making extra requests from the listing.
            if counts.get('pics') and not counts.get('vids'):
                photo_only_count += 1
                continue
            title = link.text() or link.attrs.get('title') or 'Album'
            image_node = next(card.walk('img'), None)
            image_url = ''
            if image_node:
                image_url = session.media(image_node.attrs.get('data-src') or image_node.attrs.get('src', ''), page_url, include_cookies=False)
            # Prefer actual video content when opening the album, even if the
            # counts in a listing are missing or out of date.
            section = 'vids' if counts.get('vids') else None
            summary = ''
            if counts.get('vids'):
                summary += '[COLOR hotpink][I] {0} vids[/I][/COLOR]'.format(counts['vids'])
            if counts.get('pics'):
                summary += '[COLOR orange][I] {0} pics[/I][/COLOR]'.format(counts['pics'])
            author_nodes = [n for n in card.walk() if n.has_class('album-user')]
            # Reposts have a separate div for the reposter before the original author span.
            author_node = next((n for n in author_nodes if n.tag == 'span'),
                               author_nodes[0] if author_nodes else None)
            author_name = author_node.text() if author_node else ''
            context = []
            if author_name:
                author_link = next(author_node.walk('a'), None)
                target = author_link.attrs.get('href') if author_link else BASE + parse.quote(author_name, safe='') + '?t=posts'
                try:
                    target = _page_url(target, page_url)
                    context = [('[COLOR deeppink]Author page [{0}][/COLOR]'.format(author_name),
                                'RunPlugin({0})'.format(_action_url('Related', url=target)))]
                except EromeError:
                    pass
            label = title + (' [by ' + author_name + (' - ' if summary else '') + summary + ' ]'
                             if author_name else summary)
            if is_profile:
                context.append(('Refresh author list', 'RunPlugin({0})'.format(_action_url('RefreshProfile'))))
            if is_feed:
                context.extend(feed_context)
            add_dir(label, album_url, 'List2', image_url, desc=label, section=section, contextm=context)
            album_count += 1
        has_next = _next_page(page, page_url, 'UserFeed' if is_feed else 'List', add_dir=add_dir)
        if is_profile and _page_kind(page_url) == 'profile' and _page_features(source)['profile']:
            _remember_profile(url, rows, session)
            _mark_following_profile_opened(url, session)
        elif is_profile:
            _clear_profile_view(FOLLOWING_VIEW_PROPERTY)
        if is_feed:
            _remember_profile(url, rows, session, FEED_VIEW_PROPERTY)
        if not album_count and not has_next:
            if photo_only_count:
                utils.notify('Erome', 'No video albums found on this page.')
            elif is_feed:
                utils.notify('Erome', 'No albums found in this feed.')
    except EromeError as exc:
        _clear_navigation_views()
        _report(exc)


@site.register()
def List(url):
    _list(url)
    utils.eod(cache=False)


@site.register()
def RefreshProfile():
    _clear_navigation_views()
    _refresh()


@site.register()
def RefreshFollowing():
    _clear_navigation_views()
    _refresh()


@site.register()
def RefreshUserFeed():
    _clear_navigation_views()
    _refresh()


@site.register()
def UserFeed(url=FEED_URL):
    try:
        url = _page_url(url)
        if parse.urlsplit(url).path.rstrip('/') != '/user/feed':
            raise EromeError('Unknown Erome user feed address.')
        _list(url)
    except EromeError as exc:
        _clear_navigation_views()
        _report(exc)
    utils.eod(cache=False)


@site.register()
def ToggleFeedType(url):
    try:
        url = _page_url(url)
        if parse.urlsplit(url).path.rstrip('/') != '/user/feed':
            raise EromeError('Open the Erome User Feed to change the filter.')
        types = ('all', 'posts', 'reposts')
        feed_type = types[(types.index(_feed_type(url)) + 1) % len(types)]
        target = _feed_url(url, feed_type)
        _clear_navigation_views()
        xbmc.executebuiltin('Container.Update({0})'.format(_action_url('UserFeed', url=target)))
    except EromeError as exc:
        _report(exc)


@site.register()
def ToggleSearchSort(url):
    try:
        url = _page_url(url)
        sort = _search_sort(url)
        if not sort:
            raise EromeError('Open Erome search results to change the sort.')
        target = _search_results_url(url, 'hot' if sort == 'new' else 'new')
        xbmc.executebuiltin('Container.Update({0})'.format(_action_url('List', url=target)))
    except EromeError as exc:
        _report(exc)


@site.register()
def GotoPage(url, np=None, lp=None, list_mode='List'):
    number = xbmcgui.Dialog().numeric(0, 'Enter page number')
    if not number or not number.isdigit() or int(number) < 1:
        return
    if lp and str(lp).isdigit() and int(lp) > 0 and int(number) > int(lp):
        _report('Page number is out of range.')
        return
    try:
        if list_mode not in ('List', 'Following', 'UserFeed'):
            raise EromeError('Unknown Erome page list.')
        parts = parse.urlsplit(_page_url(url))
        query = parse.parse_qsl(parts.query, keep_blank_values=True)
        query = [(key, value) for key, value in query if key != 'page'] + [('page', number)]
        target = parse.urlunsplit((parts.scheme, parts.netloc, parts.path, parse.urlencode(query), ''))
        if list_mode == 'UserFeed':
            _clear_navigation_views()
        xbmc.executebuiltin('Container.Update({0})'.format(_action_url(list_mode, url=target)))
    except EromeError as exc:
        _report(exc)


def _album_media(source, page_url):
    videos, photos = [], []
    for group in Page(source).root.walk():
        if not group.has_class('media-group'):
            continue
        video_node = next(group.walk('video'), None)
        if video_node:
            sources = {}
            for node in video_node.walk('source'):
                target = _media_url(node.attrs.get('src', ''), page_url)
                if target:
                    sources[node.attrs.get('label') or node.attrs.get('res') or 'Original'] = target
            if not sources and video_node.attrs.get('src'):
                target = _media_url(video_node.attrs['src'], page_url)
                if target:
                    sources['Original'] = target
            if sources:
                duration = next((n.text() for n in group.walk() if n.has_class('duration')), '')
                videos.append({'sources': sources, 'image': video_node.attrs.get('poster', ''), 'duration': duration})
        else:
            node = next((n for n in group.walk('img') if n.has_class('img-front')), None)
            if node:
                target = _media_url(node.attrs.get('data-src') or node.attrs.get('src', ''), page_url)
                if target:
                    photos.append(target)
    return videos, photos


@site.register()
def List2(url, section=None):
    try:
        source, page_url, session = _get_page(url)
        videos, photos = _album_media(source, page_url)
        # Existing explicit photo favorites still work. Normal album entries,
        # including older "both" favorites, go straight to videos if present.
        show_videos = section != 'pics' and bool(videos)
        if show_videos:
            for index, video in enumerate(videos):
                # Favorites store the album and video index, never a login cookie.
                target = page_url + '#erome-video-{0}'.format(index)
                quality = max(video['sources'], key=lambda x: int(re.sub(r'\D', '', x) or '0'))
                site.add_download_link('Video {0}'.format(index + 1), target, 'Playvid',
                                       session.media(video['image'], page_url, include_cookies=False) if video['image'] else '',
                                       duration=video['duration'], quality=quality)
        elif section == 'pics':
            for index, image_url in enumerate(photos):
                site.add_img_link('Photo {0}'.format(index + 1), page_url + '#erome-photo-{0}'.format(index), 'Showpic')
        if not show_videos and section != 'pics' and photos:
            utils.notify('Erome', 'This album contains photos only.')
        if not videos and not photos:
            utils.notify('Erome', 'No media found. The album may be unavailable to this account.')
            _clear_navigation_views()
        else:
            _mark_album_opened(_page_url(url), session)
    except EromeError as exc:
        _clear_navigation_views()
        _report(exc)
    utils.eod(cache=False)


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(url, 'Search')
    else:
        List(url + parse.quote_plus(keyword))


@site.register()
def Search_user(url, keyword=None):
    _clear_navigation_views()
    if not keyword:
        site.search_dir(url, 'Search_user')
    else:
        List(BASE + parse.quote(keyword.strip(), safe='') + '?t=posts')


def _profile_name(url):
    name = parse.unquote(parse.urlsplit(_page_url(url)).path).strip('/')
    reserved = {'a', 'explore', 'user', 'search', 's', 'upload', 'login', 'logout',
                'register', 'settings', 'account', 'following', 'followers',
                'notifications', 'messages', 'chat', 'api', 'img', 'css', 'js'}
    if not name or '/' in name or name.casefold() in reserved:
        raise EromeError('Please open a valid Erome author profile.')
    return name


def _profile_follow_info(source, url):
    name = _profile_name(url)
    page = Page(source)
    profile = next((node for node in page.root.walk() if node.attrs.get('id') == 'user'), None)
    heading = next((node for node in profile.walk('h1') if node.has_class('username')), None) if profile else None
    if heading is None or heading.text().casefold() != name.casefold():
        raise EromeError('The Erome author profile could not be confirmed. Open the profile again.')
    controls = set()
    for node in profile.walk('button'):
        follow, following = node.has_class('user-follow'), node.has_class('user-unfollow')
        if not follow and not following:
            continue
        user_id = node.attrs.get('data-id', '')
        if follow == following or not re.fullmatch(r'[1-9][0-9]*', user_id):
            raise EromeError('Erome changed its follow control. Please report this to EvelK.')
        controls.add((user_id, following))
    if len(controls) != 1:
        raise EromeError('The Erome follow control is missing or ambiguous. Open the profile again.')
    user_id, following = controls.pop()
    token = next((node.attrs.get('content', '') for node in page.root.walk('meta')
                  if node.attrs.get('name') == 'csrf-token'), '')
    return {'id': user_id, 'following': following, 'name': heading.text(), 'csrf_token': token}


@site.register()
def FollowAuthor(url):
    _clear_navigation_views()
    confirmed_follow = False
    try:
        url = _page_url(url)
        name = _profile_name(url)
        session = EromeSession()
        if not session.cookies or not _saved_account():
            raise EromeError('Following an author requires an Erome login. Open Browser Access / Login first.')
        source, profile_url, status = session.fetch(url)
        if status >= 400:
            raise EromeError('Erome returned HTTP {0}. The author profile could not be loaded.'.format(status))
        if _challenge_page(source) or session.last_response.get('challenge_header'):
            raise EromeError('Erome is requesting a browser security check. Try again later.')
        if parse.urlsplit(profile_url).path.rstrip('/') == '/user/login' or _has_login_form(source):
            raise EromeError('Your Erome login expired. Sign in in your browser and import your session again.')
        if _profile_name(profile_url).casefold() != name.casefold():
            raise EromeError('Erome redirected to another profile. Open the author profile again.')
        confirmed, _, _ = _confirm_session(session, source, status)
        if not confirmed:
            raise EromeError('Your Erome login could not be confirmed. Open Browser Access / Login first.')
        # Keep the original profile: login verification can return the home page.
        info = _profile_follow_info(source, url)
        if info['following']:
            utils.notify('Erome', 'You already follow {0}.'.format(info['name']))
            return
        if not info['csrf_token']:
            raise EromeError('The Erome follow token is missing. Open the profile again.')
        parts = parse.urlsplit(profile_url)
        endpoint = parse.urlunsplit((parts.scheme, parts.netloc, '/user/follow/' + info['id'], '', ''))
        uncertain = 'The follow result could not be confirmed. Open the profile to check your follow status.'
        try:
            result, result_url, status = session.fetch(endpoint, data={}, referer=profile_url,
                                                      ajax=True, csrf_token=info['csrf_token'])
        except EromeError:
            # A connection failure can happen after the server receives the POST.
            raise EromeError(uncertain)
        if status == 419:
            raise EromeError('The Erome follow token expired. Choose Follow author again for a fresh token.')
        if status == 401 or parse.urlsplit(result_url).path.rstrip('/') == '/user/login' or _has_login_form(result):
            raise EromeError('Your Erome login expired. Sign in in your browser and import your session again.')
        if status == 429:
            raise EromeError('Erome is limiting requests. Try following the author later.')
        if status == 403 or _challenge_page(result) or session.last_response.get('challenge_header'):
            raise EromeError('Erome is requesting a browser security check. The follow could not be confirmed.')
        if status >= 400:
            raise EromeError('Erome returned HTTP {0}. Open the profile to check your follow status.'.format(status))
        try:
            verification, verified_url, verify_status = session.fetch(profile_url)
            if (verify_status >= 400 or _challenge_page(verification)
                    or session.last_response.get('challenge_header')
                    or _profile_name(verified_url).casefold() != name.casefold()):
                raise EromeError(uncertain)
            verified = _profile_follow_info(verification, url)
            if verified['id'] != info['id'] or not verified['following']:
                raise EromeError(uncertain)
        except EromeError:
            raise EromeError(uncertain)
        confirmed_follow = True
        session.save()
        utils.notify('Erome', 'You are now following {0}.'.format(info['name']))
        _refresh()
    except EromeError as exc:
        _report(exc)
    except OSError:
        _report('Author followed, but the Erome session could not be saved.' if confirmed_follow
                else 'The Erome session could not be read. Check Kodi profile storage.')


@site.register()
def Related(url):
    _clear_navigation_views()
    try:
        url = _page_url(url)
        author = _profile_name(url)
        choice = xbmcgui.Dialog().select('Author: ' + author, ['Open profile', 'Follow author'])
        if choice == 0:
            xbmc.executebuiltin('Container.Update({0})'.format(_action_url('List', url=url)))
        elif choice == 1:
            FollowAuthor(url)
    except EromeError as exc:
        _report(exc)


@site.register()
def Playvid(url, name, download=None):
    try:
        parts = parse.urlsplit(url)
        selected = re.fullmatch(r'erome-video-(\d+)', parts.fragment)
        if selected:
            source, page_url, session = _get_page(url)
            videos, _ = _album_media(source, page_url)
            index = int(selected.group(1))
            if index >= len(videos):
                raise EromeError('This video is no longer available in the album.')
            choices = videos[index]['sources']
            numbered = {label: target for label, target in choices.items() if re.search(r'\d', label)}
            target = (utils.prefquality(numbered, sort_by=lambda x: int(re.sub(r'\D', '', x) or '0'), reverse=True)
                      if numbered else next(iter(choices.values()), ''))
            target = session.media(target, page_url) if target else ''
        else:
            # Accept direct links saved from an earlier Erome implementation too.
            session = EromeSession()
            target = session.media(url.split('|')[0], BASE)
        if target:
            utils.VideoPlayer(name, download).play_from_direct_link(target)
    except EromeError as exc:
        _report(exc)


@site.register()
def Showpic(url, name=None):
    try:
        selected = re.fullmatch(r'erome-photo-(\d+)', parse.urlsplit(url).fragment)
        if selected:
            source, page_url, session = _get_page(url)
            _, photos = _album_media(source, page_url)
            index = int(selected.group(1))
            if index >= len(photos):
                raise EromeError('This photo is no longer available in the album.')
            target = session.media(photos[index], page_url)
        else:
            target = EromeSession().media(url.split('|')[0], BASE)
        if target:
            utils.showimage(target)
    except EromeError as exc:
        _report(exc)
