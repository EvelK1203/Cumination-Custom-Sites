'''CuMination custom-site provider for EPawg.

Target: CuMination 1.1.200+ on Kodi 19+ / Python 3.
'''

import html
import re
import time

from six.moves import http_cookiejar, urllib_error, urllib_parse, urllib_request

import xbmc

from resources.lib import utils
from resources.lib.customsite import CustomSite


AUTHOR = 'EvelK'
SITE_NAME = 'epawg_arc'
BASE_URL = 'https://epawg.com/'
TRENDING_URL = BASE_URL
LATEST_URL = urllib_parse.urljoin(BASE_URL, 'latest-updates/')
TOP_RATED_URL = urllib_parse.urljoin(BASE_URL, 'top-rated/')
MOST_VIEWED_URL = urllib_parse.urljoin(BASE_URL, 'most-popular/')
CATEGORIES_URL = urllib_parse.urljoin(BASE_URL, 'categories/')
MODELS_URL = urllib_parse.urljoin(BASE_URL, 'models/')
SEARCH_URL = urllib_parse.urljoin(BASE_URL, 'search/')

# EPawg normally marks private entries in the listing HTML. Keep confirmed IDs
# as a fallback for older pages or theme variants where that marker is absent.
KNOWN_PRIVATE_VIDEO_IDS = frozenset(('581762', '1055923', '1056427'))

site = CustomSite(AUTHOR, SITE_NAME)

# Keep the player-page and media requests in the same session. EPawg's KVS
# get_file routes can be tied to cookies issued while loading the player.
_COOKIE_JAR = http_cookiejar.CookieJar()
_OPENER = urllib_request.build_opener(urllib_request.HTTPCookieProcessor(_COOKIE_JAR))


def _absolute(value, base=BASE_URL):
    value = html.unescape(value or '').strip()
    if value.startswith('//'):
        value = 'https:' + value
    return urllib_parse.urljoin(base, value)


def _clean(value):
    value = re.sub(r'<[^>]+>', ' ', value or '')
    return re.sub(r'\s+', ' ', html.unescape(value)).strip()


def _video_id(video_url):
    match = re.search(r'/videos/(\d+)', urllib_parse.urlsplit(video_url or '').path, re.IGNORECASE)
    return match.group(1) if match else ''


def _is_private_video(markup, video_url=''):
    if _video_id(video_url) in KNOWN_PRIVATE_VIDEO_IDS:
        return True

    source = html.unescape(markup or '')
    private_markers = (
        r'class=["\'][^"\']*\b(?:ico-private|is-private|video-private|private|locked)\b[^"\']*["\']',
        r'\b(?:data-private|data-is-private)=["\']?(?:1|true|yes)\b',
        r'class=["\'][^"\']*(?:fa-lock|icon-lock|ico-lock)[^"\']*["\']',
        r'>\s*(?:private|private video)\s*<',
        r'\b(?:this\s+)?video\s+is\s+private\b',
    )
    return any(re.search(pattern, source, re.IGNORECASE) for pattern in private_markers)


def _is_private_video_page(markup, video_url=''):
    '''Detect a private detail page without matching private related cards.'''
    if _video_id(video_url) in KNOWN_PRIVATE_VIDEO_IDS:
        return True
    source = _clean(markup)
    return bool(re.search(
        r'\b(?:this\s+)?video\s+is\s+(?:a\s+)?private(?:\s+video)?\b'
        r'|\bprivate\s+video\s+(?:is\s+)?(?:unavailable|cannot\s+be\s+played)\b',
        source,
        re.IGNORECASE,
    ))


def _headers(referer=BASE_URL, accept=None):
    return {
        'User-Agent': utils.USER_AGENT,
        'Accept': accept or 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.9',
        'Accept-Encoding': 'identity',
        'Referer': referer or BASE_URL,
    }


def _fetch(url, referer=BASE_URL):
    try:
        return utils.getHtml(url, referer, headers=_headers(referer))
    except Exception as exc:
        utils.kodilog('EPawg: request failed for {} ({})'.format(url, exc))
        return ''


def _fetch_fresh(url, referer=BASE_URL):
    '''Fetch an uncached player page so its signed stream URL stays current.'''
    try:
        request = urllib_request.Request(url, headers=_headers(referer))
        response = _OPENER.open(request, timeout=30)
        raw = response.read()
        encoding = response.headers.get_content_charset() or 'utf-8'
        return raw.decode(encoding, 'replace')
    except Exception as exc:
        utils.kodilog('EPawg: fresh request failed for {} ({})'.format(url, exc))
        return ''


def _cookie_header():
    return '; '.join('{}={}'.format(cookie.name, cookie.value) for cookie in _COOKIE_JAR)


def _media_headers(referer):
    headers = {
        'User-Agent': utils.USER_AGENT,
        'Referer': referer or BASE_URL,
        'Origin': BASE_URL.rstrip('/'),
        'Accept': '*/*',
    }
    cookies = _cookie_header()
    if cookies:
        headers['Cookie'] = cookies
    return urllib_parse.urlencode(headers)


def _image_from_tag(image_tag):
    for attribute in ('data-original', 'data-src', 'data-thumb', 'src'):
        match = re.search(
            r'\b{}=["\']([^"\']+)["\']'.format(attribute),
            image_tag or '',
            re.IGNORECASE,
        )
        if not match:
            continue
        image_url = _absolute(match.group(1))
        if image_url and not image_url.startswith('data:image/'):
            return '{}|{}'.format(image_url, _media_headers(BASE_URL))
    return ''


def _page_url(url, page):
    page = max(1, int(page or 1))
    if page == 1:
        return _absolute(url)

    parsed = urllib_parse.urlsplit(_absolute(url))
    if parsed.path.startswith('/search/'):
        query = dict(urllib_parse.parse_qsl(parsed.query, keep_blank_values=True))
        query['from_videos'] = str(page)
        return urllib_parse.urlunsplit((
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            urllib_parse.urlencode(query),
            '',
        ))

    path = re.sub(r'/\d+/?$', '', parsed.path.rstrip('/'))
    return urllib_parse.urlunsplit((
        parsed.scheme,
        parsed.netloc,
        '{}/{}/'.format(path, page),
        parsed.query,
        '',
    ))


def _extract_videos(page_html):
    videos = []
    seen = set()
    source = page_html or ''
    blocks = re.split(
        r'(?=<div\b[^>]+class=["\'][^"\']*\bitem\b[^"\']*["\'])',
        source,
        flags=re.IGNORECASE,
    )

    for block in blocks:
        link_match = re.search(
            r'<a\b([^>]*?)href=["\']([^"\']*/videos/\d+/[^"\']+)["\']([^>]*)>',
            block,
            re.IGNORECASE,
        )
        if not link_match:
            continue

        video_url = _absolute(link_match.group(2))
        if not video_url or video_url in seen:
            continue
        if _is_private_video(block, video_url):
            utils.kodilog('EPawg: hiding private video {}'.format(_video_id(video_url) or video_url))
            seen.add(video_url)
            continue

        image_match = re.search(r'<img\b[^>]*>', block, re.IGNORECASE)
        image_tag = image_match.group(0) if image_match else ''
        attrs = '{} {}'.format(link_match.group(1), link_match.group(3))

        title_match = re.search(r'\b(?:alt|title)=["\']([^"\']+)["\']', image_tag, re.IGNORECASE)
        if not title_match:
            title_match = re.search(r'\btitle=["\']([^"\']+)["\']', attrs, re.IGNORECASE)
        if not title_match:
            title_match = re.search(
                r'<(?:strong|div|span)\b[^>]*class=["\'][^"\']*title[^"\']*["\'][^>]*>'
                r'([\s\S]*?)</(?:strong|div|span)>',
                block,
                re.IGNORECASE,
            )

        title = _clean(title_match.group(1) if title_match else '')
        if not title:
            slug = urllib_parse.urlsplit(video_url).path.rstrip('/').split('/')[-1]
            title = slug.replace('-', ' ').replace('_', ' ').title()

        duration_match = re.search(
            r'<(?:div|span)\b[^>]*class=["\'][^"\']*(?:duration|time|length)[^"\']*["\'][^>]*>'
            r'([\s\S]*?)</(?:div|span)>',
            block,
            re.IGNORECASE,
        )
        duration = _clean(duration_match.group(1) if duration_match else '')
        if not re.search(r'\d+:\d{2}', duration):
            badge = re.search(r'\b(\d{1,2}:\d{2}(?::\d{2})?)\b', block)
            duration = badge.group(1) if badge else ''

        seen.add(video_url)
        videos.append({
            'label': title,
            'url': video_url,
            'thumb': _image_from_tag(image_tag),
            'title': title,
            'duration': duration,
        })

    # Fallback for a theme variant without item wrappers.
    if not videos:
        for match in re.finditer(
            r'<a\b([^>]*?)href=["\']([^"\']*/videos/\d+/[^"\']+)["\']([^>]*)>'
            r'([\s\S]{0,2500}?)</a>',
            source,
            re.IGNORECASE,
        ):
            video_url = _absolute(match.group(2))
            if not video_url or video_url in seen:
                continue
            body = match.group(4)
            if _is_private_video('{} {}'.format(match.group(0), body), video_url):
                utils.kodilog('EPawg: hiding private video {}'.format(_video_id(video_url) or video_url))
                seen.add(video_url)
                continue
            image_match = re.search(r'<img\b[^>]*>', body, re.IGNORECASE)
            image_tag = image_match.group(0) if image_match else ''
            title_match = re.search(r'\b(?:alt|title)=["\']([^"\']+)["\']', image_tag, re.IGNORECASE)
            title = _clean(title_match.group(1) if title_match else body)
            if not title:
                continue
            seen.add(video_url)
            videos.append({
                'label': title,
                'url': video_url,
                'thumb': _image_from_tag(image_tag),
                'title': title,
                'duration': '',
            })

    return videos


def _video_context_menu(video_url):
    lookup_url = (
        utils.addon_sys
        + '?mode=' + site.get_full_mode('Lookupinfo')
        + '&url=' + urllib_parse.quote_plus(video_url)
    )
    related_url = (
        utils.addon_sys
        + '?mode=' + site.get_full_mode('Related')
        + '&url=' + urllib_parse.quote_plus(video_url)
    )
    return [
        ('[COLOR deeppink]Lookup info[/COLOR]', 'RunPlugin({})'.format(lookup_url)),
        ('[COLOR deeppink]Related videos[/COLOR]', 'RunPlugin({})'.format(related_url)),
    ]


def _extract_taxonomy(page_html):
    '''Extract clickable category and tag links from a video detail page.'''
    choices = {}
    seen = set()
    for match in re.finditer(
        r'<a\b([^>]*?)href=["\']([^"\']+)["\']([^>]*)>([\s\S]*?)</a>',
        page_html or '',
        re.IGNORECASE,
    ):
        target_url = _absolute(match.group(2))
        parsed = urllib_parse.urlsplit(target_url)
        target_host = re.sub(r'^www\.', '', parsed.netloc.lower())
        site_host = re.sub(r'^www\.', '', urllib_parse.urlsplit(BASE_URL).netloc.lower())
        if target_host != site_host:
            continue

        type_name = ''
        if re.search(r'/(?:categories)/[^/]+/?$', parsed.path, re.IGNORECASE):
            type_name = 'Category'
        elif re.search(r'/(?:tags)/[^/]+/?$', parsed.path, re.IGNORECASE):
            type_name = 'Tag'
        if not type_name or target_url in seen:
            continue

        label = _clean(match.group(4))
        if not label:
            label = parsed.path.rstrip('/').split('/')[-1].replace('-', ' ').replace('_', ' ').title()
        if not label:
            continue

        seen.add(target_url)
        choices['{} - {}'.format(type_name, label)] = target_url
    return choices


def _has_next_page(page_html, current_url, page):
    next_page = int(page) + 1
    if urllib_parse.urlsplit(current_url).path.startswith('/search/'):
        return bool(re.search(
            r'from_videos(?:\+from_albums)?\s*[:=]\s*["\']?{}'.format(next_page),
            page_html or '',
            re.IGNORECASE,
        ))

    next_path = urllib_parse.urlsplit(_page_url(current_url, next_page)).path
    if re.search(r'href=["\'][^"\']*{}["\']'.format(re.escape(next_path)), page_html or '', re.IGNORECASE):
        return True
    return bool(re.search(r'>\s*{}\s*<'.format(next_page), page_html or ''))


def _extract_directories(page_html, marker):
    marker = '/{}/'.format(marker.strip('/'))
    directories = []
    seen = set()

    for match in re.finditer(
        r'<a\b([^>]*?)href=["\']([^"\']+)["\']([^>]*)>([\s\S]{0,2500}?)</a>',
        page_html or '',
        re.IGNORECASE,
    ):
        directory_url = _absolute(match.group(2))
        path = urllib_parse.urlsplit(directory_url).path
        if marker not in path or path.rstrip('/') == marker.rstrip('/'):
            continue
        if directory_url in seen or re.search(r'/\d+/?$', path):
            continue

        body = match.group(4)
        image_match = re.search(r'<img\b[^>]*>', body, re.IGNORECASE)
        image_tag = image_match.group(0) if image_match else ''
        attrs = '{} {}'.format(match.group(1), match.group(3))
        title_match = re.search(r'\btitle=["\']([^"\']+)["\']', attrs, re.IGNORECASE)
        if not title_match:
            title_match = re.search(r'\b(?:alt|title)=["\']([^"\']+)["\']', image_tag, re.IGNORECASE)
        title = _clean(title_match.group(1) if title_match else body)
        if not title:
            title = path.rstrip('/').split('/')[-1].replace('-', ' ').title()
        title = re.sub(r'\s+\d+\s+videos?.*$', '', title, flags=re.IGNORECASE).strip()
        if not title:
            continue

        seen.add(directory_url)
        directories.append((title, directory_url, _image_from_tag(image_tag)))
    return directories


def _extract_next_directory_url(page_html):
    for match in re.finditer(
        r'<a\b([^>]*?)href=["\']([^"\']+)["\']([^>]*)>([\s\S]{0,200}?)</a>',
        page_html or '',
        re.IGNORECASE,
    ):
        attrs = '{} {}'.format(match.group(1), match.group(3)).lower()
        label = _clean(match.group(4)).lower()
        if re.search(r'\bclass=["\'][^"\']*next', attrs) or label in ('next', 'next page', '›', '»'):
            return _absolute(match.group(2))
    return ''


@site.register(default_mode=True)
def Main():
    site.add_dir('[COLOR hotpink]Trending[/COLOR]', TRENDING_URL, 'List', site.img_cat, page=1)
    site.add_dir('[COLOR hotpink]Top Rated[/COLOR]', TOP_RATED_URL, 'List', site.img_cat, page=1)
    site.add_dir('[COLOR hotpink]Most Viewed[/COLOR]', MOST_VIEWED_URL, 'List', site.img_cat, page=1)
    site.add_dir('[COLOR hotpink]Categories[/COLOR]', CATEGORIES_URL, 'Categories', site.img_cat)
    site.add_dir('[COLOR hotpink]Models[/COLOR]', MODELS_URL, 'Models', site.img_models)
    site.add_dir('[COLOR hotpink]Search[/COLOR]', SEARCH_URL, 'Search', site.img_search)
    List(LATEST_URL, page=1)


@site.register()
def List(url, page=1):
    page = max(1, int(page or 1))
    target_url = _page_url(url, page)
    page_html = _fetch(target_url, url or BASE_URL)
    if not page_html:
        utils.notify('EPawg', 'Unable to load the video listing')
        utils.eod()
        return

    videos = _extract_videos(page_html)
    if not videos:
        utils.notify('EPawg', 'No videos found')

    for video in videos:
        site.add_download_link(
            video['label'],
            video['url'],
            'Playvid',
            video['thumb'],
            video['title'],
            contextm=_video_context_menu(video['url']),
            duration=video['duration'],
        )

    if _has_next_page(page_html, target_url, page):
        next_page = page + 1
        site.add_dir(
            '[COLOR hotpink]Next Page...[/COLOR] ({})'.format(next_page),
            url,
            'List',
            site.img_next,
            page=next_page,
        )
    utils.eod()


def _list_directories(url, marker, mode, default_image):
    page_html = _fetch(url)
    if not page_html:
        utils.notify('EPawg', 'Unable to load {}'.format(marker))
        utils.eod()
        return

    for title, directory_url, image_url in _extract_directories(page_html, marker):
        site.add_dir(title, directory_url, 'List', image_url or default_image, page=1)

    next_url = _extract_next_directory_url(page_html)
    if next_url:
        site.add_dir('[COLOR hotpink]Next Page...[/COLOR]', next_url, mode, site.img_next)
    utils.eod()


@site.register()
def Categories(url):
    _list_directories(url or CATEGORIES_URL, 'categories', 'Categories', site.img_cat)


@site.register()
def Models(url):
    _list_directories(url or MODELS_URL, 'models', 'Models', site.img_models)


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(url, 'Search')
        return
    slug = re.sub(r'[^a-z0-9]+', '-', keyword.strip().lower()).strip('-')
    List('{}{}/'.format(url, urllib_parse.quote(slug)), page=1)


@site.register()
def Lookupinfo(url):
    page_html = _fetch_fresh(url, BASE_URL) or _fetch(url, BASE_URL)
    choices = _extract_taxonomy(page_html)
    if not choices:
        utils.notify('EPawg', 'No categories or tags found for this video')
        return

    selected_url = utils.selector('Choose item', choices, show_on_one=True)
    if not selected_url:
        return
    context_url = (
        utils.addon_sys
        + '?mode=' + site.get_full_mode('List')
        + '&url=' + urllib_parse.quote_plus(selected_url)
    )
    xbmc.executebuiltin('Container.Update({})'.format(context_url))


@site.register()
def Related(url):
    context_url = (
        utils.addon_sys
        + '?mode=' + site.get_full_mode('List')
        + '&url=' + urllib_parse.quote_plus(url)
    )
    xbmc.executebuiltin('Container.Update({})'.format(context_url))


def _is_kvs_player(page_html):
    return bool(re.search(
        r'kt_player\s*\(|license_code\s*:|video(?:_alt)?_url(?:_\d+p|\d*)?\s*:',
        page_html or '',
        re.IGNORECASE,
    ))


def _extract_iframe(page_html, page_url):
    candidates = []
    for iframe_tag in re.findall(r'<iframe\b[^>]*>', page_html or '', re.IGNORECASE):
        match = re.search(r'\b(?:src|data-src)=["\']([^"\']+)["\']', iframe_tag, re.IGNORECASE)
        if match:
            candidates.append(_absolute(match.group(1), page_url))
    candidates.sort(key=lambda value: (0 if '/embed/' in value.lower() else 1, value))
    return candidates[0] if candidates else ''


def _embed_from_video_url(url):
    match = re.search(r'/videos/(\d+)', urllib_parse.urlsplit(url).path, re.IGNORECASE)
    return urllib_parse.urljoin(BASE_URL, 'embed/{}'.format(match.group(1))) if match else ''


def _normalize_stream(value, page_url, license_code=''):
    stream_url = html.unescape(value or '').replace('\\/', '/').strip()
    if stream_url.startswith('function/0/'):
        if not license_code:
            return ''
        try:
            from resources.lib.decrypters.kvsplayer import kvs_decode
            stream_url = kvs_decode(stream_url, license_code)
        except Exception as exc:
            utils.kodilog('EPawg: KVS decode failed ({})'.format(exc))
            return ''
    elif stream_url.startswith('function/'):
        stream_url = stream_url.split('/', 2)[-1]
    return _absolute(stream_url, page_url)


def _with_rnd(stream_url):
    '''Add the KVS cache-buster without changing its signed path.'''
    parsed = urllib_parse.urlsplit(stream_url)
    query = re.sub(r'(^|&)rnd=[^&]*&?', r'\1', parsed.query, flags=re.IGNORECASE).strip('&')
    rnd = 'rnd={}'.format(int(time.time() * 1000))
    query = '{}&{}'.format(query, rnd) if query else rnd
    return urllib_parse.urlunsplit((
        parsed.scheme,
        parsed.netloc,
        parsed.path,
        query,
        parsed.fragment,
    ))


def _stream_candidates(stream_url):
    '''Return safe variants while preserving EPawg's significant .mp4/ route.'''
    routes = [stream_url]
    parsed = urllib_parse.urlsplit(stream_url)
    if '/get_file/' in parsed.path and parsed.path.lower().endswith('.mp4'):
        routes.insert(0, urllib_parse.urlunsplit((
            parsed.scheme,
            parsed.netloc,
            parsed.path + '/',
            parsed.query,
            parsed.fragment,
        )))

    candidates = []
    for route in routes:
        if '/get_file/' in urllib_parse.urlsplit(route).path:
            candidates.append(_with_rnd(route))
        candidates.append(route)

    output = []
    seen = set()
    for candidate in candidates:
        if candidate not in seen:
            seen.add(candidate)
            output.append(candidate)
    return output


def _probe_stream(stream_url, referer):
    '''Verify a signed URL before handing it to Kodi and keep redirect targets.'''
    headers = _headers(referer, accept='*/*')
    headers['Origin'] = BASE_URL.rstrip('/')
    headers['Range'] = 'bytes=0-0'
    request = urllib_request.Request(stream_url, headers=headers)
    try:
        response = _OPENER.open(request, timeout=15)
        status = response.getcode()
        final_url = response.geturl()
        response.close()
        if status in (200, 206):
            return final_url, status
        return '', status
    except urllib_error.HTTPError as exc:
        utils.kodilog('EPawg: stream probe HTTP {} for {}'.format(exc.code, stream_url))
        return '', exc.code
    except Exception as exc:
        utils.kodilog('EPawg: stream probe failed ({})'.format(exc))
        return '', 0


def _ordered_streams(sources):
    if not sources:
        return []
    preferred = list(sources.values())[0] if len(sources) == 1 else utils.prefquality(sources, reverse=True)
    return [preferred] + [value for value in sources.values() if value != preferred]


def _validated_stream(sources, referer):
    '''Try each quality and route variant; return a playable URL plus fallback.'''
    fallback = ''
    uncertain = False
    for stream_url in _ordered_streams(sources):
        for candidate in _stream_candidates(stream_url):
            if not fallback:
                fallback = candidate
            final_url, status = _probe_stream(candidate, referer)
            if final_url:
                return final_url, fallback, False
            if status not in (404, 410):
                uncertain = True
    return '', fallback, uncertain


def _extract_streams(page_html, page_url):
    source = page_html or ''
    sources = {}
    license_match = re.search(r'license_code\s*:\s*(["\'])([^"\']+)\1', source, re.IGNORECASE)
    license_code = html.unescape(license_match.group(2)).strip() if license_match else ''

    pattern = re.compile(
        r'\b(video(?:_alt)?_url(?:_\d+p|\d*)?)\s*:\s*(["\'])(.*?)\2',
        re.IGNORECASE,
    )
    for match in pattern.finditer(source):
        variable = match.group(1)
        value = match.group(3)
        if not value or value.startswith('?login'):
            continue

        quality_match = re.search(r'_(\d+)p', variable, re.IGNORECASE)
        quality = '{}p'.format(quality_match.group(1)) if quality_match else '0p'
        if quality == '0p':
            label_match = re.search(
                r'\b{}_text\s*:\s*(["\'])(.*?)\1'.format(re.escape(variable)),
                source[match.end():match.end() + 1200],
                re.IGNORECASE,
            )
            label = _clean(label_match.group(2) if label_match else '')
            number = re.search(r'\d+', label)
            if number:
                quality = '{}p'.format(number.group(0))
            elif label.lower() == '4k':
                quality = '4k'

        stream_url = _normalize_stream(value, page_url, license_code)
        if stream_url and re.search(r'\.(?:mp4|m4v|m3u8)/?(?:\?|&|$)', stream_url, re.IGNORECASE):
            sources[quality] = stream_url

    for source_tag in re.findall(r'<source\b[^>]*>', source, re.IGNORECASE):
        match = re.search(r'\bsrc=["\']([^"\']+)["\']', source_tag, re.IGNORECASE)
        if not match:
            continue
        stream_url = _normalize_stream(match.group(1), page_url, license_code)
        if stream_url and re.search(r'\.(?:mp4|m4v|m3u8)/?(?:\?|&|$)', stream_url, re.IGNORECASE):
            sources.setdefault('0p', stream_url)

    for value in re.findall(r'https?://[^"\']+\.(?:mp4|m4v|m3u8)/?(?:\?[^"\']*)?', source, re.IGNORECASE):
        if 'preview' in value.lower():
            continue
        stream_url = _normalize_stream(value, page_url, license_code)
        if stream_url:
            sources.setdefault('0p', stream_url)
    return sources


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    player.progress.update(20, '[CR]Loading fresh EPawg player[CR]')
    utils.kodilog('EPawg: loading fresh detail page')

    player_url = url
    player_html = _fetch_fresh(url, BASE_URL)
    if _is_private_video_page(player_html, url):
        utils.kodilog('EPawg: blocked private video {}'.format(_video_id(url) or url))
        utils.notify('EPawg', 'This is a private video and cannot be played')
        player.progress.close()
        return
    if not _is_kvs_player(player_html):
        cached_html = _fetch(url, BASE_URL)
        if _is_private_video_page(cached_html, url):
            utils.kodilog('EPawg: blocked private video {}'.format(_video_id(url) or url))
            utils.notify('EPawg', 'This is a private video and cannot be played')
            player.progress.close()
            return
        if _is_kvs_player(cached_html):
            player_html = cached_html

    if not _is_kvs_player(player_html):
        embed_url = _embed_from_video_url(url)
        if embed_url:
            utils.kodilog('EPawg: trying same-site embed')
            embed_html = _fetch_fresh(embed_url, url)
            if embed_html:
                player_url = embed_url
                player_html = embed_html

    if not _is_kvs_player(player_html) and player_html:
        iframe_url = _extract_iframe(player_html, url)
        if iframe_url and iframe_url != player_url:
            utils.kodilog('EPawg: trying discovered iframe')
            iframe_html = _fetch_fresh(iframe_url, url)
            if iframe_html:
                player_url = iframe_url
                player_html = iframe_html

    if not player_html:
        utils.kodilog('EPawg: no player response')
        utils.notify('EPawg', 'Unable to load the video player')
        player.progress.close()
        return

    sources = _extract_streams(player_html, player_url)
    utils.kodilog('EPawg: resolved {} detail stream(s)'.format(len(sources)))
    stream_url, fallback_url, uncertain = _validated_stream(sources, player_url)

    # A detail page may expose a stale signed route while the same-site embed
    # contains a current one, so test the embed even when detail parsing worked.
    if not stream_url:
        embed_url = _embed_from_video_url(url)
        if embed_url and embed_url != player_url:
            utils.kodilog('EPawg: trying same-site embed stream')
            embed_html = _fetch_fresh(embed_url, url)
            embed_sources = _extract_streams(embed_html, embed_url)
            utils.kodilog('EPawg: resolved {} embed stream(s)'.format(len(embed_sources)))
            embed_stream, embed_fallback, embed_uncertain = _validated_stream(embed_sources, embed_url)
            if embed_stream:
                stream_url = embed_stream
                player_url = embed_url
            elif embed_fallback and embed_uncertain:
                fallback_url = embed_fallback
                player_url = embed_url
                uncertain = True

    if not stream_url and fallback_url and uncertain:
        utils.kodilog('EPawg: probe inconclusive; trying corrected KVS route')
        stream_url = fallback_url

    if stream_url:
        player.progress.update(90, '[CR]Playing video[CR]')
        player.play_from_direct_link('{}|{}'.format(stream_url, _media_headers(player_url)))
        return

    if _is_kvs_player(player_html):
        utils.kodilog('EPawg: using CuMination KVS fallback')
        player.progress.update(70, '[CR]Resolving video stream[CR]')
        player.play_from_kt_player(player_html, referer=player_url)
        return

    utils.kodilog('EPawg: player contained no playable stream')
    utils.notify('EPawg', 'Unable to resolve the video stream')
    player.progress.close()
