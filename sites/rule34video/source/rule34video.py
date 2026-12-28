# -*- coding: utf-8 -*-
"""Rule34 Video custom-site rework, EvelK, 2026-10-28, v1.1.3.

Integrates with Team Cumination's CustomSite and shared KVS player.
Copyright (C) 2026 EvelK. GPL-3.0-or-later; see LICENSE.txt.
"""

import hashlib
import gzip
import json
import os
import re
import secrets
import ssl
import time
import unicodedata
import zlib
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from html.parser import HTMLParser
from http.cookiejar import Cookie, DefaultCookiePolicy, LWPCookieJar
from urllib import parse as urlparse
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, HTTPCookieProcessor, HTTPSHandler, Request, build_opener, urlopen

from resources.lib import utils
from resources.lib.customsite import CustomSite


site = CustomSite('EvelK', 'rule34video')
BASE = 'https://rule34video.com/'
VERSION = '1.1.3'
SESSION_CHECK_TTL = 15
FAVOURITES_URL = BASE + 'my/favourites/videos/'
PLAYLISTS_URL = BASE + 'my/playlists/'
PUBLIC_PLAYLISTS_URL = BASE + 'playlists/'
PLAYLIST_SORTS = [('Recently Updated', 'last_content_date'), ('Most Viewed', 'playlist_viewed'),
                  ('Top Rated', 'rating'), ('Most Commented', 'most_commented'),
                  ('Most Videos', 'total_videos')]
SUBSCRIPTIONS_URL = BASE + 'my/subscriptions/'
SUBSCRIPTION_SORTS = [('Newest', 'post_date'), ('Oldest', 'post_date asc'),
                      ('Most Viewed', 'video_viewed'), ('Top Rated', 'rating'),
                      ('Longest', 'duration'), ('A-Z', 'title')]
_SESSION = None
LETTERS = [('All', '')] + [(c, c) for c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ']
VIDEO_SORTS = [('Newest', 'post_date'), ('Most Viewed', 'video_viewed'),
               ('Top Rated', 'rating'), ('Longest', 'duration'),
               ('Random', 'pseudo_rand')]
CATEGORY_SORTS = [('A-Z', 'title'), ('Most Viewed', 'avg_videos_popularity'),
                  ('Top Rated', 'avg_videos_rating'), ('Most Videos', 'total_videos')]
TAG_GROUPS = [('All Tags', ''), ('Body & Features', 'body'),
              ('Positions & Acts', 'positions'), ('Moments', 'moments'),
              ('Camera', 'camera'), ('Motion', 'motion'), ('Sizes', 'sizes'),
              ('Style & Genre', 'style'), ('Characters', 'characters'),
              ('Categories', 'categories'), ('Other Tags', 'other')]
TYPES = [('All', ''), ('Straight', '2109'), ('Gay', '192'),
         ('Futa', '15'), ('Music', '4747'), ('Iwara', '1821')]
DATES = [('Any Time', ''), ('Past 24 Hours', '1'), ('Past 2 Days', '2'),
         ('Past Week', '3'), ('Past Month', '4'), ('Past 3 Months', '5'),
         ('Past Year', '6')]
DURATIONS = [('Any', ''), ('Under 1 Minute', '0-60'), ('1-5 Minutes', '60-300'),
             ('5-20 Minutes', '300-1200'), ('Over 20 Minutes', '1200-')]
QUALITIES = [('Any', ''), ('HD 720p+', '1'), ('Full HD 1080p+', '2'), ('4K', '3')]
UPLOADERS = [('All', ''), ('Verified', '1'), ('Unverified', '2')]
FILTER_KEYS = ('flag1', 'rd_flag1', 'post_date_from', 'post_date_to',
               'duration_from', 'duration_to', 'is_hd', 'flag2',
               'tag_ids', 'category_ids', 'model_ids', 'temp_skip_items',
               'skip_tags_custom', 'search_query')


class _Node:
    def __init__(self, tag='', attrs=None, parent=None):
        self.tag, self.attrs, self.parent = tag, dict(attrs or []), parent
        self.children = []

    def get(self, name, default=''):
        return self.attrs.get(name, default) or default

    def has(self, cls):
        return cls in self.get('class').split()

    def all(self, tag=None, cls=None, ident=None):
        for node in self.children:
            if isinstance(node, _Node):
                if ((not tag or node.tag == tag) and (not cls or node.has(cls))
                        and (not ident or node.get('id') == ident)):
                    yield node
                for child in node.all(tag, cls, ident):
                    yield child

    def first(self, tag=None, cls=None, ident=None):
        return next(self.all(tag, cls, ident), None)

    def text(self):
        parts = [node.text() if isinstance(node, _Node) else node
                 for node in self.children]
        return re.sub(r'\s+', ' ', ' '.join(parts)).strip()

    def ancestor(self, cls):
        node = self
        while node:
            if node.has(cls):
                return node
            node = node.parent
        return None


class _DOM(HTMLParser):
    VOID = set('area base br col embed hr img input link meta param source track wbr'.split())

    def __init__(self, html):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.root = _Node('root')
        self.current = self.root
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, attrs, self.current)
        self.current.children.append(node)
        if tag not in self.VOID:
            self.current = node

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        node = self.current
        while node is not self.root:
            if node.tag == tag:
                self.current = node.parent
                return
            node = node.parent

    def handle_data(self, data):
        self.current.children.append(data)


def _query(url, values):
    parts = urlparse.urlsplit(url)
    params = dict(urlparse.parse_qsl(parts.query, keep_blank_values=True))
    for key, value in values.items():
        if value is None or value == '':
            params.pop(key, None)
        else:
            params[key] = str(value)
    return urlparse.urlunsplit((parts.scheme, parts.netloc, parts.path,
                               urlparse.urlencode(params), ''))


def _state(url):
    return dict(urlparse.parse_qsl(urlparse.urlsplit(url).query, keep_blank_values=True))


def _first_page(url):
    return _query(url, {key: None for key in _state(url)
                        if key in ('from', 'from_videos', 'from_albums', 'page', 'offset', '_')
                        or key.startswith('from_') or key.startswith('_az_')})


def _absolute(url):
    if not url:
        return ''
    return urlparse.urljoin(BASE, unescape(str(url).strip()))


def _internal(url):
    parts = urlparse.urlsplit(_absolute(url))
    return parts.scheme == 'https' and parts.hostname in ('rule34video.com', 'www.rule34video.com')


class _AccountError(Exception):
    pass


class _SiteCookiePolicy(DefaultCookiePolicy):
    def set_ok(self, cookie, request):
        return _internal(request.full_url) and DefaultCookiePolicy.set_ok(self, cookie, request)

    def return_ok(self, cookie, request):
        return _internal(request.full_url) and DefaultCookiePolicy.return_ok(self, cookie, request)


class _SiteRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, newurl):
        if not _internal(newurl):
            raise _AccountError('The account request redirected outside this site.')
        return HTTPRedirectHandler.redirect_request(self, request, response, code, message, headers, newurl)


def _private_mode(path, mode):
    try:
        os.chmod(path, mode)
    except OSError:
        pass


class _AccountSession:
    """Isolated persistent cookies and browser identity; passwords are never stored."""
    def __init__(self, load=True):
        self.folder = os.path.join(utils.TRANSLATEPATH(utils.profileDir), 'EvelK_rule34video')
        self.cookie_path = os.path.join(self.folder, 'account_cookies.lwp')
        self.meta_path = os.path.join(self.folder, 'account_session.json')
        self.jar = LWPCookieJar(self.cookie_path, policy=_SiteCookiePolicy(
            strict_ns_domain=DefaultCookiePolicy.DomainStrictNonDomain))
        self.ua, self.active = utils.USER_AGENT, False
        self._validation, self._validated_at = None, 0.0
        if load:
            try:
                with open(self.meta_path, 'r', encoding='utf-8') as stream:
                    meta = json.load(stream)
                self.jar.load(ignore_discard=True, ignore_expires=False)
                self.ua = meta.get('user_agent') or self.ua
                self.active = bool(meta.get('active') and len(self.jar))
            except (OSError, ValueError):
                pass
        context = ssl.create_default_context()
        if not context.cert_store_stats().get('x509_ca'):
            try:
                import certifi
                context.load_verify_locations(certifi.where())
            except (ImportError, OSError):
                pass
        self.opener = build_opener(HTTPCookieProcessor(self.jar), _SiteRedirects(),
                                   HTTPSHandler(context=context))

    def csrf_cookie(self):
        for cookie in self.jar:
            if cookie.name == 'csrf_token' and not cookie.is_expired():
                return cookie.value
        token = secrets.token_hex(32)
        self.jar.set_cookie(Cookie(0, 'csrf_token', token, None, False,
                                   'rule34video.com', False, False, '/', True,
                                   True, None, True, None, None, {}, False))
        return token

    def save(self):
        os.makedirs(self.folder, mode=0o700, exist_ok=True)
        _private_mode(self.folder, 0o700)
        cookie_tmp, meta_tmp = self.cookie_path + '.tmp', self.meta_path + '.tmp'
        self.jar.save(cookie_tmp, ignore_discard=True, ignore_expires=True)
        _private_mode(cookie_tmp, 0o600)
        os.replace(cookie_tmp, self.cookie_path)
        with open(meta_tmp, 'w', encoding='utf-8') as stream:
            json.dump({'active': self.active, 'user_agent': self.ua}, stream)
        _private_mode(meta_tmp, 0o600)
        os.replace(meta_tmp, self.meta_path)

    def clear(self):
        self.active = False
        self._validation, self._validated_at = None, 0.0
        self.jar.clear()
        for path in (self.cookie_path, self.meta_path):
            try:
                os.remove(path)
            except OSError:
                pass

    def request(self, url, data=None, json_response=False, headers=None):
        if not _internal(url):
            raise _AccountError('Account requests must use this site over HTTPS.')
        hdr = dict(utils.base_hdrs)
        hdr.update({'User-Agent': self.ua, 'Referer': BASE, 'Cache-Control': 'no-cache',
                    'Accept-Encoding': 'identity'})
        if json_response:
            hdr.update({'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest'})
        if headers:
            hdr.update(headers)
        if data is not None:
            data = urlparse.urlencode(data).encode('utf-8')
            hdr.update({'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
                        'Origin': BASE.rstrip('/')})
        request = Request(url, data=data, headers=hdr)
        try:
            try:
                response = self.opener.open(request, timeout=25)
            except HTTPError as error:
                response = error
            with response:
                raw = response.read(8 * 1024 * 1024)
                encoding = response.headers.get('Content-Encoding', '').lower()
                if encoding == 'gzip':
                    raw = gzip.decompress(raw)
                elif encoding == 'deflate':
                    raw = zlib.decompress(raw)
                body = raw.decode('utf-8', 'replace')
                final_url, status = response.geturl(), response.code
        except (URLError, OSError, zlib.error):
            raise _AccountError('Unable to reach the site. Your saved login has been kept.')
        if not _internal(final_url):
            raise _AccountError('The account request left this site.')
        if self.active:
            try:
                self.save()
            except OSError:
                raise _AccountError('The account session could not be saved. Please check device storage.')
        return body, final_url, status


def _session():
    global _SESSION
    if _SESSION is None:
        _SESSION = _AccountSession()
    return _SESSION


def _logged_in(html):
    root = html if isinstance(html, _Node) else _DOM(html).root
    return any(_internal(a.get('href')) and urlparse.urlsplit(_absolute(a.get('href'))).path == '/logout/'
               for a in root.all('a') if a.get('href'))


def _login_form(root):
    for form in root.all('form'):
        if any(n.get('name') == 'pass' for n in form.all('input')):
            return form
    return None


def _authentication_state(html, final_url, status, root=None):
    """True = authenticated, False = explicitly logged out, None = inconclusive."""
    if status == 401:
        return False
    if (200 <= status < 400 or status == 403) and isinstance(html, str) and html.lstrip().startswith('{'):
        try:
            data = json.loads(html)
            if isinstance(data, dict):
                if data.get('logged_in') is False:
                    return False
                expired = {'not_logged_in', 'login_required', 'session_expired',
                           'invalid_session', 'not_authenticated'}
                if any(isinstance(e, dict) and e.get('code') in expired for e in data.get('errors', [])):
                    return False
        except (ValueError, TypeError):
            pass
    if not 200 <= status < 400:
        return None
    if urlparse.urlsplit(final_url).path.rstrip('/') == '/login':
        return False
    if root is None:
        root = html if isinstance(html, _Node) else _DOM(html).root
    if _logged_in(root):
        return True
    if _login_form(root):
        return False
    if any(_internal(a.get('href')) and urlparse.urlsplit(_absolute(a.get('href'))).path.rstrip('/') == '/login'
           for a in root.all('a') if a.get('href')):
        return False
    return None


def _mark_session(account, result):
    account._validation, account._validated_at = result, time.monotonic()


def _expire_session():
    # Only clear this device. A remote logout could affect another active device.
    account = _session()
    was_active = account.active
    account.clear()
    if was_active:
        _notice('Your saved login has expired or was signed out on another device. Please log in again.')


def _check_session(force=False):
    account = _session()
    if not account.active:
        return False
    checked = vars(account).get('_validated_at', 0.0)
    if not force and checked and 0 <= time.monotonic() - checked < SESSION_CHECK_TTL:
        return vars(account).get('_validation')
    try:
        probe = _query(FAVOURITES_URL, {'_': secrets.token_hex(12)})
        html, final_url, status = account.request(probe, headers={
            'Cache-Control': 'no-cache, no-store', 'Pragma': 'no-cache'})
        result = _authentication_state(html, final_url, status)
        if result is False:
            _expire_session()
            return False
        _mark_session(account, result)
        if result is None:
            _notice('Could not verify your saved login. It has been kept; use Check Login to retry.')
        return result
    except _AccountError:
        _mark_session(account, None)
        _notice('Could not verify your saved login. It has been kept; use Check Login to retry.')
        return None


@site.register()
def CheckLogin(url=BASE):
    # Refreshing Main forces a fresh server check and rebuilds the account menus.
    _navigate('Main', BASE)


def _account_error(data, default):
    if isinstance(data, dict):
        for error in data.get('errors', []):
            if isinstance(error, dict) and error.get('message'):
                return _DOM(str(error['message'])).root.text()[:240]
    return default


def _login():
    global _SESSION
    username = utils.dialog.input('Rule34 Video - Username or Email').strip()
    if not username:
        return False
    gui = utils.xbmcgui
    password = utils.dialog.input('Rule34 Video - Password',
                                  type=getattr(gui, 'INPUT_ALPHANUM', 0),
                                  option=getattr(gui, 'ALPHANUM_HIDE_INPUT', 1))
    if not password:
        return False
    candidate = _AccountSession(load=False)
    try:
        html, final_url, status = candidate.request(BASE + 'login/')
        form = _login_form(_DOM(html).root)
        if status >= 400 or not form:
            raise _AccountError('The login form is unavailable or requires browser verification.')
        fields = {n.get('name'): n.get('value') for n in form.all('input')
                  if n.get('type') == 'hidden' and n.get('name')}
        fields.update({'username': username, 'pass': password, 'remember_me': '1',
                       'action': 'login', 'mode': 'async', 'format': 'json',
                       'csrf_token': candidate.csrf_cookie()})
        action_url = urlparse.urljoin(final_url, form.get('action') or final_url)
        body, _, status = candidate.request(action_url, fields, json_response=True)
        fields['pass'] = ''
        password = ''
        try:
            data = json.loads(body)
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        if status >= 400 or data.get('status') != 'success':
            raise _AccountError(_account_error(data, 'Login failed. Check your details or browser verification.'))
        check, final_url, status = candidate.request(FAVOURITES_URL)
        if _authentication_state(check, final_url, status) is not True:
            raise _AccountError('Login could not be verified. The previous saved session has been kept.')
        candidate.active = True
        _mark_session(candidate, True)
        candidate.save()
        _SESSION = candidate
        _notice('Logged in successfully.')
        return True
    except _AccountError as error:
        _notice(str(error))
        return False
    except OSError:
        _notice('The login session could not be saved on this device.')
        return False
    finally:
        password = ''


@site.register()
def Login(url=BASE + 'login/'):
    if _login():
        utils.xbmc.executebuiltin('Container.Refresh')


@site.register()
def Logout(url=BASE + 'logout/'):
    account = _session()
    try:
        if account.active:
            account.request(BASE + 'logout/')
    except _AccountError:
        pass
    account.clear()
    _notice('Logged out.')
    utils.xbmc.executebuiltin('Container.Refresh')


def _require_account():
    if not _session().active:
        return _login()
    state = _check_session()
    if state is True:
        return True
    if state is None:
        return False
    if _login():
        return True
    _navigate('Main', BASE)
    return False


def _account_document(url):
    if not _require_account():
        return None
    try:
        html, final_url, status = _session().request(url)
        root = _DOM(html).root
        auth = _authentication_state(html, final_url, status, root=root)
        if auth is False:
            _expire_session()
            _navigate('Main', BASE)
            return None
        if status >= 400:
            raise _AccountError('This account page is unavailable. Please try again.')
        if (urlparse.urlsplit(url).path.startswith('/my/')
                and _state(url).get('mode') != 'async' and auth is not True):
            raise _AccountError('The account page could not be verified. No account data was displayed.')
        expected = _state(url).get('block_id', '')
        if _state(url).get('mode') == 'async' and expected:
            blocks = {n.get('id') for n in root.all() if n.get('id').endswith('_items')}
            if blocks and expected + '_items' not in blocks and not root.first(ident=expected):
                raise _AccountError('The account list response could not be verified. No account data was displayed.')
        return root
    except _AccountError as error:
        _notice(str(error))
        return None


def _account_action(url, fields):
    if not _require_account():
        return None
    try:
        account = _session()
        body, final_url, status = account.request(_query(BASE + 'playlist_security.php',
                                                {'_': int(time.time() * 1000)}), json_response=True)
        if _authentication_state(body, final_url, status) is False:
            _expire_session()
            _navigate('Main', BASE)
            return None
        security = json.loads(body)
        if not isinstance(security, dict):
            raise ValueError('Invalid security response')
        token = security.get('csrf_token', '')
        if status >= 400 or not re.fullmatch(r'[a-f0-9]{64}', token):
            raise _AccountError('Your account session could not be verified. Please log in again.')
        payload = dict(fields, mode='async', format='json', csrf_token=account.csrf_cookie())
        parts = urlparse.urlsplit(url)
        target = urlparse.urlunsplit((parts.scheme, parts.netloc, parts.path, '', ''))
        body, final_url, status = account.request(target, payload, json_response=True,
                                           headers={'X-Playlist-CSRF': token})
        if _authentication_state(body, final_url, status) is False:
            _expire_session()
            _navigate('Main', BASE)
            return None
        data = json.loads(body)
        if not isinstance(data, dict):
            raise ValueError('Invalid account response')
        if status >= 400 or data.get('status') != 'success':
            codes = [e.get('code') for e in data.get('errors', []) if isinstance(e, dict)]
            if 'exists' in codes:
                return {'status': 'exists'}
            raise _AccountError(_account_error(data, 'The account change was not accepted. Please try again.'))
        return data
    except (ValueError, TypeError):
        _notice('The site returned an unexpected account response. No change was confirmed.')
    except _AccountError as error:
        _notice(str(error))
    return None


def _get(url, json_response=False, document=False):
    if _session().active and _internal(url):
        try:
            body, final_url, status = _session().request(url, json_response=json_response)
            root = _DOM(body).root if document else None
            if _authentication_state(body, final_url, status, root=root) is False:
                _expire_session()
                return _Node('root') if document else ''
            if status >= 400:
                raise _AccountError('The authenticated page request failed. Please try again.')
            return root if document else body
        except _AccountError as error:
            _notice(str(error))
            return _Node('root') if document else ''
    headers = dict(utils.base_hdrs)
    if json_response:
        headers.update({'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest'})
    html = utils.getHtml(url, BASE, headers=headers)
    if isinstance(html, bytes):
        html = html.decode('utf-8', 'replace')
    html = html or ''
    return _DOM(html).root if document else html


def _document(url):
    return _get(url, document=True)


def _label(options, value, default=None):
    return next((label for label, key in options if str(key) == str(value)),
                default if default is not None else options[0][0])


def _plugin(mode, url, **kwargs):
    values = {'mode': site.get_full_mode(mode), 'url': url}
    values.update(kwargs)
    return utils.addon_sys + '?' + urlparse.urlencode(values)


def _navigate(mode, url):
    utils.xbmc.executebuiltin('Container.Update(' + _plugin(mode, url) + ')')


def _notice(message):
    utils.notify('Rule34 Video', message)


def _icon(name, fallback='img_cat'):
    # Released Cumination versions expose different optional menu icons.
    return getattr(site, name, None) or getattr(site, fallback, None) or site.image


def _control(label, url, section, target):
    site.add_dir(label, url, 'Choose', _icon('img_filters'), section=section,
                 channel=target, Folder=False)


def _async(url, block, params):
    values = {'mode': 'async', 'function': 'get_block', 'block_id': block}
    values.update(params)
    target = _query(url, values)
    # KVS needs an explicit empty section to clear a previous artist letter.
    if 'section' in params and params['section'] == '':
        target += ('&' if '?' in target else '?') + 'section='
    return target


def _pager_params(value):
    result = {}
    for part in value.split(';'):
        # KVS can join several pagination variables with a plus sign.
        for pair in re.split(r'\+(?=[a-zA-Z_]+:)', part):
            if ':' in pair:
                key, val = pair.split(':', 1)
                result[key.strip()] = urlparse.unquote(val.strip())
    return result


def _next_url(root, url):
    for holder in root.all(cls='next'):
        anchor = holder.first('a')
        if not anchor:
            continue
        block = anchor.get('data-block-id')
        if block:
            params = _pager_params(anchor.get('data-parameters'))
            if not any(key == 'from' or key.startswith('from_') for key in params):
                continue
            # Keep explicit filters even when a pager omits them.
            current = _state(url)
            for key in ('sort_by', 'section') + FILTER_KEYS:
                if key in current:
                    params[key] = current[key]
            return _async(url, block, params)
        href = anchor.get('href')
        if href and not href.startswith('#') and _internal(href):
            return _absolute(href)
    return ''


def _number(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _kvs_navigation(root, url):
    """Read the site's actual page bounds and keep the right asynchronous block."""
    state = _state(url)
    next_url = _next_url(root, url)
    keys, active, last, sample = [], 0, 0, None
    for anchor in root.all('a'):
        if not anchor.ancestor('pagination'):
            continue
        params = _pager_params(anchor.get('data-parameters'))
        page_keys = [k for k in params if k == 'from' or k.startswith('from_')]
        if not page_keys:
            continue
        sample = sample or anchor
        keys = keys or page_keys
        page = _number(params[page_keys[0]])
        if anchor.ancestor('active'):
            active = page
        if anchor.text().strip().lower() == 'last' or anchor.ancestor('last'):
            last = max(last, page)
    keys = keys or [next((k for k in _state(next_url) if k == 'from' or k.startswith('from_')), 'from')]
    current = max(1, _number(state.get(keys[0]), active or 1))
    for node in root.all():
        if node.get('data-pages'):
            last = max(last, _number(node.get('data-pages')))
            if keys[0] not in state:
                current = max(1, _number(node.get('data-page'), current))
    if not next_url:
        last = max(last, current)
    info = {'key': keys[0], 'keys': keys, 'current': current, 'last': last,
            'start': 1, 'step': 1}
    if next_url:
        canonical = _query(next_url, {key: current for key in keys})
    elif sample and sample.get('data-block-id'):
        values = _pager_params(sample.get('data-parameters'))
        values.update({key: current for key in keys})
        for key in ('sort_by', 'section') + FILTER_KEYS:
            if key in state:
                values[key] = state[key]
        canonical = _async(url, sample.get('data-block-id'), values)
    else:
        canonical = url
    return canonical, next_url, info


def _character_navigation(root, url, items):
    state = _state(url)
    current = max(1, _number(state.get('page'), 1))
    more = root.first(cls='cs-more')
    total = _number(more.get('data-cs-total')) if more else 0
    shown = _number(more.get('data-cs-to')) if more else 0
    size = (shown + current - 1) // current if shown else len(items)
    last = (total + size - 1) // size if total and size else 0
    anchor = next((a for a in root.all('a') if 'data-cs-more' in a.attrs), None)
    next_url = ''
    if anchor and _internal(anchor.get('href')):
        next_url = _query(_absolute(anchor.get('href')), {
            key: value for key, value in state.items() if key != 'page'})
    if not next_url:
        last = max(last, current)
    return url, next_url, {'key': 'page', 'current': current, 'last': last,
                           'start': 1, 'step': 1}


def _pagination(url, mode, info, next_url=''):
    if not next_url and info.get('last', 0) <= 1 and info.get('current', 1) <= 1:
        return
    context = json.dumps(info, separators=(',', ':'))
    jump = _plugin('JumpPage', url, channel=mode, section=context)
    current, last = info.get('current', 1), info.get('last', 0)
    label = 'Jump to Page... ({}{})'.format(current, ' of ' + str(last) if last else '')
    site.add_dir(label, url, 'JumpPage', _icon('img_next'), channel=mode,
                 section=context, Folder=False)
    if next_url:
        site.add_dir('Next Page', next_url, mode, _icon('img_next'),
                     contextm=[('Jump to Page', 'RunPlugin(' + jump + ')')])


def _kvs_pagination(root, url, mode):
    current_url, next_url, info = _kvs_navigation(root, url)
    _pagination(current_url, mode, info, next_url)


@site.register()
def JumpPage(url, channel='List', section=''):
    try:
        info = json.loads(section)
    except (ValueError, TypeError):
        return
    current, last = _number(info.get('current'), 1), _number(info.get('last'))
    heading = 'Jump to Page' + (' (1-{})'.format(last) if last else '')
    value = utils.dialog.numeric(0, heading, str(current))
    if not value:
        return
    page = _number(value)
    if page < 1 or (last and page > last):
        _notice('Enter a page from 1 to {}.'.format(last) if last else 'Enter a page of 1 or greater.')
        return
    raw = _number(info.get('start'), 1) + (page - 1) * max(1, _number(info.get('step'), 1))
    keys = info.get('keys') or [info.get('key', 'from')]
    values = {key: raw for key in keys
              if key in ('from', 'page', 'offset') or key.startswith('from_')}
    if values:
        _navigate(channel, _query(url, values))


def _sort_key(name):
    text = unicodedata.normalize('NFKD', name).casefold().strip()
    return ''.join(c for c in text if not unicodedata.combining(c))


def _alphabet_view(url, key, fetch, parse_items, navigation):
    """Seek the selected letter in sorted pages, rather than downloading the directory."""
    state = _state(url)
    letter = state.get('letter', '').upper()
    cache = {}

    def read(page):
        if page not in cache:
            target = _query(url, {key: page})
            root = fetch(target)
            items = parse_items(root)
            cache[page] = (root, items, navigation(root, target, items))
        return cache[page]

    if letter not in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ' or len(letter) != 1:
        page = max(1, _number(state.get(key), 1))
        root, items, (current_url, next_url, info) = read(page)
        return root, items, current_url, next_url, info

    first = _number(state.get('_az_first'))
    end = _number(state.get('_az_last'))
    if state.get('_az_letter') != letter or first < 1 or end < first:
        root, items, (_, _, info) = read(1)
        last = max(1, info.get('last', 0))
        lower, upper = letter.casefold(), chr(ord(letter.casefold()) + 1)
        low, high = 1, last
        while low < high:
            middle = (low + high) // 2
            _, rows, _ = read(middle)
            if rows and _sort_key(rows[-1]['name']) < lower:
                low = middle + 1
            else:
                high = middle
        first = low
        root, items, _ = read(first)
        if not any(_sort_key(item['name']).startswith(lower) for item in items):
            return root, [], url, '', {'key': key, 'current': 1, 'last': 1}
        low, high = first, last + 1
        while low < high:
            middle = (low + high) // 2
            _, rows, _ = read(middle)
            if not rows or _sort_key(rows[0]['name']) >= upper:
                high = middle
            else:
                low = middle + 1
        end = max(first, low - 1)

    page = min(end, max(first, _number(state.get(key), first)))
    root, items, _ = read(page)
    items = [item for item in items if _sort_key(item['name']).startswith(letter.casefold())]
    annotated = _query(url, {key: page, '_az_first': first, '_az_last': end, '_az_letter': letter})
    following = _query(annotated, {key: page + 1}) if page < end else ''
    info = {'key': key, 'current': page - first + 1, 'last': end - first + 1,
            'start': first, 'step': 1}
    return root, items, annotated, following, info


def _image(node):
    img = node.first('img')
    if not img:
        return ''
    for key in ('data-rd-jpg', 'data-rd-src', 'data-original', 'data-src', 'data-lazy-src', 'src'):
        value = img.get(key)
        if value and not value.startswith('data:'):
            return _absolute(value)
    return ''


def _image_extension(data):
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return '.webp'
    if data.startswith(b'\xff\xd8\xff'):
        return '.jpg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return '.png'
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return '.gif'
    return ''


def _thumbnail_stem(url):
    raw_url = url.split('|', 1)[0]
    folder = os.path.join(utils.TRANSLATEPATH(utils.profileDir),
                          'thumbnails', 'EvelK_rule34video')
    return os.path.join(folder, hashlib.sha256(raw_url.encode('utf-8')).hexdigest())


def _cached_thumbnail(url):
    try:
        stem = _thumbnail_stem(url)
        now = time.time()
        for suffix in ('.jpg', '.webp', '.png', '.gif'):
            path = stem + suffix
            if os.path.isfile(path) and os.path.getsize(path) > 0:
                if now - os.path.getmtime(path) < 14 * 86400:
                    return path
    except (OSError, ValueError):
        pass
    return ''


def _thumbnail(url):
    """Use content signatures, safe filenames, and a persistent per-site cache."""
    if not url:
        return site.image
    cached = _cached_thumbnail(url)
    if cached:
        return cached
    raw_url = url.split('|', 1)[0]
    agent = _session().ua if _session().active else utils.USER_AGENT
    fallback = raw_url + '|' + urlparse.urlencode({
        'Referer': BASE, 'User-Agent': agent})
    tmp = ''
    try:
        stem = _thumbnail_stem(raw_url)
        os.makedirs(os.path.dirname(stem), exist_ok=True)
        headers = dict(utils.base_hdrs)
        headers.update({'Referer': BASE, 'User-Agent': agent,
                        'Accept': 'image/jpeg,image/png,image/webp,image/gif'})
        with urlopen(Request(raw_url, headers=headers), timeout=8) as response:
            data = response.read(4 * 1024 * 1024 + 1)
        suffix = _image_extension(data)
        if not suffix or len(data) > 4 * 1024 * 1024:
            return fallback
        path = stem + suffix
        tmp = path + '.' + str(os.getpid()) + '.tmp'
        with open(tmp, 'wb') as output:
            output.write(data)
        os.replace(tmp, path)
        return path
    except Exception:
        return fallback
    finally:
        if tmp and os.path.isfile(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _thumbnails(items):
    urls = list(dict.fromkeys(item.get('image') for item in items if item.get('image')))
    thumbs, missing = {}, []
    for url in urls:
        cached = _cached_thumbnail(url)
        if cached:
            thumbs[url] = cached
        else:
            missing.append(url)
    if missing:
        with ThreadPoolExecutor(max_workers=min(6, len(missing))) as pool:
            thumbs.update(zip(missing, pool.map(_thumbnail, missing)))
    return thumbs


def _video_scope(root):
    for node in root.all():
        ident = node.get('id')
        if ident.endswith('_items') and 'list_videos' in ident:
            return node.parent
    return root


def _videos(root):
    items, seen = [], set()
    for card in root.all():
        if not (card.get('data-video-card-id') or (card.has('item') and card.has('thumb'))):
            continue
        link = next((a for a in card.all('a')
                     if re.search(r'/videos?/\d+/', a.get('href'))), None)
        if not link or not _internal(link.get('href')):
            continue
        url = _absolute(link.get('href'))
        if url in seen:
            continue
        seen.add(url)
        image = card.first('img')
        title = card.first(cls='thumb_title')
        name = link.get('title') or (image.get('alt') if image else '')
        name = name or (title.text() if title else '') or link.text()
        duration = card.first(cls='time') or card.first(cls='ma-dur')
        duration_text = duration.text() if duration else ''
        match = re.search(r'\b\d{1,3}:\d{2}(?::\d{2})?\b', duration_text)
        seconds = _number(card.get('data-dur'))
        if not seconds and match:
            for part in match.group().split(':'):
                seconds = seconds * 60 + int(part)
        display_duration = match.group() if match else '{}:{:02d}'.format(seconds // 60, seconds % 60) if seconds else ''
        hd = any(n.has('custom-hd') or n.has('custom-4k') for n in card.all())
        items.append({'name': unescape(name).strip(), 'url': url,
                      'image': _image(card), 'duration': display_duration,
                      'seconds': seconds, 'views': _float(card.get('data-views')),
                      'rating': _float(card.get('data-rating')),
                      'quality': ' [COLOR orange]HD[/COLOR]' if hd else ''})
    return items


def _float(value):
    try:
        return float(value)
    except (ValueError, TypeError):
        return 0.0


def _add_videos(root, items=None):
    items = _videos(root) if items is None else items
    thumbs = _thumbnails(items)
    for item in items:
        cm = [('Lookup Info', 'RunPlugin(' + _plugin('LookupInfo', item['url']) + ')'),
              ('Related Videos', 'Container.Update(' + _plugin('Related', item['url']) + ')')]
        site.add_download_link(item['name'], item['url'], 'Playvid',
                               thumbs.get(item['image'], site.image), item['name'],
                               duration=item['duration'], quality=item['quality'], contextm=cm)
    return len(items)


def _add_directories(items, mode):
    thumbs = _thumbnails(items)
    for item in items:
        site.add_dir(item['name'], item['url'], mode,
                     thumbs.get(item.get('image'), site.image), desc=item.get('desc', ''))


def _list(url):
    root = _video_scope(_document(url))
    count = _add_videos(root)
    if count:
        _kvs_pagination(root, url, 'List')
    if not count:
        _notice('No videos found. The page may be unavailable or require browser access.')


@site.register(default_mode=True)
def Main(url=BASE):
    authenticated = _check_session(force=True)
    root = _video_scope(_document(url))
    site.add_dir('Categories', BASE + 'categories/', 'Categories', _icon('img_cat'))
    site.add_dir('Artists', BASE + 'top-model/', 'Artists', _icon('img_models'))
    site.add_dir('Tags', BASE + 'tags/', 'Tags', _icon('img_tags'))
    site.add_dir('Characters', BASE + 'top-characters/', 'Characters', _icon('img_star', 'img_models'))
    site.add_dir('Playlists', PUBLIC_PLAYLISTS_URL, 'PublicPlaylists', _icon('img_movies'))
    site.add_dir('Search', BASE + 'search/', 'Search', _icon('img_search'))
    if authenticated is True and _session().active:
        site.add_dir('Favourites', FAVOURITES_URL, 'Favourites', _icon('img_favorites'))
        site.add_dir('My Playlists', PLAYLISTS_URL, 'Playlists', _icon('img_movies'))
        site.add_dir('Subscriptions', SUBSCRIPTIONS_URL, 'Subscriptions', _icon('img_followed'))
        site.add_dir('Logout', BASE + 'logout/', 'Logout', _icon('img_logout'), Folder=False)
    elif _session().active:
        site.add_dir('Check Login', BASE, 'CheckLogin', _icon('img_login'), Folder=False)
        site.add_dir('Logout', BASE + 'logout/', 'Logout', _icon('img_logout'), Folder=False)
    else:
        site.add_dir('Login', BASE + 'login/', 'Login', _icon('img_login'), Folder=False)
    _control('Sort: ' + _label(VIDEO_SORTS, _state(url).get('sort_by', 'post_date')),
             url, 'videos', 'Main')
    count = _add_videos(root)
    if count:
        _kvs_pagination(root, url, 'List')
    if not count:
        _notice('No videos found. The page may be unavailable or require browser access.')
    utils.eod()


@site.register()
def Favourites(url=FAVOURITES_URL):
    root = _account_document(url)
    if root is not None:
        scope = _video_scope(root)
        count = _add_videos(scope)
        if count:
            _kvs_pagination(scope, url, 'Favourites')
        else:
            _notice('No favourites found.')
    utils.eod()


def _playlists(root):
    scope = root.first(ident='list_playlists_my_created_playlists_items') or root
    items, seen = [], set()
    for card in scope.all():
        if not (card.has('ma-pl') or (card.has('item') and card.get('data-count'))):
            continue
        link = next((a for a in card.all('a') if re.search(r'/(?:my/)?playlists/\d+/', a.get('href'))), None)
        href = card.get('data-url') or (link.get('href') if link else '')
        if not href or not _internal(href) or href in seen:
            continue
        seen.add(href)
        name = card.get('data-title') or (link.get('title') or link.text() if link else '')
        items.append({'name': name, 'url': _absolute(href), 'image': _image(card),
                      'desc': card.get('data-count') + ' videos'})
    return items


def _public_playlist_scope(root):
    expected = root.first(ident='list_playlists_common_playlists_list_items')
    if expected:
        return expected
    return next((node for node in root.all() if 'list_playlists' in node.get('id')
                 and node.get('id').endswith('_items')
                 and 'sidebar' not in node.get('id') and '_my_' not in node.get('id')), None)


def _public_playlists(root):
    scope = _public_playlist_scope(root) or root
    items, seen = [], set()
    for anchor in scope.all('a'):
        href = anchor.get('href')
        if not _internal(href) or not re.match(r'^/playlists/\d+/', urlparse.urlsplit(_absolute(href)).path):
            continue
        href = _absolute(href)
        if href in seen:
            continue
        card = anchor.ancestor('item') or anchor.ancestor('ma-pl') or anchor
        title = card.first(cls='thumb_title') or card.first(cls='title') or card.first(cls='name')
        image = card.first('img')
        name = (card.get('data-title') or anchor.get('title')
                or (title.text() if title else '') or (image.get('alt') if image else '')
                or anchor.text())
        if not name:
            continue
        count = card.first(cls='totalplaylist') or card.first(cls='videos_count')
        description = card.get('data-count') + ' videos' if card.get('data-count') else count.text() if count else ''
        seen.add(href)
        items.append({'name': unescape(name).strip(), 'url': href,
                      'image': _image(card), 'desc': description})
    return items


@site.register()
def PublicPlaylists(url=PUBLIC_PLAYLISTS_URL):
    state = _state(url)
    sort = state.get('sort_by', 'last_content_date')
    block = state.get('block_id', '')
    native_keys = ['from']
    if not block or 'list_playlists' not in block:
        page = _document(_query(url, {'sort_by': sort}))
        scope = _public_playlist_scope(page)
        block = scope.get('id')[:-6] if scope else 'list_playlists_common_playlists_list'
        native_keys = _kvs_navigation(page, url)[2].get('keys', native_keys)
    page_keys = [key for key in state if key == 'from' or key.startswith('from_')]
    values = {key: state[key] for key in page_keys} if page_keys else {key: '1' for key in native_keys}
    values['sort_by'] = sort
    target = _async(url, block, values)
    _control('Sort: ' + _label(PLAYLIST_SORTS, sort), target, 'playlist_sort', 'PublicPlaylists')
    root = _document(target)
    items = _public_playlists(root)
    _add_directories(items, 'List')
    if items:
        _kvs_pagination(root, target, 'PublicPlaylists')
    else:
        _notice('No public playlists found.')
    utils.eod()


@site.register()
def Playlists(url=PLAYLISTS_URL):
    root = _account_document(url)
    if root is not None:
        items = _playlists(root)
        _add_directories(items, 'PlaylistVideos')
        if items:
            _kvs_pagination(root, url, 'Playlists')
        else:
            _notice('No playlists found.')
    utils.eod()


@site.register()
def PlaylistVideos(url):
    root = _account_document(url)
    if root is not None:
        scope = _video_scope(root)
        count = _add_videos(scope)
        if count:
            _kvs_pagination(scope, url, 'PlaylistVideos')
        else:
            _notice('This playlist has no available videos.')
    utils.eod()


def _subscription_members(root):
    scope = next((n for n in root.all() if n.get('id').endswith('_items')
                  and 'subscription' in n.get('id') and 'videos' not in n.get('id')), None)
    scope = scope or root.first(cls='ma') or root
    items, seen = [], set()
    for anchor in scope.all('a'):
        href = anchor.get('href')
        if not _internal(href) or not re.search(r'/(?:members/\d+|models/[^/?#]+)/', href):
            continue
        if anchor.ancestor('ma-nav') or anchor.ancestor('hd-menu') or href in seen:
            continue
        img = anchor.first('img')
        title = anchor.get('title') or (img.get('alt') if img else '') or anchor.text()
        if not title or len(title) > 160:
            continue
        seen.add(href)
        items.append({'name': title, 'url': _absolute(href), 'image': _image(anchor)})
    return items


def _subscription_items(root, state):
    items = _videos(root)
    duration = state.get('sub_duration', '')
    if duration and '-' in duration:
        low, high = duration.split('-', 1)
        minimum, maximum = _number(low), _number(high)
        items = [item for item in items if item['seconds'] >= minimum
                 and (not maximum or item['seconds'] < maximum)]
    sort = state.get('sub_sort', 'post_date')
    if sort == 'title':
        letter = state.get('letter', '').casefold()
        if letter:
            items = [item for item in items if _sort_key(item['name']).startswith(letter)]
        items.sort(key=lambda item: _sort_key(item['name']))
    elif sort in ('video_viewed', 'rating', 'duration'):
        key = {'video_viewed': 'views', 'rating': 'rating', 'duration': 'seconds'}[sort]
        items.sort(key=lambda item: item[key], reverse=True)
    return items


@site.register()
def Subscriptions(url=SUBSCRIPTIONS_URL):
    if not _require_account():
        utils.eod()
        return
    state = _state(url)
    view = state.get('view', 'members')
    _control('View: ' + ('New Videos' if view == 'videos' else 'Members'),
             url, 'subscriptions_view', 'Subscriptions')
    if view != 'videos':
        target = _query(url, dict(mode=None, function=None, block_id=None, view='members',
                                  sub_sort=None, sub_duration=None, sort_by=None,
                                  duration_from=None, duration_to=None, letter=None))
        root = _account_document(target)
        if root is not None:
            items = _subscription_members(root)
            _add_directories(items, 'List')
            if items:
                _kvs_pagination(root, _query(target, {'view': 'members'}), 'Subscriptions')
            else:
                _notice('No subscribed members found.')
        utils.eod()
        return
    sort = state.get('sub_sort', 'post_date')
    duration = state.get('sub_duration', '')
    _control('Sort: ' + _label(SUBSCRIPTION_SORTS, sort), url, 'subscriptions_sort', 'Subscriptions')
    _control('Duration: ' + _label(DURATIONS, duration), url, 'subscriptions_duration', 'Subscriptions')
    if sort == 'title':
        _control('Letter: ' + (state.get('letter') or 'All'), url, 'subscription_letter', 'Subscriptions')
    low, high = duration.split('-', 1) if '-' in duration else ('', '')
    target = _async(_query(url, {'view': None}), 'list_videos_videos_from_my_subscriptions', {
        'sort_by': sort, 'from': state.get('from', '1'),
        'duration_from': low if low != '0' else '', 'duration_to': high})
    alphabet = sort == 'title' and bool(state.get('letter'))
    if alphabet:
        root, _, current, following, info = _alphabet_view(
            target, 'from',
            lambda page_url: _video_scope(_account_document(page_url) or _Node('root')),
            _videos, lambda scope, page_url, items: _kvs_navigation(scope, page_url))
    else:
        root = _account_document(target)
    if root is not None:
        scope = _video_scope(root)
        items = _subscription_items(scope, state)
        _add_videos(scope, items)
        if not alphabet:
            current, following, info = _kvs_navigation(scope, target)
        # The public URL defaults to videos; the add-on intentionally defaults to members.
        current = _query(current, {'view': 'videos'})
        following = _query(following, {'view': 'videos'}) if following else ''
        _pagination(current, 'Subscriptions', info, following)
        if not items:
            _notice('No videos on this page match these subscription filters.')
    utils.eod()


@site.register()
def List(url):
    _control('Sort: ' + _label(VIDEO_SORTS, _state(url).get('sort_by', 'post_date')),
             url, 'videos', 'List')
    if '/search/' in urlparse.urlsplit(url).path:
        site.add_dir('Search Filters', url, 'SearchFilters', _icon('img_filters'), Folder=False)
    _list(url)
    utils.eod()


def _categories(root):
    scope = root.first(ident='list_categories_categories_list_items') or root
    items, seen = [], set()
    for anchor in scope.all('a'):
        href = anchor.get('href')
        if not re.search(r'/categories/[^/?#]+/', href) or not _internal(href):
            continue
        image = anchor.first('img')
        if href in seen:
            continue
        seen.add(href)
        title = anchor.first(cls='thumb_title') or anchor.parent.first(cls='thumb_title')
        name = (image.get('alt') if image else '') or (title.text() if title else anchor.text())
        items.append({'name': name,
                      'url': _absolute(href), 'image': _image(anchor)})
    return items


@site.register()
def Categories(url=BASE + 'categories/'):
    state = _state(url)
    sort = state.get('sort_by', 'total_videos')
    _control('Sort: ' + _label(CATEGORY_SORTS, sort), url, 'categories', 'Categories')
    if sort == 'title':
        _control('Letter: ' + (state.get('letter') or 'All'), url, 'category_letter', 'Categories')
    request_url = _async(url, 'list_categories_categories_list',
                         {'sort_by': sort, 'from': state.get('from', '1')})
    if sort == 'title' and state.get('letter'):
        root, items, current_url, next_url, info = _alphabet_view(
            request_url, 'from', _document, _categories,
            lambda root, url, items: _kvs_navigation(root, url))
    else:
        root = _document(request_url)
        items = _categories(root)
        current_url, next_url, info = _kvs_navigation(root, request_url)
    _add_directories(items, 'List')
    if items:
        _pagination(current_url, 'Categories', info, next_url)
    if not items:
        _notice('No categories found.')
    utils.eod()


def _artists(root):
    # Use the page's Top Artists box, excluding the general Artists directory.
    headings = [h for h in root.all('h2') if h.text().strip().lower() == 'top artists']
    scope = headings[-1].parent.parent if headings else None
    items, seen = [], set()
    if not scope:
        return items
    for anchor in scope.all('a'):
        href = anchor.get('href')
        if '/models/' not in href or not _internal(href) or href in seen:
            continue
        name = anchor.first(cls='name')
        img = anchor.first('img')
        title = name.text() if name else (img.get('alt') if img else '')
        if title:
            items.append({'name': title, 'url': _absolute(href), 'image': _image(anchor)})
            seen.add(href)
    return items[:10]


def _artist_directory(root):
    scope = root.first(ident='list_models_models_list_items') or root
    items, seen = [], set()
    for anchor in scope.all('a'):
        href = anchor.get('href')
        if '/models/' not in href or not _internal(href) or href in seen:
            continue
        name = anchor.first(cls='name')
        img = anchor.first('img')
        title = name.text() if name else (img.get('alt') if img else '') or anchor.get('title')
        if title:
            seen.add(href)
            items.append({'name': title, 'url': _absolute(href), 'image': _image(anchor)})
    return items


@site.register()
def Artists(url=BASE + 'top-model/'):
    state = _state(url)
    sort = state.get('sort', 'top')
    _control('Sort: ' + ('A-Z' if sort == 'az' else 'Top Artists'), url, 'artists', 'Artists')
    if sort == 'az':
        _control('Letter: ' + (state.get('letter') or 'All'), url, 'artist_letter', 'Artists')
        request_url = _async(url, 'list_models_models_list', {
            'section': state.get('letter', ''), 'sort_by': 'title',
            'from': state.get('from', '1')})
        root = _document(request_url)
        items = _artist_directory(root)
        if state.get('letter'):
            items = [item for item in items
                     if _sort_key(item['name']).startswith(state['letter'].casefold())]
        items.sort(key=lambda item: item['name'].casefold())
    else:
        items = _artists(_document(BASE + 'top-model/'))
    _add_directories(items, 'List')
    if sort == 'az' and items:
        _kvs_pagination(root, request_url, 'Artists')
    if not items:
        _notice('No artists found for this selection.')
    utils.eod()


def _tag_request(url):
    state = _state(url)
    group = state.get('g', '')
    params = {'action': 'tags', 'view': 'group' if group else 'popular', 'g': group,
              'offset': state.get('offset', '0'), 'limit': '100' if group else '50'}
    if state.get('sort') == 'az':
        params.update({'sort': 'az', 'letter': state.get('letter', '')})
    return _query(BASE + 'tag_wiki.php', params)


def _tag_items(data):
    items, seen = [], set()
    for item in data.get('items', []):
        href = _absolute(item.get('url', ''))
        if not item.get('url') or not _internal(href) or href in seen:
            continue
        seen.add(href)
        name = unescape(str(item.get('n') or item.get('name') or '')).strip()
        count = item.get('v', item.get('count', ''))
        if name:
            label = '{} ({:,} videos)'.format(name, int(count)) if str(count).isdigit() else name
            items.append({'name': label, 'url': href, 'desc': unescape(str(item.get('s') or ''))})
    return items


def _html_tags(root):
    items = []
    for row in root.all(cls='twt-row'):
        anchor = row.first('a', cls='twt-row__n')
        if anchor and _internal(anchor.get('href')):
            count = row.first(cls='twt-row__v')
            items.append({'name': anchor.text() + (' (' + count.text() + ')' if count else ''),
                          'url': _absolute(anchor.get('href')), 'desc': ''})
    more = root.first(ident='twt-more')
    next_offset = more.get('data-twt-offset') if more and 'hidden' not in more.attrs else ''
    return items, next_offset


@site.register()
def Tags(url=BASE + 'tags/'):
    state = _state(url)
    _control('Sort: ' + ('A-Z' if state.get('sort') == 'az' else 'Most Used'),
             url, 'tag_sort', 'Tags')
    _control('Group: ' + _label(TAG_GROUPS, state.get('g', '')), url, 'tag_group', 'Tags')
    if state.get('sort') == 'az':
        _control('Letter: ' + (state.get('letter') or 'All'), url, 'tag_letter', 'Tags')
    items, next_offset, total = [], '', 0
    limit = 100 if state.get('g') else 50
    try:
        data = json.loads(_get(_tag_request(url), json_response=True))
        if not isinstance(data, dict) or data.get('status') != 'ok':
            raise ValueError('Tag API did not return a list')
        items = _tag_items(data)
        offset = int(state.get('offset', '0'))
        received = len(data.get('items', []))
        total = int(data.get('total', offset + received))
        if received and offset + received < total:
            next_offset = str(offset + received)
    except (ValueError, TypeError, KeyError):
        # The server-rendered first page remains usable if the API is unavailable.
        if not state.get('offset') and state.get('sort') != 'az':
            root = _document(_query(BASE + 'tags/', {'g': state.get('g', '')}))
            items, next_offset = _html_tags(root)
            listing = root.first(ident='twt-list')
            total = _number(listing.get('data-twt-total')) if listing else 0
    for item in items:
        site.add_dir(item['name'], item['url'], 'List', _icon('img_tags'), desc=item.get('desc', ''))
    if items:
        info = {'key': 'offset', 'current': _number(state.get('offset')) // limit + 1,
                'last': (total + limit - 1) // limit if total else 0,
                'start': 0, 'step': limit}
        _pagination(url, 'Tags', info, _query(url, {'offset': next_offset}) if next_offset else '')
    if not items:
        _notice('No tags found for these filters.')
    utils.eod()


def _characters(root):
    items, seen = [], set()
    for card in root.all(cls='cs-card'):
        anchor = card.first('a', cls='cs-fr')
        if not anchor or not _internal(anchor.get('href')):
            continue
        href = _absolute(anchor.get('href'))
        if href in seen:
            continue
        seen.add(href)
        meta = card.first(cls='cs-card__m')
        items.append({'name': anchor.text(), 'url': href, 'image': _image(card),
                      'mode': 'Characters', 'desc': meta.text() if meta else ''})
    if items:
        return items
    # A franchise page uses a ranked character list, linking directly to video tags.
    for row in root.all(cls='cs-row'):
        links = ([row] if row.tag == 'a' else []) + list(row.all('a'))
        anchor = next((a for a in links if '/tags/' in a.get('href') and _internal(a.get('href'))), None)
        if not anchor:
            continue
        href = _absolute(anchor.get('href'))
        if href in seen:
            continue
        seen.add(href)
        name = row.first(cls='cs-row__n') or row.first(cls='cs-row__n2')
        img = row.first('img')
        title = name.text() if name else (img.get('alt') if img else '') or anchor.text()
        items.append({'name': title, 'url': href, 'image': _image(row),
                      'mode': 'List', 'desc': ''})
    return items


@site.register()
def Characters(url=BASE + 'top-characters/'):
    state = _state(url)
    _control('Sort: ' + ('A-Z' if state.get('sort') == 'az' else 'Biggest'),
             url, 'characters', 'Characters')
    if state.get('sort') == 'az':
        _control('Letter: ' + (state.get('letter') or 'All'), url, 'character_letter', 'Characters')
    if state.get('sort') == 'az' and state.get('letter'):
        root, items, current_url, next_url, info = _alphabet_view(
            url, 'page', _document, _characters, _character_navigation)
    else:
        root = _document(url)
        items = _characters(root)
        current_url, next_url, info = _character_navigation(root, url, items)
    thumbs = _thumbnails(items)
    for item in items:
        site.add_dir(item['name'], item['url'], item['mode'],
                     thumbs.get(item['image'], site.image), desc=item['desc'])
    if items:
        _pagination(current_url, 'Characters', info, next_url)
    if not items:
        _notice('No characters found.')
    utils.eod()


@site.register()
def Choose(url, section='videos', channel='List'):
    choices = {
        'videos': (VIDEO_SORTS, 'sort_by', 'post_date'),
        'categories': (CATEGORY_SORTS, 'sort_by', 'total_videos'),
        'artists': ([('Top Artists', 'top'), ('A-Z', 'az')], 'sort', 'top'),
        'characters': ([('Biggest', ''), ('A-Z', 'az')], 'sort', ''),
        'tag_sort': ([('Most Used', ''), ('A-Z', 'az')], 'sort', ''),
        'tag_group': (TAG_GROUPS, 'g', ''),
        'tag_letter': (LETTERS + [('#', '#')], 'letter', ''),
        'category_letter': (LETTERS, 'letter', ''),
        'artist_letter': (LETTERS, 'letter', ''),
        'character_letter': (LETTERS, 'letter', ''),
        'playlist_sort': (PLAYLIST_SORTS, 'sort_by', 'last_content_date'),
        'subscriptions_view': ([('Members', 'members'), ('New Videos', 'videos')], 'view', 'members'),
        'subscriptions_sort': (SUBSCRIPTION_SORTS, 'sub_sort', 'post_date'),
        'subscriptions_duration': (DURATIONS, 'sub_duration', ''),
        'subscription_letter': (LETTERS, 'letter', '')}
    if section not in choices:
        return
    options, key, default = choices[section]
    value = _state(url).get(key, default)
    selected = next((i for i, pair in enumerate(options) if pair[1] == value), 0)
    index = utils.dialog.select('Rule34 Video', [p[0] for p in options], preselect=selected)
    if index < 0:
        return
    values = {key: options[index][1]}
    if section in ('tag_sort', 'tag_group', 'categories', 'artists', 'characters', 'subscriptions_sort'):
        values['letter'] = None
    if section in ('artists', 'artist_letter'):
        values['section'] = None
    if section == 'playlist_sort':
        values.update({key: '1' for key in _state(url) if key == 'from' or key.startswith('from_')})
    target = _query(_first_page(url), values)
    # KVS sorting is requested through the same block on page one.
    if section == 'videos' and channel != 'Main':
        block = _state(url).get('block_id')
        if block:
            target = _async(target, block, {'from': '1'})
    _navigate(channel, target)


@site.register()
def Search(url=BASE + 'search/', keyword=None):
    if not keyword:
        site.search_dir(url, 'Search')
        return
    title = urlparse.quote(re.sub(r'\s+', '-', str(keyword).strip()), safe='-')
    target = _query(BASE + 'search/' + title + '/', _state(url))
    List(target)


@site.register()
def SearchFilters(url):
    # URL-scoped choices preserve each search when moving between pages and back.
    state = _state(url)
    fields = [('Sort', 'sort_by', VIDEO_SORTS, 'post_date'),
              ('Type', 'flag1', TYPES, ''), ('Date Added', 'post_date_from', DATES, ''),
              ('Duration', 'duration', DURATIONS, ''), ('Quality', 'is_hd', QUALITIES, ''),
              ('Uploaders', 'flag2', UPLOADERS, '')]
    if state.get('duration_from') or state.get('duration_to'):
        state['duration'] = state.get('duration_from', '0') + '-' + state.get('duration_to', '')
    while True:
        labels = ['Apply Filters']
        labels.extend(name + ': ' + _label(options, state.get(key, default))
                      for name, key, options, default in fields)
        labels.append('Reset Filters')
        choice = utils.dialog.select('Search Filters', labels)
        if choice < 0:
            return
        if choice == len(labels) - 1:
            for key in FILTER_KEYS + ('duration', 'sort_by'):
                state.pop(key, None)
            continue
        if choice == 0:
            duration = state.pop('duration', '')
            low, high = duration.split('-', 1) if '-' in duration else ('', '')
            state['duration_from'], state['duration_to'] = low if low != '0' else '', high
            state.pop('rd_flag1', None)
            state.pop('post_date_to', None)
            updates = {key: state.get(key) for key in FILTER_KEYS + ('sort_by',)}
            target = _query(_first_page(url), updates)
            block = state.get('block_id')
            if block:
                target = _async(target, block, {'from': '1'})
            _navigate('List', target)
            return
        name, key, options, default = fields[choice - 1]
        selected = next((i for i, pair in enumerate(options)
                         if pair[1] == state.get(key, default)), 0)
        index = utils.dialog.select(name, [pair[0] for pair in options], preselect=selected)
        if index >= 0:
            state[key] = options[index][1]


def _metadata(root):
    scope = root.first(ident='tab_video_info') or root.first(cls='vp-credits') or root
    groups = {key: [] for key in ('Artist', 'Uploaded By', 'Characters', 'Categories', 'Tags')}
    seen = set()
    for anchor in scope.all('a'):
        href = anchor.get('href')
        if not _internal(href):
            continue
        path = urlparse.urlsplit(_absolute(href)).path
        group = None
        if path.startswith('/models/'):
            group = 'Artist'
        elif path.startswith('/members/'):
            group = 'Uploaded By'
        elif path.startswith('/categories/'):
            group = 'Categories'
        elif path.startswith('/tags/') and anchor.has('tag_item'):
            group = 'Characters' if anchor.ancestor('vp-group--characters') else 'Tags'
        if not group or (group, href) in seen:
            continue
        img = anchor.first('img')
        name = anchor.text() or (img.get('alt') if img else '')
        if not name:
            continue
        seen.add((group, href))
        groups[group].append((unescape(name).strip(), _absolute(href)))
    return groups


def _visible(node):
    while node:
        if node.has('hidden') or 'hidden' in node.attrs or 'display:none' in node.get('style').replace(' ', ''):
            return False
        node = node.parent
    return True


@site.register()
def AddFavourite(url):
    root = _account_document(url)
    if root is None:
        return
    match = re.search(r'/videos?/(\d+)/', urlparse.urlsplit(url).path)
    video_id = match.group(1) if match else ''
    for anchor in root.all('a'):
        if anchor.get('data-video-id') == video_id and anchor.get('data-fav-type') == '0':
            if anchor.has('delete') and _visible(anchor) and anchor.get('aria-pressed') == 'true':
                _notice('This video is already in your account favourites.')
                return
    if not video_id:
        _notice('The video ID could not be found.')
        return
    result = _account_action(url, {'action': 'add_to_favourites', 'video_id': video_id, 'fav_type': '0'})
    if result:
        _notice('Already in your account favourites.' if result.get('status') == 'exists'
                else 'Added to your account favourites.')


@site.register()
def Subscribe(url):
    root = _account_document(url)
    if root is None:
        return
    path = urlparse.urlsplit(url).path
    kind = 'user' if path.startswith('/members/') else 'model' if path.startswith('/models/') else ''
    if not kind:
        _notice('This page does not have a supported subscription type.')
        return
    member = re.search(r'/members/(\d+)/', path)
    expected_id = member.group(1) if member else ''
    controls = [n for n in root.all() if n.get('data-subscribe-to') == kind
                and n.get('data-id').isdigit() and (not expected_id or n.get('data-id') == expected_id)]
    unsubscribe = [n for n in root.all() if n.get('data-unsubscribe-to') == kind
                   and (not expected_id or n.get('data-id') == expected_id) and _visible(n)]
    control = next((n for n in controls if _visible(n)), None)
    if not control and unsubscribe:
        _notice('You are already subscribed to this ' + ('member.' if kind == 'user' else 'artist.'))
        return
    if not control:
        _notice('The Subscribe control could not be found on this page.')
        return
    result = _account_action(url, {'action': 'subscribe', 'subscribe_' + kind + '_id': control.get('data-id')})
    if result:
        _notice('Already subscribed.' if result.get('status') == 'exists'
                else 'Subscribed to this ' + ('member.' if kind == 'user' else 'artist.'))


@site.register()
def LookupInfo(url):
    groups = _metadata(_document(url))
    labels, links = ['Add to Favourites'], [('favourite', url)]
    for group, values in groups.items():
        for name, href in values:
            labels.append(group + ' - ' + name)
            links.append((group, href))
    index = utils.dialog.select('Lookup Info', labels)
    if index >= 0:
        group, href = links[index]
        if group == 'favourite':
            AddFavourite(href)
        elif group in ('Artist', 'Uploaded By'):
            choice = utils.dialog.select(group, ['Browse Videos', 'Subscribe'])
            if choice == 0:
                _navigate('List', href)
            elif choice == 1:
                Subscribe(href)
        else:
            _navigate('List', href)


@site.register()
def Related(url):
    root = _document(url)
    scope = root.first(ident='custom_list_videos_related_videos')
    if not scope:
        scope = next((n for n in root.all() if 'related' in n.get('id')
                      and 'list_videos' in n.get('id')), None)
    count = _add_videos(scope) if scope else 0
    if not count:
        _notice('No related videos found.')
    utils.eod()


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    try:
        player.progress.update(25, 'Loading video page')
        # Fetch a fresh page for playback; never reuse saved stream tokens.
        html = _get(url)
        if re.search(r'\bkt_player\s*\(', html) and re.search(r'\bvideo(?:_alt)?_url\s*:', html):
            player.progress.update(60, 'Preparing video')
            if _session().active:
                import inspect
                if 'user_agent' in inspect.signature(player.play_from_kt_player).parameters:
                    player.play_from_kt_player(html, url, user_agent=_session().ua)
                else:
                    player.play_from_kt_player(html, url)
            else:
                player.play_from_kt_player(html, url)
        else:
            player.progress.close()
            _notice('No playable KVS source found on this page.')
    except Exception:
        player.progress.close()
        utils.kodilog('Rule34 Video: playback page could not be prepared')
        _notice('Unable to load this video. Please try again.')
