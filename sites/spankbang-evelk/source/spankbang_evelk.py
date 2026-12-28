# -*- coding: utf-8 -*-
"""
SpankBang custom site for CuMination
Fast fetch build 1.2.17
Author: EvelK

Purpose of this build:
- Reuse a matching FlareSolverr user agent and cookies for direct GETs.
- Fall back to FlareSolverr when direct GET is challenged or unavailable.
- Log the returned solution metadata and a short HTML preview BEFORE parsing.
- Keep the normal public catalogue parser and the login / playlist entry points.
- Never log cookie values, passwords, or submitted credentials.
"""

import difflib
import hashlib
import html as html_lib
import json
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib import parse as urllib_parse
from urllib import request as urllib_request
from html.parser import HTMLParser

from kodi_six import xbmc, xbmcgui, xbmcplugin
from resources.lib import basics, utils
from resources.lib.customsite import CustomSite
from resources.lib.flaresolverr import FlareSolverrManager

AUTHOR = "EvelK"
VERSION = "1.2.17"
CUSTOM_NAME = "spankbang_evelk"
MODE_PREFIX = "custom_{}_by_{}".format(CUSTOM_NAME, AUTHOR)

site = CustomSite(AUTHOR, CUSTOM_NAME)

_LAST_UA = ""
UA_FILE = os.path.join(basics.profileDir, "spankbang_evelk_user_agent.txt")
USERNAME_FILE = os.path.join(basics.profileDir, "spankbang_evelk_username.txt")
ENTRY_SORT_FILE = os.path.join(basics.profileDir, "spankbang_evelk_entry_sort.txt")
AVATAR_DIR = os.path.join(basics.profileDir, "spankbang_evelk_avatars")
ENTRY_SORTS = (
    ("Recommended", ""),
    ("Trending", "trending_videos/"),
    ("New", "new_videos/"),
    ("Popular", "most_popular/"),
)


def _entry_sort_index():
    try:
        with open(ENTRY_SORT_FILE, "r", encoding="utf-8") as source:
            selected = source.read(32).strip()
        for index, (label, path) in enumerate(ENTRY_SORTS):
            if selected == label:
                return index
    except (OSError, UnicodeError):
        pass
    return 2  # Keep the current New videos entry view on first install.


def _save_entry_sort(index):
    try:
        os.makedirs(basics.profileDir, exist_ok=True)
        temp = ENTRY_SORT_FILE + ".tmp"
        with open(temp, "w", encoding="utf-8") as destination:
            destination.write(ENTRY_SORTS[index][0])
        os.replace(temp, ENTRY_SORT_FILE)
        return True
    except (OSError, UnicodeError):
        utils.notify("SpankBang", "Could not save entry sort")
        return False


def _log(message):
    utils.kodilog("SpankBang EvelK DIAG: {}".format(message))


def _cookies_for_url(url):
    """Select cookies Chrome may attach to this specific SpankBang URL."""
    parsed = urllib_parse.urlsplit(url)
    host = (parsed.hostname or "").lower()
    path = parsed.path or "/"
    if not _safe_spankbang_url(url):
        return []
    selected = []
    try:
        for cookie in utils.cj:
            domain = (cookie.domain or "").lower().lstrip(".")
            if not domain or not (host == domain or (
                    cookie.domain_specified and host.endswith("." + domain))):
                continue
            cookie_path = cookie.path or "/"
            if not (path == cookie_path or path.startswith(
                    cookie_path if cookie_path.endswith("/") else cookie_path + "/")):
                continue
            selected.append(cookie)
    except Exception as exc:
        _log("could not enumerate existing cookies ({})".format(type(exc).__name__))
    return selected


def _flare_cookies(url):
    """Return cookies valid for this URL in the format accepted by FlareSolverr.

    Values are sent to FlareSolverr but are NEVER written to the Kodi log.
    """
    return [{
        "name": cookie.name,
        "value": cookie.value,
        "domain": cookie.domain,
        "path": cookie.path or "/",
    } for cookie in _cookies_for_url(url)]


def _cookie_names(url=None):
    return sorted({cookie.name for cookie in _cookies_for_url(url or site.url)})


def _clean_preview(html):
    preview = html[:1200] if html else ""
    preview = re.sub(r"(?is)<script[^>]*>.*?</script>", " ", preview)
    preview = re.sub(r"(?is)<style[^>]*>.*?</style>", " ", preview)
    preview = re.sub(r"\s+", " ", preview).strip()

    # Defensive redaction for common account-field patterns.
    preview = re.sub(
        r"(?i)(email|username|password)\s*[:=]\s*([\"'])[^\"']+\2",
        r"\1=<redacted>",
        preview,
    )
    return preview[:300]


def _html_title(html):
    m = re.search(r"<title[^>]*>(.*?)</title>", html or "", re.I | re.S)
    if not m:
        return "<none>"
    return re.sub(r"\s+", " ", m.group(1)).strip()[:160]


def _logged_in_state(html):
    if not html:
        return "unknown"
    m = re.search(r'"isLoggedIn"\s*:\s*(true|false)', html, re.I)
    if m:
        return m.group(1).lower()
    return "unknown"


def _clean_username(value):
    if not isinstance(value, str):
        return ""
    # User-controlled account labels must not inject Kodi formatting tags.
    value = re.sub(r"[\[\]\r\n\t]", "", value).strip()
    return value[:60] if value and "@" not in value else ""


def _username_from_page(html):
    """Use the account object embedded in a signed-in page, if available."""
    if _logged_in_state(html) != "true":
        return ""
    match = re.search(
        r"siteData\.global\s*=\s*JSON\.parse\(\s*`([^`]+)`\s*\)",
        html or "", re.S,
    )
    if not match:
        return ""
    try:
        account = json.loads(match.group(1)).get("user") or {}
    except (ValueError, TypeError, AttributeError):
        return ""
    if not isinstance(account, dict) or account.get("isLoggedIn") is not True:
        return ""
    for key in ("username", "userName", "displayName", "nickname", "name"):
        name = _clean_username(account.get(key))
        if name:
            return name
    return ""


def _saved_username():
    try:
        with open(USERNAME_FILE, "r", encoding="utf-8") as source:
            return _clean_username(source.read(128))
    except (OSError, UnicodeError):
        return ""


def _save_username(value):
    name = _clean_username(value)
    if not name:
        return
    try:
        os.makedirs(basics.profileDir, exist_ok=True)
        temp = USERNAME_FILE + ".tmp"
        with open(temp, "w", encoding="utf-8") as destination:
            destination.write(name)
        os.replace(temp, USERNAME_FILE)
    except (OSError, UnicodeError):
        pass


def _safe_spankbang_url(url):
    parsed = urllib_parse.urlsplit(url)
    return parsed.scheme == "https" and (parsed.hostname or "").lower() in (
        "spankbang.com", "www.spankbang.com"
    )


def _cached_user_agent():
    if _LAST_UA:
        return _LAST_UA
    try:
        with open(UA_FILE, "r", encoding="utf-8") as source:
            ua = source.read(512).strip()
        if ua.startswith("Mozilla/") and "\n" not in ua and "\r" not in ua:
            return ua
    except (OSError, UnicodeError):
        pass
    return ""


def _save_user_agent(ua):
    if not ua.startswith("Mozilla/") or len(ua) > 500 or "\n" in ua or "\r" in ua:
        return
    try:
        os.makedirs(basics.profileDir, exist_ok=True)
        temp = UA_FILE + ".tmp"
        with open(temp, "w", encoding="utf-8") as destination:
            destination.write(ua)
        os.replace(temp, UA_FILE)
    except (OSError, UnicodeError) as exc:
        _log("could not save browser identity ({})".format(type(exc).__name__))


def _direct_fetch(url):
    """Try existing clearance with the matching browser identity."""
    ua = _cached_user_agent()
    names = _cookie_names(url)
    if not ua or "cf_clearance" not in names:
        _log("fast GET unavailable; browser identity or clearance missing")
        return ""

    try:
        opener = urllib_request.build_opener(urllib_request.HTTPCookieProcessor(utils.cj))
        request = urllib_request.Request(url, headers={
            "User-Agent": ua,
            "Referer": site.url,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-US,en;q=0.9",
        })
        with opener.open(request, timeout=12) as response:
            final_url = response.geturl()
            status = response.getcode()
            if not _safe_spankbang_url(final_url) or status != 200:
                _log("fast GET returned another destination or status={}".format(status))
                return ""
            charset = response.headers.get_content_charset() or "utf-8"
            html = response.read().decode(charset, errors="replace")
        prefix = html[:12000].lower()
        if (not html or "cf-chl" in prefix or "/cdn-cgi/challenge-platform/" in prefix
                or re.search(r"<title[^>]*>\s*just a moment", prefix)
                or "<title>site unavailable</title>" in prefix):
            _log("fast GET returned an interstitial; using FlareSolverr")
            return ""
        _log("fast GET succeeded; bytes={} login state={}".format(
            len(html), _logged_in_state(html)))
        return html
    except Exception as exc:
        _log("fast GET unavailable ({}); using FlareSolverr".format(type(exc).__name__))
        return ""


def _diagnostic_fetch(url):
    """Fetch through FlareSolverr and log the result before any parser runs."""
    global _LAST_UA

    if not _safe_spankbang_url(url):
        _log("request rejected: URL is not on SpankBang")
        utils.notify("SpankBang", "Invalid SpankBang URL")
        return ""
    _log("request URL={}".format(url))
    direct = _direct_fetch(url)
    if direct:
        return direct
    cookies = _flare_cookies(url)
    _log("sending {} existing SpankBang cookie(s); names={}".format(
        len(cookies), ",".join(_cookie_names(url)) if cookies else "<none>"
    ))

    try:
        fs_host = utils.addon.getSetting("fs_host")
        _log("FlareSolverr endpoint configured={}".format(bool(fs_host)))
        manager = FlareSolverrManager(fs_host)

        # One try is deliberate in this diagnostic build.
        try:
            response = manager.request(
                url,
                cookies=cookies if cookies else None,
                tries=1,
            )
        except ValueError as exc:
            if not cookies or "invalid cookie domain" not in str(exc).lower():
                raise
            _log("FlareSolverr rejected a cookie domain; retrying without imported cookies")
            response = manager.request(url, tries=1)

        _log("FlareSolverr HTTP status={}".format(response.status_code))
        data = response.json()
        solution = data.get("solution") or {}

        status = solution.get("status")
        final_url = solution.get("url") or ""
        ua = solution.get("userAgent") or ""
        html = solution.get("response") or ""

        if ua:
            _LAST_UA = ua
            _save_user_agent(ua)

        low = html.lower()
        marker_map = (
            ("cloudflare", "cloudflare"),
            ("just a moment", "just a moment"),
            ("checking your browser", "checking your browser"),
            ("access denied", "access denied"),
            ("enable javascript", "enable javascript"),
            ("captcha", "captcha"),
            ("age verification", "age verification"),
        )
        markers = [label for needle, label in marker_map if needle in low]

        video_lists = len(re.findall(r'data-testid=["\']video-list["\']', html, re.I))
        video_items = len(re.findall(r'data-testid=["\']video-item["\']', html, re.I))

        _log("solution.status={}".format(status))
        _log("solution.url={}".format(final_url or "<none>"))
        _log("solution.userAgent={}".format(ua or "<none>"))
        _log("response.length={}".format(len(html)))
        _log("HTML title={}".format(_html_title(html)))
        _log("siteData isLoggedIn={}".format(_logged_in_state(html)))
        _log("parser markers: video-list={} video-item={}".format(video_lists, video_items))
        _log("challenge/interstitial markers={}".format(
            ",".join(markers) if markers else "<none>"
        ))
        if "/users/" not in url and "/playlist/" not in url:
            _log("HTML preview={}".format(_clean_preview(html) or "<empty>"))

        if status != 200:
            raise ValueError("solution.status was {}".format(status))
        if not html:
            raise ValueError("FlareSolverr returned an empty response")

        try:
            utils.savecookies(data)
            names = _cookie_names()
            _log("saved FlareSolverr cookies; names={}".format(
                ",".join(names) if names else "<none>"
            ))
        except Exception as exc:
            _log("cookie sync failed ({})".format(type(exc).__name__))

        return html

    except Exception as exc:
        _log("FETCH FAILED {}: {}".format(type(exc).__name__, str(exc)[:300]))
        utils.notify("SpankBang", "Page request failed - check kodi.log")
        return ""


def _normalize_links(html):
    if not html:
        return ""
    return html.replace('href="/', 'href="{}'.format(site.url))


def _parse_video_list(html, source_url):
    """Parse current data-testid based SpankBang catalogue markup."""
    html = _normalize_links(html)

    blocks = list(re.finditer(r'<div[^>]*data-testid=["\']video-list["\']', html, re.I))
    _log("parser found {} video-list block(s)".format(len(blocks)))
    if blocks:
        html = html[blocks[-1].start():]

    delimiter = r'data-testid=["\']video-item["\']'
    raw_items = max(0, len(re.split(delimiter, html, flags=re.I)) - 1)
    _log("parser sees {} raw video-item block(s) after scoping".format(raw_items))

    re_videopage = r'<a\s+href="([^"]+)"'
    re_name = r'alt="([^"]+)"'
    re_img = r'src="([^"]+\.jpg[^"]*)"'
    re_duration = r'data-testid=["\']video-item-length["\']\s*>\s*([^\s<]+)'
    re_quality = r'data-testid=["\']video-item-resolution["\']\s*>\s*([^\s<]+)'

    utils.videos_list(
        site,
        "Playvid",
        html,
        delimiter,
        re_videopage,
        re_name,
        re_img,
        re_duration=re_duration,
        re_quality=re_quality,
        contextm=[(
            "[COLOR violet]Lookup Info[/COLOR]",
            "RunPlugin({}?mode={}.LookupInfo&url=)".format(
                utils.addon_sys, MODE_PREFIX),
        )],
    )

    nextp = re.search(
        r'class=["\']next["\'][^>]*>\s*<a\s*href=["\']([^"\']+)',
        html,
        re.I | re.S,
    )
    if not nextp:
        nextp = re.search(
            r'<a[^>]+(?:rel=["\']next["\']|data-testid=["\'][^"\']*next[^"\']*["\'])[^>]+href=["\']([^"\']+)',
            html,
            re.I | re.S,
        )
    if nextp:
        npurl = nextp.group(1).replace("&amp;", "&")
        if npurl.startswith("/"):
            npurl = site.url[:-1] + npurl
        site.add_dir("Next Page", npurl, "List", site.img_next)
        _log("parser next page={}".format(npurl))
    else:
        _log("parser did not find a next-page link")

    if raw_items == 0:
        utils.notify("SpankBang", "No video items parsed - check DIAG lines in kodi.log")


@site.register(default_mode=True)
def Main():
    sort_index = _entry_sort_index()
    listing_url = site.url + ENTRY_SORTS[sort_index][1]
    listing_html = _diagnostic_fetch(listing_url)
    signed_in = _logged_in_state(listing_html) == "true"
    username = (_username_from_page(listing_html) or _saved_username()) if signed_in else ""
    if username:
        _save_username(username)

    site.add_dir("[COLOR hotpink]Tags[/COLOR]", site.url + "tags", "Tags", site.img_cat)
    site.add_dir("[COLOR hotpink]Models[/COLOR]", site.url + "pornstars_alphabet", "ModelsAlphabet", site.img_models)
    site.add_dir("[COLOR hotpink]Channels[/COLOR]", site.url + "channels", "Channels", site.img_cat)
    site.add_dir("[COLOR hotpink]Creators[/COLOR]", site.url + "creators", "Creators", site.img_cat)
    site.add_dir("[COLOR hotpink]Search[/COLOR]", site.url + "s/", "Search", site.img_search)
    site.add_dir("[COLOR hotpink]Entry Videos: {} (change)[/COLOR]".format(
        ENTRY_SORTS[sort_index][0]), "", "SetEntrySort", site.img_cat, Folder=False)
    if signed_in:
        label = "Signed In - {}".format(username) if username else "Signed In"
        site.add_dir("[COLOR hotpink]{}[/COLOR]".format(label), "", "AccountStatus",
                     site.img_login, Folder=False)
    else:
        site.add_dir("[COLOR hotpink]Sign In[/COLOR]",
                     site.url + "users/auth?ajax=1&login=1", "Login",
                     site.img_login, Folder=False)
    site.add_dir("[COLOR hotpink]My Playlists[/COLOR]", site.url + "users/playlists",
                 "MyPlaylists", site.img_favorites)
    site.add_dir("[COLOR hotpink]Subscribed Playlists[/COLOR]",
                 site.url + "users/subscriptions_playlists", "SubscribedPlaylists",
                 site.img_favorites)
    site.add_dir("[COLOR hotpink]Open playlist URL[/COLOR]", "", "OpenPlaylistURL",
                 site.img_favorites, Folder=False)

    if listing_html:
        _parse_video_list(listing_html, listing_url)
    utils.eod()


@site.register()
def SetEntrySort():
    selected = xbmcgui.Dialog().select(
        "Entry videos", [label for label, path in ENTRY_SORTS])
    if selected < 0 or selected == _entry_sort_index():
        return
    if _save_entry_sort(selected):
        utils.refresh()


@site.register()
def AccountStatus():
    username = _saved_username()
    if username:
        utils.notify("SpankBang", "Signed in as {}".format(username))
        return
    value = xbmcgui.Dialog().input("Username to display", type=xbmcgui.INPUT_ALPHANUM)
    if _clean_username(value):
        _save_username(value)
        utils.refresh()


@site.register()
def List(url):
    if "?" not in url and "/new_videos/" in url:
        url = url + "?o=new&q=&d="

    html = _diagnostic_fetch(url)
    if not html:
        utils.eod()
        return

    _parse_video_list(html, url)
    utils.eod()


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(url, "Search")
        return
    List(url + keyword.replace(" ", "+") + "/")


@site.register()
def Tags(url):
    html = _diagnostic_fetch(url)
    if not html:
        utils.eod()
        return

    html = _normalize_links(html)
    matches = re.findall(
        r'<a\s+href="([^"]+)"\s+class="keyword">([^<]+)<',
        html,
        re.I | re.S,
    )

    if not matches:
        matches = re.findall(
            r'<a[^>]+href="([^"]+)"[^>]+data-testid=["\']tag["\'][^>]*>\s*([^<]+)',
            html,
            re.I | re.S,
        )

    seen = set()
    count = 0
    for href, name in sorted(matches, key=lambda x: x[1].lower()):
        if href in seen:
            continue
        seen.add(href)
        if href.startswith("/"):
            href = site.url[:-1] + href
        site.add_dir(name.strip(), href, "List")
        count += 1
    _log("Tags parser produced {} unique item(s)".format(count))
    utils.eod()


@site.register()
def ModelsAlphabet(url):
    html = _diagnostic_fetch(url)
    if not html:
        utils.eod()
        return

    matches = re.findall(
        r'href="([^"]+)"[^>]*data-testid=["\']alphabet-letter["\'][^>]*>\s*([^\s<]+)\s*<',
        html,
        re.I | re.S,
    )
    _log("ModelsAlphabet parser produced {} item(s)".format(len(matches)))
    for href, name in matches:
        if href.startswith("/"):
            href = site.url[:-1] + href
        site.add_dir(name.strip(), href, "Models")
    utils.eod()


@site.register()
def Models(url):
    html = _diagnostic_fetch(url)
    if not html:
        utils.eod()
        return

    matches = re.findall(
        r'<a\s+href="([^"]*/pornstar/[^"]*)"[^>]*>\s*([^\n<]+?)\s*<span[^>]*>\s*(\d+)\s*<',
        html,
        re.I | re.S,
    )
    _log("Models parser produced {} item(s)".format(len(matches)))
    for href, name, videos in matches:
        if href.startswith("/"):
            href = site.url[:-1] + href
        site.add_dir(
            "{} [COLOR hotpink]({})[/COLOR]".format(name.strip(), videos),
            href,
            "List",
        )
    utils.eod()


@site.register()
def Channels(url):
    _directory_index(url, "channels")


@site.register()
def Creators(url):
    _directory_index(url, "creators")


@site.register()
def Playvid(url, name, download=None):
    vp = utils.VideoPlayer(name, download)
    vp.progress.update(25, "[CR]Loading video page[CR]")

    html = _diagnostic_fetch(url)
    if not html:
        try:
            vp.progress.close()
        except Exception:
            pass
        return

    sources = {}
    srcs = re.findall(
        r"[\"'](240p|320p|480p|720p|1080p|4k)[\"']:\s*\[[\"']([^\"']+)",
        html,
        re.I | re.S,
    )
    _log("playback parser found quality keys={}".format(
        ",".join(sorted(set(q for q, _ in srcs))) if srcs else "<none>"
    ))
    for quality, videourl in srcs:
        if videourl:
            sources[quality] = videourl

    videourl = utils.prefquality(
        sources,
        sort_by=lambda x: 1081 if x == "4k" else int(x[:-1]),
        reverse=True,
    )
    if not videourl:
        _log("playback parser found no playable URL")
        utils.notify("SpankBang", "No playable source found - check kodi.log")
        try:
            vp.progress.close()
        except Exception:
            pass
        return

    videourl = videourl.replace(r"\u0026", "&")
    ua = _LAST_UA or utils.USER_AGENT
    videourl += "|User-Agent={}&Referer={}".format(ua, url)
    vp.play_from_direct_link(videourl)


class _LoginForm(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_form = False
        self.found = False
        self.fields = {}

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "form" and attributes.get("id") == "auth_login_form":
            self.in_form = True
            self.found = True
        elif self.in_form and tag == "input" and attributes.get("name"):
            self.fields[attributes["name"]] = attributes.get("value", "")

    def handle_endtag(self, tag):
        if tag == "form":
            self.in_form = False


def _login_accepted(response):
    response = (response or "").strip()
    if response in ("OK", "Log out"):
        return True
    try:
        answer = json.loads(response)
    except (ValueError, TypeError):
        return False
    return isinstance(answer, dict) and (
        answer.get("status") == "OK" or answer.get("success") is True
    )


def _login_response_category(response):
    """Classify the reply without recording its text or account information."""
    low = (response or "").lower()
    if not low:
        return "empty"
    if any(marker in low for marker in (
            "cf-chl", "challenge-platform", "just a moment",
            "checking your browser", "cloudflare ray id")):
        return "cloudflare challenge"
    if "captcha" in low or "turnstile" in low:
        return "captcha required"
    if any(marker in low for marker in ("too many attempts", "rate limit", "try again later")):
        return "rate limited"
    if any(marker in low for marker in (
            "incorrect password", "invalid password", "wrong password",
            "incorrect username", "invalid username", "invalid credentials",
            "invalid login", "incorrect login")):
        return "credentials rejected"
    if "access denied" in low or "forbidden" in low:
        return "access denied"
    if "auth_login_form" in low:
        return "login form returned"
    if low.lstrip().startswith(("<html", "<!doctype")):
        return "other HTML"
    return "other text"


class _VisibleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript"):
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _safe_form_changes(before, after):
    """Only return vocabulary words; never log returned HTML or user input."""
    def words(source):
        parser = _VisibleText()
        parser.feed(source or "")
        return re.findall(r"[a-z]+", " ".join(parser.parts).lower())

    old, new = words(before), words(after)
    delta = []
    for op, _a, _b, c, d in difflib.SequenceMatcher(
            None, old, new, autojunk=False).get_opcodes():
        if op in ("insert", "replace"):
            delta.extend(new[c:d])
    allowed = {
        "invalid", "incorrect", "wrong", "username", "password", "email",
        "account", "credentials", "csrf", "token", "expired", "blocked",
        "captcha", "verify", "verification", "please", "try", "again",
        "error", "required", "confirm", "activation", "login", "failed",
        "not", "found", "exist", "security", "code", "session", "too",
        "many", "attempts", "temporarily", "disabled",
    }
    return sorted(set(delta) & allowed)


@site.register()
def Login(url):
    """Submit the site's login form without logging credentials."""
    html = _diagnostic_fetch(url)
    if not html:
        return
    parser = _LoginForm()
    parser.feed(html)
    csrf = parser.fields.get("csrf_token")
    _log("login form found={} csrf token present={}; input names={}".format(
        parser.found, bool(csrf), ",".join(sorted(parser.fields))
    ))
    if not csrf:
        utils.notify("SpankBang", "Sign-in form or CSRF token unavailable")
        return

    dialog = xbmcgui.Dialog()
    username = dialog.input("SpankBang username", type=xbmcgui.INPUT_ALPHANUM)
    if not username:
        return
    password = dialog.input(
        "SpankBang password",
        type=xbmcgui.INPUT_ALPHANUM,
        option=xbmcgui.ALPHANUM_HIDE_INPUT,
    )
    if not password:
        return

    headers = {
        "Referer": url,
        "User-Agent": _LAST_UA or utils.USER_AGENT,
        "X-Requested-With": "XMLHttpRequest",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    }
    _log("login POST starting")
    try:
        result = utils._postHtml(url, form_data={
            "l_username": username,
            "l_password": password,
            "csrf_token": csrf,
        }, headers=headers)
    except Exception as exc:
        _log("login POST failed ({})".format(type(exc).__name__))
        utils.notify("SpankBang", "Sign-in failed - check kodi.log")
        return
    finally:
        del password

    accepted = _login_accepted(result)
    category = _login_response_category(result)
    if category == "login form returned":
        _log("login response added keywords={}".format(
            ",".join(_safe_form_changes(html, result)) or "<none>"
        ))
    _log("login POST completed; accepted={}; response type={}; size={}".format(
        accepted, category, len(result or "")
    ))

    # Some successful AJAX replies are plain text. Check the actual account
    # state before reporting a failure, without sending the password again.
    account_html = _diagnostic_fetch(site.url)
    state = _logged_in_state(account_html)
    _log("post-login home page state={}".format(state))
    if state == "true":
        _save_username(_username_from_page(account_html) or username)
        utils.notify("SpankBang", "Signed in. Open My Playlists.")
        utils.refresh()
    elif not account_html:
        utils.notify("SpankBang", "Could not confirm sign-in - check kodi.log")
    elif accepted:
        utils.notify("SpankBang", "Sign-in accepted, but session not retained")
    elif category == "credentials rejected":
        utils.notify("SpankBang", "Username or password rejected")
    elif category in ("cloudflare challenge", "captcha required", "access denied"):
        utils.notify("SpankBang", "Login request was blocked - check kodi.log")
    else:
        utils.notify("SpankBang", "Sign-in failed - check kodi.log")

class _PlaylistLinks(HTMLParser):
    """Collect playlist anchors, including image alt text and link metadata."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "a":
            self.current = {
                "href": attributes.get("href", ""),
                "title": attributes.get("title", "") or attributes.get("aria-label", ""),
                "alt": "", "img": "", "text": [],
                "rel": attributes.get("rel", ""),
                "class": attributes.get("class", ""),
            }
        elif tag == "img" and self.current is not None:
            self.current["alt"] = attributes.get("alt", "")
            self.current["img"] = (attributes.get("data-src") or
                                   attributes.get("src") or "")

    def handle_data(self, data):
        if self.current is not None:
            self.current["text"].append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.current is not None:
            self.links.append(self.current)
            self.current = None


def _playlist_entries(page_html, source_url):
    parser = _PlaylistLinks()
    parser.feed(page_html)
    entries = []
    seen = set()
    generic = {"show more", "view more", "more", "open", "view playlist"}
    for link in parser.links:
        target = urllib_parse.urljoin(source_url, html_lib.unescape(link["href"]))
        if not _safe_spankbang_url(target):
            continue
        parsed = urllib_parse.urlsplit(target)
        match = re.fullmatch(r"/([a-z0-9]+)/playlist/([^/]+)/?", parsed.path, re.I)
        if not match:
            continue
        canonical = urllib_parse.urlunsplit((parsed.scheme, parsed.netloc,
                                              parsed.path.rstrip("/") + "/", "", ""))
        if canonical in seen:
            continue
        seen.add(canonical)
        slug = urllib_parse.unquote_plus(match.group(2)).replace("_", " ")
        text_label = " ".join(" ".join(link["text"]).split())
        candidates = (text_label, link["title"], link["alt"])
        label = next((" ".join(candidate.split()) for candidate in candidates
                      if candidate and candidate.strip().lower() not in generic), slug)
        entries.append((label, canonical))
    return entries


def _directory_entries(page_html, source_url, kind):
    """Collect profile cards from the Channels or Creators directory."""
    main = re.search(r"<main\b[^>]*>(.*?)</main>", page_html, re.I | re.S)
    content = main.group(1) if main else page_html
    tag, testid = (("section", "trending-channels-section") if kind == "channel"
                   else ("ul", "trending-creators-section"))
    cards = re.search(
        r'<{}\b[^>]*data-testid=["\']{}["\'][^>]*>(.*?)</{}>'.format(tag, testid, tag),
        content, re.I | re.S)
    parser = _PlaylistLinks()
    parser.feed(cards.group(1) if cards else content)
    entries = []
    seen = {}
    path_pattern = re.compile(r"/[a-z0-9]+/{}/([^/]+)/?".format(kind), re.I)
    for link in parser.links:
        target = urllib_parse.urljoin(source_url, html_lib.unescape(link["href"]))
        if not _safe_spankbang_url(target):
            continue
        parsed = urllib_parse.urlsplit(target)
        match = path_pattern.fullmatch(parsed.path)
        if not match:
            continue
        canonical = urllib_parse.urlunsplit((parsed.scheme, parsed.netloc,
                                              parsed.path.rstrip("/") + "/", "", ""))
        raw_text = " ".join(" ".join(link["text"]).split())
        raw_text = re.sub(r"^(?:\d+(?:\.\d+)?[KMB]?\s+){1,3}", "", raw_text, flags=re.I)
        candidates = (link["title"], raw_text, link["alt"])
        label = next((re.sub(r"[\[\]\r\n]", "", html_lib.unescape(value)).strip()[:100]
                      for value in candidates if value and value.strip()), "")
        if not label:
            label = urllib_parse.unquote_plus(match.group(1)).replace("_", " ")
        image = urllib_parse.urljoin(source_url, link["img"]) if link["img"] else ""
        if canonical in seen:
            index = seen[canonical]
            if image and not entries[index][2]:
                entries[index] = (label, canonical, image)
            continue
        seen[canonical] = len(entries)
        entries.append((label, canonical, image))
    return entries


def _directory_next_page(page_html, source_url, kind):
    parsed_source = urllib_parse.urlsplit(source_url)
    current = re.fullmatch(r"/{}(?:/(\d+))?/?".format(kind), parsed_source.path, re.I)
    if not current:
        return ""
    next_number = int(current.group(1) or 1) + 1
    parser = _PlaylistLinks()
    parser.feed(page_html)
    for link in parser.links:
        target = urllib_parse.urljoin(source_url, html_lib.unescape(link["href"]))
        if not _safe_spankbang_url(target):
            continue
        target_path = urllib_parse.urlsplit(target).path
        match = re.fullmatch(r"/{}(?:/(\d+))?/?".format(kind), target_path, re.I)
        if match and int(match.group(1) or 1) == next_number:
            return target
    return ""


def _avatar_cache_path(url):
    """Return an existing local avatar, if it was fetched on an earlier visit."""
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
    for extension in ("jpg", "png", "webp"):
        path = os.path.join(AVATAR_DIR, "{}.{}".format(digest, extension))
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            return path
    return ""


def _cache_avatar(url):
    """Download an avatar with the page's browser identity for Kodi artwork."""
    parsed = urllib_parse.urlsplit(url)
    if not _safe_spankbang_url(url) or not parsed.path.startswith("/avatar/"):
        return url
    cached = _avatar_cache_path(url)
    if cached:
        return cached
    try:
        opener = urllib_request.build_opener(urllib_request.HTTPCookieProcessor(utils.cj))
        request = urllib_request.Request(url, headers={
            "User-Agent": _cached_user_agent() or utils.USER_AGENT,
            "Referer": site.url,
            "Accept": "image/avif,image/webp,image/png,image/jpeg,*/*;q=0.8",
        })
        with opener.open(request, timeout=5) as response:
            final_url = response.geturl()
            if (response.getcode() != 200 or not _safe_spankbang_url(final_url)
                    or not urllib_parse.urlsplit(final_url).path.startswith("/avatar/")):
                return url
            data = response.read(2 * 1024 * 1024 + 1)
        if len(data) > 2 * 1024 * 1024:
            return url
        if data.startswith(b"\xff\xd8\xff"):
            extension = "jpg"
        elif data.startswith(b"\x89PNG\r\n\x1a\n"):
            extension = "png"
        elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
            extension = "webp"
        else:
            return url
        os.makedirs(AVATAR_DIR, exist_ok=True)
        filename = hashlib.sha256(url.encode("utf-8")).hexdigest() + "." + extension
        path = os.path.join(AVATAR_DIR, filename)
        temp = path + ".tmp.{}".format(threading.get_ident())
        try:
            with open(temp, "wb") as output:
                output.write(data)
            os.replace(temp, path)
        finally:
            if os.path.exists(temp):
                os.remove(temp)
        return path
    except (OSError, ValueError, AttributeError):
        return url
    except Exception:
        # Artwork should never prevent the directory from opening.
        return url


def _directory_artwork(entries):
    images = list(dict.fromkeys(image for _, _, image in entries if image))
    artwork = {image: _avatar_cache_path(image) or image for image in images}
    uncached = [image for image in images if artwork[image] == image]
    if uncached:
        # Avoid waiting on every image when the site blocks direct avatar GETs.
        first = uncached.pop(0)
        artwork[first] = _cache_avatar(first)
        if artwork[first] != first:
            with ThreadPoolExecutor(max_workers=8) as pool:
                for image, result in zip(uncached, pool.map(_cache_avatar, uncached)):
                    artwork[image] = result
    local_count = sum(bool(image and os.path.isfile(artwork[image])) for image in images)
    _log("directory avatars: {} local, {} remote fallback".format(
        local_count, len(images) - local_count))
    return artwork


def _add_profile_dir(label, target, image):
    """Expose profile artwork in Kodi's icon, thumb and poster views."""
    if site.widget:
        return
    art = image or site.img_cat
    mode = site.get_full_mode("List")
    url = (basics.addon_sys + "?url=" + urllib_parse.quote_plus(target)
           + "&mode=" + mode + "&name=" + urllib_parse.quote_plus(label))
    item = xbmcgui.ListItem(label)
    item.setArt({"thumb": art, "icon": art, "poster": art,
                 "fanart": os.path.join(basics.rootDir, "fanart.jpg")})
    if basics.KODIVER > 19.8:
        item.getVideoInfoTag().setTitle(label)
    else:
        item.setInfo("Video", {"Title": label})
    favorite = (basics.addon_sys + "?url=" + urllib_parse.quote_plus(target)
                + "&favmode=" + mode + "&mode=favorites.add_listitem"
                + "&img=" + urllib_parse.quote_plus(art)
                + "&name=" + urllib_parse.quote_plus(label))
    menu = [
        ("[COLOR hotpink]Add item to ...[/COLOR]", "RunPlugin({})".format(favorite)),
        ("[COLOR hotpink]Addon settings[/COLOR]",
         "RunPlugin({}?mode=utils.openSettings)".format(basics.addon_sys)),
        ("[COLOR hotpink]Set this view as default[/COLOR]",
         "RunPlugin({}?mode=utils.setview)".format(basics.addon_sys)),
    ]
    item.addContextMenuItems(menu, replaceItems=False)
    xbmcplugin.addDirectoryItem(handle=basics.addon_handle, url=url,
                                listitem=item, isFolder=True)


def _directory_index(url, kind):
    if not _safe_spankbang_url(url) or not re.fullmatch(
            r"/{}(?:/\d+)?/?".format(kind), urllib_parse.urlsplit(url).path, re.I):
        utils.eod()
        return
    page_html = _diagnostic_fetch(url)
    if not page_html:
        utils.eod()
        return
    entries = _directory_entries(page_html, url, kind[:-1])
    artwork = _directory_artwork(entries)
    for label, target, image in entries:
        _add_profile_dir(label, target, artwork.get(image, image))
    next_url = _directory_next_page(page_html, url, kind)
    if next_url:
        site.add_dir("Next Page", next_url, "Channels" if kind == "channels" else "Creators",
                     site.img_next)
    _log("{} directory found {} profiles; next page={}".format(kind, len(entries), bool(next_url)))
    if not entries and not next_url:
        utils.notify("SpankBang", "No {} found on this page".format(kind))
    utils.eod()


def _lookup_label(link, path, group):
    generic = {"show more", "view more", "more", "open", "view playlist"}
    # A video thumbnail's anchor text is its duration (for example "74m").
    # The image alt text carries the actual video title.
    if group == "Related Videos":
        candidates = (link["alt"], link["title"])
    else:
        candidates = (" ".join(link["text"]), link["title"], link["alt"])
    label = ""
    for candidate in candidates:
        value = " ".join(html_lib.unescape(candidate or "").split())
        value = re.sub(r"[\[\]\r\n]", "", value).strip()
        if value and value.lower() not in generic:
            label = value[:110]
            break
    if not label:
        label = urllib_parse.unquote_plus(path.rstrip("/").split("/")[-1]).replace("_", " ")[:110]
    if group == "Related Videos":
        text = " ".join(link["text"])
        duration = re.search(r"\b\d{1,3}(?::\d{2}){1,2}\b|\b\d{1,4}\s*(?:h|m|s)\b",
                             text, re.I)
        if duration:
            label += " ({})".format(duration.group(0).replace(" ", ""))
    return label


class _VideoTagLinks(_PlaylistLinks):
    """Collect only links inside the selected video's video-tags container."""
    def __init__(self):
        super().__init__()
        self.depth = 0
        self.root_tag = ""
        self.found = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if not self.depth and not self.found and attributes.get("data-testid") == "video-tags":
            self.root_tag = tag
            self.depth = 1
            self.found = True
        elif self.depth and tag == self.root_tag:
            self.depth += 1
        if self.depth:
            super().handle_starttag(tag, attrs)

    def handle_data(self, data):
        if self.depth:
            super().handle_data(data)

    def handle_endtag(self, tag):
        if self.depth:
            super().handle_endtag(tag)
            if tag == self.root_tag:
                self.depth -= 1


def _video_lookup_entries(page_html, source_url):
    """Find direct links shown on the video page, preserving page order."""
    main = re.search(r"<main\b[^>]*>(.*?)</main>", page_html, re.I | re.S)
    content = main.group(1) if main else page_html
    parser = _PlaylistLinks()
    parser.feed(content)

    # Related video cards have their own performers and tags, sometimes before
    # any video-list marker. The current video's pills live in video-tags.
    details = _VideoTagLinks()
    details.feed(content)
    groups = {key: [] for key in (
        "Uploader", "Performers", "Tags", "Related Playlists", "Related Videos")}
    seen = {key: set() for key in groups}
    patterns = (
        ("Uploader", re.compile(
            r"(?:/[a-z0-9]+/(?:channel|user)/[^/]+|/profile/[^/]+(?:/videos)?|/users/(?!playlists|subscriptions_playlists|auth)[^/]+)/?$",
            re.I)),
        ("Performers", re.compile(r"/[a-z0-9]+/pornstar/[^/]+/?$", re.I)),
        ("Tags", re.compile(r"/s/[^/]+/?$", re.I)),
        ("Related Playlists", re.compile(r"/[a-z0-9]+/playlist/[^/]+/?$", re.I)),
        ("Related Videos", re.compile(r"/[a-z0-9]+/video/[^/]+/?$", re.I)),
    )
    source_path = urllib_parse.urlsplit(source_url).path
    source_id = re.match(r"/([a-z0-9]+)/video/", source_path, re.I)
    if not source_id:
        source_id = re.match(r"/[a-z0-9]+-([a-z0-9]+)/playlist/", source_path, re.I)
    for group, pattern in patterns:
        links = details.links if group in ("Uploader", "Performers", "Tags") else parser.links
        for link in links:
            target = urllib_parse.urljoin(source_url, html_lib.unescape(link["href"]))
            if not _safe_spankbang_url(target):
                continue
            parsed = urllib_parse.urlsplit(target)
            match = pattern.fullmatch(parsed.path)
            if not match:
                continue
            if group == "Uploader" and groups[group]:
                continue
            if group == "Related Videos" and source_id and parsed.path.lower().startswith(
                    "/{}/video/".format(source_id.group(1).lower())):
                continue
            canonical = urllib_parse.urlunsplit((parsed.scheme, parsed.netloc,
                                                  parsed.path.rstrip("/") + "/", "", ""))
            if canonical not in seen[group]:
                seen[group].add(canonical)
                image = urllib_parse.urljoin(source_url, link["img"]) if link["img"] else ""
                groups[group].append((_lookup_label(link, parsed.path, group), canonical, image))
    return groups


def _subscribe_context(playlist_url):
    plugin_url = (utils.addon_sys + "?mode={}.SubscribePlaylist&url=".format(MODE_PREFIX)
                  + urllib_parse.quote_plus(playlist_url))
    return [("[COLOR violet]Subscribe to playlist[/COLOR]",
             "RunPlugin({})".format(plugin_url))]


def _add_related_playlist(label, target, image):
    try:
        site.add_dir(label, target, "Playlist", image or site.img_favorites,
                     contextm=_subscribe_context(target))
    except TypeError:
        # Older CuMination builds may not pass context menus through add_dir.
        site.add_dir(label, target, "Playlist", image or site.img_favorites)
        site.add_dir("[COLOR violet]Subscribe - {}[/COLOR]".format(label), target,
                     "SubscribePlaylist", site.img_favorites, Folder=False)


@site.register()
def LookupInfo(url):
    # Playlist video cards use /playlist-id-video-id/playlist/name instead of
    # the usual /video-id/video/title. A playlist folder has no hyphenated id.
    video_path = urllib_parse.urlsplit(url).path
    if not _safe_spankbang_url(url) or not re.fullmatch(
            r"/(?:[a-z0-9]+/video/[^/]+|[a-z0-9]+-[a-z0-9]+/playlist/[^/]+)/?",
            video_path, re.I):
        utils.notify("SpankBang", "Invalid video URL")
        return
    html = _diagnostic_fetch(url)
    if not html:
        return
    groups = _video_lookup_entries(html, url)
    choices = []
    for group, entries in groups.items():
        for label, target, image in entries:
            choices.append(("{} - {}".format(group, label), group, target, label))
    _log("lookup found uploader={} performers={} tags={} playlists={} videos={}".format(
        *(len(groups[key]) for key in groups)))
    if not choices:
        utils.notify("SpankBang", "No lookup links found on this video page")
        return

    # The standard Kodi picker is the same popup used by WhoresHub Lookup Info.
    selected = xbmcgui.Dialog().select("Choose item", [item[0] for item in choices])
    if selected < 0:
        return
    display, group, target, label = choices[selected]
    if group == "Related Playlists":
        state = _logged_in_state(html)
        if state == "unknown":
            state = _logged_in_state(_diagnostic_fetch(site.url))
        if state == "true":
            action = xbmcgui.Dialog().select(
                "Playlist - {}".format(label),
                ["Open playlist", "Subscribe to playlist"],
            )
            if action == 1:
                SubscribePlaylist(target)
                return
            if action < 0:
                return
        mode = "Playlist"
    elif group == "Related Videos":
        mode = "Playvid"
    else:
        mode = "List"

    plugin_url = (utils.addon_sys + "?mode={}.{}&url={}".format(
        MODE_PREFIX, mode, urllib_parse.quote_plus(target)))
    if mode == "Playvid":
        plugin_url += "&name={}".format(urllib_parse.quote_plus(display))
        xbmc.executebuiltin("PlayMedia({})".format(plugin_url))
    else:
        xbmc.executebuiltin("Container.Update({})".format(plugin_url))


class _SubscribeControls(HTMLParser):
    """Identify an explicit subscribe control without guessing site endpoints."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms = []
        self.controls = []
        self.form = None
        self.control = None
        self.csrf = ""

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if tag == "meta" and data.get("name", "").lower() in ("csrf-token", "csrf_token"):
            self.csrf = data.get("content", "")
        if tag == "form":
            self.form = {"action": data.get("action", ""),
                         "method": data.get("method", "post").lower(),
                         "fields": {}, "hint": " ".join((data.get("id", ""), data.get("class", "")))}
            self.forms.append(self.form)
        elif tag == "input":
            if self.form is not None and data.get("name"):
                self.form["fields"][data["name"]] = data.get("value", "")
            if data.get("type", "").lower() in ("submit", "button"):
                self.controls.append((data, data.get("value", ""), self.form))
        elif tag in ("button", "a") or (tag == "span" and
                "save_subscription" in data.get("onclick", "")):
            self.control = {"tag": tag, "attrs": data, "text": [], "form": self.form}

    def handle_data(self, data):
        if self.control is not None:
            self.control["text"].append(data)

    def handle_endtag(self, tag):
        if self.control is not None and tag == self.control["tag"]:
            self.controls.append((self.control["attrs"],
                                  " ".join(self.control["text"]), self.control["form"]))
            self.control = None
        if tag == "form":
            self.form = None


def _subscribe_action(page_html, playlist_url):
    parser = _SubscribeControls()
    parser.feed(page_html)
    # The playlist page uses a span with a JavaScript click handler. Its
    # function calls api_call('user/subscribe_playlist', id), which sends
    # POST /api/user/subscribe_playlist with form fields id and data=0.
    for attrs, label, form in parser.controls:
        onclick = attrs.get("onclick", "")
        match = re.fullmatch(
            r"\s*save_subscription\(\s*['\"](\d{1,20})['\"]\s*,\s*this\s*,\s*"
            r"['\"]playlist['\"]\s*\)\s*;?\s*", onclick, re.I)
        if not match:
            continue
        if "subscribed" in (attrs.get("class", "").lower().split()):
            return ("already", "", {}, "")
        return (urllib_parse.urljoin(playlist_url, "/api/user/subscribe_playlist"),
                "post", {"id": match.group(1), "data": "0"}, "")

    already_subscribed = False
    for attrs, label, form in parser.controls:
        hint = " ".join((label, attrs.get("title", ""), attrs.get("aria-label", ""),
                         attrs.get("id", ""), attrs.get("class", ""),
                         form["hint"] if form else "")).lower()
        if "unsubscribe" in hint:
            already_subscribed = True
            continue
        if "subscribe" not in hint:
            continue
        action = (attrs.get("hx-post") or attrs.get("data-subscribe-url") or
                  attrs.get("data-url") or attrs.get("data-endpoint") or
                  attrs.get("data-href") or attrs.get("formaction") or
                  attrs.get("href") or (form["action"] if form else ""))
        if not action or action.startswith(("#", "javascript:")):
            continue
        target = urllib_parse.urljoin(playlist_url, html_lib.unescape(action))
        if not _safe_spankbang_url(target):
            continue
        method = (attrs.get("formmethod") or attrs.get("data-method") or
                  (form["method"] if form else "post")).lower()
        if attrs.get("hx-post"):
            method = "post"
        if method not in ("get", "post"):
            continue
        fields = dict(form["fields"]) if form else {}
        if attrs.get("name"):
            fields[attrs["name"]] = attrs.get("value", "")
        if parser.csrf and "csrf_token" not in fields:
            fields["csrf_token"] = parser.csrf
        return target, method, fields, parser.csrf
    return ("already", "", {}, "") if already_subscribed else None


def _subscribe_response_accepted(response):
    try:
        answer = json.loads(response or "")
    except (ValueError, TypeError):
        answer = None
    if isinstance(answer, dict):
        return (answer.get("success") is True or answer.get("subscribed") is True or
                str(answer.get("status", "")).lower() in ("ok", "success"))
    return (response or "").strip().lower() in ("ok", "subscribed")


@site.register()
def SubscribePlaylist(url):
    if not _safe_spankbang_url(url) or not re.fullmatch(
            r"/[a-z0-9]+/playlist/[^/]+/?", urllib_parse.urlsplit(url).path, re.I):
        utils.notify("SpankBang", "Invalid playlist URL")
        return
    html = _diagnostic_fetch(url)
    if not html:
        return
    state = _logged_in_state(html)
    if state == "unknown":
        state = _logged_in_state(_diagnostic_fetch(site.url))
    if state != "true":
        utils.notify("SpankBang", "Sign in before subscribing to playlists")
        return
    action = _subscribe_action(html, url)
    if action and action[0] == "already":
        utils.notify("SpankBang", "Already subscribed to this playlist")
        return
    if not action:
        utils.notify("SpankBang", "Subscribe control unavailable; check kodi.log")
        _log("playlist subscribe action not exposed in page markup")
        return
    target, method, fields, csrf = action
    try:
        if method == "get":
            response = _diagnostic_fetch(target)
        else:
            headers = {"Referer": url, "User-Agent": _cached_user_agent() or utils.USER_AGENT,
                       "Origin": "{}://{}".format(*urllib_parse.urlsplit(url)[:2]),
                       "X-Requested-With": "XMLHttpRequest",
                       "Accept": "application/json, text/javascript, */*; q=0.01",
                       "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"}
            if csrf:
                headers["X-CSRF-Token"] = csrf
            response = utils._postHtml(target, form_data=fields, headers=headers)
    except Exception as exc:
        _log("playlist subscribe request failed ({})".format(type(exc).__name__))
        utils.notify("SpankBang", "Could not subscribe; check kodi.log")
        return
    # The site's JavaScript changes the button before the AJAX reply arrives,
    # so confirm the persisted state with a fresh page request.
    after_html = _diagnostic_fetch(url)
    after_action = _subscribe_action(after_html, url) if after_html else None
    if after_action and after_action[0] == "already":
        utils.notify("SpankBang", "Subscribed to playlist")
    elif _subscribe_response_accepted(response):
        utils.notify("SpankBang", "Request accepted; check Subscribed Playlists")
    else:
        _log("playlist subscribe response unconfirmed; type={}".format(
            _login_response_category(response)))
        utils.notify("SpankBang", "Could not confirm subscription; check Subscribed Playlists")


def _playlist_index_path(path, expected_path):
    path = path.rstrip("/")
    return path == expected_path or bool(re.fullmatch(
        re.escape(expected_path) + r"/\d+", path
    ))


def _playlist_next_page(page_html, source_url, expected_path):
    parser = _PlaylistLinks()
    parser.feed(page_html)
    source = urllib_parse.urlsplit(source_url)
    source_key = (source.path.rstrip("/"), source.query)
    for link in parser.links:
        target = urllib_parse.urljoin(source_url, html_lib.unescape(link["href"]))
        if not _safe_spankbang_url(target):
            continue
        parsed = urllib_parse.urlsplit(target)
        if not _playlist_index_path(parsed.path, expected_path):
            continue
        if (parsed.path.rstrip("/"), parsed.query) == source_key:
            continue
        label = " ".join(" ".join(link["text"]).lower().split())
        classes = link["class"].lower().split()
        is_next = ("next" in link["rel"].lower().split() or
                   "next" in classes or
                   label in ("next", "next page", "show more", "load more"))
        if is_next:
            return urllib_parse.urlunsplit((parsed.scheme, parsed.netloc,
                                            parsed.path, parsed.query, ""))
    return ""


def _playlist_index(url, expected_path, title):
    parsed = urllib_parse.urlsplit(url)
    if not _safe_spankbang_url(url) or not _playlist_index_path(parsed.path, expected_path):
        utils.eod()
        return
    html = _diagnostic_fetch(url)
    if not html:
        utils.eod()
        return
    if (_logged_in_state(html) == "false" or
            re.search(r'id=["\']auth_login_form["\']', html, re.I)):
        site.add_dir("[COLOR hotpink]Sign in to see {}[/COLOR]".format(title),
                     site.url + "users/auth?ajax=1&login=1", "Login",
                     site.img_login, Folder=False)
        utils.eod()
        return

    entries = _playlist_entries(html, url)
    for label, href in entries:
        site.add_dir(label, href, "Playlist")

    _log("{} parser produced {} unique playlist(s)".format(title, len(entries)))
    next_url = _playlist_next_page(html, url, expected_path)
    if next_url:
        next_mode = "SubscribedPlaylists" if title == "Subscribed Playlists" else "MyPlaylists"
        site.add_dir("Next Page", next_url, next_mode, site.img_next)
    if not entries and not next_url:
        utils.notify("SpankBang", "No {} found on this page".format(title.lower()))
    utils.eod()


@site.register()
def MyPlaylists(url):
    _playlist_index(url, "/users/playlists", "My Playlists")


@site.register()
def SubscribedPlaylists(url):
    _playlist_index(url, "/users/subscriptions_playlists", "Subscribed Playlists")


@site.register()
def OpenPlaylistURL():
    value = xbmcgui.Dialog().input(
        "SpankBang playlist URL",
        type=xbmcgui.INPUT_ALPHANUM,
    )
    value = (value or "").strip()
    if not value:
        return
    if value.startswith("/"):
        value = site.url[:-1] + value
    if not value.startswith("http") or "/playlist/" not in value:
        utils.notify("SpankBang", "That does not look like a SpankBang playlist URL")
        return

    Playlist(value)


@site.register()
def Playlist(url):
    html = _diagnostic_fetch(url)
    if not html:
        utils.eod()
        return
    _parse_video_list(html, url)
    utils.eod()
