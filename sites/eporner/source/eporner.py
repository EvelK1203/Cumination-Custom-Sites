# -*- coding: utf-8 -*-
"""Eporner custom site for CuMination, by EvelK.

Playback/hash handling derived from CuMination's GPL-3.0-or-later Eporner
module (Ultimate Whitecream, Copyright 2016 Whitecream).
Reworked browsing, parsers and menus: EvelK, 2026.
Distributed under the GNU General Public License, version 3 or later.
"""

import hashlib
import gzip
from http.cookiejar import Cookie, CookieJar, DefaultCookiePolicy
import json
import os
import re
import sys
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import (Request, urlopen, build_opener, HTTPCookieProcessor,
                            HTTPRedirectHandler, HTTPSHandler)
from urllib.error import HTTPError, URLError

import xbmc
import xbmcgui
import xbmcplugin
import xbmcvfs
from resources.lib import utils
from resources.lib.customsite import CustomSite


site = CustomSite('EvelK', 'eporner')
BASE = 'https://www.eporner.com/'
VERSION = '1.1.9'
VIDEO_KINDS = {'videos', 'playlist', 'channel-videos', 'pornstar-videos',
               'profile-videos', 'profile-activity'}
PRODUCTIONS = [('All', ''), ('Professional', 'pro'), ('Homemade', 'home')]
FRONT_SORTS = [('Newest', ''), ('Best', 'best-videos/'),
               ('Top Rated', 'top-rated/'), ('Most Viewed', 'most-viewed/')]
VIDEO_SORTS = [('Most Recent', 'recent'), ('Weekly Top', 'top-weekly'),
               ('Monthly Top', 'top-monthly'), ('Most Viewed', 'most-viewed'),
               ('Top Rated', 'top-rated'), ('Longest', 'longest'), ('Shortest', 'shortest')]
PLAYLIST_SORTS = [('Top Rated', 'best-playlists/'),
                  ('Most Recent', 'best-playlists/recent/'),
                  ('Most Viewed', 'best-playlists/most-viewed/')]
SORT_CODES = {code for _, code in VIDEO_SORTS} | {'newest', 'top-rated', 'most-viewed'}
VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
        'link', 'meta', 'param', 'source', 'track', 'wbr'}
_MEMORY = {}
_AUTH = None
_AUTH_LOADED = False
ACCOUNT_SECTIONS = [('Liked', 'liked'), ('Playlist Subs', 'playlists'),
                    ('User Subs', 'users'), ('Favourites', 'favourites')]
SUBSCRIPTION_SECTIONS = ('users', 'playlists')


class SessionExpired(ValueError):
    pass


class UnavailableVideo(ValueError):
    pass


class EpornerCookiePolicy(DefaultCookiePolicy):
    def set_ok(self, cookie, request):
        return (urlsplit(request.full_url).scheme == 'https'
                and cookie.domain.lstrip('.').lower() in ('eporner.com', 'www.eporner.com')
                and super().set_ok(cookie, request))

    def return_ok(self, cookie, request):
        return urlsplit(request.full_url).scheme == 'https' and super().return_ok(cookie, request)


class EpornerRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not onsite(newurl):
            raise ValueError('Eporner redirected outside its secure account site. Please sign in again.')
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None:
            # The cookie processor recalculates cookies for the new path/domain.
            for name in list(redirected.headers) + list(redirected.unredirected_hdrs):
                if name.lower() in ('cookie', 'x-csrf-token', 'authorization'):
                    redirected.remove_header(name)
        return redirected


class AccountSession:
    def __init__(self, user_agent, cookies=(), account=None):
        if not isinstance(user_agent, str):
            raise ValueError('A complete browser session needs both Cookie and User-Agent.')
        self.user_agent = clean(user_agent)
        if not self.user_agent or '\r' in user_agent or '\n' in user_agent:
            raise ValueError('A complete browser session needs both Cookie and User-Agent.')
        self.jar = CookieJar(policy=EpornerCookiePolicy())
        for record in cookies:
            self.jar.set_cookie(cookie_from_record(record))
        self.account = dict(account or {})
        self.valid = bool(self.account.get('login'))
        self.csrf = ''
        self.checked_at = 0
        self.persist = False
        context = ssl.create_default_context()
        try:
            import certifi
            context.load_verify_locations(certifi.where())
        except (ImportError, OSError):
            pass
        self.opener = build_opener(HTTPSHandler(context=context),
                                   EpornerRedirects(), HTTPCookieProcessor(self.jar))

    def fetch(self, url, data=None, referer=BASE, accept='text/html,application/json'):
        if not onsite(url):
            raise ValueError('Invalid Eporner account address')
        headers = {'User-Agent': self.user_agent, 'Accept': accept,
                   'Accept-Encoding': 'gzip'}
        if referer:
            headers['Referer'] = referer
        body = None
        if data is not None:
            body = (data if isinstance(data, str) else urlencode(data)).encode('utf-8')
            headers.update({'Content-Type': 'application/x-www-form-urlencoded',
                            'Origin': BASE.rstrip('/'), 'X-Requested-With': 'XMLHttpRequest'})
            if self.csrf:
                headers['X-CSRF-TOKEN'] = self.csrf
        try:
            response = self.opener.open(Request(url, body, headers), timeout=25)
        except HTTPError as error:
            response = error
        except (URLError, TimeoutError) as error:
            raise ValueError('Could not reach Eporner. Your saved session has been preserved.') from None
        try:
            status = response.getcode()
            raw = response.read(8 * 1024 * 1024 + 1)
            if len(raw) > 8 * 1024 * 1024:
                raise ValueError('The Eporner response was too large.')
            if response.headers.get('Content-Encoding', '').lower() == 'gzip':
                raw = gzip.decompress(raw)
            text = raw.decode('utf-8', 'replace')
        finally:
            response.close()
        token = csrf_token(text)
        if token:
            self.csrf = token
        identity = account_identity(text)
        if identity:
            self.account, self.valid = identity, True
        elif re.search(r'EP\.user\.logged\s*=\s*(?:false|0)\s*;', text):
            self.valid = False
        if status in (401, 419):
            self.valid = False
            raise SessionExpired('Your Eporner session has expired. Please log in again.')
        if self.persist:
            save_account_session(self)
        return text, status


def cookie_from_record(record):
    domain = str(record.get('domain') or 'www.eporner.com').lower()
    if domain.lstrip('.') not in ('eporner.com', 'www.eporner.com'):
        raise ValueError('The imported session contains cookies for another website.')
    name, value = str(record.get('name') or ''), str(record.get('value') or '')
    if not name or any(c in name + value for c in '\r\n'):
        raise ValueError('Invalid browser cookie.')
    expires = record.get('expires', record.get('expirationDate'))
    if expires in (None, '', -1, '-1', 0, '0'):
        expires = None
    else:
        expires = int(float(expires))
        if expires > 100000000000:
            expires //= 1000
    host_only = record.get('hostOnly', not domain.startswith('.'))
    path = str(record.get('path') or '/')
    return Cookie(0, name, value, None, False, domain, not host_only, domain.startswith('.'),
                  path if path.startswith('/') else '/', True, bool(record.get('secure', True)),
                  expires, expires is None, None, None, record.get('rest') or {}, False)


def cookie_records(jar):
    return [{'name': c.name, 'value': c.value, 'domain': c.domain, 'path': c.path,
             'secure': c.secure, 'expires': c.expires, 'hostOnly': not c.domain_specified,
             'rest': c._rest} for c in jar if not c.is_expired()]


def csrf_token(source):
    match = re.search(r'EP\.user\.csrfToken\s*=\s*[\'\"]([^\'\"]+)[\'\"]', source)
    if match:
        return match.group(1)
    root = Document(source).root
    return next((i.get('value') for i in root.all('input') if i.get('name') == 'csrf_token'), '')


def account_identity(source):
    if not re.search(r'EP\.user\.logged\s*=\s*(?:true|1)\s*;', source):
        return None
    login = re.search(r'EP\.user\.login\s*=\s*[\'\"]([A-Za-z0-9_.-]+)[\'\"]', source)
    user_id = re.search(r'EP\.user\.id\s*=\s*[\'\"]?(\d+)', source)
    if not login:
        return None
    return {'login': login.group(1), 'id': user_id.group(1) if user_id else ''}


def account_session():
    global _AUTH, _AUTH_LOADED
    if not _AUTH_LOADED:
        _AUTH_LOADED = True
        try:
            with open(os.path.join(data_dir(), 'session.json'), encoding='utf-8') as f:
                data = json.load(f)
            if not data.get('cookies') or not data.get('user_agent'):
                return None
            _AUTH = AccountSession(data['user_agent'], data['cookies'], data.get('account'))
            _AUTH.persist = True
        except (OSError, ValueError, TypeError):
            _AUTH = None
    return _AUTH


def save_account_session(session):
    path = os.path.join(data_dir(), 'session.json')
    data = {'user_agent': session.user_agent, 'cookies': cookie_records(session.jar),
            'account': session.account if session.valid else {}}
    temp = path + '.tmp'
    with open(temp, 'w', encoding='utf-8') as f:
        json.dump(data, f)
    try:
        os.chmod(temp, 0o600)
    except OSError:
        pass
    os.replace(temp, path)


def commit_session(candidate):
    global _AUTH, _AUTH_LOADED
    if not candidate.valid or not candidate.account.get('login') or not cookie_records(candidate.jar):
        raise ValueError('Login could not be verified. The previous session has been preserved.')
    save_account_session(candidate)
    candidate.persist = True
    _AUTH, _AUTH_LOADED = candidate, True
    _MEMORY.clear()


def validate_session(force=False, session=None):
    session = session or account_session()
    if session is None:
        return None
    if not force and session.valid and time.time() - session.checked_at < 60:
        return session
    text, status = session.fetch(BASE + 'my/')
    identity = account_identity(text)
    session.checked_at = time.time()
    session.valid = bool(identity and status == 200)
    if identity:
        session.account = identity
    if session.persist:
        save_account_session(session)
    return session if session.valid else None


def require_session():
    session = validate_session(force=True)
    if session is None:
        raise SessionExpired('Please log in to Eporner using Browser Access / Login.')
    return session


def signed_in():
    session = account_session()
    return bool(session and session.valid)


def current_user_agent():
    session = account_session()
    return session.user_agent if session else utils.USER_AGENT


def json_response(source):
    try:
        payload = json.loads(source)
    except (ValueError, TypeError):
        raise ValueError('Eporner did not return a valid account response. Sign in again or import a browser session.') from None
    if not isinstance(payload, dict):
        raise ValueError('Unexpected Eporner account response.')
    return payload


def account_message(payload, default):
    text = payload.get('message') or payload.get('msg_body') or payload.get('error') or default
    if not isinstance(text, str):
        text = default
    return clean(re.sub(r'<[^>]+>', ' ', text))[:350]


def login_with_password(username, password):
    candidate = AccountSession(utils.USER_AGENT)
    candidate.fetch(BASE + 'login/')
    text, status = candidate.fetch(BASE + 'xhr/login/', {
        'xhr': '1', 'act': 'login', 'login': username, 'pass': password,
        'googleToken': '', 'ref': '/my/'}, referer=BASE + 'login/')
    result = json_response(text)
    if status != 200 or str(result.get('status')) != '1':
        raise ValueError(account_message(result, 'Login failed. Please check your details or import a browser session.'))
    if not validate_session(force=True, session=candidate):
        raise ValueError('Login could not be verified. The previous session has been preserved.')
    commit_session(candidate)
    return candidate


def browser_session(source, user_agent=''):
    """Accept Netscape/JSON exports or a pasted Cookie header plus exact UA."""
    source = source.lstrip('\ufeff').strip()
    if not source:
        raise ValueError('The browser session file is empty.')
    records = []
    if source.startswith(('[', '{')):
        data = json.loads(source)
        if isinstance(data, dict):
            user_agent = data.get('user_agent') or data.get('userAgent') or data.get('User-Agent') or user_agent
            data = data.get('cookies', data.get('Cookie', data.get('cookie', [])))
        if isinstance(data, list):
            records = [c for c in data if isinstance(c, dict)
                       and str(c.get('domain') or 'www.eporner.com').lstrip('.') in ('eporner.com', 'www.eporner.com')]
        elif isinstance(data, str):
            source = data
    if not records:
        for line in source.splitlines():
            match = re.match(r'#?\s*(?:User-Agent|UA)\s*:\s*(.+)', line, re.I)
            if match:
                user_agent = match.group(1).strip()
                continue
            http_only = line.startswith('#HttpOnly_')
            if http_only:
                line = line[len('#HttpOnly_'):]
            elif line.startswith('#'):
                continue
            fields = line.split('\t')
            if len(fields) >= 7:
                domain, subdomains, path, secure, expires, name, value = fields[:7]
                if domain.lstrip('.') in ('eporner.com', 'www.eporner.com'):
                    records.append({'domain': domain, 'hostOnly': subdomains.upper() != 'TRUE',
                                    'path': path, 'secure': secure.upper() == 'TRUE',
                                    'expires': expires, 'name': name, 'value': value,
                                    'rest': {'HttpOnly': None} if http_only else {}})
        if not records and not source.startswith(('[', '{')):
            header = re.sub(r'^Cookie\s*:\s*', '', source.splitlines()[0], flags=re.I)
            for field in header.split(';'):
                name, sep, value = field.strip().partition('=')
                if sep and name:
                    records.append({'name': name, 'value': value, 'domain': 'www.eporner.com',
                                    'path': '/', 'secure': True, 'hostOnly': True})
    if not records or not user_agent:
        raise ValueError('Import both the Eporner Cookie and the exact browser User-Agent together.')
    return AccountSession(user_agent, records)


def account_url(session, section='users', current=''):
    prefix = BASE + 'profile/' + quote(session.account['login'], safe='') + '/'
    suffix = {'liked': 'liked-videos/', 'playlists': 'my/subscriptions/',
              'users': 'my/subscriptions/', 'favourites': 'favourite-videos/'}[section]
    if section not in SUBSCRIPTION_SECTIONS:
        return with_page(prefix + suffix, page_number(current))
    query = dict(parse_qsl(urlsplit(current).query))
    params = {}
    for key in (section, section + '_rows'):
        value = query.get(key, '')
        if value.isascii() and value.isdigit():
            params[key] = value
    if section not in params and page_number(current) > 1:
        params[section] = page_number(current)
    return set_query(prefix + suffix, **params)


def account_state(session, section):
    kind = 'account-users' if section == 'users' else 'account-playlists' if section == 'playlists' else 'account-videos'
    return {'k': kind, 'u': account_url(session, section), 'account_section': section}


@site.register()
def AccessMenu(url=''):
    try:
        session = validate_session(force=True)
        if session:
            site.add_dir('Signed in as ' + session.account['login'], BASE + 'my/', 'SessionStatus',
                         site.img_login, Folder=False)
        site.add_dir('Log in with Username / Password', BASE + 'login/', 'Login', site.img_login, Folder=False)
        site.add_dir('Import Browser Session File (TXT / JSON)', BASE + 'login/', 'ImportBrowserSession',
                     site.img_login, Folder=False)
        site.add_dir('Paste Browser Cookie + User-Agent', BASE + 'login/', 'PasteBrowserSession',
                     site.img_login, Folder=False)
        site.add_dir('Validate Session', BASE + 'my/', 'SessionStatus', site.img_refresh, Folder=False)
        if account_session():
            site.add_dir('Logout', BASE + 'login/', 'Logout', site.img_logout, Folder=False)
    except (OSError, ValueError) as error:
        show_error(error)
        site.add_dir('Log in with Username / Password', BASE + 'login/', 'Login', site.img_login, Folder=False)
        site.add_dir('Import Browser Session File (TXT / JSON)', BASE + 'login/', 'ImportBrowserSession',
                     site.img_login, Folder=False)
        if account_session():
            site.add_dir('Logout', BASE + 'login/', 'Logout', site.img_logout, Folder=False)
    finally:
        utils.eod(cache=False)


@site.register()
def Login(url=''):
    session = account_session()
    username = utils._get_keyboard(default=session.account.get('login', '') if session else '',
                                    heading='Eporner username')
    if not username:
        return
    password = utils._get_keyboard(heading='Eporner password', hidden=True)
    if not password:
        return
    try:
        session = login_with_password(username, password)
        utils.notify('Eporner', 'Signed in as ' + session.account['login'])
        xbmc.executebuiltin('Container.Refresh')
    except (OSError, ValueError) as error:
        show_error(error)
    finally:
        password = ''


def finish_browser_import(source):
    try:
        candidate = browser_session(source)
    except ValueError as error:
        if 'Import both' not in str(error):
            raise
        user_agent = utils._get_keyboard(heading='Exact User-Agent from the same browser')
        if not user_agent:
            return False
        candidate = browser_session(source, user_agent)
    if not validate_session(force=True, session=candidate):
        raise ValueError('The browser session did not verify. Your previous session has been preserved.')
    commit_session(candidate)
    utils.notify('Eporner', 'Signed in as ' + candidate.account['login'])
    xbmc.executebuiltin('Container.Refresh')
    return True


@site.register()
def ImportBrowserSession(url=''):
    path = xbmcgui.Dialog().browseSingle(1, 'Eporner browser session (TXT / JSON)', 'files', '.txt|.json')
    if not path:
        return
    try:
        f = xbmcvfs.File(path)
        try:
            source = f.read()
        finally:
            f.close()
        if len(source) > 1024 * 1024:
            raise ValueError('The browser session file is too large.')
        finish_browser_import(source)
    except (OSError, ValueError) as error:
        show_error(error)


@site.register()
def PasteBrowserSession(url=''):
    source = utils._get_keyboard(heading='Paste Eporner Cookie header or cookie JSON', hidden=True)
    if not source:
        return
    try:
        finish_browser_import(source)
    except (OSError, ValueError) as error:
        show_error(error)


@site.register()
def SessionStatus(url=''):
    try:
        session = validate_session(force=True)
        xbmcgui.Dialog().ok('Eporner - Session', 'Signed in as ' + session.account['login'] if session
                            else 'No valid Eporner session. Please log in or import Cookie + User-Agent.')
        xbmc.executebuiltin('Container.Refresh')
    except (OSError, ValueError) as error:
        show_error(error)


@site.register()
def Logout(url=''):
    global _AUTH, _AUTH_LOADED
    path = os.path.join(data_dir(), 'session.json')
    try:
        if os.path.isfile(path):
            os.remove(path)
    except OSError:
        show_error('Could not remove the saved Eporner session.')
        return
    _AUTH, _AUTH_LOADED = None, True
    _MEMORY.clear()
    utils.notify('Eporner', 'Logged out of this custom site.')
    xbmc.executebuiltin('Container.Refresh')


@site.register()
def Profile(url=''):
    try:
        session = require_session()
        for label, section in ACCOUNT_SECTIONS:
            site.add_dir(label, pack(account_state(session, section)), 'Browse', site.img_favorites)
    except (OSError, ValueError) as error:
        show_error(error)
    finally:
        utils.eod(cache=False)


def video_id(root):
    menu = root.first(id='uvpmenu')
    value = menu.get('data-video-id') if menu else ''
    if not value.isdigit():
        raise ValueError('The numeric Eporner video ID was not found.')
    return value


def subscription_target(root, scope):
    if scope == 'uploader':
        containers = [root.first(id='video-info-tags'), root.first(id='cppbar')]
    elif scope == 'playlist':
        containers = [root.first(id='pcontent') or root]
    elif scope == 'profile':
        containers = [root.first(cls='pf-head') or root.first(id='pcontent') or root]
    else:
        raise ValueError('Invalid subscription action.')
    for container in containers:
        if not container:
            continue
        for node in container.walk():
            kind, identifier = node.get('data-subscribe-type'), node.get('data-subscribe-id')
            if not kind or not identifier:
                match = re.search(r'EP\.subscribe\.sub\(\s*this\s*,\s*(\d+)\s*,\s*[\'\"](user|channel|playlist)[\'\"]',
                                  node.get('onclick'))
                if match:
                    identifier, kind = match.groups()
            allowed = ('playlist',) if scope == 'playlist' else ('user',) if scope == 'profile' else ('user', 'channel')
            if identifier.isdigit() and kind in allowed:
                return {'id': identifier, 'type': kind, 'subscribed': node.get('data-subscribed') == 'yes'}
    return None


def mutation(session, endpoint, fields, referer):
    text, status = session.fetch(BASE + endpoint, fields, referer=referer, accept='application/json')
    result = json_response(text)
    if status != 200 or str(result.get('status')) != '1':
        raise ValueError(account_message(result, 'Eporner rejected the account action. Please refresh your login session.'))
    return result


@site.register()
def AddFavourite(url):
    try:
        session = require_session()
        root = Document(get_page(url, cache=False)).root
        if not session.valid:
            raise SessionExpired('Your Eporner session has expired. Please log in again.')
        mutation(session, 'manage-list/', {'type': 'video', 'fid': video_id(root),
                                          'list': 'favorite', 'action': 'add'}, url)
        utils.notify('Eporner', 'Added to your account Favourites.')
    except (OSError, ValueError) as error:
        show_error(error)


@site.register()
def SetSubscription(url):
    state = unpack(url)
    try:
        session = require_session()
        root = Document(get_page(state['u'], cache=False)).root
        if not session.valid:
            raise SessionExpired('Your Eporner session has expired. Please log in again.')
        target = subscription_target(root, state.get('scope', 'playlist'))
        if not target:
            raise ValueError('No subscription control was supplied for this item.')
        action = state.get('action', 'sub')
        if action not in ('sub', 'unsub'):
            raise ValueError('Invalid subscription action.')
        if target['subscribed'] == (action == 'sub'):
            utils.notify('Eporner', 'Already subscribed.' if action == 'sub' else 'Already unsubscribed.')
            return
        mutation(session, 'manage-subscribe/', {'action': action, 'subscribe_id': target['id'],
                                               'subscribe_type': target['type']}, state['u'])
        utils.notify('Eporner', 'Subscribed.' if action == 'sub' else 'Unsubscribed.')
        xbmc.executebuiltin('Container.Refresh')
    except (OSError, ValueError) as error:
        show_error(error)


def subscription_cards(section, kind):
    result, seen = [], set()
    if not section:
        return result
    for row in section.all(cls='pf-subs-row'):
        link = row.first('a', cls='pf-sname')
        url = absolute(link.get('href')) if link else ''
        if not onsite(url) or url in seen:
            continue
        name = link.text()
        if not name:
            continue
        count = ''
        if kind == 'playlists':
            videos = re.search(r'\bVideos:\s*([\d,]+)', first_text(row, 'pf-smeta'), re.I)
            if videos:
                count = videos.group(1) + ' videos'
        result.append({'name': name, 'url': url, 'img': image_url(row), 'count': count})
        seen.add(url)
    return result


class Node:
    """Small standard-library HTML tree; no optional Kodi parsing dependency."""
    def __init__(self, tag='', attrs=()):
        self.tag = tag
        self.attrs = dict(attrs)
        self.children = []
        self.classes = frozenset((self.attrs.get('class') or '').split())

    def get(self, key, default=''):
        return self.attrs.get(key) or default

    def has(self, cls):
        return cls in self.classes

    def walk(self):
        for child in self.children:
            if isinstance(child, Node):
                yield child
                yield from child.walk()

    def all(self, tag=None, cls=None, id=None):
        return [n for n in self.walk()
                if (tag is None or n.tag == tag)
                and (cls is None or n.has(cls))
                and (id is None or n.get('id') == id)]

    def first(self, tag=None, cls=None, id=None):
        return next((n for n in self.walk()
                     if (tag is None or n.tag == tag)
                     and (cls is None or n.has(cls))
                     and (id is None or n.get('id') == id)), None)

    def text(self):
        return clean(' '.join(c.text() if isinstance(c, Node) else c
                              for c in self.children))


class Document(HTMLParser):
    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.root = Node('document')
        self.stack = [self.root]
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attrs):
        # Browsers implicitly close these tags in older site markup.
        if tag in ('li', 'p') and self.stack[-1].tag == tag:
            self.stack.pop()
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
                return

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def clean(value):
    return re.sub(r'\s+', ' ', unescape(str(value or ''))).strip()


def absolute(value, base=BASE):
    value = unescape(value or '').strip()
    if not value or value.startswith(('data:', 'javascript:', '#')):
        return ''
    return urljoin(base, value)


def onsite(value):
    parts = urlsplit(absolute(value))
    return parts.scheme == 'https' and parts.hostname in ('www.eporner.com', 'eporner.com')


def pack(state):
    return json.dumps(state, ensure_ascii=True, separators=(',', ':'))


def unpack(value):
    if value and value.startswith('{'):
        try:
            state = json.loads(value)
            if isinstance(state, dict) and onsite(state.get('u', BASE)):
                return state
        except (ValueError, TypeError):
            pass
    return {'k': 'videos', 'u': absolute(value) if onsite(value) else BASE}


def plugin(mode, value, **extra):
    args = {'mode': site.get_full_mode(mode), 'url': value}
    args.update(extra)
    return sys.argv[0] + '?' + urlencode(args)


def command(mode, value, update=False):
    return '{}({})'.format('Container.Update' if update else 'RunPlugin', plugin(mode, value))


def navigate(state):
    xbmc.executebuiltin(command('Browse', pack(state), update=True))


def data_dir():
    path = os.path.join(utils.profileDir, 'EvelK_eporner')
    os.makedirs(path, exist_ok=True)
    return path


def preferences():
    try:
        with open(os.path.join(data_dir(), 'preferences.json'), encoding='utf-8') as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_preference(key, value):
    data = preferences()
    data[key] = value
    path = os.path.join(data_dir(), 'preferences.json')
    temp = path + '.tmp'
    with open(temp, 'w', encoding='utf-8') as f:
        json.dump(data, f)
    os.replace(temp, path)


def production():
    value = preferences().get('production', '')
    return value if value in ('', 'pro', 'home') else ''


def production_name():
    return dict((code, label) for label, code in PRODUCTIONS)[production()]


def classify_state(state):
    """Old video-folder links must retain the actual section's capabilities."""
    state = dict(state)
    state['u'] = without_production(state.get('u', BASE))
    if state.get('k', 'videos') == 'videos':
        path = urlsplit(state['u']).path
        if re.match(r'^/profile/[^/]+/playlist/', path):
            state['k'] = 'playlist'
        elif path.startswith('/profile/'):
            if re.match(r'^/profile/[^/]+/(?:playlists|shared-lists)/', path):
                state['k'] = 'profile-playlists'
            elif re.match(r'^/profile/[^/]+/?$', path):
                state['k'] = 'profile'
            else:
                state['k'] = 'profile-videos'
        elif path.startswith('/channel/'):
            state['k'] = 'channel-videos'
        elif path.startswith('/pornstar/'):
            state['k'] = 'pornstar-videos'
    state.setdefault('k', 'videos')
    return state


def supports_production(state):
    kind = state.get('k', 'videos')
    if kind in ('main', 'categories', 'search-videos'):
        return True
    return kind == 'videos' and urlsplit(state.get('u', BASE)).path.startswith(('/cat/', '/tag/'))


def set_query(url, **changes):
    parts = urlsplit(url)
    params = dict(parse_qsl(parts.query, keep_blank_values=True))
    for key, value in changes.items():
        if value is None or value == '':
            params.pop(key, None)
        else:
            params[key] = str(value)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), ''))


def page_number(url, query_key=None):
    parts = urlsplit(url)
    tail = parts.path.rstrip('/').rsplit('/', 1)[-1]
    if query_key:
        tail = dict(parse_qsl(parts.query)).get(query_key, tail)
    return max(1, int(tail)) if tail.isascii() and tail.isdigit() else 1


def with_page(url, number, query_key=None):
    if query_key:
        return set_query(url, **{query_key: number if number > 1 else None})
    p = urlsplit(url)
    path = re.sub(r'/\d+/?$', '/', p.path)
    if number > 1:
        path = path.rstrip('/') + '/' + str(number) + '/'
    return urlunsplit((p.scheme, p.netloc, path or '/', p.query, ''))


def without_production(url):
    p = urlsplit(url)
    path = re.sub(r'/PROD-(?:pro|home)(?=/|$)', '', p.path, flags=re.I)
    return urlunsplit((p.scheme, p.netloc, path, p.query, ''))


def with_production(url, value=None):
    """Apply the saved site-native PROD modifier before the page number."""
    value = production() if value is None else value
    url = without_production(url)
    if not value:
        return url
    p = urlsplit(url)
    path = p.path
    # Main-page aliases use the category-list route when filters are present.
    aliases = {'/': '',
               '/top-rated/': 'SORT-top-rated/', '/most-viewed/': 'SORT-most-viewed/'}
    basepath = re.sub(r'/\d+/?$', '/', path)
    number = page_number(url)
    if basepath in aliases:
        path = '/cat/all/PROD-' + value + '/' + aliases[basepath]
    elif basepath == '/best-videos/':
        path = basepath + 'PROD-' + value + '/'
    elif basepath.startswith(('/cat/', '/tag/')):
        path = basepath.rstrip('/') + '/PROD-' + value + '/'
    else:
        return url  # Search/directory routes are resolved before video filtering.
    if number > 1:
        path = path.rstrip('/') + '/' + str(number) + '/'
    return urlunsplit((p.scheme, p.netloc, path, p.query, ''))


def sorted_video_url(url, code):
    p = urlsplit(with_page(without_production(url), 1))
    parts = p.path.strip('/').split('/')
    parts = [x for x in parts if not x.startswith('SORT-') and x not in SORT_CODES]
    if parts and parts[0] == 'cat':
        if code != 'recent':
            parts.append('SORT-' + code)
    elif code != 'recent':
        parts.append(code)
    path = '/' + '/'.join(parts) + '/'
    return urlunsplit((p.scheme, p.netloc, path, p.query, ''))


def choice(title, options, current=None):
    labels = [x[0] for x in options]
    selected = next((i for i, x in enumerate(options) if x[1] == current), 0)
    idx = xbmcgui.Dialog().select(title, labels, preselect=selected)
    return options[idx][1] if 0 <= idx < len(options) else None


def get_page(url, cache=True):
    if not onsite(url):
        raise ValueError('Invalid Eporner page address')
    if account_session() is not None:
        # Never mix private/account pages with public or other-user caches.
        return request_html(url, fresh=True)
    key = hashlib.sha256(url.encode('utf-8')).hexdigest()
    now = time.time()
    if cache and key in _MEMORY and now - _MEMORY[key][0] < 180:
        return _MEMORY[key][1]
    cachepath = os.path.join(data_dir(), 'pages')
    os.makedirs(cachepath, exist_ok=True)
    filename = os.path.join(cachepath, key + '.html')
    if cache:
        try:
            if now - os.path.getmtime(filename) < 180:
                with open(filename, encoding='utf-8') as f:
                    source = f.read()
                    _MEMORY[key] = (now, source)
                    return source
        except OSError:
            pass
    source = request_html(url, fresh=not cache)
    if cache:
        _MEMORY[key] = (now, source)
        try:
            with open(filename, 'w', encoding='utf-8') as f:
                f.write(source)
            # Keep only a small public-page cache, expiring old entries.
            for name in os.listdir(cachepath):
                path = os.path.join(cachepath, name)
                if now - os.path.getmtime(path) > 900:
                    os.remove(path)
        except OSError:
            pass
    return source


def request_html(url, data=None, fresh=False, referer=BASE, accept=None, use_session=True):
    if not onsite(url):
        raise ValueError('Invalid Eporner page address')
    # Fresh requests bypass CuMination's getHtml cache as well as the local cache.
    session = account_session() if use_session else None
    if session is not None:
        source, status = session.fetch(url, data=data, referer=referer,
                                       accept=accept or 'text/html,application/json')
        if status >= 400:
            raise ValueError('Eporner rejected the request. Please validate your login session.')
    else:
        fetch = getattr(utils, '_getHtml', utils.getHtml) if fresh or data is not None else utils.getHtml
        kwargs = {}
        headers = {}
        if data is not None:
            kwargs['data'] = data
            headers.update({'Content-Type': 'application/x-www-form-urlencoded', 'User-Agent': utils.USER_AGENT})
        if accept:
            headers.update({'Accept': accept, 'User-Agent': utils.USER_AGENT})
        if headers:
            kwargs['headers'] = headers
        source = fetch(url, referer, **kwargs)
    if isinstance(source, bytes):
        source = source.decode('utf-8', 'replace')
    if not source or re.search(r'<title>\s*(?:Just a moment|Site Unavailable)', source, re.I):
        raise ValueError('The Eporner page could not be loaded. Please try again.')
    return source


def get_document(url):
    return Document(get_page(url)).root


def first_text(root, cls):
    node = root.first(cls=cls)
    return node.text() if node else ''


def image_url(node, video_id=''):
    imgs = node.all('img')
    for img in imgs:
        for key in ('data-src', 'data-original', 'src'):
            value = img.get(key)
            if value.startswith(('http://', 'https://', '//')):
                return absolute(value)
    if video_id:
        frame = next((img.get('data-st').split('|')[1] for img in imgs
                      if len(img.get('data-st').split('|')) > 1), '1')
        return 'https://imggen.eporner.com/{}/480/270/{}.jpg'.format(video_id, frame)
    # On live pages these attributes are normally absolute; support relative CDN URLs.
    for img in imgs:
        value = img.get('data-src') or img.get('src')
        if value and not value.startswith('data:') and '_files/' not in value:
            return absolute(value)
    return site.image or ''


def video_cards(root):
    result, seen = [], set()
    for card in root.all(cls='mb'):
        if card.has('mbplaylist'):
            continue
        anchor = next((a for a in card.all('a')
                       if re.search(r'/(?:video-[^/]+|hd-porn/[^/]+)/', a.get('href'))), None)
        if not anchor:
            continue
        url = absolute(anchor.get('href'))
        if not onsite(url) or url in seen:
            continue
        title = first_text(card, 'mbtit')
        img = card.first('img')
        title = title or (img.get('alt') if img else '') or anchor.get('title')
        if not title:
            continue
        seen.add(url)
        result.append({'name': clean(title), 'url': url,
                       'img': image_url(card, card.get('data-id')),
                       'duration': first_text(card, 'mbtim'),
                       'quality': first_text(card, 'mvhdico'),
                       'rating': first_text(card, 'mbrate'),
                       'views': first_text(card, 'mbvie')})
    return result


def directory_cards(root, kind):
    if kind == 'categories':
        nodes, titleclass, countclass = root.all(cls='ctbinner'), '', ''
    elif kind == 'channels':
        nodes, titleclass, countclass = root.all(cls='channelscategoriesbox'), '', ''
    elif kind == 'pornstars':
        nodes, titleclass, countclass = root.all(cls='mbprofile'), 'mbtit', 'mbtim'
    else:
        nodes, titleclass, countclass = root.all(cls='mbplaylist'), 'mbtitphoto2', 'mbphoto2_playlistico'
    result, seen = [], set()
    for card in nodes:
        a = card.first('a')
        if not a:
            continue
        url = absolute(a.get('href'))
        if not onsite(url) or url in seen:
            continue
        seen.add(url)
        title = first_text(card, titleclass) if titleclass else ''
        heading = card.first('h2')
        img = card.first('img')
        title = title or (heading.text() if heading else '')
        title = title or (img.get('alt') if img else '') or a.get('title') or a.text()
        if not title:
            continue
        count = first_text(card, countclass) if countclass else ''
        if count and kind == 'playlists':
            count += ' videos'
        result.append({'name': clean(title), 'url': url, 'img': image_url(card), 'count': count})
    return result


def next_url(root, current, query_key=None):
    if root is None:
        return ''
    if query_key:
        # The account subscription sections page independently on one URL.
        pager = root.first(cls='subs-pager') or root
        current_path = urlsplit(current).path.rstrip('/')
        current_page = page_number(current, query_key)
        numbered = ''
        for link in pager.all('a'):
            target = absolute(link.get('href'), current)
            if not onsite(target) or urlsplit(target).path.rstrip('/') != current_path:
                continue
            target_page = page_number(target, query_key)
            if target_page <= current_page:
                continue
            if link.has('nmnext') or 'next' in link.get('rel').split():
                return target
            if target_page == current_page + 1:
                numbered = target
        return numbered
    a = root.first('a', cls='nmnext')
    if not a:
        a = next((n for n in root.all('a') if n.get('rel') == 'next'), None)
    url = absolute(a.get('href'), current) if a else ''
    return url if onsite(url) and url != current else ''


def search_details(root):
    tags, cats, seen_tags, seen_cats = [], [], set(), set()
    for a in root.all('a'):
        url = absolute(a.get('href'))
        if not onsite(url):
            continue
        if a.has('ep-rs-chip') and url not in seen_tags:
            seen_tags.add(url)
            tags.append((a.text(), url))
        slug = a.get('data-search-video-filter-category-link')
        if slug and slug not in seen_cats:
            seen_cats.add(slug)
            name = a.first(cls='catname')
            cats.append((name.text() if name else a.text(), slug))
    return tags, cats


def resolved_search_url(root):
    for f in root.all('form'):
        action = absolute(f.get('action'))
        if onsite(action) and urlsplit(action).path.startswith('/tag/'):
            return action
    for a in root.all('a'):
        if a.text() in ('Weekly Top', 'Monthly Top') and '/tag/' in a.get('href'):
            return sorted_video_url(absolute(a.get('href')), 'recent')
    for link in root.all('link'):
        if link.get('rel') == 'canonical' and urlsplit(absolute(link.get('href'))).path.startswith('/tag/'):
            return absolute(link.get('href'))
    return ''


def submit_video_search(keyword):
    """Submit the real POST form and read the site's generated result URL."""
    landing = Document(get_page(BASE, cache=False)).root
    form = landing.first('form', id='forma')
    if not form:
        raise ValueError('Eporner did not supply its search form. Please try again.')
    action = absolute(form.get('action'))
    if not onsite(action) or urlsplit(action).path != '/search/':
        raise ValueError('Eporner supplied an unexpected search form address.')
    fields = {i.get('name'): i.get('value') for i in form.all('input')
              if i.get('type').lower() == 'hidden' and i.get('name')}
    # Keep any live CSRF fields from this browser session. Do not hard-code
    # tokens or infer the random suffix of a tag from the search words.
    fields.update(search=clean(keyword), searchtype='video')
    source = request_html(action, data=urlencode(fields), fresh=True)
    root = Document(source).root
    resolved = resolved_search_url(root)
    if not resolved:
        text = root.text().lower()
        if video_cards(root) or not re.search(r'no (?:videos|results|matches)|nothing found|did not match', text):
            raise ValueError('Eporner did not return search results. Please try the search again.')
        resolved = action
    return root, resolved


def playlist_owner(root, current):
    header = root.first('a', cls='pf-strip-who')
    if header and onsite(header.get('href')):
        url = absolute(header.get('href'))
        if re.match(r'^/profile/[^/]+/?$', urlsplit(url).path):
            name = header.first(cls='pf-strip-name')
            return (name.text() if name else unquote(urlsplit(url).path.strip('/').split('/')[1]), url)
    match = re.match(r'^/profile/([^/]+)/playlist/', urlsplit(current).path)
    if match:
        return unquote(match.group(1)), BASE + 'profile/' + match.group(1) + '/'
    return None


def profile_links(root, current):
    match = re.match(r'^/profile/([^/]+)/', urlsplit(current).path)
    if not match:
        return []
    prefix = '/profile/' + match.group(1) + '/'
    supported = {'playlists/': ('Playlists', 'profile-playlists'),
                 'shared-lists/': ('Shared Lists', 'profile-playlists'),
                 'favourite-videos/': ('Favourites', 'profile-videos'),
                 'videos/': ('Uploaded Videos', 'profile-videos')}
    result, seen = [], set()
    for a in root.all('a'):
        url = absolute(a.get('href'))
        path = urlsplit(url).path
        if not onsite(url) or not path.startswith(prefix) or url in seen:
            continue
        section = path[len(prefix):]
        if section not in supported:
            continue
        label, kind = supported[section]
        count = a.first(cls='pf-count')
        if count and count.text():
            label += ' ({})'.format(count.text())
        seen.add(url)
        result.append((label, {'k': kind, 'u': url}))
    if root.first(cls='pf-activity'):
        result.append(('Recent Activity', {'k': 'profile-activity', 'u': current}))
    return result


def lookup_groups(root):
    groups = [('Uploaded By', []), ('Categories', []), ('Tags', []), ('Pornstars', [])]
    info = root.first(id='video-info-tags')
    if info:
        mapping = {'vit-uploader': 0, 'vit-channel': 0,
                   'vit-category': 1, 'vit-tag': 2, 'vit-pornstar': 3}
        for li in info.all('li'):
            for cls, group in mapping.items():
                a = li.first('a')
                if li.has(cls) and a and onsite(a.get('href')):
                    groups[group][1].append((a.text(), absolute(a.get('href'))))
    # Profile uploader is outside the tags on community-uploaded videos.
    uploader = (root.first(id='cppbar') or root.first(id='uploader')
                or root.first(id='video-uploader') or root.first(cls='video-uploader'))
    if uploader:
        for a in uploader.all('a'):
            if re.match(r'https?://(?:www\.)?eporner\.com/(?:channel|profile)/[^/]+/?$', absolute(a.get('href'))):
                groups[0][1].append((a.text(), absolute(a.get('href'))))
    if not groups[0][1]:
        description = root.first(cls='video-description')
        if description:
            for a in description.all('a'):
                url = absolute(a.get('href'))
                if (a.get('title').lower() == 'author' and onsite(url)
                        and re.match(r'^/profile/[^/]+/?$', urlsplit(url).path)):
                    groups[0][1].append((a.text(), url))
    for _, links in groups:
        links[:] = list(dict.fromkeys((clean(n), u) for n, u in links if clean(n)))
    return groups


def image_signature(data):
    if data.startswith(b'\xff\xd8\xff'):
        return '.jpg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return '.png'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return '.webp'
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return '.gif'
    if len(data) > 12 and data[4:8] == b'ftyp' and any(x in data[8:40] for x in (b'avif', b'avis')):
        return '.avif'
    return ''


def compatible_image(url):
    """Cache image bytes with the real extension; never label WebP as JPG."""
    if not url or not url.startswith(('https://', 'http://')):
        return url
    path = urlsplit(url).path.lower()
    if path.endswith(('.png', '.webp', '.gif')):
        return url
    directory = os.path.join(data_dir(), 'thumbnails')
    os.makedirs(directory, exist_ok=True)
    digest = hashlib.sha256(url.encode('utf-8')).hexdigest()
    for ext in ('.jpg', '.webp', '.png', '.gif'):
        filename = os.path.join(directory, digest + ext)
        if os.path.isfile(filename):
            return filename
    headers = {'User-Agent': current_user_agent(), 'Referer': BASE,
               'Accept': 'image/jpeg,image/png,image/webp;q=0.8', 'Accept-Encoding': 'identity'}
    try:
        with urlopen(Request(url, headers=headers), timeout=7) as response:
            data = response.read(3 * 1024 * 1024 + 1)
        ext = image_signature(data)
        if ext == '.avif':
            # CDN variants negotiate AVIF on a JPG URL. Retry the original
            # still image service with a JPEG-only Accept header.
            headers['Accept'] = 'image/jpeg'
            parts = urlsplit(url)
            match = re.search(r'/([0-9]+)/([0-9]+)_\d+\.(?:jpg|avif)$', parts.path)
            retry = ('https://imggen.eporner.com/{}/480/270/{}.jpg'.format(*match.groups())
                     if match else url)
            with urlopen(Request(retry, headers=headers), timeout=7) as response:
                data = response.read(3 * 1024 * 1024 + 1)
            ext = image_signature(data)
        if ext not in ('.jpg', '.webp', '.png', '.gif') or len(data) > 3 * 1024 * 1024:
            return site.image or ''
        filename = os.path.join(directory, digest + ext)
        temp = filename + '.tmp'
        with open(temp, 'wb') as f:
            f.write(data)
        os.replace(temp, filename)
        return filename
    except (OSError, ValueError):
        return url + '|' + urlencode(headers)


def prepare_images(items):
    # Resolve CustomSite metadata on the Kodi thread before worker use.
    _ = site.image
    directory = os.path.join(data_dir(), 'thumbnails')
    if os.path.isdir(directory):
        now = time.time()
        for name in os.listdir(directory):
            path = os.path.join(directory, name)
            try:
                if now - os.path.getmtime(path) > 8 * 3600:
                    os.remove(path)
            except OSError:
                pass
    urls = list(dict.fromkeys(i['img'] for i in items if i.get('img')))
    if not urls:
        return
    with ThreadPoolExecutor(max_workers=8) as pool:
        fixed = dict(zip(urls, pool.map(compatible_image, urls)))
    for item in items:
        item['img'] = fixed.get(item.get('img'), item.get('img', ''))


def add_control(label, state, action):
    site.add_dir('[COLOR white]{}[/COLOR]'.format(label), pack(state), action,
                 site.img_filters, Folder=False)


def add_videos(items):
    prepare_images(items)
    for item in items:
        context = [('[COLOR white]Lookup Info[/COLOR]', command('LookupInfo', item['url'])),
                   ('[COLOR white]Related Video[/COLOR]', command('Related', item['url'], update=True)),
                   ('[COLOR white]Playlists[/COLOR]', command('VideoPlaylists', item['url'], update=True))]
        desc = item['name']
        if item['rating']:
            desc += '[CR]Rating: ' + item['rating']
        if item['views']:
            desc += '[CR]Views: ' + item['views']
        site.add_download_link(item['name'], item['url'], 'Playvid', item['img'], desc,
                               duration=item['duration'], quality=item['quality'], contextm=context)


def add_directories(items, kind, subscribed=False):
    prepare_images(items)
    if kind == 'categories':
        items.sort(key=lambda i: i['name'].casefold())
    for item in items:
        label = item['name'] + ('  [{}]'.format(item['count']) if item['count'] else '')
        destination = {'pornstars': 'pornstar-videos', 'channels': 'channel-videos',
                       'playlists': 'playlist', 'users': 'profile'}.get(kind, 'videos')
        context = None
        if signed_in() and kind in ('playlists', 'users'):
            scope = 'playlist' if kind == 'playlists' else 'profile'
            if kind == 'playlists':
                action = 'unsub' if subscribed else 'sub'
                title = 'Unsubscribe from Playlist' if subscribed else 'Subscribe to Playlist'
            else:
                action, title = 'unsub', 'Unsubscribe from Uploader'
            context = [(title, command('SetSubscription', pack({'u': item['url'], 'scope': scope, 'action': action}))) ]
        site.add_dir(label, pack({'k': destination, 'u': item['url']}), 'Browse', item['img'], contextm=context)


def add_pagination(root, state, current, query_key=None):
    target = next_url(root, current, query_key)
    if target:
        # Preserve include/exclude and the saved production even if the
        # site's next link omits them.
        query = dict(parse_qsl(urlsplit(current).query))
        query.update(dict(parse_qsl(urlsplit(target).query)))
        if query_key:
            query = {key: query[key] for key in (query_key, query_key + '_rows') if key in query}
        p = urlsplit(target)
        target = urlunsplit((p.scheme, p.netloc, p.path, urlencode(query), ''))
        newstate = dict(state, u=target)
        if supports_production(state):
            newstate['u'] = with_production(target)
        else:
            newstate['u'] = without_production(target)
        context = [('Jump to page', command('JumpToPage', pack(state)))]
        site.add_dir('Next Page ({})'.format(page_number(target, query_key)), pack(newstate), 'Browse',
                     site.img_next, contextm=context)


def show_error(error):
    utils.notify('Eporner', str(error))


@site.register(default_mode=True)
def Main():
    front = preferences().get('front_sort', '')
    if front not in dict((c, n) for n, c in FRONT_SORTS):
        front = ''
    Browse(pack({'k': 'main', 'u': BASE + front, 'sort': front}))


@site.register()
def Browse(url):
    state = classify_state(unpack(url))
    kind = state.get('k', 'videos')
    state.setdefault('k', kind)
    current = state.get('u', BASE)
    if supports_production(state):
        current = with_production(current)
    state['u'] = current
    subscriptions = None
    try:
        if kind.startswith('account-'):
            session = require_session()
            section = state.get('account_section')
            if section not in dict((code, label) for label, code in ACCOUNT_SECTIONS):
                raise ValueError('Unknown Profile section.')
            current = account_url(session, section, current)
            state['u'] = current
            if section in SUBSCRIPTION_SECTIONS:
                subscriptions = section
        if kind == 'search-videos' and urlsplit(current).path.startswith('/search/'):
            keyword = state.get('q') or dict(parse_qsl(urlsplit(current).query)).get('search', '')
            if not keyword:
                raise ValueError('Please enter search words before opening search results.')
            state['q'] = keyword
            root, resolved = submit_video_search(keyword)
            current = with_production(resolved)
            if production():
                root = get_document(current)
            state['u'] = current
        else:
            root = get_document(current)
        if kind.startswith('account-') and (not signed_in() or root.first('form', id='loginform')):
            raise SessionExpired('Your Eporner session has expired. Please log in again.')
        pagination_root = root
        if supports_production(state):
            add_control('Production: ' + production_name(), state, 'ChooseProduction')
        if kind == 'playlist':
            owner = playlist_owner(root, current)
            if owner:
                label, profile = owner
                context = [('Subscribe to Uploader', command('SetSubscription', pack(
                    {'u': profile, 'scope': 'profile', 'action': 'sub'})))] if signed_in() else None
                site.add_dir('Uploader: ' + label, pack({'k': 'profile', 'u': profile}), 'Browse',
                             site.img_models, contextm=context)
            if signed_in():
                target = subscription_target(root, 'playlist')
                if target:
                    action = 'unsub' if target['subscribed'] else 'sub'
                    label = 'Unsubscribe from Playlist' if target['subscribed'] else 'Subscribe to Playlist'
                    site.add_dir(label, pack({'u': current, 'scope': 'playlist', 'action': action}),
                                 'SetSubscription', site.img_followed, Folder=False)
        if kind == 'main':
            sort = state.get('sort', preferences().get('front_sort', ''))
            add_control('Sort: ' + dict((c, n) for n, c in FRONT_SORTS).get(sort, 'Newest'), state, 'ChooseFrontSort')
            site.add_dir('Browser Access / Login', BASE + 'login/', 'AccessMenu', site.img_login)
            if signed_in():
                site.add_dir('Profile', account_url(account_session()), 'Profile', site.img_models)
            for label, path, route in [('Categories', 'cats/', 'categories'),
                                       ('Pornstars', 'pornstar-list/', 'pornstars'),
                                       ('Channels', 'channels/', 'channels'),
                                       ('Playlists', 'best-playlists/', 'playlists')]:
                site.add_dir(label, pack({'k': route, 'u': BASE + path}), 'Browse', site.image)
            login_context = [('Browser Access / Login', command('AccessMenu', BASE + 'login/', update=True))]
            site.add_dir('Search', BASE + 'search/', 'Search', site.img_search, contextm=login_context)
        elif kind == 'pornstars':
            add_control('A-Z: ' + state.get('letter', 'All'), state, 'ChooseLetter')
        elif kind == 'playlists':
            selected = state.get('sort', 'best-playlists/')
            add_control('Sort: ' + dict((c, n) for n, c in PLAYLIST_SORTS).get(selected, 'Top Rated'),
                        state, 'ChoosePlaylistSort')
            site.add_dir('Search Playlists', BASE + 'search-playlists/', 'SearchPlaylists', site.img_search)
        if kind.startswith('search-'):
            types = {'search-videos': 'Videos', 'search-pornstars': 'Pornstars', 'search-playlists': 'Playlists'}
            add_control('Results: ' + types.get(kind, 'Videos'), state, 'ChooseSearchType')
            if kind == 'search-videos':
                add_control('Sort: ' + dict((c, n) for n, c in VIDEO_SORTS).get(state.get('sort', 'recent'), 'Most Recent'),
                            state, 'ChooseVideoSort')
                tags, categories = search_details(root)
                add_control('Tags ({})'.format(len(tags)), state, 'SearchTags')
                included = dict(parse_qsl(urlsplit(current).query)).get('include', '')
                label = next((n for n, slug in categories if slug == included), 'All')
                add_control('Categories: ' + label, state, 'SearchCategories')
        elif kind in VIDEO_KINDS and kind not in ('playlist', 'profile-activity'):
            add_control('Sort: ' + dict((c, n) for n, c in VIDEO_SORTS).get(state.get('sort', 'recent'), 'Most Recent'),
                        state, 'ChooseVideoSort')
        if kind != 'profile':
            add_control('Jump to page', state, 'JumpToPage')
        if kind == 'profile':
            if signed_in():
                target = subscription_target(root, 'profile')
                if target:
                    action = 'unsub' if target['subscribed'] else 'sub'
                    label = 'Unsubscribe from Uploader' if target['subscribed'] else 'Subscribe to Uploader'
                    site.add_dir(label, pack({'u': current, 'scope': 'profile', 'action': action}),
                                 'SetSubscription', site.img_followed, Folder=False)
            items = profile_links(root, current)
            for label, target in items:
                site.add_dir(label, pack(target), 'Browse', site.img_models)
        elif kind in VIDEO_KINDS or kind in ('main', 'search-videos', 'account-videos'):
            scope = root.first(cls='pf-activity') if kind == 'profile-activity' else root
            items = video_cards(scope) if scope else []
            add_videos(items)
        elif subscriptions:
            pagination_root = root.first(id='subs-' + subscriptions)
            items = subscription_cards(pagination_root, subscriptions)
            add_directories(items, subscriptions, subscribed=True)
        else:
            cardkind = {'search-pornstars': 'pornstars', 'search-playlists': 'playlists',
                        'profile-playlists': 'playlists'}.get(kind, kind)
            items = directory_cards(root, cardkind)
            add_directories(items, cardkind)
        add_pagination(pagination_root, state, current, subscriptions)
        if not items:
            utils.notify('Eporner', 'No results on this page with the selected filters.')
    except (OSError, ValueError, KeyError, TypeError) as error:
        show_error(error)
    finally:
        # No Kodi directory cache: back-navigation must use current Production.
        utils.eod(cache=False)


@site.register()
def ChooseProduction(url):
    state = classify_state(unpack(url))
    if not supports_production(state):
        return
    value = choice('Production', PRODUCTIONS, production())
    if value is None:
        return
    save_preference('production', value)
    if state.get('k') == 'main':
        state['u'] = BASE + state.get('sort', '')
    else:
        state['u'] = with_page(without_production(state['u']), 1)
    navigate(state)


@site.register()
def ChooseFrontSort(url):
    state = unpack(url)
    value = choice('Front Page', FRONT_SORTS, state.get('sort', ''))
    if value is not None:
        save_preference('front_sort', value)
        state.update(u=BASE + value, sort=value)
        navigate(state)


@site.register()
def ChoosePlaylistSort(url):
    state = unpack(url)
    value = choice('Playlists', PLAYLIST_SORTS, state.get('sort', 'best-playlists/'))
    if value is not None:
        state.update(u=BASE + value, sort=value)
        navigate(state)


@site.register()
def ChooseVideoSort(url):
    state = unpack(url)
    value = choice('Sort Videos', VIDEO_SORTS, state.get('sort', 'recent'))
    if value is not None:
        state.update(u=sorted_video_url(state['u'], value), sort=value)
        navigate(state)


@site.register()
def ChooseLetter(url):
    state = unpack(url)
    letters = [('All', 'All')] + [(chr(c), chr(c)) for c in range(65, 91)]
    value = choice('Pornstars A-Z', letters, state.get('letter', 'All'))
    if value is not None:
        state.update(letter=value, u=BASE + 'pornstar-list/' + (value + '/' if value != 'All' else ''))
        navigate(state)


def search_state(keyword, kind='search-videos'):
    keyword = clean(keyword)
    if kind == 'search-videos':
        url = BASE + 'search/'
    else:
        slug = quote(re.sub(r'\s+', '-', keyword.lower()), safe='-')
        url = BASE + kind + '/' + slug + '/'
    return {'k': kind, 'u': url, 'q': keyword, 'sort': 'recent'}


@site.register()
def Search(url='', keyword=None):
    if not keyword:
        site.search_dir(BASE + 'search/', 'Search')
    else:
        Browse(pack(search_state(keyword)))


@site.register()
def SearchPlaylists(url='', keyword=None):
    if not keyword:
        site.search_dir(BASE + 'search-playlists/', 'SearchPlaylists')
    else:
        Browse(pack(search_state(keyword, 'search-playlists')))


@site.register()
def ChooseSearchType(url):
    state = unpack(url)
    value = choice('Search Results', [('Videos', 'search-videos'), ('Pornstars', 'search-pornstars'),
                                     ('Playlists', 'search-playlists')], state.get('k'))
    if value is not None:
        keyword = state.get('q', '')
        if not keyword:
            root = get_document(state['u'])
            keyword = next((i.get('value') for i in root.all('input') if i.get('name') == 'search'), '')
        if keyword:
            newstate = search_state(keyword, value)
            if state['k'] == 'search-videos':
                newstate['video_url'] = state['u']
                newstate['video_sort'] = state.get('sort', 'recent')
            elif state.get('video_url'):
                newstate.update(video_url=state['video_url'], video_sort=state.get('video_sort', 'recent'))
            if value == 'search-videos' and state.get('video_url'):
                newstate.update(u=state['video_url'], sort=state.get('video_sort', 'recent'))
            navigate(newstate)


@site.register()
def SearchTags(url):
    state = unpack(url)
    try:
        tags, _ = search_details(get_document(state['u']))
        if not tags:
            xbmcgui.Dialog().ok('Eporner - Tags', 'No related tags were supplied for this search.')
            return
        value = choice('Search Tags', tags)
        if value is not None:
            label = next(n for n, u in tags if u == value)
            navigate({'k': 'search-videos', 'u': value, 'q': label, 'sort': 'recent'})
    except (OSError, ValueError) as error:
        show_error(error)


@site.register()
def SearchCategories(url):
    state = unpack(url)
    try:
        _, categories = search_details(get_document(state['u']))
        selected = dict(parse_qsl(urlsplit(state['u']).query)).get('include', '')
        value = choice('Search Categories', [('All / Clear category', '')] + categories, selected)
        if value is not None:
            state['u'] = set_query(with_page(state['u'], 1), include=value)
            navigate(state)
    except (OSError, ValueError) as error:
        show_error(error)


@site.register()
def JumpToPage(url):
    state = unpack(url)
    section = state.get('account_section')
    query_key = section if section in SUBSCRIPTION_SECTIONS else None
    value = xbmcgui.Dialog().input('Jump to page', str(page_number(state['u'], query_key)),
                                 type=xbmcgui.INPUT_NUMERIC)
    if value and value.isascii() and value.isdigit() and int(value) > 0:
        state['u'] = with_page(state['u'], int(value), query_key)
        navigate(state)


@site.register()
def LookupInfo(url):
    try:
        root = get_document(url)
        groups = lookup_groups(root)
        labels, destinations, actions = [], [], []
        for heading, links in groups:
            labels.append('[B]' + heading + '[/B]')
            destinations.append(None)
            actions.append(None)
            if links:
                for label, dest in links:
                    labels.append('    ' + label)
                    destinations.append(dest)
                    actions.append(None)
            else:
                labels.append('    None listed')
                destinations.append(None)
                actions.append(None)
        if signed_in():
            labels.extend(['[B]Account[/B]', '    Add to Favourites'])
            destinations.extend([None, None])
            actions.extend([None, ('AddFavourite', url)])
            target = subscription_target(root, 'uploader')
            if target:
                action = 'unsub' if target['subscribed'] else 'sub'
                labels.append('    Unsubscribe from Uploader' if target['subscribed'] else '    Subscribe to Uploader')
                destinations.append(None)
                actions.append(('SetSubscription', pack({'u': url, 'scope': 'uploader', 'action': action})))
        while True:
            idx = xbmcgui.Dialog().select('Eporner - Lookup Info', labels)
            if idx < 0:
                return
            if actions[idx]:
                mode, target = actions[idx]
                xbmc.executebuiltin(command(mode, target))
                return
            if destinations[idx]:
                navigate({'k': 'videos', 'u': destinations[idx]})
                return
    except (OSError, ValueError) as error:
        show_error(error)


@site.register()
def Related(url):
    try:
        root = get_document(url)
        related = root.first(id='relateddiv')
        items = video_cards(related) if related else []
        add_videos(items)
        if not items:
            utils.notify('Eporner', 'No related videos were supplied for this video.')
    except (OSError, ValueError) as error:
        show_error(error)
    finally:
        utils.eod(cache=False)


@site.register()
def VideoPlaylists(url):
    try:
        root = get_document(url)
        block = root.first(id='inplaylistsdiv')
        items = directory_cards(block, 'playlists') if block else []
        add_directories(items, 'playlists')
        if not items:
            utils.notify('Eporner', 'No playlists were supplied for this video.')
    except (OSError, ValueError) as error:
        show_error(error)
    finally:
        utils.eod(cache=False)


def encode_base_n(num, base=36):
    table = '0123456789abcdefghijklmnopqrstuvwxyz'
    if num == 0:
        return '0'
    result = ''
    while num:
        num, digit = divmod(num, base)
        result = table[digit] + result
    return result


def playback_identity(source):
    # Signed-in pages also define EP.user.hash before the player block.
    # Only the video's own hash can be used to sign its playback request.
    vid = re.search(r"\bEP\.video\.player\.vid\s*=\s*['\"]([A-Za-z0-9]+)['\"]", source)
    token = re.search(r"\bEP\.video\.player\.hash\s*=\s*['\"]([0-9a-fA-F]{32})['\"]", source)
    if not vid or not token:
        raise ValueError('No playable Eporner video was found on this page.')
    raw = token.group(1)
    hashed = ''.join(encode_base_n(int(raw[i:i+8], 16)) for i in range(0, 32, 8))
    return vid.group(1), hashed


def native_playback_context(source, url):
    flag = re.search(r'EP\.video\.player\.embed\s*=\s*(true|false|1|0)\s*;', source, re.I)
    embed = 'true' if flag and flag.group(1).lower() in ('true', '1') else 'false'
    canonical = re.search(r'''EP\.video\.player\.url\s*=\s*['"]([^'"]+)['"]''', source)
    referer = unescape(canonical.group(1)) if canonical else url
    if not onsite(referer):
        referer = url
    return embed, referer


def playback_endpoint(vid, token, embed='true'):
    return BASE + 'xhr/video/' + vid + '?' + urlencode({
        'hash': token, 'domain': 'www.eporner.com', 'fallback': 'false',
        'embed': embed, 'supportedFormats': 'dash,mp4'}, safe=',')


def playback_response(payload):
    try:
        data = json.loads(payload)
    except (ValueError, TypeError):
        data = None
    if not isinstance(data, dict):
        xbmc.log('[Eporner {}] Video API did not return a source object'.format(VERSION), xbmc.LOGWARNING)
        return {}
    if not isinstance(data.get('sources'), dict):
        data['sources'] = {}
    return data


def mp4_sources(data):
    result = {}
    warning = False
    sources = (data.get('sources') or {}).get('mp4', {})
    if isinstance(sources, dict):
        entries = sources.items()
    elif isinstance(sources, list):
        entries = ((entry.get('label') or entry.get('height') or 'MP4', entry)
                   for entry in sources if isinstance(entry, dict))
    else:
        entries = ()
    for label, entry in entries:
        url = entry.get('src') if isinstance(entry, dict) else entry
        if not isinstance(url, str) or not url.startswith(('https://', 'http://')):
            continue
        if warning_source(url):
            warning = True
            continue
        result[str(label)] = url
    if warning and not result:
        xbmc.log('[Eporner {}] Playback API returned only the unavailable-video notice'.format(VERSION),
                 xbmc.LOGWARNING)
        raise UnavailableVideo('Eporner returned its unavailable-video notice instead of playable video sources.')
    if data.get('available') is False:
        raise UnavailableVideo('Eporner reports that this video is unavailable.')
    return result


def public_mp4_sources(url, progress):
    source = request_html(url, referer='', use_session=False)
    if progress.iscanceled():
        return {}
    vid, token = playback_identity(source)
    progress.update(60, '[CR]Getting video sources[CR]')
    payload = request_html(playback_endpoint(vid, token), referer='', use_session=False)
    return mp4_sources(playback_response(payload))


def manifest_sources(data, kind):
    if data.get('available') is False:
        return []
    streams = (data.get('sources') or {}).get(kind) or {}
    auto = streams.get('auto') if isinstance(streams, dict) else None
    urls = []
    if not isinstance(auto, dict):
        return urls
    for key in ('src', 'srcFallback'):
        value = auto.get(key)
        if not isinstance(value, str) or not value.strip() or any(c in value for c in '|\r\n'):
            continue
        try:
            url = urljoin(BASE, value.strip().replace('&amp;', '&'))
            parts = urlsplit(url)
        except ValueError:
            continue
        host = parts.hostname or ''
        if (parts.scheme == 'https' and parts.username is None
                and (host == 'eporner.com' or host.endswith('.eporner.com'))
                and url not in urls and not warning_source(url)):
            urls.append(url)
    return urls


def warning_source(url):
    parts = urlsplit(url)
    host = parts.hostname or ''
    return ((host == 'eporner.com' or host.endswith('.eporner.com'))
            and unquote(parts.path).lower().rstrip('/') == '/na.mp4')


def quality_number(label):
    label = str(label).strip().lower()
    if label.startswith('4k'):
        return 2160
    number = re.search(r'(?<!\w)(\d{3,4})(?:p|(?=\s|$))', label)
    return int(number.group(1)) if number else 0


def select_mp4_source(sources, maximum=None):
    if not sources:
        return None
    if maximum is None:
        try:
            preference = int(utils.addon.getSetting('qualityask'))
        except (ValueError, TypeError):
            preference = 4
        if preference not in (0, 1, 2, 3):
            return utils.selector('Eporner - Select Quality', sources,
                                  sort_by=quality_number, reverse=True)
        maximum = (2160, 1080, 720, 576)[preference]

    choices = [(quality_number(label), url) for label, url in sources.items()]
    choices = sorted((item for item in choices if item[0] > 0),
                     key=lambda item: item[0], reverse=True)
    if not choices:
        return next(iter(sources.values()))
    return next((url for height, url in choices if height <= maximum), choices[-1][1])


def media_readable(url, headers, kind='mp4'):
    options = dict(headers)
    options.update({'connection-timeout': '4', 'redirect-limit': '2'})
    if kind == 'mp4':
        options['Range'] = 'bytes=0-1023'
    try:
        with xbmcvfs.File(url + '|' + urlencode(options)) as stream:
            if kind == 'hls':
                prefix = bytes(stream.readBytes(12))
                if prefix.startswith(b'\xef\xbb\xbf'):
                    prefix = prefix[3:]
                return prefix.startswith((b'#EXTM3U\n', b'#EXTM3U\r\n'))
            if kind == 'dash':
                prefix = bytes(stream.readBytes(4096))
                return bool(re.match(
                    br'(?:\xef\xbb\xbf)?\s*(?:<\?xml[^>]*\?>\s*)?(?:<!--.*?-->\s*)*'
                    br'<(?:[\w.-]+:)?MPD[\s>]', prefix, re.S))
            # Validate an ISO base media box so an HTML error page with
            # HTTP 200 does not count as a working MP4.
            return stream.readBytes(8)[4:8] in (b'ftyp', b'styp', b'free', b'wide', b'mdat', b'moov', b'sidx', b'skip')
    except (OSError, RuntimeError, ValueError):
        return False


def play_manifest(url, name, headers, kind):
    encoded_headers = urlencode(headers)
    if kind == 'hls' and encoded_headers:
        url += '|' + encoded_headers
    item = xbmcgui.ListItem(label=name, path=url)
    thumb = xbmc.getInfoImage('ListItem.Thumb')
    item.setArt({'thumb': thumb, 'poster': thumb, 'icon': 'DefaultVideo.png'})
    item.setContentLookup(False)
    if kind == 'dash':
        item.setMimeType('application/dash+xml')
        item.setProperty('inputstream', 'inputstream.adaptive')
        if encoded_headers:
            if getattr(utils, 'KODIVER', 21) > 21.8:
                item.setProperty('inputstream.adaptive.common_headers', encoded_headers)
            else:
                item.setProperty('inputstream.adaptive.manifest_headers', encoded_headers)
                item.setProperty('inputstream.adaptive.stream_headers', encoded_headers)
    else:
        item.setMimeType('application/vnd.apple.mpegurl')
        item.setProperty('inputstream', 'inputstream.ffmpeg')
    item.setProperty('script.trakt.exclude', '1')
    handle = int(sys.argv[1])
    if handle == -1:
        xbmc.Player().play(url, item)
    else:
        xbmcplugin.setResolvedUrl(handle, True, item)


@site.register()
def Playvid(url, name, download=None):
    vp = utils.VideoPlayer(name, download)
    mode = 'CuMination public resolver'
    stage = 'public video sources'
    try:
        xbmc.log('[Eporner {}] Playback start: {}'.format(VERSION, mode), xbmc.LOGINFO)
        vp.progress.update(25, '[CR]Loading video page[CR]')
        # Use the same requests and direct MP4 handoff as the built-in site.
        # The custom account session is used only if public resolution fails.
        try:
            sources = public_mp4_sources(url, vp.progress)
        except (OSError, ValueError):
            if vp.progress.iscanceled():
                return
            if account_session() is None:
                raise
            sources = {}
        if vp.progress.iscanceled():
            return
        if sources:
            stage = 'quality selection'
            selected = select_mp4_source(sources)
            if selected and not vp.progress.iscanceled():
                stage = 'Kodi MP4 handoff'
                xbmc.log('[Eporner {}] CuMination direct MP4 handoff'.format(VERSION), xbmc.LOGINFO)
                vp.play_from_direct_link(selected)
            return

        session = account_session()
        mode = 'signed-in native player' if session is not None else 'fresh public resolver'
        stage = 'video page'
        xbmc.log('[Eporner {}] No public MP4. Trying {}.'.format(VERSION, mode), xbmc.LOGINFO)
        source = request_html(url, fresh=True, referer=BASE if session is not None else '',
                              accept='text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'
                              if session is not None else None)
        stage = 'player identity'
        vid, token = playback_identity(source)
        embed, referer = native_playback_context(source, url) if session is not None else ('true', '')
        accept = '*/*' if session is not None else None
        endpoint = playback_endpoint(vid, token, embed)
        # The video API supplies signed media URLs. Only the saved User-Agent
        # accompanies signed-in media requests.
        media_headers = {'User-Agent': session.user_agent} if session is not None else {}
        selected_label = None
        manifests = {'dash': [], 'hls': []}
        for fallback in (False, True):
            if vp.progress.iscanceled():
                return
            target = set_query(endpoint, fallback=str(fallback).lower(), supportedFormats='dash,mp4')
            if fallback:
                vp.progress.update(85, '[CR]Trying the fallback video server[CR]')
            else:
                vp.progress.update(60, '[CR]Getting video sources[CR]')
            stage = 'fallback video API' if fallback else 'video API'
            try:
                payload = request_html(target, referer=referer, fresh=True, accept=accept)
            except SessionExpired:
                raise
            except (OSError, ValueError):
                if not fallback:
                    raise
                xbmc.log('[Eporner {}] Fallback MP4 request failed'.format(VERSION), xbmc.LOGWARNING)
                break
            if vp.progress.iscanceled():
                return
            data = playback_response(payload)
            stage = 'video sources'
            try:
                sources = mp4_sources(data)
            except UnavailableVideo:
                if fallback:
                    break
                raise
            for kind in manifests:
                manifests[kind].extend(manifest_sources(data, kind))
            if not sources:
                if download == 1:
                    raise ValueError('Eporner did not return a downloadable MP4 for this video.')
                continue
            stage = 'quality selection'
            if selected_label is not None:
                selected = sources.get(selected_label)
                if not selected:
                    selected = select_mp4_source(sources, quality_number(selected_label))
            else:
                selected = select_mp4_source(sources)
                if not selected:
                    return
                selected_label = next(label for label, link in sources.items() if link == selected)
            if vp.progress.iscanceled():
                return
            media_url = selected.replace('&amp;', '&')
            available = download == 1
            if not available:
                vp.progress.update(95 if fallback else 75, '[CR]Checking video server[CR]')
                stage = 'media connection'
                available = media_readable(media_url, media_headers)
            if vp.progress.iscanceled():
                return
            if available:
                if fallback:
                    xbmc.log('[Eporner {}] Fallback video server responded'.format(VERSION), xbmc.LOGINFO)
                if media_headers:
                    media_url += '|' + urlencode(media_headers)
                stage = 'Kodi handoff'
                vp.play_from_direct_link(media_url)
                return
            if not fallback:
                xbmc.log('[Eporner {}] MP4 did not open. Requesting fallback MP4.'.format(VERSION),
                         xbmc.LOGWARNING)
        stream_offered = False
        for kind, urls in manifests.items():
            if vp.progress.iscanceled():
                return
            if kind == 'dash' and not xbmc.getCondVisibility('System.AddonIsEnabled(inputstream.adaptive)'):
                if urls:
                    xbmc.log('[Eporner {}] DASH needs InputStream Adaptive enabled'.format(VERSION), xbmc.LOGINFO)
                continue
            label = kind.upper()
            if kind == 'hls' and not urls:
                stage = 'HLS video API'
                target = set_query(endpoint, fallback='false', supportedFormats='hls,mp4')
                data = playback_response(request_html(target, referer=referer, fresh=True, accept=accept))
                urls = manifest_sources(data, kind)
            if not urls:
                xbmc.log('[Eporner {}] No {} manifest supplied'.format(VERSION, label), xbmc.LOGINFO)
                continue
            vp.progress.update(95, '[CR]Trying a {} stream[CR]'.format(label))
            stage = label + ' connection'
            stream_offered = True
            for media_url in dict.fromkeys(urls):
                if vp.progress.iscanceled():
                    return
                available = media_readable(media_url, media_headers, kind)
                if vp.progress.iscanceled():
                    return
                if available:
                    xbmc.log('[Eporner {}] {} manifest opened'.format(VERSION, label), xbmc.LOGINFO)
                    vp.progress.close()
                    stage = 'Kodi {} handoff'.format(label)
                    play_manifest(media_url, name, media_headers, kind)
                    return
        if stream_offered:
            raise ValueError('Could not open an Eporner stream. Please try again shortly.')
        raise ValueError('Unable to play this video. No usable alternate stream was supplied.')
    except (OSError, ValueError, KeyError, TypeError) as error:
        # Log stages without credentials, cookie values or signed stream URLs.
        xbmc.log('[Eporner {}] Playback failed: {}; {}; {}'.format(
            VERSION, mode, stage, type(error).__name__), xbmc.LOGERROR)
        show_error(error)
    finally:
        vp.progress.close()
