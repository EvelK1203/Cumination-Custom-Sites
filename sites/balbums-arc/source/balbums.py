'''CuMination custom-site provider for Bunkr Album Archive (balbums.st).

Target: CuMination 1.1.200+ on Kodi 19+ / Python 3.
'''

import html
import gzip
import json
import os
import re
import ssl
import sys
import time
from http import cookiejar

try:
    import certifi
except ImportError:
    certifi = None

from six.moves import urllib_error, urllib_parse, urllib_request
from kodi_six import xbmc, xbmcgui, xbmcvfs

from resources.lib import basics, utils
from resources.lib.customsite import CustomSite


AUTHOR = 'EvelK'
SITE_NAME = 'balbums_arc'
BASE_URL = 'https://balbums.st/'
BROWSER_HOST = 'balbums.st'
BUNKR_URL = 'https://bunkr.cr/'
VIDEO_EXTENSIONS = ('.mp4', '.m4v', '.mov', '.webm', '.mkv', '.avi')
PREFERENCES_FILE = os.path.join(basics.profileDir, 'balbums_arc_preferences.json')
SESSION_FILE = os.path.join(basics.profileDir, 'balbums_evelk_browser_session.json')
SESSION_MAX_BYTES = 2 * 1024 * 1024
DEFAULT_PREFERENCES = {'per': 100, 'sort': 'latest', 'view': 'advanced', 'file_sort': 'date',
                       'use_browser_cookies': False}
PER_OPTIONS = (20, 40, 60, 100)
SORT_OPTIONS = (('Latest', 'latest'), ('Oldest', 'oldest'))
FILE_SORT_OPTIONS = (('Date', 'date'), ('Name', 'name'), ('Size', 'size'))
ALBUM_PAGE_BATCH = 10

site = CustomSite(AUTHOR, SITE_NAME)
_SESSION = None
_SESSION_LOADED = False


class _SessionError(Exception):
    pass


def _session_origin(url):
    try:
        target = urllib_parse.urlsplit(url)
        return (target.scheme == 'https' and target.hostname == BROWSER_HOST
                and target.port in (None, 443) and not target.username and not target.password)
    except ValueError:
        return False


def _valid_ua(value):
    if not isinstance(value, str):
        raise _SessionError('A browser User-Agent is required along with the cookies.')
    value = value.strip()
    if not 10 <= len(value) <= 2048 or any(ord(c) < 32 or ord(c) >= 127 for c in value):
        raise _SessionError('Enter the complete browser User-Agent on one line.')
    return value


def _normal_cookie(item):
    if not isinstance(item, dict):
        raise _SessionError('Invalid cookie entry.')
    domain = item.get('domain', BROWSER_HOST)
    if not isinstance(domain, str) or domain.lower().lstrip('.') != BROWSER_HOST:
        return None  # Other sites in a browser export are never imported.
    name, value = item.get('name'), item.get('value')
    if (not isinstance(name, str) or not re.fullmatch(r'[!#$%&\'*+.^_`|~0-9a-zA-Z-]+', name)
            or not isinstance(value, str) or any(ord(c) < 32 or ord(c) >= 127 for c in value)):
        raise _SessionError('The cookie file contains an invalid name or value.')
    path = item.get('path', '/')
    if not isinstance(path, str) or not path.startswith('/') or any(ord(c) < 32 for c in path):
        raise _SessionError('The cookie file contains an invalid path.')
    expiry = item.get('expirationDate', item.get('expires', item.get('expiry')))
    if item.get('session') is True or expiry in (None, '', 0, -1, '0', '-1'):
        expiry = None
    else:
        try:
            expiry = int(float(expiry))
        except (TypeError, ValueError, OverflowError):
            raise _SessionError('The cookie file contains an invalid expiry date.')
        if expiry <= time.time():
            return None
    return {'name': name, 'value': value, 'domain': domain.lower(), 'path': path,
            'hostOnly': bool(item.get('hostOnly', not domain.startswith('.'))),
            'secure': bool(item.get('secure', True)), 'expires': expiry,
            'httpOnly': bool(item.get('httpOnly', False))}


def _parse_session(text, ua=''):
    text = text.lstrip('\ufeff').strip(' \r\n')
    if not text or len(text.encode('utf-8')) > SESSION_MAX_BYTES:
        raise _SessionError('Choose a cookie file smaller than 2 MB.')
    entries = []
    if text.startswith(('[', '{')):
        try:
            payload = json.loads(text)
        except ValueError:
            raise _SessionError('The JSON cookie file is invalid.')
        if isinstance(payload, dict):
            ua = ua or payload.get('userAgent') or payload.get('user_agent') or ''
            entries = payload.get('cookies')
        else:
            entries = payload
        if not isinstance(entries, list):
            raise _SessionError('The JSON file must contain a cookies list.')
    else:
        raw = []
        for line in text.splitlines():
            line = line.strip(' \r')
            if not line.strip():
                continue
            header = re.match(r'(?i)^#?\s*(?:user-agent|user_agent|useragent)\s*[:=]\s*(.+)$', line)
            if header:
                ua = ua or header.group(1)
                continue
            http_only = line.startswith('#HttpOnly_')
            if line.startswith('#') and not http_only:
                continue
            line = line[len('#HttpOnly_'):] if http_only else line
            parts = line.split('\t', 6)
            if len(parts) == 7:
                domain, subdomains, path, secure, expiry, name, value = parts
                if subdomains.upper() not in ('TRUE', 'FALSE') or secure.upper() not in ('TRUE', 'FALSE'):
                    raise _SessionError('Invalid Netscape cookie flags.')
                entries.append({'domain': domain, 'hostOnly': subdomains.upper() != 'TRUE',
                                'path': path, 'secure': secure.upper() == 'TRUE',
                                'expires': expiry, 'name': name, 'value': value, 'httpOnly': http_only})
            else:
                raw.append(re.sub(r'(?i)^cookie:\s*', '', line))
        if raw:
            if entries:
                raise _SessionError('Do not mix a Cookie header with Netscape cookie rows.')
            for pair in ';'.join(raw).split(';'):
                if not pair.strip():
                    continue
                name, separator, value = pair.strip().partition('=')
                if not separator:
                    raise _SessionError('Paste the Cookie request header or import a TXT/JSON export.')
                entries.append({'name': name, 'value': value})
    normalized = {}
    for entry in entries:
        cookie = _normal_cookie(entry)
        if cookie:
            normalized[(cookie['domain'], cookie['path'], cookie['name'])] = cookie
    if not normalized:
        raise _SessionError('No unexpired balbums.st cookies were found.')
    return {'cookies': list(normalized.values()), 'user_agent': ua}


def _load_session():
    global _SESSION, _SESSION_LOADED
    if not _SESSION_LOADED:
        _SESSION_LOADED = True
        try:
            with open(SESSION_FILE, 'r', encoding='utf-8') as stored:
                content = stored.read(SESSION_MAX_BYTES + 1)
            _SESSION = _parse_session(content)
            _SESSION['user_agent'] = _valid_ua(_SESSION['user_agent'])
        except (OSError, ValueError, _SessionError):
            # Retain a distinguishable invalid state; never silently use an
            # anonymous/solver request when an imported session is broken.
            _SESSION = {} if os.path.exists(SESSION_FILE) else None
    return _SESSION


def _save_session(session):
    global _SESSION, _SESSION_LOADED
    xbmcvfs.mkdirs(basics.profileDir)
    temporary = SESSION_FILE + '.tmp'
    try:
        with open(temporary, 'w', encoding='utf-8') as stored:
            json.dump(session, stored)
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        os.replace(temporary, SESSION_FILE)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)
    _SESSION, _SESSION_LOADED = session, True


class _SessionRedirect(urllib_request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _session_origin(newurl):
            raise _SessionError('The site redirected outside balbums.st. The session was not forwarded.')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _CookiePolicy(cookiejar.DefaultCookiePolicy):
    def set_ok(self, cookie, request):
        return (cookie.domain.lstrip('.').lower() == BROWSER_HOST
                and super().set_ok(cookie, request))


def _session_jar(session):
    jar = cookiejar.CookieJar(policy=_CookiePolicy())
    for entry in session.get('cookies', []):
        item = _normal_cookie(entry)
        if not item:
            continue
        jar.set_cookie(cookiejar.Cookie(
            version=0, name=item['name'], value=item['value'], port=None, port_specified=False,
            domain=item['domain'], domain_specified=not item['hostOnly'],
            domain_initial_dot=item['domain'].startswith('.'), path=item['path'], path_specified=True,
            secure=item['secure'], expires=item['expires'], discard=item['expires'] is None,
            comment=None, comment_url=None, rest={'HttpOnly': None} if item['httpOnly'] else {},
            rfc2109=False))
    return jar


def _direct_index(url, session):
    if not _session_origin(url):
        raise _SessionError('Browser sessions can only be used with HTTPS on balbums.st.')
    ua = _valid_ua(session.get('user_agent'))
    jar = _session_jar(session)
    request = urllib_request.Request(url, headers=dict(_headers(BASE_URL), **{
        'User-Agent': ua, 'Accept-Encoding': 'gzip'}))
    jar.add_cookie_header(request)
    if not request.has_header('Cookie'):
        raise _SessionError('No valid cookies match this page. Import a fresh browser session.')
    # Use an isolated cookie jar and verified HTTPS; do not use CuMination's
    # global opener, cached pages, FlareSolverr or another site's cookies.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    if certifi is not None:
        context.load_verify_locations(cafile=certifi.where())
    opener = urllib_request.build_opener(urllib_request.HTTPSHandler(context=context),
                                         urllib_request.HTTPCookieProcessor(jar), _SessionRedirect())
    try:
        response = opener.open(request, timeout=30)
    except urllib_error.HTTPError as error:
        response = error
    except OSError:
        raise _SessionError('Could not reach balbums.st. Your saved session was kept.')
    with response:
        if not _session_origin(response.geturl()):
            raise _SessionError('The response is outside balbums.st.')
        status = response.code
        body = response.read(8 * 1024 * 1024 + 1)
        if len(body) > 8 * 1024 * 1024:
            raise _SessionError('The site response was too large.')
        if response.headers.get('Content-Encoding', '').lower() == 'gzip':
            try:
                body = gzip.decompress(body)
            except (OSError, EOFError):
                raise _SessionError('The site returned an unreadable response.')
        if len(body) > 8 * 1024 * 1024:
            raise _SessionError('The site response was too large.')
        page_html = body.decode('utf-8', 'replace')
    utils.kodilog('BAlbums: browser session request HTTP {}; checkpoint={}'.format(
        status, _is_checkpoint(page_html)))
    if _is_checkpoint(page_html):
        raise _SessionError('Sentinel still requires verification. Complete the check in your browser, '
                            'then import fresh cookies and its matching User-Agent. Use the same public IP/VPN.')
    if status != 200:
        raise _SessionError('The site returned HTTP {}. Your saved session was kept.'.format(status))
    return page_html, jar


def _jar_session(jar, ua):
    return {'user_agent': ua, 'cookies': [
        {'name': c.name, 'value': c.value, 'domain': c.domain, 'hostOnly': not c.domain_specified,
         'path': c.path, 'secure': c.secure, 'expires': c.expires,
         'httpOnly': c.has_nonstandard_attr('HttpOnly')}
        for c in jar if not c.is_expired() and c.domain.lstrip('.').lower() == BROWSER_HOST]}


def _verify_session(session):
    page_html, jar = _direct_index(_index_url(), session)
    if not _extract_albums(page_html):
        raise _SessionError('The site did not return a recognizable album index. The import was not saved.')
    candidate = _jar_session(jar, session['user_agent'])
    if not candidate['cookies']:
        raise _SessionError('The site removed the session cookies. The import was not saved.')
    return candidate


def _read_browser_file(heading):
    path = xbmcgui.Dialog().browseSingle(1, heading, 'files', '.txt|.json|.cookies')
    if not path:
        return None
    handle = None
    try:
        handle = xbmcvfs.File(path)
        content = handle.read(SESSION_MAX_BYTES + 1)
    except (OSError, RuntimeError):
        raise _SessionError('Could not read that file. Choose a local TXT or JSON file.')
    finally:
        if handle is not None:
            handle.close()
    if not content or len(content.encode('utf-8')) > SESSION_MAX_BYTES:
        raise _SessionError('The file is empty or larger than 2 MB.')
    return content


def _ask_browser_ua():
    dialog = xbmcgui.Dialog()
    choice = dialog.select('Matching browser User-Agent', ['Paste User-Agent', 'Import User-Agent TXT file'])
    if choice < 0:
        return None
    if choice == 0:
        value = dialog.input('Paste the matching browser User-Agent')
    else:
        value = _read_browser_file('Select User-Agent TXT file')
    if not value:
        return None
    value = re.sub(r'(?i)^#?\s*(?:user-agent|user_agent|useragent)\s*[:=]\s*', '', value.strip())
    return _valid_ua(value)


def _check_and_save(session):
    progress = xbmcgui.DialogProgress()
    progress.create('Bunkr Albums', 'Checking cookies and User-Agent with balbums.st...')
    try:
        candidate = _verify_session(session)
        if progress.iscanceled():
            return False
        _save_session(candidate)
    finally:
        progress.close()
    return True


def _cookies_enabled():
    return _preferences()['use_browser_cookies']


def _toggle_cookie_access():
    enabled = _cookies_enabled()
    if not enabled and not _load_session():
        xbmcgui.Dialog().ok('Bunkr Albums',
                            'Import cookies and the matching User-Agent before enabling browser cookies.')
        return
    try:
        _save_preference('use_browser_cookies', not enabled)
    except OSError:
        xbmcgui.Dialog().ok('Bunkr Albums', 'Could not save the browser access setting.')
        return
    utils.notify('Bunkr Albums', 'Browser cookies {}'.format('Off' if enabled else 'On'))
    xbmc.executebuiltin('Container.Refresh')


@site.register()
def BrowserAccess(url=BASE_URL, section='', keyword=''):
    global _SESSION, _SESSION_LOADED
    dialog = xbmcgui.Dialog()
    session = _load_session()
    state = 'Session saved' if session else ('Session needs replacing' if session is not None else 'No session saved')
    enabled = _cookies_enabled()
    choice = dialog.select('Browser Access / Login - ' + state, [
        'Browser cookies: {} - {}'.format('On' if enabled else 'Off', 'Disable' if enabled else 'Enable'),
        'Import cookies + User-Agent from TXT / JSON',
        'Paste Cookie header + User-Agent',
        'Test saved session', 'Clear saved session', 'How to export a browser session'])
    if choice < 0:
        return
    if choice == 0:
        _toggle_cookie_access()
        return
    choice -= 1
    if choice == 4:
        dialog.textviewer('BAlbums browser access',
            'Browser cookies are optional and Off by default. With cookies Off, the album index '
            'loads without your imported browser session. Use this when the site has no CAPTCHA. '
            'Your saved session stays available when cookies are disabled.\n\n'
            '1. If verification is required, open https://balbums.st/ in your browser and complete the CAPTCHA.\n\n'
            '2. Export cookies for balbums.st as a Netscape TXT or JSON file. '
            'The cookies needed include any HttpOnly cookies; document.cookie may omit them.\n\n'
            '3. Include your browser User-Agent in the export or provide it separately. '
            'In Firefox Network tools, select a request to balbums.st and read User-Agent '
            'under Request Headers. The Cookie request header can also be pasted directly.\n\n'
            'Combined TXT format: add a line such as\n# User-Agent: YOUR COMPLETE BROWSER USER-AGENT\n'
            'above the Netscape cookie rows. Combined JSON: use a userAgent string and a cookies list.\n\n'
            '4. Import that file here. If the file has no User-Agent, you will be asked to paste '
            'it or choose a separate TXT file. Successful import enables browser cookies. '
            'On Fire TV, copy the files to local storage first.\n\n'
            'Keep the browser and Kodi on the same public IP / VPN exit. The imported session '
            'is used only for balbums.st. A failed or canceled import keeps the previous session. '
            'Sentinel may reject transfer or require another check when cookies expire. '
            'Keep exported session files private; they are not needed for support logs.')
        return
    if choice == 3:
        if session is not None and dialog.yesno('Bunkr Albums', 'Clear only the BAlbums browser session?'):
            try:
                if os.path.exists(SESSION_FILE):
                    os.remove(SESSION_FILE)
                _save_preference('use_browser_cookies', False)
            except OSError:
                dialog.ok('Bunkr Albums', 'Could not clear the saved session.')
                return
            _SESSION, _SESSION_LOADED = None, True
            utils.notify('Bunkr Albums', 'Browser session cleared')
            xbmc.executebuiltin('Container.Refresh')
        return
    try:
        if choice == 2:
            if session is None:
                dialog.ok('Bunkr Albums', 'Import both cookies and the matching browser User-Agent first.')
                return
            if _check_and_save(session):
                utils.notify('Bunkr Albums', 'Session accepted; album index loaded')
            return
        if choice == 0:
            content = _read_browser_file('Select balbums.st cookies TXT / JSON')
        else:
            content = dialog.input('Paste balbums.st Cookie request header',
                                   type=xbmcgui.INPUT_ALPHANUM, option=xbmcgui.ALPHANUM_HIDE_INPUT)
        if not content:
            return
        candidate = _parse_session(content)
        if not candidate['user_agent']:
            ua = _ask_browser_ua()
            if not ua:
                return
            candidate['user_agent'] = ua
        candidate['user_agent'] = _valid_ua(candidate['user_agent'])
        if _check_and_save(candidate):
            _save_preference('use_browser_cookies', True)
            utils.notify('Bunkr Albums', 'Browser session imported; cookies On')
            xbmc.executebuiltin('Container.Refresh')
    except _SessionError as error:
        dialog.ok('Bunkr Albums', str(error))
    except OSError:
        dialog.ok('Bunkr Albums', 'Could not save the session. Your previous session was kept.')


def _preferences():
    settings = dict(DEFAULT_PREFERENCES)
    try:
        with open(PREFERENCES_FILE, 'r', encoding='utf-8') as stored:
            saved = json.load(stored)
        if saved.get('per') in PER_OPTIONS:
            settings['per'] = saved['per']
        for key, choices in (('sort', SORT_OPTIONS), ('file_sort', FILE_SORT_OPTIONS)):
            if saved.get(key) in [value for _, value in choices]:
                settings[key] = saved[key]
        if saved.get('view') in ('advanced', 'paginated'):
            settings['view'] = saved['view']
        if isinstance(saved.get('use_browser_cookies'), bool):
            settings['use_browser_cookies'] = saved['use_browser_cookies']
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return settings


def _save_preference(key, value):
    settings = _preferences()
    settings[key] = value
    xbmcvfs.mkdirs(basics.profileDir)
    temporary = PREFERENCES_FILE + '.tmp'
    try:
        with open(temporary, 'w', encoding='utf-8') as stored:
            json.dump(settings, stored)
        os.replace(temporary, PREFERENCES_FILE)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


def _menu(mode, url, section, keyword=''):
    query = urllib_parse.urlencode({
        'mode': site.get_full_mode(mode), 'url': url,
        'section': section, 'keyword': keyword,
    })
    return 'RunPlugin({}?{})'.format(sys.argv[0], query)


def _search_menu(url, keyword=''):
    return [
        ('Results per page...', _menu('SearchOption', url, 'per', keyword)),
        ('Sort albums...', _menu('SearchOption', url, 'sort', keyword)),
        ('Browser Access / Login', _menu('BrowserAccess', BASE_URL, '')),
    ]


def _album_menu(url):
    return [
        ('Album view...', _menu('AlbumOption', url, 'view')),
        ('Sort album files...', _menu('AlbumOption', url, 'file_sort')),
    ]


def _absolute(value, base=BASE_URL):
    return urllib_parse.urljoin(base, html.unescape(value or '').strip())


def _clean(value):
    value = re.sub(r'<[^>]+>', ' ', value or '')
    return re.sub(r'\s+', ' ', html.unescape(value)).strip()


def _headers(referer):
    session = _load_session() if _session_origin(referer) and _cookies_enabled() else None
    return {
        'User-Agent': session.get('user_agent', utils.USER_AGENT) if session else utils.USER_AGENT,
        'Accept': 'text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.9',
        'Referer': referer,
    }


def _fetch(url, referer=BASE_URL):
    if _session_origin(url) and _cookies_enabled():
        session = _load_session()
        if not session:
            raise _SessionError('The saved session is missing or expired. Import a fresh session, '
                                'or turn browser cookies Off in Browser Access / Login to browse without it.')
        page_html, jar = _direct_index(url, session)
        updated = _jar_session(jar, session['user_agent'])
        if not updated['cookies']:
            raise _SessionError('The site removed the cookies. Import a fresh browser session.')
        if updated != session:
            _save_session(updated)
        return page_html
    if _session_origin(url):
        # Always fetch the current public page, so an old cached checkpoint
        # cannot keep blocking the index after the site removes protection.
        return utils._getHtml(url, referer, headers=_headers(referer), error=True)
    return utils.getHtml(url, referer, headers=_headers(referer))


def _is_checkpoint(page_html):
    return bool(re.search(r'<title\s*>\s*Checkpoint\s*\|\s*Sentinel\s*</title\s*>',
                          page_html or '', re.IGNORECASE))


def _fetch_index(url):
    try:
        return _fetch(url) or ''
    except urllib_error.HTTPError as error:
        utils.kodilog('BAlbums: index request returned HTTP {}'.format(error.code))
    except OSError as error:
        utils.kodilog('BAlbums: index request failed ({})'.format(type(error).__name__))
    return ''


def _show_checkpoint(url):
    utils.kodilog('BAlbums: Sentinel browser verification required on ' + BROWSER_HOST)
    dialog = xbmcgui.Dialog()
    message = ('Verification is currently required. Complete the check at balbums.st in your browser. '
               'Then use Browser Access / Login '
               'to import that site\'s cookies and the matching browser User-Agent. '
               'When protection is removed, you can turn browser cookies Off.')
    # Only open URLs generated for the BAlbums index. Do not open URLs supplied
    # by the remote response or send Kodi cookies to the browser.
    target = urllib_parse.urlsplit(url)
    if sys.platform == 'win32' and target.scheme == 'https' and target.netloc == BROWSER_HOST:
        if dialog.yesno('Bunkr Albums', message + '\n\nOpen this page in your browser?'):
            try:
                os.startfile(url)
                return
            except OSError:
                dialog.ok('Bunkr Albums', 'Could not open the browser. Open ' + BASE_URL + ' manually.')
    else:
        dialog.ok('Bunkr Albums', message + '\n\nOpen ' + BASE_URL)


def _media_headers(referer):
    return urllib_parse.urlencode({
        'User-Agent': utils.USER_AGENT,
        'Referer': referer,
    })


def _image_url(value, referer):
    image = _absolute(value, referer)
    if not image or image.startswith('data:image/'):
        return ''
    return '{}|{}'.format(image, _media_headers(referer))


def _index_url(page=1, keyword='', per=100, sort='latest'):
    query = urllib_parse.urlencode({
        'mode': 'broad',
        'page': max(1, int(page or 1)),
        'per': per,
        'search': keyword or '',
        'sort': sort,
    })
    return '{}?{}'.format(BASE_URL, query)


def _extract_albums(page_html):
    albums = []
    seen = set()
    pattern = re.compile(
        r'<a\b[^>]*href=["\'](https?://[^"\']+/a/[^"\']+)["\'][^>]*>'
        r'([\s\S]{0,7000}?)</a>',
        re.IGNORECASE,
    )
    for match in pattern.finditer(page_html or ''):
        album_url = _absolute(match.group(1))
        if album_url in seen:
            continue
        body = match.group(2)
        title_match = re.search(r'<h3\b[^>]*>([\s\S]*?)</h3>', body, re.IGNORECASE)
        title = _clean(title_match.group(1) if title_match else '')
        if not title:
            continue
        count_match = re.search(r'([\d,]+)\s+files?', body, re.IGNORECASE)
        count = count_match.group(1) if count_match else ''
        image_match = re.search(
            r'<img\b[^>]*\bsrc=["\'](https?://[^"\']+)["\'][^>]*>',
            body,
            re.IGNORECASE,
        )
        label = title
        if count:
            label += ' [COLOR white]({} files)[/COLOR]'.format(count)
        seen.add(album_url)
        albums.append({
            'label': label,
            'title': title,
            'url': album_url,
            'thumb': _image_url(image_match.group(1), BASE_URL) if image_match else '',
        })
    return albums


def _extract_album_videos(page_html, album_url):
    videos = []
    seen = set()
    blocks = re.split(
        r'(?=<div\b[^>]*class=["\'][^"\']*\btheItem\b[^"\']*["\'])',
        page_html or '',
        flags=re.IGNORECASE,
    )
    for block in blocks:
        root_match = re.search(
            r'<div\b([^>]*)class=["\'][^"\']*\btheItem\b[^"\']*["\']([^>]*)>',
            block,
            re.IGNORECASE,
        )
        link_match = re.search(
            r'<a\b[^>]*href=["\']([^"\']*/f/[^"\']+)["\']',
            block,
            re.IGNORECASE,
        )
        if not root_match or not link_match:
            continue

        attrs = '{} {}'.format(root_match.group(1), root_match.group(2))
        title_match = re.search(r'\btitle=["\']([^"\']+)["\']', attrs, re.IGNORECASE)
        if not title_match:
            title_match = re.search(
                r'<p\b[^>]*class=["\'][^"\']*\btheName\b[^"\']*["\'][^>]*>'
                r'([\s\S]*?)</p>',
                block,
                re.IGNORECASE,
            )
        title = _clean(title_match.group(1) if title_match else '')
        is_video = title.lower().endswith(VIDEO_EXTENSIONS) or bool(
            re.search(r'\btype-Video\b', block, re.IGNORECASE)
        )
        if not title or not is_video:
            continue

        item_url = _absolute(link_match.group(1), album_url)
        if item_url in seen:
            continue
        image_match = re.search(
            r'<img\b[^>]*class=["\'][^"\']*grid-images_box-img[^"\']*["\'][^>]*'
            r'\bsrc=["\']([^"\']+)["\']',
            block,
            re.IGNORECASE,
        )
        if not image_match:
            image_match = re.search(
                r'<img\b[^>]*\bsrc=["\'](https?://static\.[^"\']+)["\']',
                block,
                re.IGNORECASE,
            )
        size_match = re.search(
            r'<p\b[^>]*class=["\'][^"\']*\btheSize\b[^"\']*["\'][^>]*>'
            r'([\s\S]*?)</p>',
            block,
            re.IGNORECASE,
        )
        size = _clean(size_match.group(1) if size_match else '')
        date_match = re.search(r'(\d{2}:\d{2}:\d{2})\s+(\d{2})/(\d{2})/(\d{4})', block)
        date_key = '{}{}{}{}'.format(date_match.group(4), date_match.group(3),
                                     date_match.group(2), date_match.group(1)) if date_match else ''
        size_parts = re.search(r'([\d,.]+)\s*(B|KB|MB|GB|TB)\b', size, re.IGNORECASE)
        size_key = (float(size_parts.group(1).replace(',', '')) *
                    1024 ** ('B', 'KB', 'MB', 'GB', 'TB').index(size_parts.group(2).upper())) if size_parts else 0
        label = title
        if size:
            label += ' [COLOR white][{}][/COLOR]'.format(size)

        seen.add(item_url)
        videos.append({
            'label': label,
            'title': title,
            'url': item_url,
            'thumb': _image_url(image_match.group(1), album_url) if image_match else '',
            'date_key': date_key,
            'size_key': size_key,
        })
    return videos


def _next_page(page_html, current_page):
    numbers = [
        int(value) for value in re.findall(
            r'href=["\'][^"\']*[?&](?:amp;)?page=(\d+)[^"\']*["\']',
            page_html or '',
            re.IGNORECASE,
        )
    ]
    larger = [number for number in numbers if number > int(current_page)]
    if larger:
        return min(larger)

    count_match = re.search(
        r'page\s*<[^>]*>\s*\d+\s*</[^>]+>\s*of\s*<[^>]*>\s*(\d+)',
        page_html or '',
        re.IGNORECASE,
    )
    if count_match and int(current_page) < int(count_match.group(1)):
        return int(current_page) + 1
    return None


def _album_page_url(url, page, advanced=False):
    parsed = urllib_parse.urlsplit(url)
    query = dict(urllib_parse.parse_qsl(parsed.query, keep_blank_values=True))
    if advanced:
        query['advanced'] = '1'
        query.pop('page', None)
    elif int(page) > 1:
        query['page'] = str(page)
    else:
        query.pop('page', None)
    if not advanced:
        query.pop('advanced', None)
    return urllib_parse.urlunsplit((
        parsed.scheme,
        parsed.netloc,
        parsed.path,
        urllib_parse.urlencode(query),
        '',
    ))


def _trusted_cdn_url(url):
    parsed = urllib_parse.urlsplit(url)
    host = (parsed.hostname or '').lower()
    return parsed.scheme == 'https' and (host == 'cdn.cr' or host.endswith('.cdn.cr'))


def _fresh_json(url, referer):
    request = urllib_request.Request(url, headers=_headers(referer))
    with urllib_request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode('utf-8', 'replace'))


def _resolve_signed_stream(page_html, item_url):
    cdn_match = re.search(r'\bjsCDN\s*=\s*(["\'])(.*?)\1', page_html or '', re.IGNORECASE)
    sign_match = re.search(r'\bsignUrl\s*=\s*(["\'])(.*?)\1', page_html or '', re.IGNORECASE)
    if not cdn_match or not sign_match:
        return ''

    cdn_url = html.unescape(cdn_match.group(2)).replace('\\/', '/')
    sign_url = html.unescape(sign_match.group(2)).replace('\\/', '/')
    if not _trusted_cdn_url(cdn_url) or not _trusted_cdn_url(sign_url):
        utils.kodilog('BAlbums: rejected an untrusted CDN/signing URL')
        return ''

    cdn = urllib_parse.urlsplit(cdn_url)
    request_url = '{}?{}'.format(sign_url, urllib_parse.urlencode({'path': cdn.path}))
    try:
        payload = _fresh_json(request_url, item_url)
        token = str(payload['token'])
        expiry = str(payload['ex'])
    except Exception as error:
        utils.kodilog('BAlbums: signing request failed ({})'.format(error))
        return ''

    query = dict(urllib_parse.parse_qsl(cdn.query, keep_blank_values=True))
    query.update({'token': token, 'ex': expiry})
    return urllib_parse.urlunsplit((
        cdn.scheme,
        cdn.netloc,
        cdn.path,
        urllib_parse.urlencode(query),
        '',
    ))


@site.register(default_mode=True)
def Main():
    site.add_dir('Browser Access / Login (optional; cookies {})'.format('On' if _cookies_enabled() else 'Off'),
                 BASE_URL, 'BrowserAccess', site.img_login, Folder=False)
    site.add_dir('[COLOR white]Search Albums[/COLOR]', BASE_URL, 'Search',
                 site.img_search, contextm=_search_menu(BASE_URL))
    Albums(BASE_URL, page=1)


@site.register()
def Albums(url, page=1, keyword=''):
    page = max(1, int(page or 1))
    settings = _preferences()
    listing_url = _index_url(page, keyword, settings['per'], settings['sort'])
    try:
        page_html = _fetch_index(listing_url)
    except _SessionError as error:
        xbmcgui.Dialog().ok('Bunkr Albums', str(error))
        utils.eod()
        return
    if _is_checkpoint(page_html):
        _show_checkpoint(listing_url)
        utils.eod()
        return
    if not page_html:
        utils.notify('Bunkr Albums', 'Could not load the album index')
        utils.eod()
        return
    albums = _extract_albums(page_html)
    if not albums:
        utils.notify('Bunkr Albums', 'No albums found')
    for album in albums:
        site.add_dir(
            album['label'],
            album['url'],
            'Album',
            album['thumb'] or site.img_cat,
            page=1,
            contextm=_search_menu(url, keyword) + _album_menu(album['url']),
        )

    next_page = _next_page(page_html, page)
    if next_page:
        site.add_dir(
            '[COLOR white]Next Page...[/COLOR] ({})'.format(next_page),
            url,
            'Albums',
            site.img_next,
            page=next_page,
            keyword=keyword,
            contextm=_search_menu(url, keyword),
        )
    utils.eod()


@site.register()
def Album(url, page=1):
    page = max(1, int(page or 1))
    settings = _preferences()
    advanced = settings['view'] == 'advanced'
    next_page = None
    if advanced and page == 1:
        advanced_html = _fetch(_album_page_url(url, 1, advanced=True), BUNKR_URL)
        videos = _extract_album_videos(advanced_html, url)
    else:
        videos = []
    if not videos:
        # Advanced View can be a JavaScript-only shell. Collect ordinary pages
        # into one Kodi directory when that happens, retaining a bounded continuation.
        seen = set()
        for current_page in range(page, page + (ALBUM_PAGE_BATCH if advanced else 1)):
            page_html = _fetch(_album_page_url(url, current_page), BUNKR_URL)
            for video in _extract_album_videos(page_html, url):
                if video['url'] not in seen:
                    seen.add(video['url'])
                    videos.append(video)
            next_page = _next_page(page_html, current_page)
            if not next_page or next_page <= current_page or not page_html:
                next_page = None
                break
    sort_key = settings['file_sort']
    if sort_key == 'name':
        videos.sort(key=lambda video: video['title'].casefold())
    elif sort_key == 'size':
        videos.sort(key=lambda video: video['size_key'], reverse=True)
    else:
        videos.sort(key=lambda video: video['date_key'], reverse=True)
    if not videos:
        utils.notify('Bunkr Albums', 'No videos found in this album')
    for video in videos:
        site.add_download_link(
            video['label'],
            video['url'],
            'Playvid',
            video['thumb'],
            video['title'],
            contextm=_album_menu(url),
        )

    if next_page:
        site.add_dir(
            '[COLOR white]Next Album Page...[/COLOR] ({})'.format(next_page),
            url,
            'Album',
            site.img_next,
            page=next_page,
            contextm=_album_menu(url),
        )
    utils.eod()


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(url, 'Search')
        return
    Albums(url, page=1, keyword=keyword.strip())


@site.register()
def SearchOption(url, section, keyword=''):
    settings = _preferences()
    if section == 'per':
        choices = [(str(number), number) for number in PER_OPTIONS]
        heading, key = 'Albums per page', 'per'
    elif section == 'sort':
        choices = SORT_OPTIONS
        heading, key = 'Sort albums', 'sort'
    else:
        return
    selected = xbmcgui.Dialog().select(heading, [label for label, _ in choices],
                                       preselect=[value for _, value in choices].index(settings[key]))
    if selected >= 0:
        _save_preference(key, choices[selected][1])
        xbmc.executebuiltin('Container.Refresh')


@site.register()
def AlbumOption(url, section):
    settings = _preferences()
    if section == 'view':
        choices = (('Advanced', 'advanced'), ('Paginated', 'paginated'))
        heading, key = 'Album view', 'view'
    elif section == 'file_sort':
        choices = FILE_SORT_OPTIONS
        heading, key = 'Sort album files', 'file_sort'
    else:
        return
    selected = xbmcgui.Dialog().select(heading, [label for label, _ in choices],
                                       preselect=[value for _, value in choices].index(settings[key]))
    if selected >= 0:
        _save_preference(key, choices[selected][1])
        xbmc.executebuiltin('Container.Refresh')


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    player.progress.update(25, '[CR]Loading Bunkr file page[CR]')
    page_html = _fetch(url, BUNKR_URL)
    if not page_html:
        utils.notify('Bunkr Albums', 'Unable to load the file page')
        player.progress.close()
        return

    player.progress.update(60, '[CR]Signing media stream[CR]')
    stream_url = _resolve_signed_stream(page_html, url)
    if not stream_url:
        source_match = re.search(
            r'<source\b[^>]*\bsrc=["\']([^"\']+)["\']',
            page_html,
            re.IGNORECASE,
        )
        stream_url = _absolute(source_match.group(1), url) if source_match else ''
    if not stream_url:
        utils.notify('Bunkr Albums', 'Unable to resolve this video')
        player.progress.close()
        return

    utils.kodilog('BAlbums: signed stream resolved')
    player.progress.update(90, '[CR]Playing video[CR]')
    player.play_from_direct_link('{}|{}'.format(stream_url, _media_headers(url)))
