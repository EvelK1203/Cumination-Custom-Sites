# -*- coding: utf-8 -*-
"""PornOne custom site for Cumination / Kodi 19+.

Reworks Cumination's PornOne integration (Copyright 2015 Whitecream).
Author: EvelK. License: GPL-3.0-or-later.
"""
import copy
import gzip
import json
import os
import re
import sys
import tempfile
from html import unescape
from html.parser import HTMLParser
from http.cookiejar import DefaultCookiePolicy, LWPCookieJar
from urllib.error import HTTPError
from urllib.parse import parse_qsl, quote, unquote, urlencode, urldefrag, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, HTTPCookieProcessor, Request, build_opener

from resources.lib import basics, utils
from resources.lib.customsite import CustomSite

site = CustomSite('EvelK', 'pornone')
BASE = 'https://pornone.com/'
SORTS = [('Front Page', 'selected'), ('Newest', 'newest'), ('Views', 'views'),
         ('Rating', 'rating'), ('Favorites', 'favorites'), ('Comments', 'comments'),
         ('Votes', 'votes'), ('Longest', 'longest')]
TIMES = [('All Time', ''), ('Last Month', 'month'), ('Last Week', 'week'), ('Last 24h', 'today')]
ORIENTATIONS = [('Straight', ''), ('Trans', 'shemale'), ('Gay', 'gay')]
CATALOG_SORTS = [('Popular', 'popular'), ('Views', 'views'), ('# of Videos', 'videos'),
                 ('Subscribed', 'subscribed'), ('Alphabetic', 'alphabetic')]
VOID = set('area base br col embed hr img input link meta param source track wbr'.split())
SUBSCRIPTIONS = [('Users', 'users'), ('Videos', 'videos'), ('Pornstars', 'pornstars')]
PLAYLIST_PAGE_SIZE = 25
_SESSION = None


class Node:
    def __init__(self, tag='', attrs=(), parent=None):
        self.tag, self.attrs, self.parent, self.children = tag, dict(attrs), parent, []

    def get(self, key, default=''):
        return self.attrs.get(key) or default

    def has(self, cls):
        return cls in self.get('class').split()

    def walk(self, tag=None, cls=None):
        for child in self.children:
            if isinstance(child, Node):
                if (tag is None or child.tag == tag) and (cls is None or child.has(cls)):
                    yield child
                for node in child.walk(tag, cls):
                    yield node

    def text(self):
        parts = []
        for child in self.children:
            if isinstance(child, str):
                parts.append(child)
            elif child.tag not in ('script', 'style'):
                parts.append(child.text())
        return ' '.join(' '.join(parts).split())


class Document(HTMLParser):
    """Small standard-library DOM; no optional parser modules needed on Fire TV."""
    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.root = Node('document')
        self.stack = [self.root]
        self.feed(source or '')
        self.close()

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.stack[-1])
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


def _abs(url, base=BASE):
    url = unescape((url or '').strip())
    if not url or url.startswith(('#', 'javascript:', 'data:')):
        return ''
    result = urljoin(base, url)
    return result if urlsplit(result).scheme in ('http', 'https') else ''


def _internal(url):
    return urlsplit(url).hostname in ('pornone.com', 'www.pornone.com')


def _session_url(url):
    parts = urlsplit(url)
    return _internal(url) and parts.scheme == 'https' and not parts.username and not parts.password and parts.port in (None, 443)


def _cookie_destination(url):
    parts = urlsplit(url)
    host = (parts.hostname or '').lower()
    return parts.scheme == 'https' and (host == 'pornone.com' or host.endswith('.pornone.com')) and not parts.username and not parts.password and parts.port in (None, 443)


class SessionError(Exception):
    pass


class LoginRequired(SessionError):
    pass


class SiteCookies(DefaultCookiePolicy):
    def __init__(self):
        super().__init__(strict_ns_domain=DefaultCookiePolicy.DomainStrictNonDomain)

    def set_ok(self, cookie, request):
        domain = cookie.domain.lstrip('.').lower()
        return bool(_session_url(request.full_url) and (domain == 'pornone.com' or domain.endswith('.pornone.com'))
                    and super().set_ok(cookie, request))

    def return_ok(self, cookie, request):
        return bool(_cookie_destination(request.full_url) and super().return_ok(cookie, request))


class SiteRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urljoin(req.full_url, newurl)
        if not _session_url(target):
            raise SessionError('The account request redirected outside PornOne HTTPS.')
        # Cookie headers must be rebuilt by the cookie jar for the destination path.
        redirected = super().redirect_request(req, fp, code, msg, headers, target)
        if redirected is not None:
            redirected.remove_header('Cookie')
        return redirected


def _private_file(path, writer):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix='.pornone-', dir=os.path.dirname(path))
    os.close(handle)
    try:
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        writer(temporary)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


class BrowserSession:
    """Isolated account cookies; credentials are used for login only."""
    def __init__(self, load=True):
        self.directory = os.path.join(basics.profileDir, 'pornone_evelk')
        self.cookie_file = os.path.join(self.directory, 'session.lwp')
        self.account_file = os.path.join(self.directory, 'account.json')
        self.jar = LWPCookieJar(policy=SiteCookies())
        self.account = {}
        self.user_agent = utils.USER_AGENT
        if load:
            try:
                with open(self.account_file, encoding='utf-8') as handle:
                    saved = json.load(handle)
                self.jar.load(self.cookie_file, ignore_discard=True, ignore_expires=False)
                if isinstance(saved, dict) and str(saved.get('id', '')).isdigit() and saved.get('username'):
                    self.account = saved
                    self.user_agent = saved.get('user_agent') or self.user_agent
            except (OSError, ValueError):
                self.account = {}
        self.opener = build_opener(SiteRedirects(), HTTPCookieProcessor(self.jar))

    def active(self):
        return bool(self.account and any(not c.is_expired() and c.domain.lstrip('.').lower() in ('pornone.com', 'www.pornone.com') for c in self.jar))

    def save(self):
        if not self.account:
            return
        self.account['user_agent'] = self.user_agent
        _private_file(self.cookie_file, lambda path: self.jar.save(path, ignore_discard=True, ignore_expires=False))
        def write_account(path):
            with open(path, 'w', encoding='utf-8') as handle:
                json.dump(self.account, handle)
        _private_file(self.account_file, write_account)

    def clear(self):
        self.account = {}
        self.jar.clear()
        for path in (self.account_file, self.cookie_file):
            try:
                os.remove(path)
            except FileNotFoundError:
                pass

    def seed_clearance(self):
        # Reuse Cumination's existing site clearance, without copying account cookies.
        try:
            identity = utils._cf_get_identity('pornone.com')
            self.user_agent = identity.get('user_agent') or self.user_agent
        except (AttributeError, TypeError):
            pass
        for cookie in getattr(utils, 'cj', []):
            if cookie.name in ('cf_clearance', '__cf_bm') and not cookie.is_expired() and cookie.domain.lstrip('.').lower() in ('pornone.com', 'www.pornone.com'):
                self.jar.set_cookie(copy.copy(cookie))

    def request(self, url, data=None, referer=BASE, ajax=False):
        if not _session_url(url):
            raise SessionError('Invalid PornOne account destination.')
        headers = {'User-Agent': self.user_agent, 'Referer': referer, 'Accept': 'application/json, text/html, */*'}
        if ajax:
            headers['X-Requested-With'] = 'XMLHttpRequest'
        encoded = None
        if data is not None:
            encoded = urlencode(data).encode('utf-8')
            headers.update({'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8', 'Origin': BASE.rstrip('/')})
        request = Request(url, data=encoded, headers=headers)
        try:
            response = self.opener.open(request, timeout=30)
        except HTTPError as error:
            if error.code == 401:
                self.clear()
                raise LoginRequired('Your PornOne login has expired.')
            # A 403 can be a temporary challenge. Keep the saved session intact.
            raise SessionError('PornOne returned HTTP ' + str(error.code))
        try:
            final_url = response.geturl()
            if not _session_url(final_url):
                raise SessionError('Invalid account redirect destination.')
            raw = response.read(8 * 1024 * 1024)
            if response.headers.get('Content-Encoding', '').lower() == 'gzip':
                raw = gzip.decompress(raw)
            source = raw.decode(response.headers.get_content_charset() or 'utf-8', 'replace')
        finally:
            response.close()
        if any(marker in source.lower() for marker in ('<title>site unavailable', 'cf-chl-', 'cf_chl_', '<title>just a moment', 'challenge-platform/')):
            raise SessionError('PornOne returned an access challenge. Try again later.')
        if self.account:
            self.save()
        return source, final_url


def _session():
    global _SESSION
    if _SESSION is None:
        _SESSION = BrowserSession()
    return _SESSION


def _js_number(source, name):
    match = re.search(r'\b' + re.escape(name) + r'\s*=\s*[\'\"]?(\d+)\b', source)
    return match.group(1) if match else None


def _identity(source, tree):
    if _js_number(source, 'logged') != '1':
        return {}
    account_id = _js_number(source, 'us')
    for anchor in tree.walk('a'):
        href = _abs(anchor.get('href'))
        match = re.fullmatch(r'/user/([^/]+)/(\d+)/?', urlsplit(href).path)
        if match and _internal(href) and account_id and match.group(2) == account_id:
            return {'id': account_id, 'username': unquote(match.group(1)), 'profile_url': href}
    return {}


def _observe_session(source, tree, final_url, required=False):
    session = _session()
    identity = _identity(source, tree)
    if identity:
        if session.account and identity['id'] != str(session.account['id']):
            session.clear()
            raise LoginRequired('The PornOne account changed. Log in again.')
        session.account.update(identity)
        session.save()
        return
    reported_id = _js_number(source, 'us')
    if _js_number(source, 'logged') == '1' and reported_id and session.account and reported_id != str(session.account['id']):
        session.clear()
        raise LoginRequired('The PornOne account changed. Log in again.')
    expired = _js_number(source, 'logged') == '0' or urlsplit(final_url).path.rstrip('/') == '/login'
    if expired:
        session.clear()
        utils.notify('PornOne', 'Your login has expired. Please log in again.')
        if required:
            raise LoginRequired('Login required.')
    elif required and (_js_number(source, 'logged') != '1' or reported_id != str(session.account.get('id', ''))):
        raise SessionError('Unable to verify the PornOne login on this page.')


def _require_session():
    if not _session().active():
        raise LoginRequired('Log in to PornOne first.')
    _fetch(BASE, fresh=True, require_login=True)
    return _session().account


def _account_url(section, account=None):
    account = account or _session().account
    prefixes = {'favourites': 'favorite', 'playlists': 'playlist', 'users': 'subscriptions',
                'videos': 'allsubscriptions', 'pornstars': 'subscriptions_stars'}
    return BASE + prefixes[section] + '/' + quote(account['username'], safe='') + '/' + str(account['id']) + '/'


def _account_menu(include_views=True):
    session = _session()
    if not include_views:
        site.add_dir('[COLOR white]Login / Renew Session[/COLOR]', BASE + 'login/', 'Login', site.img_login, Folder=False, list_avail=False)
        if session.active():
            site.add_dir('[COLOR white]Logout[/COLOR]', BASE, 'Logout', site.img_logout, Folder=False, list_avail=False)
        return
    if session.active():
        for title, section, icon in [('Favourites (Account)', 'favourites', site.img_favorites),
                                     ('Playlists (Account)', 'playlists', site.img_movies),
                                     ('Subscriptions', 'users', site.img_followed)]:
            site.add_dir('[COLOR white]' + title + '[/COLOR]', _account_url(section), 'Account', icon, section=section)
        site.add_dir('[COLOR white]Logout (' + session.account['username'] + ')[/COLOR]', BASE, 'Logout', site.img_logout, Folder=False, list_avail=False)
    else:
        site.add_dir('[COLOR white]Login[/COLOR]', BASE + 'login/', 'Login', site.img_login, Folder=False, list_avail=False)


@site.register()
def Login(url=None):
    global _SESSION
    username = utils.dialog.input('PornOne username or email', type=0)
    if not username:
        return
    password = utils.dialog.input('PornOne password', type=0, option=1)
    if not password:
        return
    candidate = BrowserSession(load=False)
    try:
        candidate.seed_clearance()
        source, login_url = candidate.request(BASE + 'login/')
        tree = Document(source).root
        form = next((f for f in tree.walk('form') if any(n.get('name') == 'password' for n in f.walk('input'))), None)
        if form is None:
            raise SessionError('The login form was not returned.')
        destination = _abs(form.get('action') or login_url, login_url)
        payload = {n.get('name'): n.get('value') for n in form.walk('input') if n.get('type').lower() == 'hidden' and n.get('name')}
        payload.update({'username': username.strip(), 'password': password})
        candidate.request(destination, data=payload, referer=login_url)
        # A posted form or saved cookie is not proof of authentication.
        source, _ = candidate.request(BASE)
        identity = _identity(source, Document(source).root)
        if not identity or not any(not c.is_expired() for c in candidate.jar):
            raise SessionError('Login was not accepted. Check your credentials or any website verification requirement.')
        candidate.account = identity
        candidate.save()
        _SESSION = candidate
        utils.notify('PornOne', 'Logged in as ' + identity['username'])
        _update('Main', url=BASE)
    except Exception as exc:
        utils.kodilog('PornOne login: ' + type(exc).__name__)
        utils.notify('PornOne', str(exc) if isinstance(exc, SessionError) else 'Login failed. Please try again.')
    finally:
        password = None


@site.register()
def Logout(url=None):
    session = _session()
    try:
        if session.active():
            session.request(BASE + 'logout/')
    except Exception:
        pass
    session.clear()
    utils.notify('PornOne', 'Logged out.')
    _update('Main', url=BASE)


def _plugin(mode, **params):
    params['mode'] = site.get_full_mode(mode)
    return sys.argv[0] + '?' + urlencode(params)


def _update(mode, **params):
    utils.xbmc.executebuiltin('Container.Update(' + _plugin(mode, **params) + ')')


def _query(url, **values):
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.pop('page', None)
    for key, value in values.items():
        if value is None:
            query.pop(key, None)
        else:
            query[key] = str(value)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ''))


def _carry_query(target, current):
    parts = urlsplit(target)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    for key, value in parse_qsl(urlsplit(current).query, keep_blank_values=True):
        if key != 'page' and key not in query:
            query[key] = value
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _fetch(url, fresh=False, referer=BASE, require_login=False):
    url = urldefrag(url)[0]
    if _session().active():
        source, final_url = _session().request(url, referer=referer, ajax='/ajax/' in urlsplit(url).path)
        tree = Document(source).root
        if '/ajax/' not in urlsplit(final_url).path:
            _observe_session(source, tree, final_url, required=require_login)
        return source, tree
    if require_login:
        raise LoginRequired('Log in to PornOne first.')
    getter = getattr(utils, '_getHtml', utils.getHtml) if fresh else utils.getHtml
    source = getter(url, referer) or ''
    if isinstance(source, bytes):
        source = source.decode('utf-8', 'replace')
    if 'Unable to access this site.' in source or '<title>Site Unavailable</title>' in source:
        raise ValueError('PornOne is unavailable. Try again later.')
    return source, Document(source).root


def _label(options, key, default=''):
    return next((label for label, value in options if value == key), default)


def _selection(tree, options, url, kind):
    keys = {value for _, value in options}
    query = dict(parse_qsl(urlsplit(url).query, keep_blank_values=True))
    querykey = 'sort' if kind in ('sort', 'catalog') else 'filter'
    if query.get(querykey) in keys:
        return query[querykey]
    for node in tree.walk(cls='sortmenu'):
        if node.get('data-id') in keys and (node.has('text-light-red') or node.has('active')):
            return node.get('data-id')
    pieces = urlsplit(url).path.strip('/').split('/')
    for piece in reversed(pieces):
        if piece in keys:
            return piece
    return 'popular' if kind == 'catalog' else ('selected' if kind == 'sort' else '')


def _front_route(url):
    allowed = {value for _, value in SORTS + TIMES + ORIENTATIONS}
    return all(x in allowed or x.isdigit() for x in urlsplit(url).path.strip('/').split('/'))


def _orientation(url):
    return next((key for _, key in ORIENTATIONS if key and key in urlsplit(url).path.split('/')), '')


def _offered(tree, key):
    for node in tree.walk():
        if node.has('sortmenu') and node.attrs.get('data-id') == key:
            href = node.get('href')
            if not href:
                match = re.search(r"(?:window\.)?location(?:\.href)?\s*=\s*['\"]([^'\"]+)", node.get('onclick'))
                href = match.group(1) if match else ''
            result = _abs(href)
            if result and _internal(result):
                return result
    return ''


def _filter_url(url, kind, key, tree):
    offered = _offered(tree, key)
    if offered:
        # Search's query and category restrictions survive links generated without them.
        result = _carry_query(offered, url)
        if urlsplit(url).path.strip('/').startswith('search'):
            result = _query(result, **{('sort' if kind == 'sort' else 'filter'): key})
        return result
    if urlsplit(url).path.strip('/').startswith('search'):
        return _query(url, **{('sort' if kind == 'sort' else 'filter'): key})
    # Compatibility fallback for layouts without server-rendered menu links.
    parts = urlsplit(url)
    pieces = parts.path.strip('/').split('/') if parts.path.strip('/') else []
    if pieces and pieces[-1].isdigit() and _front_route(url):
        pieces.pop()
    times = {value for _, value in TIMES if value}
    sorts = {value for _, value in SORTS}
    if pieces and pieces[-1] in times:
        pieces.pop()
    oldsort = _selection(tree, SORTS, url, 'sort')
    oldtime = _selection(tree, TIMES, url, 'time')
    pieces = [p for p in pieces if p not in sorts]
    chosen_sort = key if kind == 'sort' else oldsort
    chosen_time = key if kind == 'time' else oldtime
    if chosen_sort and chosen_sort != 'selected':
        pieces.append(chosen_sort)
    if chosen_time:
        pieces.append(chosen_time)
    return _query(urlunsplit((parts.scheme, parts.netloc, '/' + '/'.join(pieces) + ('/' if pieces else ''), parts.query, '')))


def _image(anchor):
    images = list(anchor.walk('img'))
    images.sort(key=lambda i: (i.has('imgvideo') or i.has('thumbimg'), int(i.get('width', '0')) if i.get('width', '0').isdigit() else 0), reverse=True)
    for img in images:
        src = img.get('data-src') or img.get('data-original') or img.get('data-lazy-src') or img.get('src')
        if img.get('alt').lower() in ('hd video', 'add to', 'rank', 'country flag', 'verified'):
            continue
        if '_files/' in src and img.get('data-path'):
            frame = re.search(r'/(b\d+)', src)
            src = img.get('data-path') + (frame.group(1) if frame else 'b1') + '.jpg'
        image = _abs(src)
        if image and not image.lower().endswith('.svg'):
            return image
    return ''


def _video_cards(tree, related=False):
    roots = list(tree.walk(cls='js-related')) if related else [tree]
    if related and not roots:
        roots = [tree]
    seen, result = set(), []
    for root in roots:
        for anchor in root.walk('a'):
            href = urldefrag(_abs(anchor.get('href')))[0]
            if not href or not _internal(href) or anchor.has('livecam'):
                continue
            if '/shorts/' in urlsplit(href).path.lower():
                continue
            images = list(anchor.walk('img'))
            isvideo = anchor.has('videocard') or any(img.has('imgvideo') for img in images)
            if not isvideo:
                continue
            if not re.search(r'/\d+/?$', urlsplit(href).path):
                continue
            identity = urlsplit(href).path.rstrip('/').split('/')[-1]
            if identity in seen:
                continue
            seen.add(identity)
            titles = list(anchor.walk(cls='videotitle'))
            title = titles[0].text() if titles else ''
            if not title:
                title = next((i.get('alt') for i in images if i.get('alt') and i.get('alt').lower() not in ('hd video', 'add to')), '')
            title = title or anchor.get('title') or 'Video ' + identity
            duration_nodes = list(anchor.walk(cls='durlabel'))
            duration = re.search(r'\d{1,3}:\d{2}(?::\d{2})?', duration_nodes[0].text()) if duration_nodes else None
            quality = 'HD' if any(i.get('alt').lower() == 'hd video' for i in images) else ''
            result.append({'url': href, 'name': title.strip(), 'image': _image(anchor),
                           'duration': duration.group(0) if duration else '', 'quality': quality})
    return result


def _next_url(tree, url):
    for node in tree.walk():
        next_link = 'next' in node.get('rel').split()
        next_button = node.tag == 'a' and (node.get('title').lower() == 'next page' or node.get('aria-label').lower() == 'next page')
        if node.tag in ('link', 'a') and (next_link or next_button):
            target = _abs(node.get('href'), url)
            if target and _internal(target) and urldefrag(target)[0] != urldefrag(url)[0]:
                return _carry_query(target, url)
    # The search UI can render JavaScript page controls instead of hrefs.
    query = dict(parse_qsl(urlsplit(url).query))
    current = int(query.get('page', '1')) if query.get('page', '1').isdigit() else 1
    matches = re.findall(r'/(\d+)/?$', urlsplit(url).path)
    if matches:
        current = int(matches[-1])
    for node in tree.walk():
        match = re.search(r'gosearch\((\d+)\)', node.get('onclick'))
        if match and int(match.group(1)) == current + 1:
            target = _query(url)
            parts = urlsplit(target)
            if matches:
                target = urlunsplit((parts.scheme, parts.netloc, re.sub(r'/\d+/?$', '/', parts.path), parts.query, ''))
            return _query(target, page=current + 1)
    return ''


def _page_links(tree, url):
    links = []
    for node in tree.walk('a'):
        parent = node.parent
        in_pages = False
        for _ in range(5):
            if parent is None:
                break
            if parent.get('aria-label').lower() == 'pagination' or parent.has('pages') or parent.has('pagination'):
                in_pages = True
                break
            parent = parent.parent
        numeric = node.text().isdigit() and (in_pages or node.has('linkage'))
        semantic = any(r in node.get('rel').split() for r in ('next', 'prev', 'first', 'last')) or node.get('title').lower() in ('next page', 'previous page', 'last page', 'first page')
        href = _abs(node.get('href'), url)
        if href and _internal(href) and (numeric or semantic):
            links.append((node, _carry_query(href, url)))
    return links


def _page_current(tree, url):
    query = dict(parse_qsl(urlsplit(url).query))
    if query.get('page', '').isdigit():
        return max(1, int(query['page']))
    for node in tree.walk():
        if node.get('aria-current') == 'page' and node.text().isdigit():
            return max(1, int(node.text()))
    next_url = _next_url(tree, url)
    if next_url:
        next_path = urlsplit(next_url).path
        current_path = urlsplit(url).path
        match = re.search(r'/(\d+)/?$', next_path)
        if match:
            if re.sub(r'\d+/?$', '', next_path).rstrip('/') == current_path.rstrip('/'):
                return 1
            current = re.search(r'/(\d+)/?$', current_path)
            if current:
                return int(current.group(1))
    for node in tree.walk():
        if node.text().isdigit() and (node.has('active') or node.has('selected') or node.get('aria-current') == 'true'):
            return max(1, int(node.text()))
    return 1


def _page_limit(tree, url):
    for node in tree.walk():
        if 'last' in node.get('rel').split() or node.get('title').lower() == 'last page':
            target = _abs(node.get('href'), url)
            query = dict(parse_qsl(urlsplit(target).query))
            if query.get('page', '').isdigit():
                return int(query['page'])
            match = re.search(r'/(\d+)/?$', urlsplit(target).path)
            if match:
                return int(match.group(1))
    return None


def _page_url(tree, url, number):
    links = _page_links(tree, url)
    for _, target in links:
        if 'page' in dict(parse_qsl(urlsplit(target).query)):
            return _query(target, page=number)
    if 'page' in dict(parse_qsl(urlsplit(url).query)):
        return _query(url, page=number)
    template = ''
    for node, target in links:
        if node.text().isdigit() and int(node.text()) >= 2:
            match = re.search(r'/(\d+)/?$', urlsplit(target).path)
            if match and int(match.group(1)) == int(node.text()):
                template = target
                break
    if not template:
        template = _next_url(tree, url)
    if not template:
        template = next((target for node, target in links if 'next' in node.get('rel').split() or node.get('title').lower() == 'next page'), '')
    if template:
        parts = urlsplit(template)
        if 'page' in dict(parse_qsl(parts.query)):
            return _query(template, page=number)
        if re.search(r'/\d+/?$', parts.path):
            path = re.sub(r'/\d+/?$', '/' + str(number) + '/' if number > 1 else '/', parts.path)
            return _carry_query(urlunsplit((parts.scheme, parts.netloc, path, parts.query, '')), url)
    if any('gosearch(' in n.get('onclick') for n in tree.walk()):
        return _query(url, page=number)
    # Last pages can have only a Previous Page link and the current page marker.
    current = _page_current(tree, url)
    if current > 1 and re.search(r'/' + str(current) + r'/?$', urlsplit(url).path):
        parts = urlsplit(url)
        path = re.sub(r'/\d+/?$', '/' + str(number) + '/' if number > 1 else '/', parts.path)
        return urlunsplit((parts.scheme, parts.netloc, path, parts.query, ''))
    raise SessionError('This listing does not expose page navigation.')


def _goto_context(url, mode, section=None, channel=None, page=None):
    return [('Go to Page...', 'RunPlugin(' + _plugin('GoToPage', url=url, section=mode, keyword=section or '',
                                                       channel=channel or '', page=str(page or '')) + ')')]


def _goto_row(url, mode, section=None, channel=None, page=None):
    site.add_dir('[COLOR white]Go to Page...[/COLOR]', url, 'GoToPage', site.img_next, section=mode,
                 keyword=section or '', channel=channel, page=page, Folder=False, list_avail=False)


def _paging(tree, url, mode, section=None, channel=None):
    target = _next_url(tree, url)
    if target:
        site.add_dir('[COLOR white]Next Page...[/COLOR]', target, mode, site.img_next, section=section, channel=channel,
                     contextm=_goto_context(url, mode, section, channel))
    if target or _page_links(tree, url) or any('gosearch(' in n.get('onclick') for n in tree.walk()):
        _goto_row(url, mode, section, channel)


@site.register()
def GoToPage(url, section='Videos', keyword=None, channel=None, page=None):
    try:
        _, tree = _fetch(url, fresh=True, require_login=section in ('Account', 'PlaylistPage'))
        current = _page_current(tree, url)
        maximum = _page_limit(tree, url)
        if section == 'Related':
            current, maximum = int(page or 0) + 1, 6
        elif section == 'Account' and keyword == 'playlist-videos':
            source, tree = _fetch(url, fresh=True, require_login=True)
            record = next((r for r in _playlist_records(source, tree) if r['id'] == str(channel)), {})
            ids = _playlist_ids(record)
            if not ids and record.get('url'):
                detail, detail_tree = _fetch(_abs(record['url']), fresh=True, require_login=True)
                richer = next((r for r in _playlist_records(detail, detail_tree) if r['id'] == str(channel)), {})
                ids = _playlist_ids(richer)
            current, maximum = int(page or 1), (len(ids) + PLAYLIST_PAGE_SIZE - 1) // PLAYLIST_PAGE_SIZE
            if not maximum:
                raise SessionError('Playlist page information is not available.')
        title = 'Go to page (1-' + str(maximum) + ')' if maximum else 'Go to page'
        answer = utils.dialog.input(title, defaultt=str(current), type=2)
        if not answer:
            return
        if not answer.isdigit() or int(answer) < 1 or (maximum and int(answer) > maximum):
            raise SessionError('Enter a valid page number' + (' from 1 to ' + str(maximum) if maximum else '') + '.')
        number = int(answer)
        if section == 'Related':
            _update('Related', url=url, page=number - 1)
        elif section == 'Account' and keyword == 'playlist-videos':
            _update('Account', url=url, section=keyword, channel=channel, page=number)
        else:
            params = {'url': _page_url(tree, url, number)}
            if keyword:
                params['section'] = keyword
            if channel:
                params['channel'] = channel
            if section not in ('Main', 'Videos', 'Catalog', 'Account', 'PlaylistPage'):
                raise SessionError('Invalid page destination.')
            _update(section, **params)
    except SessionError as exc:
        utils.notify('PornOne', str(exc))
    except Exception as exc:
        utils.kodilog('PornOne page selector: ' + type(exc).__name__)
        utils.notify('PornOne', 'Unable to open that page.')


def _add_videos(cards):
    for card in cards:
        cm = [('Lookup Info', 'RunPlugin(' + _plugin('LookupInfo', url=card['url']) + ')'),
              ('Related Videos', 'Container.Update(' + _plugin('Related', url=card['url']) + ')'),
              ('Select Quality', 'RunPlugin(' + _plugin('Playvid', url=card['url'], name=card['name'], quality='ask') + ')')]
        site.add_download_link(card['name'], card['url'], 'Playvid', card['image'] or site.image,
                               card['name'], duration=card['duration'], quality=card['quality'], contextm=cm)


def _filter_row(label, url, section):
    site.add_dir('[COLOR white]' + label + '[/COLOR]', url, 'ChooseFilter', site.img_filters,
                 section=section, Folder=False, list_avail=False)


def _videos(url, top=False):
    try:
        _, tree = _fetch(url)
        if top:
            site.add_dir('[COLOR white]Categories[/COLOR]', BASE + 'categories/', 'Categories', site.img_cat)
            site.add_dir('[COLOR white]Pornstars[/COLOR]', BASE + 'pornstars/', 'Catalog', site.img_star, section='pornstars')
            site.add_dir('[COLOR white]Channels[/COLOR]', BASE + 'channels/', 'Catalog', site.img_channels, section='channels')
            site.add_dir('[COLOR white]Search[/COLOR]', BASE + 'search?q=', 'Search', site.img_search)
            _account_menu()
            _filter_row('Orientation: ' + _label(ORIENTATIONS, _orientation(url)), url, 'orientation')
        sort_label = _label(SORTS, _selection(tree, SORTS, url, 'sort'))
        if sort_label == 'Front Page' and not _front_route(url):
            heading = next((n.text() for n in tree.walk() if n.get('id') == 'sort'), '')
            sort_label = heading or 'Default'
        _filter_row('Sort: ' + sort_label, url, 'sort')
        _filter_row('Time: ' + _label(TIMES, _selection(tree, TIMES, url, 'time')), url, 'time')
        cards = _video_cards(tree)
        _add_videos(cards)
        _paging(tree, url, 'Main' if top else 'Videos')
        if not cards:
            utils.notify('PornOne', 'No videos found for this selection.')
    except Exception as exc:
        utils.kodilog('PornOne listing: ' + str(exc))
        utils.notify('PornOne', 'Unable to load the video listing. Check the Kodi log.')
        if top:
            _account_menu(include_views=False)
    utils.eod()


@site.register(default_mode=True)
def Main(url=BASE):
    _videos(url or BASE, top=True)


@site.register()
def Videos(url):
    _videos(url)


@site.register()
def ChooseFilter(url, section=None):
    try:
        _, tree = _fetch(url)
        if section == 'orientation':
            selected = utils.dialog.select('Orientation', [x[0] for x in ORIENTATIONS])
            if selected < 0:
                return
            sort = _selection(tree, SORTS, url, 'sort')
            period = _selection(tree, TIMES, url, 'time')
            pieces = [ORIENTATIONS[selected][1]]
            if sort != 'selected':
                pieces.append(sort)
            if period:
                pieces.append(period)
            _update('Main', url=BASE + '/'.join(p for p in pieces if p) + ('/' if any(pieces) else ''))
            return
        if section == 'category-letter':
            letters = [('All', '')] + [(c, c) for c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'] + [('#', 'Hash')]
            selected = utils.dialog.select('Categories A-Z', [x[0] for x in letters])
            if selected >= 0:
                _update('Categories', url=BASE + 'categories/' + ('#catg' + letters[selected][1] if letters[selected][1] else ''))
            return
        if section in ('pornstars-letter', 'pornstars-sort', 'channels-sort'):
            catalog = section.split('-')[0]
            if section.endswith('letter'):
                options = [('All', '')] + [(c, c.lower()) for c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ']
                selected = utils.dialog.select('Pornstars A-Z', [x[0] for x in options])
                if selected < 0:
                    return
                target = BASE + 'pornstars/alphabetic/' + (options[selected][1] + '/' if options[selected][1] else '')
            else:
                options = CATALOG_SORTS
                selected = utils.dialog.select(catalog.title() + ' sort', [x[0] for x in options])
                if selected < 0:
                    return
                key = options[selected][1]
                target = _offered(tree, key) or BASE + catalog + '/' + (key + '/' if key != 'popular' else '')
            _update('Catalog', url=target, section=catalog)
            return
        options = SORTS if section == 'sort' else TIMES
        # Front Page is the site's selected feed; other result sets have the seven video sorts.
        if section == 'sort' and not _front_route(url):
            options = SORTS[1:]
        selected = utils.dialog.select('Sort videos' if section == 'sort' else 'Time period', [x[0] for x in options])
        if selected < 0:
            return
        previous_time = _selection(tree, TIMES, url, 'time')
        target = _filter_url(url, section, options[selected][1], tree)
        if section == 'sort' and previous_time:
            _, new_tree = _fetch(target)
            target = _filter_url(target, 'time', previous_time, new_tree)
        _update('Main' if _front_route(target) else 'Videos', url=target)
    except Exception as exc:
        utils.kodilog('PornOne filter: ' + str(exc))
        utils.notify('PornOne', 'Unable to change this filter.')


@site.register()
def Categories(url=BASE + 'categories/'):
    try:
        _, tree = _fetch(url)
        letter = urlsplit(url).fragment.replace('catg', '')
        _filter_row('A-Z: ' + (('#' if letter == 'Hash' else letter) or 'All'), url, 'category-letter')
        root = next((n for n in tree.walk() if letter and n.get('id') == 'catg' + letter), tree if not letter else None)
        seen = set()
        if root is not None:
            for anchor in root.walk('a'):
                images = list(anchor.walk('img'))
                if not images or not (anchor.has('popbop') or images[0].get('alt').startswith('Video category ')):
                    continue
                href = _abs(anchor.get('href'))
                if not href or not _internal(href) or href in seen:
                    continue
                seen.add(href)
                title = images[0].get('alt').replace('Video category ', '').strip() or anchor.text()
                site.add_dir(title, href, 'Videos', _image(anchor) or site.image)
    except Exception as exc:
        utils.kodilog('PornOne categories: ' + str(exc))
        utils.notify('PornOne', 'Unable to load categories.')
    utils.eod()


@site.register()
def Catalog(url, section='pornstars'):
    try:
        _, tree = _fetch(url)
        selected = _selection(tree, CATALOG_SORTS, url, 'catalog')
        _filter_row('Sort: ' + _label(CATALOG_SORTS, selected), url, section + '-sort')
        if section == 'pornstars':
            match = re.search(r'/alphabetic/([a-z])/', urlsplit(url).path)
            _filter_row('A-Z: ' + (match.group(1).upper() if match else 'All'), url, 'pornstars-letter')
        seen = set()
        for anchor in tree.walk('a'):
            href = _abs(anchor.get('href'))
            isstar = re.search(r'-porn-videos-\d+/?$', urlsplit(href).path)
            ischannel = re.search(r'/channel/[^/]+/\d+/?$', urlsplit(href).path)
            if not href or not _internal(href) or href in seen or not list(anchor.walk('img')):
                continue
            if not (isstar if section == 'pornstars' else ischannel):
                continue
            seen.add(href)
            title = anchor.get('title') or next((i.get('alt') for i in anchor.walk('img') if i.get('alt') not in ('country flag', 'Verified', 'rank')), '')
            site.add_dir(title or anchor.text(), href, 'Videos', _image(anchor) or site.image, desc=anchor.text())
        _paging(tree, url, 'Catalog', section=section)
        if not seen:
            utils.notify('PornOne', 'No entries returned for this filter.')
        elif selected == 'popular' and '/subscribed/' in urlsplit(url).path:
            utils.notify('PornOne', 'The site did not apply the Subscribed sort.')
    except Exception as exc:
        utils.kodilog('PornOne catalog: ' + str(exc))
        utils.notify('PornOne', 'Unable to load this catalog.')
    utils.eod()


@site.register()
def Search(url=BASE + 'search?q=', keyword=None):
    if not keyword:
        site.search_dir(url, 'Search')
    else:
        _videos(_query(url, q=keyword))


def _account_target(url, section, account):
    expected = _account_url(section, account)
    # Bookmarks from a previous account must not open that user's account menus.
    if not url or not _session_url(url) or not urlsplit(url).path.startswith(urlsplit(expected).path):
        return expected
    return url


def _playlist_records(source, tree):
    records = {}
    decoder = json.JSONDecoder()
    def collect(value, key=None):
        if isinstance(value, list):
            for item in value:
                collect(item)
        elif isinstance(value, dict):
            ident = str(value.get('id') or key or '')
            if ident.isdigit() and ('title' in value or 'list' in value):
                records.setdefault(ident, {}).update(value)
                records[ident]['id'] = ident
            else:
                for name, item in value.items():
                    if isinstance(item, (dict, list)):
                        collect(item, name)
    for script in tree.walk('script'):
        text = ''.join(c for c in script.children if isinstance(c, str))
        for match in re.finditer(r'\b(?:var\s+|let\s+|const\s+)?lists\s*=\s*', text):
            try:
                value, _ = decoder.raw_decode(text[match.end():].lstrip())
                collect(value)
            except ValueError:
                pass
        for match in re.finditer(r'\blists\[\s*[\'\"]?(\d+)[\'\"]?\s*\]\s*=\s*', text):
            try:
                value, _ = decoder.raw_decode(text[match.end():].lstrip())
                collect(value, match.group(1))
            except ValueError:
                pass
    for node in tree.walk():
        ident = node.get('listid') or node.get('data-playlist-id')
        if not ident.isdigit():
            continue
        item = records.setdefault(ident, {'id': ident})
        title = next((n.text() for n in node.walk(cls='titleh3') if n.text()), '')
        title = title or next((n.get('value') for n in node.walk('input') if n.has('titleinput')), '')
        if title:
            item['title'] = title
        for key in ('data-list', 'data-videoids'):
            if node.get(key):
                item['list'] = node.get(key)
        image = _image(node)
        if image:
            item['image'] = image
        for anchor in node.walk('a'):
            href = _abs(anchor.get('href'))
            if href and _internal(href) and (dict(parse_qsl(urlsplit(href).query)).get('playlist') == ident or re.search(r'/playlists?/[^/]+/\d+', urlsplit(href).path)):
                item.setdefault('url', href)
    return list(records.values())


def _playlist_ids(record):
    value = record.get('list', record.get('videos', ''))
    if isinstance(value, list):
        return [str(v) for v in value if str(v).isdigit()]
    return re.findall(r'\d+', str(value))


def _playlist_cards(value):
    if isinstance(value, dict):
        value = value.get('videos', value.get('data', []))
    cards = []
    for record in value if isinstance(value, list) else []:
        if not isinstance(record, dict):
            continue
        url = _abs(record.get('url', ''))
        if not url or not _internal(url) or '/shorts/' in urlsplit(url).path:
            continue
        title = unescape(str(record.get('title') or record.get('name') or 'Video'))
        duration = str(record.get('duration') or record.get('time') or '')
        if duration.isdigit():
            seconds = int(duration)
            duration = '{}:{:02d}'.format(seconds // 60, seconds % 60)
        if not re.fullmatch(r'\d{1,3}:\d{2}(?::\d{2})?', duration):
            duration = ''
        cards.append({'url': url, 'name': title, 'image': _abs(record.get('thumbsmall') or record.get('thumb') or record.get('image') or ''),
                      'duration': duration, 'quality': 'HD' if str(record.get('hd', '')).lower() in ('1', 'true', 'hd') else ''})
    return cards


def _subscription_entries(tree, section, account_id):
    result, seen = [], set()
    for anchor in tree.walk('a'):
        href = _abs(anchor.get('href'))
        if not href or not _internal(href) or (not list(anchor.walk('img')) and not anchor.text()):
            continue
        path = urlsplit(href).path
        if section == 'pornstars':
            match = re.search(r'-porn-videos-\d+/?$', path)
            destination = href
            fallback = ''
        else:
            match = re.fullmatch(r'/(?:submitted|user)/([^/]+)/(\d+)/?', path)
            if match and match.group(2) == str(account_id):
                continue
            destination = BASE + 'submitted/' + match.group(1) + '/' + match.group(2) + '/' if match else ''
            fallback = unquote(match.group(1)) if match else ''
        if not match or destination in seen:
            continue
        seen.add(destination)
        title = anchor.get('title') or next((i.get('alt') for i in anchor.walk('img') if i.get('alt').lower() not in ('avatar', 'country flag', 'rank', 'verified')), '')
        title = title or fallback or anchor.text()
        result.append((title, destination, _image(anchor)))
    return result


@site.register()
def ChooseSubscription(url=None, section=None):
    try:
        account = _require_session()
        chosen = utils.dialog.select('Subscriptions', [label for label, _ in SUBSCRIPTIONS])
        if chosen >= 0:
            kind = SUBSCRIPTIONS[chosen][1]
            _update('Account', url=_account_url(kind, account), section=kind)
    except SessionError as exc:
        utils.notify('PornOne', str(exc))


@site.register()
def Account(url=None, section='favourites', channel=None, page=None):
    try:
        account = _require_session()
        if section == 'playlist-videos':
            url = _account_target(url, 'playlists', account)
        else:
            url = _account_target(url, section, account)
        source, tree = _fetch(url, fresh=True, require_login=True)
        if section in ('users', 'videos', 'pornstars'):
            label = _label(SUBSCRIPTIONS, section)
            site.add_dir('[COLOR white]Subscriptions: ' + label + '[/COLOR]', url, 'ChooseSubscription', site.img_filters,
                         section=section, Folder=False, list_avail=False)
        if section == 'playlists':
            records = _playlist_records(source, tree)
            for record in records:
                title = unescape(str(record.get('title') or 'Playlist ' + record['id']))
                count = record.get('status')
                desc = str(count) + ' videos' if count is not None else ''
                image = _abs(record.get('image') or record.get('thumbsmall') or record.get('thumb') or '')
                site.add_dir(title, url, 'Account', image or site.image,
                             section='playlist-videos', channel=record['id'], desc=desc)
            _paging(tree, url, 'Account', section=section)
            if not records:
                utils.notify('PornOne', 'No playlists in this account.')
        elif section == 'playlist-videos':
            record = next((r for r in _playlist_records(source, tree) if r['id'] == str(channel)), None)
            ids = _playlist_ids(record or {})
            playlist_tree, playlist_url = tree, url
            if not ids:
                target = _abs((record or {}).get('url', ''))
                if target:
                    detail, playlist_tree = _fetch(target, fresh=True, require_login=True)
                    playlist_url = target
                    richer = next((r for r in _playlist_records(detail, playlist_tree) if r['id'] == str(channel)), None)
                    ids = _playlist_ids(richer or {})
            if ids:
                current = max(1, int(page or 1))
                maximum = (len(ids) + PLAYLIST_PAGE_SIZE - 1) // PLAYLIST_PAGE_SIZE
                if current > maximum:
                    raise SessionError('That playlist page does not exist.')
                batch = ids[(current - 1) * PLAYLIST_PAGE_SIZE:current * PLAYLIST_PAGE_SIZE]
                target = BASE + 'ajax/videoget.php?' + urlencode({'jsplaylist': ','.join(batch), 'lang_id': '1', 'lang_name': 'en'})
                response, _ = _session().request(target, referer=url, ajax=True)
                cards = _playlist_cards(json.loads(response))
                _add_videos(cards)
                if current < maximum:
                    site.add_dir('[COLOR white]Next Page...[/COLOR]', url, 'Account', site.img_next,
                                 section=section, channel=channel, page=current + 1,
                                 contextm=_goto_context(url, 'Account', section, channel, current))
                if maximum > 1:
                    _goto_row(url, 'Account', section, channel, current)
            else:
                if playlist_url != url and not list(playlist_tree.walk('video')):
                    _add_videos(_video_cards(playlist_tree))
                    _paging(playlist_tree, playlist_url, 'PlaylistPage')
                else:
                    utils.notify('PornOne', 'This playlist contains no available videos.')
        else:
            cards = _video_cards(tree)
            entries = _subscription_entries(tree, section, account['id']) if section in ('users', 'pornstars') else []
            for title, destination, image in entries:
                site.add_dir(title, destination, 'Videos', image or site.image)
            _add_videos(cards)
            _paging(tree, url, 'Account', section=section)
            if not cards and not entries:
                utils.notify('PornOne', 'No items in this account view.')
    except SessionError as exc:
        utils.notify('PornOne', str(exc))
    except Exception as exc:
        utils.kodilog('PornOne account view: ' + type(exc).__name__)
        utils.notify('PornOne', 'Unable to load this account view.')
    utils.eod()


@site.register()
def PlaylistPage(url):
    try:
        _require_session()
        _, tree = _fetch(url, fresh=True, require_login=True)
        _add_videos(_video_cards(tree))
        _paging(tree, url, 'PlaylistPage')
    except SessionError as exc:
        utils.notify('PornOne', str(exc))
    utils.eod()


def _video_state(source, tree, url):
    match = re.search(r'/(\d+)/?$', urlsplit(url).path)
    video_id = _js_number(source, 'video') or (match.group(1) if match else '')
    uploader = _js_number(source, 'uploaderid')
    if not uploader:
        groups = dict(_lookup(tree))
        if groups['Uploaded By']:
            match = re.search(r'/(\d+)/?$', urlsplit(groups['Uploaded By'][0][1]).path)
            uploader = match.group(1) if match else ''
    subscribed = None
    if uploader:
        match = re.search(r'\bsubusers\[\s*[\'\"]?' + re.escape(uploader) + r'[\'\"]?\s*\]\s*=\s*\{\s*[\'\"]?subscribed[\'\"]?\s*:\s*(\d+)', source)
        subscribed = match.group(1) if match else None
    return {'video': video_id, 'uploader': uploader, 'favorited': _js_number(source, 'favorited'),
            'subscribed': subscribed or _js_number(source, 'subscribed')}


@site.register()
def AccountAction(url, section='favorite', channel='add'):
    try:
        _require_session()
        source, tree = _fetch(url, fresh=True, require_login=True)
        state = _video_state(source, tree, url)
        if section not in ('favorite', 'subscribe') or channel not in ('add', 'remove'):
            raise SessionError('Invalid account action.')
        remove = 1 if channel == 'remove' else 0
        if section == 'favorite':
            if not state['video']:
                raise SessionError('The video ID was not found.')
            payload = {'video': state['video'], 'remove': remove}
            destination = BASE + 'ajax/favorite.php'
        else:
            if not state['uploader']:
                raise SessionError('The uploader ID was not found.')
            payload = {'userid': state['uploader'], 'remove': remove}
            destination = BASE + 'ajax/subscribe.php'
        response, _ = _session().request(destination, data=payload, referer=url, ajax=True)
        if response.lstrip('\ufeff').strip() != 'ok':
            # Revalidate, but never replay a mutation after an uncertain response.
            _require_session()
            raise SessionError('PornOne did not confirm the account change. Check the website before trying again.')
        if section == 'favorite':
            message = 'Removed from your PornOne favourites.' if remove else 'Added to your PornOne favourites.'
        else:
            message = 'Unsubscribed from the uploader.' if remove else 'Subscribed to the uploader.'
        utils.notify('PornOne', message)
        utils.xbmc.executebuiltin('Container.Refresh')
    except SessionError as exc:
        utils.notify('PornOne', str(exc))
    except Exception as exc:
        utils.kodilog('PornOne account action: ' + type(exc).__name__)
        utils.notify('PornOne', 'The account change could not be confirmed. Check the website before trying again.')


def _lookup(tree):
    groups = [('Uploaded By', []), ('Categories', []), ('Tags', []), ('Pornstars', [])]
    for anchor in tree.walk('a'):
        href = _abs(anchor.get('href'))
        if not href or not _internal(href):
            continue
        ident = anchor.get('id')
        group = None
        if '/submitted/' in urlsplit(href).path:
            group = 0
        elif re.fullmatch(r'cat\d+', ident):
            group = 1
        elif re.fullmatch(r'tag\d+', ident):
            group = 2
        elif re.fullmatch(r'(?:star|pornstar|porn)\d+', ident) or re.search(r'-porn-videos-\d+/?$', urlsplit(href).path):
            group = 3
        if group is None:
            parent = anchor.parent
            for _ in range(3):
                if parent is None:
                    break
                labels = [c.text().strip() for c in parent.children if isinstance(c, Node) and c.tag == 'span']
                if 'Pornstars' in labels:
                    group = 3
                    break
                parent = parent.parent
        title = anchor.text().strip(' ,')
        if group is not None and title and (title, href) not in groups[group][1]:
            groups[group][1].append((title, href))
    return groups


@site.register()
def LookupInfo(url):
    try:
        source, tree = _fetch(url, fresh=_session().active())
        rows, destinations = [], []
        if _session().active():
            state = _video_state(source, tree, url)
            rows.append('[B][COLOR white]Account[/COLOR][/B]')
            destinations.append(None)
            rows.append('    ' + ('Remove from Favourites (Account)' if state['favorited'] == '1' else 'Add to Favourites (Account)'))
            destinations.append(('favorite', 'remove' if state['favorited'] == '1' else 'add'))
            if state['uploader']:
                rows.append('    ' + ('Unsubscribe from Uploader' if state['subscribed'] == '1' else 'Subscribe to Uploader'))
                destinations.append(('subscribe', 'remove' if state['subscribed'] == '1' else 'add'))
        for heading, links in _lookup(tree):
            rows.append('[B][COLOR white]' + heading + '[/COLOR][/B]')
            destinations.append(None)
            for title, href in links or [('None listed', None)]:
                rows.append('    ' + title)
                destinations.append(href)
        selected = utils.dialog.select('PornOne - Lookup Info', rows)
        if selected >= 0 and destinations[selected]:
            if isinstance(destinations[selected], tuple):
                AccountAction(url, section=destinations[selected][0], channel=destinations[selected][1])
            else:
                _update('Videos', url=destinations[selected])
    except Exception as exc:
        utils.kodilog('PornOne lookup: ' + str(exc))
        utils.notify('PornOne', 'Unable to load video information.')


def _related_request(source, url, count):
    token = re.search(r"\b(?:var\s+)?relatedq\s*=\s*['\"]([^'\"]+)", source)
    refresh = re.search(r'refresh_related\(relatedq\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)', source)
    video = re.search(r'/([0-9]+)/?$', urlsplit(url).path)
    if not token or not refresh or not video:
        return ''
    values = {'query': token.group(1), 'mobile': refresh.group(1), 'isrow': refresh.group(2),
              'maincategory': refresh.group(3), 'videoid': video.group(1), 'count': count,
              'lang_id': '1', 'lang_name': 'en'}
    return BASE + 'ajax/related.php?' + urlencode(values)


@site.register()
def Related(url, page=None):
    try:
        count = int(page or 0)
        source, tree = _fetch(url)
        if count:
            target = _related_request(source, url, count)
            if not target:
                utils.eod()
                return
            _, tree = _fetch(target, referer=url)
        cards = [c for c in _video_cards(tree, related=True) if c['url'] != urldefrag(url)[0]]
        _add_videos(cards)
        if cards and count < 5 and _related_request(source, url, count + 1):
            site.add_dir('[COLOR white]Next Page...[/COLOR]', url, 'Related', site.img_next, page=count + 1,
                         contextm=_goto_context(url, 'Related', page=count))
        if cards and _related_request(source, url, 1):
            _goto_row(url, 'Related', page=count)
        if not cards:
            utils.notify('PornOne', 'No related videos found.')
    except Exception as exc:
        utils.kodilog('PornOne related: ' + str(exc))
        utils.notify('PornOne', 'Unable to load related videos.')
    utils.eod()


def _quality_number(label):
    if str(label).lower() in ('4k', 'uhd'):
        return 2160
    match = re.search(r'(\d{3,4})', str(label))
    return int(match.group(1)) if match else 0


def _sources(tree):
    videos = list(tree.walk('video'))
    player = next((v for v in videos if v.get('id').startswith('pornone-video-player')), videos[0] if videos else None)
    if player is None:
        return {}
    result = {}
    for node in [player] + list(player.walk('source')):
        url = _abs(node.get('src'))
        if not url:
            continue
        label = node.get('label') or node.get('res') or node.get('data-res') or node.get('height')
        height = _quality_number(label)
        if not height:
            match = re.search(r'\d{3,4}x(\d{3,4})', url)
            height = int(match.group(1)) if match else 720
        key = str(height) + 'p'
        if key not in result or '.mp4' in url:
            result[key] = url
    return result


@site.register()
def Playvid(url, name, download=None, quality=None):
    vp = utils.VideoPlayer(name, download)
    try:
        vp.progress.update(25, '[CR]Loading PornOne video[CR]')
        # Stream URLs are signed. Always obtain a fresh page when playback starts.
        _, tree = _fetch(url, fresh=True)
        sources = _sources(tree)
        source_page = url
        if not sources:
            # Shorts may use a JavaScript feed. The site's own embed route exposes
            # the regular player for the same numeric video ID.
            video_id = re.search(r'/([0-9]+)/?$', urlsplit(url).path)
            if video_id:
                source_page = BASE + 'embed/' + video_id.group(1) + '/'
                _, embed_tree = _fetch(source_page, fresh=True, referer=url)
                sources = _sources(embed_tree)
        if not sources:
            utils.notify('PornOne', 'No playable video sources were returned.')
            vp.progress.close()
            return
        if quality == 'ask':
            vp.progress.close()
            selected = utils.selector('Select quality', sources, sort_by=_quality_number, reverse=True, show_on_one=True)
        else:
            selected = utils.prefquality(sources.copy(), sort_by=_quality_number, reverse=True)
        if not selected:
            vp.progress.close()
            return
        session = _session()
        headers = {'User-Agent': session.user_agent if session.active() else utils.USER_AGENT,
                   'Referer': source_page, 'Origin': BASE.rstrip('/')}
        if session.active():
            media = Request(selected)
            session.jar.add_cookie_header(media)
            if media.get_header('Cookie'):
                headers['Cookie'] = media.get_header('Cookie')
        vp.play_from_direct_link(selected + '|' + urlencode(headers))
    except Exception as exc:
        vp.progress.close()
        utils.kodilog('PornOne playback: ' + type(exc).__name__)
        utils.notify('PornOne', 'Unable to prepare playback. Try again or check the Kodi log.')
