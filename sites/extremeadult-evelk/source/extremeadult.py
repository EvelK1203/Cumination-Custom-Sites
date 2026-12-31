'''CuMination custom-site provider for Extreme Adult.

Target: CuMination 1.1.200+ on Kodi 19+ / Python 3.
'''

import html
import re
import sys
from html.parser import HTMLParser

from six.moves import urllib_parse, urllib_request
from kodi_six import xbmc, xbmcgui

from resources.lib import utils
from resources.lib.customsite import CustomSite


AUTHOR = 'EvelK'
SITE_NAME = 'extremeadult_evelk'
BASE_URL = 'https://www.extreme.adult/'
LATEST_URL = urllib_parse.urljoin(BASE_URL, 'latest-updates/')
TOP_RATED_URL = urllib_parse.urljoin(BASE_URL, 'top-rated/')
MOST_VIEWED_URL = urllib_parse.urljoin(BASE_URL, 'most-popular/')
CATEGORIES_URL = urllib_parse.urljoin(BASE_URL, 'categories/')
MODELS_URL = urllib_parse.urljoin(BASE_URL, 'models/')
SEARCH_URL = urllib_parse.urljoin(BASE_URL, 'search/')
site = CustomSite(AUTHOR, SITE_NAME)


class _SectionParser(HTMLParser):
    """Read one HTML section without including adjacent recommendation blocks."""
    VOID_TAGS = frozenset(('area', 'base', 'br', 'col', 'embed', 'hr', 'img',
                           'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'))

    def __init__(self, element_id=None, css_class=None):
        HTMLParser.__init__(self, convert_charrefs=False)
        self.element_id = element_id
        self.css_class = css_class
        self.stack = []
        self.parts = []
        self.found = False
        self.done = False

    def handle_starttag(self, tag, attrs):
        if self.done:
            return
        attributes = dict(attrs)
        matches = (
            self.element_id and attributes.get('id') == self.element_id
        ) or (
            self.css_class and self.css_class in attributes.get('class', '').split()
        )
        if not self.stack and not matches:
            return
        self.found = True
        self.parts.append(self.get_starttag_text())
        if tag not in self.VOID_TAGS:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        if self.stack and not self.done:
            self.parts.append(self.get_starttag_text())

    def handle_endtag(self, tag):
        if not self.stack or self.done:
            return
        self.parts.append('</{}>'.format(tag))
        if tag in self.stack:
            index = len(self.stack) - 1 - self.stack[::-1].index(tag)
            del self.stack[index:]
        if not self.stack:
            self.done = True

    def handle_data(self, data):
        if self.stack and not self.done:
            self.parts.append(data)

    def handle_entityref(self, name):
        self.handle_data('&{};'.format(name))

    def handle_charref(self, name):
        self.handle_data('&#{};'.format(name))


def _section_html(page_html, element_id=None, css_class=None):
    parser = _SectionParser(element_id, css_class)
    parser.feed(page_html or '')
    parser.close()
    return ''.join(parser.parts) if parser.found else ''


def _absolute(value, base=BASE_URL):
    return urllib_parse.urljoin(base, html.unescape(value or '').strip())


def _clean(value):
    value = re.sub(r'<[^>]+>', ' ', value or '')
    return re.sub(r'\s+', ' ', html.unescape(value)).strip()


def _plugin_command(mode, url, update=False, **extra):
    parameters = {'mode': site.get_full_mode(mode), 'url': url}
    parameters.update(extra)
    target = '{}?{}'.format(sys.argv[0], urllib_parse.urlencode(parameters))
    return '{}({})'.format('Container.Update' if update else 'RunPlugin', target)


def _video_context(url):
    return [
        ('[COLOR white]Lookup Info[/COLOR]', _plugin_command('LookupInfo', url)),
        ('[COLOR white]Related Videos[/COLOR]', _plugin_command('Related', url, update=True)),
    ]


def _add_videos(videos):
    for video in videos:
        site.add_download_link(
            video['label'], video['url'], 'Playvid', video['thumb'], video['title'],
            duration=video['duration'], quality=video['quality'],
            contextm=_video_context(video['url']),
        )


def _lookup_groups(page_html):
    # Metadata belongs to this video. Header navigation, related cards and
    # sidebar recommendations must not supply extra model/tag links.
    details = _section_html(page_html, css_class='buttons-row')
    if not details:
        details = _section_html(page_html, css_class='top-options')
    groups = {'Models': [], 'Tags': []}
    seen = {'Models': set(), 'Tags': set()}
    for match in re.finditer(
        r'<a\b[^>]*\bhref\s*=\s*["\']([^"\']+)["\'][^>]*>([\s\S]*?)</a>',
        details, re.IGNORECASE,
    ):
        target = _absolute(match.group(1))
        parsed = urllib_parse.urlsplit(target)
        if parsed.scheme not in ('http', 'https') or _host(target) != _host(BASE_URL):
            continue
        route = re.fullmatch(r'/(models|tags)/([^/]+)/?', parsed.path, re.IGNORECASE)
        if not route:
            continue
        group = 'Models' if route.group(1).lower() == 'models' else 'Tags'
        key = parsed.path.rstrip('/').lower()
        if key in seen[group]:
            continue
        label = _clean(match.group(2))
        if not label:
            label = urllib_parse.unquote(route.group(2)).replace('-', ' ').title()
        seen[group].add(key)
        groups[group].append((label, target))
    return [('Models', groups['Models']), ('Tags', groups['Tags'])]


def _fetch(url, referer=BASE_URL):
    headers = {
        'User-Agent': utils.USER_AGENT,
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.9',
    }
    try:
        return utils.getHtml(url, referer, headers=headers)
    except Exception as exc:
        utils.kodilog('Extreme Adult: request failed ({})'.format(exc))
        return ''


def _fetch_fresh(url, referer=BASE_URL):
    """Bypass the page cache, retaining CuMination's cookies/HTTP handling."""
    headers = {
        'User-Agent': utils.USER_AGENT,
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.9',
        'Cache-Control': 'no-cache',
    }
    try:
        # getHtml is page-cached. Its underlying function makes a fresh
        # request with the same cookie and Cloudflare handling as the addon.
        fetcher = getattr(utils, '_getHtml', None)
        if callable(fetcher):
            page_html = fetcher(url, referer, headers=headers)
        else:
            if referer:
                headers['Referer'] = referer
            request = urllib_request.Request(url, headers=headers)
            with urllib_request.urlopen(request, timeout=30) as response:
                raw = response.read()
                encoding = response.headers.get_content_charset() or 'utf-8'
                page_html = raw.decode(encoding, 'replace')
        return page_html or ''
    except Exception as exc:
        # Do not put signed query tokens or cookie values in the log.
        parsed = urllib_parse.urlsplit(url)
        status = getattr(exc, 'code', None)
        utils.kodilog('Extreme Adult: fresh request failed host={} path={} error={}'.format(
            parsed.netloc, parsed.path, status or type(exc).__name__))
        return ''


def _origin(url):
    parsed = urllib_parse.urlsplit(url)
    return '{}://{}/'.format(parsed.scheme, parsed.netloc)


def _host(url):
    host = (urllib_parse.urlsplit(url).hostname or '').lower()
    return host[4:] if host.startswith('www.') else host


def _media_headers(referer, media_url=None):
    user_agent = utils.USER_AGENT
    try:
        identity = utils._cf_get_identity(urllib_parse.urlsplit(referer).hostname)
        if identity and utils._cf_has_clearance(urllib_parse.urlsplit(referer).hostname, referer):
            user_agent = identity.get('user_agent') or user_agent
    except Exception:
        pass
    headers = {
        'User-Agent': user_agent,
        'Referer': referer,
    }
    if media_url:
        headers['Origin'] = _origin(referer).rstrip('/')
        try:
            request = urllib_request.Request(media_url)
            utils.cj.add_cookie_header(request)
            cookie = request.get_header('Cookie')
            if cookie:
                headers['Cookie'] = cookie
        except Exception:
            pass
    return urllib_parse.urlencode(headers)


def _image_from_tag(image_tag):
    for attribute in ('data-original', 'data-src', 'data-thumb', 'src'):
        match = re.search(
            r'\b{}=["\']([^"\']+)["\']'.format(attribute),
            image_tag or '',
            re.IGNORECASE,
        )
        if match:
            image_url = _absolute(match.group(1))
            if image_url and not image_url.startswith('data:image/'):
                return '{}|{}'.format(image_url, _media_headers(BASE_URL))
    return ''


def _extract_videos(page_html):
    """Extract KVS video cards without depending on one exact card wrapper."""
    videos = []
    by_url = {}
    source = page_html or ''
    anchor_pattern = re.compile(
        r'<a\b([^>]*?\bhref=["\']([^"\']*/videos?/\d+/[^"\']*)["\'][^>]*)>'
        r'([\s\S]{0,5000}?)</a>',
        re.IGNORECASE,
    )

    for anchor_match in anchor_pattern.finditer(source):
        video_url = _absolute(anchor_match.group(2))
        if not video_url:
            continue

        # KVS themes vary: metadata may be inside the anchor or beside it.
        anchor_attrs = anchor_match.group(1)
        anchor_body = anchor_match.group(3)
        next_anchor = anchor_pattern.search(source, anchor_match.end())
        end = min(
            len(source),
            anchor_match.end() + 1800,
            next_anchor.start() if next_anchor else len(source),
        )
        context = source[anchor_match.start():end]

        image_tag_match = re.search(r'<img\b[^>]*>', anchor_body, re.IGNORECASE)
        if not image_tag_match:
            image_tag_match = re.search(r'<img\b[^>]*>', context, re.IGNORECASE)
        image_tag = image_tag_match.group(0) if image_tag_match else ''

        title_match = re.search(r'\btitle=["\']([^"\']+)["\']', anchor_attrs, re.IGNORECASE)
        if not title_match:
            title_match = re.search(r'\b(?:alt|title)=["\']([^"\']+)["\']', image_tag, re.IGNORECASE)
        title = _clean(title_match.group(1) if title_match else anchor_body)
        if not title_match:
            title_match = re.search(
                r'<(?:div|span|strong)\b[^>]*class=["\'][^"\']*title[^"\']*["\'][^>]*>'
                r'([\s\S]*?)</(?:div|span|strong)>',
                context,
                re.IGNORECASE,
            )
            if not title:
                title = _clean(title_match.group(1) if title_match else '')
        if not title:
            slug = urllib_parse.urlparse(video_url).path.rstrip('/').split('/')[-1]
            title = slug.replace('-', ' ').replace('_', ' ').title()

        duration_match = re.search(
            r'<(?:div|span)\b[^>]*class=["\'][^"\']*(?:duration|time|length)[^"\']*["\'][^>]*>'
            r'([\s\S]*?)</(?:div|span)>',
            context,
            re.IGNORECASE,
        )
        duration = _clean(duration_match.group(1) if duration_match else '')
        if not re.search(r'\d+:\d{2}', duration):
            duration_badge = re.search(r'\b(\d{1,2}:\d{2}(?::\d{2})?)\b', context)
            duration = duration_badge.group(1) if duration_badge else ''

        quality_match = re.search(
            r'<(?:div|span)\b[^>]*class=["\'][^"\']*(?:quality|hd)[^"\']*["\'][^>]*>'
            r'([^<]+)',
            context,
            re.IGNORECASE,
        )
        quality = _clean(quality_match.group(1) if quality_match else '')
        thumb = _image_from_tag(image_tag)

        if video_url in by_url:
            existing = by_url[video_url]
            if not existing['thumb'] and thumb:
                existing['thumb'] = thumb
            if not existing['duration'] and duration:
                existing['duration'] = duration
            if not existing['quality'] and quality:
                existing['quality'] = quality
                existing['label'] = '{} [COLOR white][{}][/COLOR]'.format(existing['title'], quality)
            continue

        video = {
            'label': title + (' [COLOR white][{}][/COLOR]'.format(quality) if quality else ''),
            'url': video_url,
            'thumb': thumb,
            'title': title,
            'duration': duration,
            'quality': quality,
        }
        by_url[video_url] = video
        videos.append(video)

    return videos


def _async_listing_url(url, page=1, block_id=None):
    """Convert a public KVS route into its asynchronous video-block route."""
    page = max(1, int(page or 1))
    parsed = urllib_parse.urlsplit(_absolute(url))
    path = parsed.path
    lower_path = path.lower()
    query = dict(urllib_parse.parse_qsl(parsed.query, keep_blank_values=True))

    if '/search/' in lower_path:
        default_block = 'list_videos_videos_list_search_result'
        sort_by = query.get('sort_by', 'post_date')
        page_key = 'from_videos'
        slug = path.rstrip('/').split('/')[-1]
        query.setdefault('q', slug.replace('-', ' '))
    elif '/latest-updates/' in lower_path:
        default_block = 'list_videos_latest_videos_list'
        sort_by = 'post_date'
        page_key = 'from'
    else:
        default_block = 'list_videos_common_videos_list'
        page_key = 'from'
        if '/top-rated/' in lower_path:
            sort_by = 'rating'
        elif '/most-popular/' in lower_path:
            sort_by = 'video_viewed'
        else:
            sort_by = 'post_date'

    query.update({
        'mode': 'async',
        'function': 'get_block',
        'block_id': block_id or default_block,
        'sort_by': sort_by,
        page_key: str(page),
    })
    other_page_key = 'from' if page_key == 'from_videos' else 'from_videos'
    query.pop(other_page_key, None)
    return urllib_parse.urlunsplit((
        parsed.scheme,
        parsed.netloc,
        path,
        urllib_parse.urlencode(query),
        '',
    ))


def _fetch_listing(url, page=1):
    primary_url = _async_listing_url(url, page)
    listing_html = _fetch(primary_url, url)
    if _extract_videos(listing_html):
        return listing_html, primary_url

    # Some KVS themes use the common block even for their named landing pages.
    fallback_url = _async_listing_url(url, page, 'list_videos_common_videos_list')
    if fallback_url != primary_url:
        fallback_html = _fetch(fallback_url, url)
        if fallback_html:
            return fallback_html, fallback_url

    # Retain compatibility if the site switches back to server-rendered cards.
    regular_html = _fetch(url, BASE_URL)
    return (regular_html or listing_html), url


def _extract_next_page(page_html, current_page):
    patterns = (
        r'class=["\'][^"\']*next[^"\']*["\'][\s\S]{0,1000}?from(?:_videos)?[^\d]{1,12}(\d+)',
        r'from(?:_videos)?\s*[:=]\s*["\']?(\d+)',
    )
    candidates = []
    for pattern in patterns:
        candidates.extend(int(value) for value in re.findall(pattern, page_html or '', re.IGNORECASE))
    candidates = [value for value in candidates if value > int(current_page)]
    return min(candidates) if candidates else None


def _extract_next_url(page_html):
    for match in re.finditer(
        r'<a\b([^>]*?)href=["\']([^"\']+)["\']([^>]*)>([\s\S]{0,250}?)</a>',
        page_html or '',
        re.IGNORECASE,
    ):
        attrs = '{} {}'.format(match.group(1), match.group(3)).lower()
        label = _clean(match.group(4)).lower()
        if (
            re.search(r'\brel=["\']?next\b', attrs)
            or re.search(r'\bclass=["\'][^"\']*\bnext\b', attrs)
            or label in ('next', 'next page', '›', '»')
        ):
            return _absolute(match.group(2))
    return ''


def _extract_directories(page_html, marker):
    directories = []
    seen = set()
    marker = '/{}/'.format(marker.strip('/'))
    base_path = urllib_parse.urlparse(_absolute(marker)).path.rstrip('/')

    for match in re.finditer(
        r'<a\b([^>]*?)href=["\']([^"\']+)["\']([^>]*)>([\s\S]{0,2400}?)</a>',
        page_html or '',
        re.IGNORECASE,
    ):
        href = _absolute(match.group(2))
        path = urllib_parse.urlparse(href).path.rstrip('/')
        if marker not in urllib_parse.urlparse(href).path or path == base_path:
            continue
        if href in seen or re.search(r'/\d+$', path):
            continue

        attrs = '{} {}'.format(match.group(1), match.group(3))
        body = match.group(4)
        image_tag_match = re.search(r'<img\b[^>]*>', body, re.IGNORECASE)
        image_tag = image_tag_match.group(0) if image_tag_match else ''

        title_match = re.search(r'\btitle=["\']([^"\']+)["\']', attrs, re.IGNORECASE)
        if not title_match:
            title_match = re.search(r'\b(?:alt|title)=["\']([^"\']+)["\']', image_tag, re.IGNORECASE)
        title = _clean(title_match.group(1) if title_match else '')
        if not title:
            title = path.split('/')[-1].replace('-', ' ').title()
        if not title or title.lower() in ('next', 'next page', 'load more'):
            continue

        seen.add(href)
        directories.append((title, href, _image_from_tag(image_tag)))
    return directories


@site.register(default_mode=True)
def Main():
    site.add_dir('[COLOR white]Top Rated[/COLOR]', TOP_RATED_URL, 'List', site.img_cat, page=1)
    site.add_dir('[COLOR white]Most Viewed[/COLOR]', MOST_VIEWED_URL, 'List', site.img_cat, page=1)
    site.add_dir('[COLOR white]Categories[/COLOR]', CATEGORIES_URL, 'Categories', site.img_cat)
    site.add_dir('[COLOR white]Models[/COLOR]', MODELS_URL, 'Models', site.img_models)
    site.add_dir('[COLOR white]Search[/COLOR]', SEARCH_URL, 'Search', site.img_search)
    List(LATEST_URL, page=1)


@site.register()
def List(url, page=1):
    page = max(1, int(page or 1))
    page_html, listing_url = _fetch_listing(url, page)
    if not page_html:
        utils.eod()
        return

    videos = _extract_videos(page_html)
    if not videos:
        utils.notify('Extreme Adult', 'No videos found')

    _add_videos(videos)

    next_page = _extract_next_page(page_html, page)
    if next_page:
        site.add_dir(
            '[COLOR white]Next Page...[/COLOR] ({})'.format(next_page),
            url,
            'List',
            site.img_next,
            page=next_page,
        )
    utils.eod()


@site.register()
def LookupInfo(url):
    page_html = _fetch(url)
    if not page_html:
        return
    groups = _lookup_groups(page_html)
    if not any(links for _, links in groups):
        utils.notify('Extreme Adult', 'No models or tags listed for this video')
        return
    dialog = xbmcgui.Dialog()
    headings = ['[COLOR white]{} ({}) >[/COLOR]'.format(heading, len(links))
                for heading, links in groups]
    while True:
        choice = dialog.select('Extreme Adult - Lookup Info', headings)
        if choice < 0:
            return
        heading, links = groups[choice]
        if not links:
            utils.notify('Extreme Adult', 'No {} listed for this video'.format(heading.lower()))
            continue
        selected = dialog.select(
            'Extreme Adult - Lookup Info > {}'.format(heading),
            [label for label, target in links],
        )
        if selected < 0:
            # Back from a group's entries returns to Models / Tags.
            continue
        xbmc.executebuiltin(_plugin_command('List', links[selected][1], update=True, page=1))
        return


@site.register()
def Related(url):
    page_html = _fetch(url)
    # Do not fall back to parsing the whole page: it also contains unrelated
    # recommendations and their independent "load more" pagination.
    related_html = _section_html(page_html, element_id='list_videos_related_videos')
    videos = _extract_videos(related_html)
    _add_videos(videos)
    if not videos:
        utils.notify('Extreme Adult', 'No related videos listed for this video')
    utils.eod()


@site.register()
def Categories(url):
    page_html = _fetch(url or CATEGORIES_URL)
    for title, category_url, image_url in _extract_directories(page_html, 'categories'):
        site.add_dir(title, category_url, 'List', image_url or site.img_cat, page=1)
    next_url = _extract_next_url(page_html)
    if next_url:
        site.add_dir('[COLOR white]Next Categories Page[/COLOR]', next_url, 'Categories', site.img_next)
    utils.eod()


@site.register()
def Models(url):
    page_html = _fetch(url or MODELS_URL)
    for title, model_url, image_url in _extract_directories(page_html, 'models'):
        site.add_dir(title, model_url, 'List', image_url or site.img_models, page=1)
    next_url = _extract_next_url(page_html)
    if next_url:
        site.add_dir('[COLOR white]Next Models Page[/COLOR]', next_url, 'Models', site.img_next)
    utils.eod()


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(url, 'Search')
        return
    slug = re.sub(r'[^a-z0-9]+', '-', keyword.strip().lower()).strip('-')
    List('{}{}/'.format(url, urllib_parse.quote(slug)), page=1)


def _extract_iframes(page_html, page_url):
    """Only follow player frames, preserving the site's actual embed ID."""
    iframe_urls = []
    for iframe_tag in re.findall(r'<iframe\b[^>]*>', page_html or '', re.IGNORECASE):
        for attribute in ('data-src', 'data-lazy-src', 'src'):
            source_match = re.search(
                r'\b{}\s*=\s*["\']([^"\']+)["\']'.format(attribute),
                iframe_tag, re.IGNORECASE,
            )
            if not source_match:
                continue
            iframe_url = _absolute(source_match.group(1), page_url)
            parsed = urllib_parse.urlsplit(iframe_url)
            host = _host(iframe_url)
            if parsed.scheme not in ('http', 'https'):
                continue
            if host == 'x-x-x.tube' or (
                host == 'extreme.adult' and '/embed/' in parsed.path.lower()
            ):
                if iframe_url not in iframe_urls:
                    iframe_urls.append(iframe_url)
                break
    return sorted(iframe_urls, key=lambda value: 0 if _host(value) == 'x-x-x.tube' else 1)


def _unescape_js(value):
    value = re.sub(r'\\u([0-9a-fA-F]{4})', lambda match: chr(int(match.group(1), 16)), value or '')
    return html.unescape(value.replace('\\/', '/'))


def _quality_label(value):
    value = _clean(value).lower()
    if value == '4k':
        return '2160p'
    if value == '8k':
        return '4320p'
    number = re.search(r'\d+', value)
    return '{}p'.format(number.group(0)) if number else '0p'


def _extract_direct_sources(page_html, page_url):
    sources = {}
    for source_tag in re.findall(r'<(?:source|video)\b[^>]*>', page_html or '', re.IGNORECASE):
        url_match = re.search(r'\bsrc=["\']([^"\']+)["\']', source_tag, re.IGNORECASE)
        if not url_match:
            continue
        stream_url = _absolute(_unescape_js(url_match.group(1)), page_url)
        if not re.search(r'\.(?:mp4|m4v|m3u8)(?:\?|$)', stream_url, re.IGNORECASE):
            continue
        quality_match = re.search(
            r'\b(?:label|res|quality)=["\']([^"\']+)["\']',
            source_tag,
            re.IGNORECASE,
        )
        raw_quality = _clean(quality_match.group(1)) if quality_match else ''
        quality = _quality_label(raw_quality)
        sources[quality] = stream_url

    for value in re.findall(
        r'(?:file|src)\s*:\s*["\']([^"\']+\.(?:mp4|m4v|m3u8)(?:\?[^"\']*)?)["\']',
        page_html or '',
        re.IGNORECASE,
    ):
        sources.setdefault('0p', _absolute(_unescape_js(value), page_url))
    return sources


def _extract_kvs_sources(page_html, page_url):
    """Parse both quoted variants of KVS player data and decode protected URLs."""
    source = page_html or ''
    sources = {}
    license_match = re.search(
        r'\blicense_code["\']?\s*:\s*(["\'])([^"\']+)\1',
        source,
        re.IGNORECASE,
    )
    license_code = html.unescape(license_match.group(2)) if license_match else ''

    pattern = re.compile(
        r'\b(video(?:_alt)?_url\d*)["\']?\s*:\s*(["\'])(.*?)\2',
        re.IGNORECASE,
    )
    for match in pattern.finditer(source):
        variable = match.group(1)
        stream_url = _unescape_js(match.group(3))
        if not stream_url or stream_url.startswith('?login'):
            continue

        quality_match = re.search(
            r'\b{}_text["\']?\s*:\s*(["\'])(.*?)\1'.format(re.escape(variable)),
            source,
            re.IGNORECASE,
        )
        raw_quality = _clean(quality_match.group(2) if quality_match else '')
        quality = _quality_label(raw_quality)

        if stream_url.startswith('function/0/'):
            if not license_code:
                continue
            try:
                from resources.lib.decrypters.kvsplayer import kvs_decode
                stream_url = kvs_decode(stream_url, license_code)
            except Exception as exc:
                utils.kodilog('Extreme Adult: KVS URL decode failed ({})'.format(type(exc).__name__))
                continue

        stream_url = _absolute(stream_url, page_url)
        if urllib_parse.urlsplit(stream_url).scheme in ('http', 'https'):
            sources[quality] = stream_url
    return sources


def _canonical_player_url(page_html, page_url):
    """A host may expose its full watch page from an embed; never guess a slug."""
    current = urllib_parse.urlsplit(page_url)
    current_id = re.search(r'/(?:embed|videos?)/(\d+)', current.path)
    if not current_id:
        return ''
    for tag in re.findall(r'<(?:link|meta)\b[^>]*>', page_html or '', re.IGNORECASE):
        if not re.search(r'\b(?:rel|property)\s*=\s*["\'](?:canonical|og:url)["\']', tag, re.IGNORECASE):
            continue
        match = re.search(r'\b(?:href|content)\s*=\s*["\']([^"\']+)["\']', tag, re.IGNORECASE)
        if not match:
            continue
        candidate = _absolute(match.group(1), page_url)
        parsed = urllib_parse.urlsplit(candidate)
        candidate_id = re.search(r'/videos?/(\d+)', parsed.path)
        if (
            parsed.scheme in ('http', 'https')
            and _host(candidate) == _host(page_url)
            and candidate_id
            and candidate_id.group(1) == current_id.group(1)
            and candidate != page_url
        ):
            return candidate
    return ''


def _embed_from_video_url(url):
    match = re.search(r'/videos?/(\d+)', urllib_parse.urlsplit(url).path, re.IGNORECASE)
    if not match:
        return ''
    return urllib_parse.urljoin(BASE_URL, 'embed/{}'.format(match.group(1)))


def _resolve_player(video_url, progress):
    """Inspect the actual detail iframe before falling back to a same-site embed."""
    queue = [(video_url, BASE_URL, 0)]
    seen = set()
    fallback_url = _embed_from_video_url(video_url)
    request_count = 0
    while (queue or fallback_url) and request_count < 6:
        if not queue:
            queue.append((fallback_url, video_url, 0))
            fallback_url = ''
        candidate, parent_url, depth = queue.pop(0)
        if candidate in seen or depth > 2:
            continue
        seen.add(candidate)
        host = _host(candidate)
        # The external embed rejects the Extreme Adult referrer in the log.
        # Load the player on its own host, then try a standalone request.
        referers = [_origin(candidate), ''] if host == 'x-x-x.tube' else [parent_url]
        for referer in referers:
            if request_count >= 6 or progress.iscanceled():
                return {}, ''
            request_count += 1
            parsed = urllib_parse.urlsplit(candidate)
            utils.kodilog('Extreme Adult: player request {} host={} path={} referrer={}'.format(
                request_count, parsed.netloc, parsed.path,
                urllib_parse.urlsplit(referer).netloc if referer else 'none'))
            page_html = _fetch_fresh(candidate, referer)
            if not page_html:
                continue
            sources = _extract_direct_sources(page_html, candidate)
            sources.update(_extract_kvs_sources(page_html, candidate))
            if sources:
                utils.kodilog('Extreme Adult: resolved {} direct stream(s) from {}'.format(
                    len(sources), parsed.netloc))
                return sources, candidate
            children = _extract_iframes(page_html, candidate)
            canonical = _canonical_player_url(page_html, candidate)
            if canonical:
                children.append(canonical)
            for child in children:
                if child not in seen:
                    queue.append((child, candidate, depth + 1))
            if children:
                break
            if re.search(r'cloudflare|cf-chl|just a moment|checking your browser', page_html, re.IGNORECASE):
                utils.kodilog('Extreme Adult: player response is a challenge page')
            elif re.search(r'forbidden|access denied|site unavailable', page_html, re.IGNORECASE):
                utils.kodilog('Extreme Adult: player response is an access-error page')
            else:
                utils.kodilog('Extreme Adult: player response has no usable stream or player iframe')
    return {}, ''


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    player.progress.update(20, '[CR]Loading fresh video page[CR]')
    sources, player_url = _resolve_player(url, player.progress)
    if player.progress.iscanceled():
        player.progress.close()
        return
    if sources:
        if len(sources) == 1:
            stream_url = list(sources.values())[0]
        else:
            stream_url = utils.prefquality(sources, reverse=True)
        if not stream_url:
            player.progress.close()
            return
        player.progress.update(90, '[CR]Playing video[CR]')
        player.play_from_direct_link('{}|{}'.format(stream_url, _media_headers(player_url, stream_url)))
        return

    utils.kodilog('Extreme Adult: no usable stream after player requests')
    utils.notify('Extreme Adult', 'Player unavailable; check the Kodi log')
    player.progress.close()
