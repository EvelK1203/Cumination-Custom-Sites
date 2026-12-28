# -*- coding: utf-8 -*-
"""RedGIFs public video catalogue for CuMination (Kodi 19+)."""

import base64
import hashlib
import html
import json
import os
import re
import sys
import tempfile
import time
from urllib import error, parse

from kodi_six import xbmc, xbmcgui
from resources.lib import basics, utils
from resources.lib.customsite import CustomSite


BASE = "https://www.redgifs.com/"
API = "https://api.redgifs.com"
AUTHOR = "EvelK"
SITE_ID = "redgifs_evelk"
NAME = "RedGIFs"
PAGE_SIZE = 40
CACHE_SECONDS = 90
PROPERTY = "cumination.EvelK.redgifs."
site = CustomSite(AUTHOR, SITE_ID)


class _APIError(Exception):
    def __init__(self, message, status=0):
        Exception.__init__(self, message)
        self.status = status


def _clean(value):
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", html.unescape(value)).strip()


def _number(value, default=0):
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return default


def _window():
    return xbmcgui.Window(10000)


def _property(name):
    try:
        return _window().getProperty(PROPERTY + name)
    except Exception:
        return ""


def _set_property(name, value):
    try:
        _window().setProperty(PROPERTY + name, value)
    except Exception:
        pass


def _headers(referer=BASE, token=None):
    result = {"User-Agent": utils.USER_AGENT, "Referer": referer,
              "Origin": BASE.rstrip("/"), "Accept": "application/json",
              "Accept-Encoding": "identity", "X-CustomHeader": referer}
    if token:
        result["Authorization"] = "Bearer " + token
    return result


def _request(endpoint, params=None, token=None, referer=BASE):
    # All API traffic stays on RedGIFs; media URLs are handled separately.
    if not endpoint.startswith(("/v1/", "/v2/")):
        raise _APIError("Invalid RedGIFs API route")
    url = API + endpoint
    if params:
        url += "?" + parse.urlencode(params)
    request = utils.Request(url, headers=_headers(referer, token))
    try:
        response = utils.urlopen(request, timeout=20)
        try:
            raw = response.read()
        finally:
            response.close()
    except error.HTTPError as exc:
        status = exc.code
        try:
            raw = exc.read()
            body = json.loads(raw.decode("utf-8", "replace"))
            issue = body.get("error", body.get("message", ""))
            if isinstance(issue, dict):
                issue = issue.get("message") or issue.get("code") or ""
            message = _clean(issue)[:160]
        except Exception:
            message = ""
        finally:
            exc.close()
        raise _APIError(message or "RedGIFs returned HTTP {}".format(status), status)
    except (error.URLError, OSError) as exc:
        raise _APIError("Unable to connect to RedGIFs ({})".format(type(exc).__name__))
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except (ValueError, UnicodeError):
        raise _APIError("RedGIFs is unavailable or returned a non-JSON page")
    if isinstance(data, dict) and data.get("error"):
        issue = data["error"]
        message = issue.get("message", "RedGIFs API error") if isinstance(issue, dict) else str(issue)
        raise _APIError(_clean(message)[:160])
    return data


def _token(refresh=False):
    now = time.time()
    if not refresh:
        try:
            saved = json.loads(_property("token"))
            if saved.get("token") and float(saved.get("expires", 0)) > now:
                return saved["token"]
        except (ValueError, TypeError, AttributeError):
            pass
    _set_property("token", "")
    data = _request("/v2/auth/temporary")
    token = data.get("token", "") if isinstance(data, dict) else ""
    if not isinstance(token, str) or not token:
        raise _APIError("RedGIFs did not issue a temporary token")
    expires = now + 540
    try:
        segment = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))
        expiry = float(claims.get("exp", expires + 45)) - 45
        expires = min(expires, expiry)
    except (ValueError, IndexError, TypeError, AttributeError):
        pass
    # Anonymous tokens remain in Kodi memory, never in the package or settings.
    _set_property("token", json.dumps({"token": token, "expires": expires}))
    return token


def _cache_path(endpoint, params):
    profile = getattr(basics, "profileDir", "")
    if not profile:
        return ""
    key = json.dumps([endpoint, params or {}], sort_keys=True, ensure_ascii=True)
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return os.path.join(profile, SITE_ID + "_cache", digest + ".json")


def _cache_read(path):
    if not path:
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            saved = json.load(handle)
        if float(saved["expires"]) > time.time():
            return saved["data"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _cache_write(path, data):
    if not path:
        return
    temporary = None
    try:
        directory = os.path.dirname(path)
        os.makedirs(directory, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory,
                                         suffix=".tmp", delete=False) as handle:
            temporary = handle.name
            json.dump({"expires": time.time() + CACHE_SECONDS, "data": data}, handle)
        os.replace(temporary, path)
        temporary = None
        files = [os.path.join(directory, name) for name in os.listdir(directory)
                 if name.endswith(".json")]
        if len(files) > 48:
            for old in sorted(files, key=os.path.getmtime)[:-48]:
                try:
                    os.remove(old)
                except OSError:
                    pass
    except (OSError, ValueError, TypeError):
        pass
    finally:
        if temporary:
            try:
                os.remove(temporary)
            except OSError:
                pass


def _api(endpoint, params=None, referer=BASE, fresh=False):
    path = _cache_path(endpoint, params) if not fresh else ""
    cached = _cache_read(path)
    if cached is not None:
        return cached
    token = _token()
    try:
        data = _request(endpoint, params, token, referer)
    except _APIError as exc:
        if exc.status != 401:
            raise
        token = _token(refresh=True)
        data = _request(endpoint, params, token, referer)
    _cache_write(path, data)
    utils.kodilog("RedGIFs: {} loaded".format(endpoint))
    return data


def _payload(data):
    if isinstance(data, dict) and isinstance(data.get("data"), dict):
        return data["data"]
    return data


def _rows(data, keys):
    data = _payload(data)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in keys:
            if isinstance(data.get(key), list):
                return data[key]
    return None


def _load_candidates(key, candidates, referer, keys):
    preferred = _number(_property("endpoint." + key), -1)
    order = list(range(len(candidates)))
    if preferred in order:
        order.remove(preferred)
        order.insert(0, preferred)
    failure = None
    for index in order:
        endpoint, params = candidates[index]
        try:
            data = _api(endpoint, params, referer)
            if _rows(data, keys) is None:
                raise _APIError("Unexpected RedGIFs listing format", 404)
            _set_property("endpoint." + key, str(index))
            return _payload(data)
        except _APIError as exc:
            failure = exc
            # Only retired routes / incompatible query formats have fallbacks.
            if exc.status not in (400, 404, 405, 410):
                raise
    raise failure or _APIError("No RedGIFs listing route available")


def _web_parts(url):
    parts = parse.urlsplit(url or BASE)
    if parts.scheme != "https" or parts.hostname not in ("redgifs.com", "www.redgifs.com"):
        raise _APIError("Invalid RedGIFs page URL")
    return parts, dict(parse.parse_qsl(parts.query, keep_blank_values=True))


def _page_url(url, page):
    parts, query = _web_parts(url)
    query["page"] = str(page)
    return parse.urlunsplit((parts.scheme, parts.netloc, parts.path,
                            parse.urlencode(query), ""))


def _page_number(url):
    _, query = _web_parts(url)
    return max(1, _number(query.get("page"), 1))


def _next_page(data, page, raw_count, count=PAGE_SIZE):
    payload = _payload(data)
    meta = dict(payload) if isinstance(payload, dict) else {}
    for key in ("pagination", "meta"):
        if isinstance(meta.get(key), dict):
            meta = dict(meta[key], **meta)
    if "pages" in meta or "totalPages" in meta:
        return page + 1 if page < _number(meta.get("pages", meta.get("totalPages"))) else None
    if "hasMore" in meta or "has_more" in meta:
        more = meta.get("hasMore", meta.get("has_more"))
        return page + 1 if more in (True, 1, "true") else None
    if "nextPage" in meta:
        following = _number(meta["nextPage"])
        return following if following > page else None
    total = meta.get("total", meta.get("totalCount"))
    if total is not None:
        return page + 1 if page * count < _number(total) else None
    return page + 1 if raw_count >= count else None


def _video_rows(data):
    return _rows(data, ("gifs", "items", "previews")) or []


def _gif(row):
    if isinstance(row, dict):
        return row.get("gif") if isinstance(row.get("gif"), dict) else row
    return {}


def _is_video(gif):
    kind = gif.get("type")
    if kind in (2, "2", "i", "image", "photo"):
        return False
    if kind in (1, "1", "g", "video", "gif"):
        return True
    urls = gif.get("urls") if isinstance(gif.get("urls"), dict) else {}
    return bool(gif.get("duration") or gif.get("hls") or
                any(re.search(r"\.(?:mp4|webm|m3u8)(?:[?#]|$)", str(urls.get(key, "")), re.I)
                    for key in ("hd", "sd", "hls", "mp4")))


def _thumbnail(gif):
    urls = gif.get("urls") if isinstance(gif.get("urls"), dict) else {}
    return (urls.get("poster") or urls.get("thumbnail") or
            gif.get("thumbnail") or gif.get("poster") or "")


def _art(url, fallback):
    if isinstance(url, str) and url.startswith("https://"):
        return url + "|" + parse.urlencode({"User-Agent": utils.USER_AGENT, "Referer": BASE})
    return fallback


def _duration(gif):
    seconds = _number(gif.get("duration"))
    if seconds <= 0:
        return ""
    if seconds >= 3600:
        return "{}:{:02d}:{:02d}".format(seconds // 3600, seconds // 60 % 60, seconds % 60)
    return "{:02d}:{:02d}".format(seconds // 60, seconds % 60)


def _tags(gif):
    values = gif.get("tags") or []
    if isinstance(values, str):
        values = [values]
    return [label for label in (_clean(value) for value in values) if label]


def _title(gif):
    title = _clean(gif.get("title") or gif.get("caption") or gif.get("description"))
    creator = _clean(gif.get("userName") or gif.get("username"))
    if not title:
        title = ", ".join(_tags(gif)[:4]) or _clean(gif.get("id")) or "RedGIFs video"
    return "{} - {}".format(creator, title) if creator else title


def _route(mode, url):
    return sys.argv[0] + "?" + parse.urlencode({"mode": site.get_full_mode(mode), "url": url})


def _add_videos(data):
    seen = set()
    added = 0
    for row in _video_rows(data):
        gif = _gif(row)
        identity = _clean(gif.get("id")).lower()
        if not re.fullmatch(r"[a-z0-9]+", identity) or identity in seen or not _is_video(gif):
            continue
        seen.add(identity)
        url = BASE + "watch/" + identity
        title = _title(gif)
        description = _clean(gif.get("caption") or gif.get("description")) or title
        context = [("[COLOR hotpink]Lookup Info[/COLOR]",
                    "RunPlugin({})".format(_route("LookupInfo", url)))]
        site.add_download_link(title, url, "Playvid",
                               _art(_thumbnail(gif), site.img_movies), description,
                               contextm=context, duration=_duration(gif))
        added += 1
    return added


def _video_candidates(url, page):
    parts, query = _web_parts(url)
    path = parts.path.rstrip("/")
    params = {"page": page, "count": PAGE_SIZE, "type": "g"}
    if path in ("", "/explore/gifs"):
        if not path:
            return "home", [("/v2/feeds/trending/popular", dict(params)),
                            ("/v2/gifs/search", dict(params, order="trending"))]
        return "gifs", [("/v2/feeds/trending/popular", dict(params, order="top_week")),
                        ("/v2/gifs/search", dict(params, order="top7"))]
    match = re.fullmatch(r"/users/([^/]+)", path)
    if match:
        user = parse.quote(parse.unquote(match.group(1)), safe="")
        return "user", [("/v2/users/{}/search".format(user), dict(params, order="latest"))]
    match = re.fullmatch(r"/niches/([^/]+)", path)
    if match:
        niche = parse.quote(parse.unquote(match.group(1)), safe="")
        # The niche API currently rejects order=trending. Use its default.
        return "niche", [("/v2/niches/{}/gifs".format(niche), dict(params))]
    if path == "/search/gifs":
        term = query.get("query", "").strip()
        if not term:
            raise _APIError("Enter a search keyword")
        # `query` is important: older search routes can silently return the
        # unfiltered home feed when given the wrong search parameter.
        return "search_gifs", [("/v2/gifs/search", dict(params, query=term, search_text=term,
                                                     order="trending"))]
    raise _APIError("Unsupported RedGIFs video page")


def _show_videos(url):
    page = _page_number(url)
    count = 0
    following = None
    # Niche feeds can contain photos. Skip a few photo-only pages automatically.
    for _ in range(4):
        key, candidates = _video_candidates(url, page)
        data = _load_candidates(key, candidates, url, ("gifs", "items", "previews"))
        count = _add_videos(data)
        raw_count = len(_video_rows(data))
        following = _next_page(data, page, raw_count)
        if count or not following:
            break
        page = following
    if following:
        site.add_dir("Next Page...", _page_url(url, following), "List", site.img_next)
    if not count:
        utils.notify(NAME, "No videos on this page" if following else "No videos found")
    utils.kodilog("RedGIFs: videos={} page={}".format(count, page))


def _creator_items(data):
    data = _payload(data)
    users = {str(user.get("username", user.get("userName", ""))).lower(): user
             for user in data.get("users", []) if isinstance(user, dict)} if isinstance(data, dict) else {}
    rows = _rows(data, ("creators", "items", "gifs", "previews", "users")) or []
    items = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        gif = _gif(row)
        user = row.get("user") if isinstance(row.get("user"), dict) else row
        username = _clean(user.get("username") or user.get("userName") or gif.get("userName"))
        if not username or username.lower() in seen:
            continue
        seen.add(username.lower())
        info = dict(users.get(username.lower(), {}), **user)
        title = _clean(info.get("name")) or username
        if title.lower() != username.lower():
            title += " ({})".format(username)
        image = (_thumbnail(gif) or info.get("thumbnail") or info.get("poster") or
                 info.get("profileImageUrl"))
        target = BASE + "users/" + parse.quote(username, safe="")
        items.append((title, target, image))
    return items, len(rows)


def _niche_items(data):
    rows = _rows(data, ("previews", "niches", "items")) or []
    items = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        niche = row.get("niche") if isinstance(row.get("niche"), dict) else row
        identity = _clean(niche.get("id") or niche.get("slug"))
        if not identity or identity.lower() in seen:
            continue
        seen.add(identity.lower())
        title = _clean(niche.get("name")) or identity.replace("-", " ").title()
        image = _thumbnail(_gif(row)) or niche.get("thumbnail") or niche.get("cover")
        target = BASE + "niches/" + parse.quote(identity, safe="")
        items.append((title, target, image))
    return items, len(rows)


def _show_directory(url, kind):
    parts, query = _web_parts(url)
    page = _page_number(url)
    term = query.get("query", "").strip()
    searching = parts.path.rstrip("/") == "/search/" + kind
    if searching and not term:
        raise _APIError("Enter a search keyword")
    count = 30 if searching else (10 if kind == "creators" else PAGE_SIZE)
    params = {"page": page, "count": count}
    if kind == "creators":
        if searching:
            candidates = [("/v2/creators/search/previews", dict(params, query=term, order="best_match")),
                          ("/v2/creators/search", dict(params, query=term)),
                          ("/v2/creators/suggest", dict(params, query=term))]
        else:
            candidates = [("/v2/creators/verified", dict(params)),
                          ("/v1/creators/search", dict(params, order="top"))]
        data = _load_candidates("search_creators" if searching else "creators",
                                candidates, url, ("creators", "items", "gifs", "previews", "users"))
        items, raw_count = _creator_items(data)
        mode = "Creators"
        fallback = site.img_models
    else:
        if searching:
            candidates = [("/v2/niches/search/previews", dict(params, query=term, order="best_match")),
                          ("/v2/niches/search", dict(params, query=term, order="best_match"))]
        else:
            candidates = [("/v2/niches", dict(params, order="subscribers", previews="yes", sort="desc"))]
        data = _load_candidates("search_niches" if searching else "niches", candidates,
                                url, ("previews", "niches", "items"))
        items, raw_count = _niche_items(data)
        mode = "Niches"
        fallback = site.img_cat
    for title, target, image in items:
        site.add_dir(title, target, "List", _art(image, fallback))
    following = _next_page(data, page, raw_count, count)
    if following:
        site.add_dir("Next Page...", _page_url(url, following), mode, site.img_next)
    if not items:
        utils.notify(NAME, "No {} found".format(kind))
    utils.kodilog("RedGIFs: {}={} page={}".format(kind, len(items), page))


def _failure(exc):
    utils.kodilog("RedGIFs: {}".format(str(exc)))
    message = str(exc) if isinstance(exc, _APIError) else "Unable to load RedGIFs"
    utils.notify(NAME, message)


@site.register(default_mode=True)
def Main():
    site.add_dir("Gifs", BASE + "explore/gifs", "List", site.img_movies)
    site.add_dir("Creators", BASE + "explore/creators", "Creators", site.img_models)
    site.add_dir("Niches", BASE + "explore/niches", "Niches", site.img_cat)
    site.add_dir("Search", BASE, "Search", site.img_search)
    try:
        _show_videos(BASE)
    except Exception as exc:
        _failure(exc)
    utils.eod()


@site.register()
def List(url):
    try:
        _show_videos(url)
    except Exception as exc:
        _failure(exc)
    utils.eod()


@site.register()
def Creators(url):
    try:
        _show_directory(url, "creators")
    except Exception as exc:
        _failure(exc)
    utils.eod()


@site.register()
def Niches(url):
    try:
        _show_directory(url, "niches")
    except Exception as exc:
        _failure(exc)
    utils.eod()


@site.register()
def Search(url):
    for title, path, mode in (("Niches", "niches", "SearchNiches"),
                              ("Creators", "creators", "SearchCreators"),
                              ("Tags", "gifs", "SearchTags"),
                              ("All", "gifs", "SearchAll")):
        site.add_dir(title, BASE + "search/" + path + "?query=", mode, site.img_search)
    utils.eod()


def _search(url, keyword, mode, destination):
    if keyword is None or keyword == "":
        site.search_dir(url, mode)
        return
    term = _clean(str(keyword))
    if not term:
        utils.eod()
        return
    try:
        parts, query = _web_parts(url)
        query["query"] = term
        query.pop("page", None)
        target = parse.urlunsplit((parts.scheme, parts.netloc, parts.path,
                                  parse.urlencode(query), ""))
        destination(target)
    except Exception as exc:
        _failure(exc)
        utils.eod()


@site.register()
def SearchNiches(url, keyword=None):
    _search(url, keyword, "SearchNiches", Niches)


@site.register()
def SearchCreators(url, keyword=None):
    _search(url, keyword, "SearchCreators", Creators)


@site.register()
def SearchTags(url, keyword=None):
    _search(url, keyword, "SearchTags", List)


@site.register()
def SearchAll(url, keyword=None):
    # The supplied Tags and All URLs both use RedGIFs' GIF-search page.
    _search(url, keyword, "SearchAll", List)


def _video_details(url):
    parts, _ = _web_parts(url)
    match = re.fullmatch(r"/(?:watch|ifr)/([a-zA-Z0-9]+)/?", parts.path)
    if not match:
        raise _APIError("Invalid RedGIFs video URL")
    data = _payload(_api("/v2/gifs/" + match.group(1).lower(), referer=url, fresh=True))
    if not isinstance(data, dict) or not isinstance(data.get("gif"), dict):
        raise _APIError("RedGIFs did not return video information")
    return data


def _lookup_entries(data):
    gif = data["gif"]
    user = data.get("user") if isinstance(data.get("user"), dict) else {}
    creator = _clean(gif.get("userName") or gif.get("username") or user.get("username"))
    entries = []
    if creator:
        entries.append(("[COLOR hotpink]Creator[/COLOR]  " + creator,
                        BASE + "users/" + parse.quote(creator, safe="")))
    lookup = {}
    for niche in data.get("niches", []) or []:
        if isinstance(niche, dict):
            identity = _clean(niche.get("id") or niche.get("slug"))
            if identity:
                lookup[identity] = niche
    associated = gif.get("niches", gif.get("nicheIds"))
    if associated is None:
        associated = list(lookup.values())
    if isinstance(associated, str):
        associated = [associated]
    seen = set()
    for value in associated or []:
        niche = value if isinstance(value, dict) else lookup.get(str(value), {"id": str(value)})
        identity = _clean(niche.get("id") or niche.get("slug"))
        if not identity or identity.lower() in seen:
            continue
        seen.add(identity.lower())
        title = _clean(niche.get("name")) or identity.replace("-", " ").title()
        entries.append(("[COLOR hotpink]Niche[/COLOR]  " + title,
                        BASE + "niches/" + parse.quote(identity, safe="")))
    return entries


@site.register()
def LookupInfo(url):
    try:
        entries = _lookup_entries(_video_details(url))
        if not entries:
            xbmcgui.Dialog().ok(NAME + " - Lookup Info", "No creator or niches listed")
            return
        choice = xbmcgui.Dialog().select(NAME + " - Lookup Info", [title for title, _ in entries])
        if 0 <= choice < len(entries):
            xbmc.executebuiltin("Container.Update({})".format(_route("List", entries[choice][1])))
    except Exception as exc:
        _failure(exc)


def _sources(gif):
    if not _is_video(gif):
        return []
    urls = gif.get("urls") if isinstance(gif.get("urls"), dict) else {}
    found = []
    for key in ("hd", "sd", "mp4", "hls"):
        value = urls.get(key)
        if not isinstance(value, str):
            continue
        parts = parse.urlsplit(value)
        if parts.scheme != "https" or re.search(r"\.(?:jpg|jpeg|png|gif|avif|webp)$", parts.path, re.I):
            continue
        if value not in found:
            found.append(value)
    if not found and gif.get("hls") and re.fullmatch(r"[a-zA-Z0-9]+", str(gif.get("id", ""))):
        found.append(API + "/v2/gifs/" + gif["id"].lower() + "/hd.m3u8")
    return found


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    try:
        player.progress.update(30, "[CR]Loading RedGIFs video[CR]")
        details = _video_details(url)
        sources = _sources(details["gif"])
        if not sources:
            raise _APIError("No playable video source found")
        source = sources[0]
        headers = {"User-Agent": utils.USER_AGENT, "Referer": url,
                   "Origin": BASE.rstrip("/")}
        if parse.urlsplit(source).hostname == "api.redgifs.com":
            headers["Authorization"] = "Bearer " + _token()
        player.progress.update(90, "[CR]Playing RedGIFs video[CR]")
        player.play_from_direct_link(source + "|" + parse.urlencode(headers))
    except Exception as exc:
        player.progress.close()
        _failure(exc)
