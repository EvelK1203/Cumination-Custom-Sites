# -*- coding: utf-8 -*-
"""JavHD Today custom site for CuMination. GPL-3.0-or-later."""

import base64
import json
import re
import sys
from html import escape, unescape
from urllib import parse

from kodi_six import xbmc
from resources.lib import utils
from resources.lib.customsite import CustomSite

site = CustomSite('EvelK', 'javhdtoday_evelk')
BASE = 'https://javhd.today/'
RECENT = BASE + 'recent/'
TITLE = 'JavHD Today'
SECTIONS = (
    ('Best Jav', 'best', 'releaseday'),
    ('Jav Sub', 'sub', 'recent'),
    ('Uncensored', 'uncensored', 'recent'),
    ('Reducing Mosaic', 'mosaic', 'recent'),
    ('Amateur', 'amateur', 'recent'),
    ('FC2PPV', 'fc2', 'recent'),
    ('Genre', 'genre', 'name'),
    ('Studios', 'studios', ''),
    ('Idols AV', 'idols', ''),
)
SORT_LABELS = {
    'recent': 'Recent', 'popular': 'Popular', 'releaseday': 'Release Day',
    'rated': 'Rated', 'discussed': 'Discussed', 'downloaded': 'Downloaded',
    'longest': 'Longest', 'watched': 'Watched',
}
SORT_DEFAULTS = {key: order for _, key, order in SECTIONS if order in SORT_LABELS}
ALIASES = {
    'best': ('best jav', 'best javs', 'best'),
    'sub': ('jav sub', 'jav subtitle', 'subtitle'),
    'uncensored': ('uncensored',),
    'mosaic': ('reducing mosaic', 'mosaic reducing', 'mosaic reduction'),
    'amateur': ('amateur',),
    'genre': ('all genres', 'genres', 'genre'),
    'studios': ('all studios', 'studios', 'studio'),
    'idols': ('all idols av', 'idols av', 'av idols', 'idols'),
    'fc2': ('fc2ppv', 'fc2 ppv', 'fc2'),
}
FALLBACK = {
    'best': 'releaseday/', 'sub': 'jav-sub/', 'uncensored': 'uncensored-jav/',
    'mosaic': 'reducing-mosaic/', 'amateur': 'amateur/',
    'genre': 'categories/', 'studios': 'channels/', 'idols': 'pornstar/',
    'fc2': 'channel/fc2ppv/',
}
TAXONOMY = {
    'Starring': ('idol', 'idols', 'actress', 'actresses', 'model', 'models',
                 'star', 'stars', 'pornstar', 'pornstars'),
    'Studio': ('studio', 'studios', 'maker', 'makers', 'channel', 'channels'),
    'Label': ('label', 'labels'),
    'Tags': ('tag', 'tags', 'genre', 'genres', 'category', 'categories'),
}
HOSTS = {'myserver': 'Myserver', 'topserver': 'Topserver',
         'maxcloud': 'Maxcloud', 'cloudwish': 'Cloudwish',
         'turbovid': 'Turbovid', 'mycloudz': 'Mycloudz',
         'upnshare': 'Upnshare', 'bpserver': 'BpServer',
         'streamtape': 'StreamTape', 'dood': 'Dood',
         'streamsb': 'StreamSB', 'mixdrop': 'MixDrop', 'vidhide': 'VidHide',
         'filemoon': 'Filemoon', 'voe': 'VOE', 'streamwish': 'StreamWish',
         'vupload': 'VUpload', 'mp4upload': 'MP4Upload', 'vidmoly': 'Vidmoly',
         'vidoza': 'Vidoza', 'javstream': 'JAVStream'}
JAV_CODE = re.compile(
    r'(?<!\w)(?:FC2(?:[ -]*PPV){0,2}[ -]+\d{5,9}'
    r'|(?:\d{1,3}|[A-Z]{2,6}|\d{1,3}[A-Z]{1,3})-\d{6}-\d{2,3}'
    r'|(?:[A-Z]{2,6}|\d{1,4}[A-Z]{1,6})[-–—]\d{2,5})(?!\w)', re.I)
ENGLISH_SUB = re.compile(r'\bEnglish\s+Sub(?:title[sd]?)?\b', re.I)


def _text(value):
    return re.sub(r'\s+', ' ', unescape(re.sub(r'<[^>]*>', ' ', value or ''))).strip()


def _title(value):
    """Start at the catalogue code, retaining an existing English Sub badge."""
    name = re.sub(r'^(?:(?:today|mosaic|reducing mosaic)(?=$|\s|[:|–—])'
                  r'|(?:(?:about|approximately)\s+)?\d+\s+'
                  r'(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?)'
                  r'\s+ago)\s*[-:|–—]?\s*', '', _text(value), flags=re.I).strip()
    code = JAV_CODE.search(name)
    if not code:
        badge = re.match(r'^(?:\[\s*)?English\s+Sub(?:title[sd]?)?\b\s*\]?\s*', name, re.I)
        if badge:
            return ('English Sub ' + name[badge.end():]).strip()
        return name
    prefix = 'English Sub ' if ENGLISH_SUB.search(name, 0, code.start()) else ''
    code_text = code[0].upper().replace('–', '-').replace('—', '-')
    return prefix + code_text + name[code.end():]


def _attr(tag, key):
    m = re.search(r'(?<![\w-]){}\s*=\s*(["\'])(.*?)\1'.format(re.escape(key)),
                  tag or '', re.I | re.S)
    if m:
        return unescape(m.group(2)).strip()
    m = re.search(r'(?<![\w-]){}\s*=\s*([^\s>]+)'.format(re.escape(key)), tag or '', re.I)
    return unescape(m.group(1)).strip() if m else ''


def _abs(value, base=BASE):
    return parse.urljoin(base, unescape(value or '').replace(r'\/', '/').strip())


def _onsite(url):
    host = parse.urlsplit(url).hostname or ''
    return host == 'javhd.today' or host.endswith('.javhd.today')


def _fetch(url):
    if not _onsite(url):
        return ''
    try:
        page = utils.getHtml(url, BASE, headers={'User-Agent': utils.USER_AGENT,
                                                  'Referer': BASE}) or ''
        if 'Site Unavailable' in page[:500]:
            return ''
        return page
    except Exception as exc:
        utils.kodilog('{}: fetch {} failed: {}'.format(TITLE, url, exc))
        return ''


def _anchors(page, base):
    for match in re.finditer(r'(<a\b[^>]*>)(.*?)</a\s*>', page or '', re.I | re.S):
        tag, body = match.group(1), match.group(2)
        url = _abs(_attr(tag, 'href'), base)
        if not _onsite(url) or not _attr(tag, 'href') or url.startswith(('javascript:', 'mailto:')):
            continue
        image = next(iter(re.findall(r'<img\b[^>]*>', body, re.I | re.S)), '')
        thumb = next((_attr(image, a) for a in ('data-original', 'data-src',
                                                'data-lazy-src', 'data-thumb', 'src')
                      if _attr(image, a)), '')
        label = _text(body) or _attr(tag, 'title') or _attr(image, 'alt')
        yield {'url': url, 'label': label, 'image': _abs(thumb, base) if thumb else '',
               'image_alt': _attr(image, 'alt'), 'tag': tag, 'body': body}


def _norm(value):
    return re.sub(r'[^a-z0-9]+', ' ', _text(value).lower()).strip()


def _section_url(page, key):
    anchors = list(_anchors(page, BASE))
    for alias in ALIASES[key]:
        matched = [a for a in anchors if _norm(a['label']) == alias]
        if matched:
            return matched[0]['url']
    for alias in ALIASES[key]:
        matched = [a for a in anchors if alias in _norm(a['label'])
                   and len(_norm(a['label'])) < len(alias) + 20]
        if matched:
            return matched[0]['url']
    return _abs(FALLBACK[key])


def _sort_url(page, url, expected):
    if not expected:
        return url
    aliases = ((expected, expected.replace(' ', '-'), expected.replace(' ', ''),
                'release date' if expected == 'user release date' else expected)
               + (('recent', 'latest', 'updated') if expected == 'latest updated' else ())
               + (('releaseday', 'release day') if expected == 'user release date' else ())
               + (('alphabetic', 'alphabetically', 'a z', 'name', 'by name')
                  if expected == 'alphabetical' else ()))
    for a in _anchors(page, url):
        label = _norm(a['label'])
        if any(label == alias or label.startswith(alias + ' ') for alias in aliases):
            return a['url']
    # Native form controls sometimes use a select rather than a linked menu.
    for form in re.findall(r'<form\b[^>]*>.*?</form>', page or '', re.I | re.S):
        for select in re.findall(r'<select\b[^>]*>.*?</select>', form, re.I | re.S):
            field = _attr(select.split('>', 1)[0], 'name')
            if not field:
                continue
            for option in re.findall(r'<option\b[^>]*>.*?</option>', select, re.I | re.S):
                if _norm(_text(option)) == expected:
                    value = _attr(option.split('>', 1)[0], 'value')
                    action = _abs(_attr(form.split('>', 1)[0], 'action') or url, url)
                    if value and _onsite(action):
                        separator = '&' if '?' in action else '?'
                        return action + separator + parse.urlencode({field: value})
    return url


def _section(key):
    # These are the actual menu destinations in the site's HTML. Its dropdown
    # headings are links to '#', so selecting the heading itself reaches home.
    return _abs(FALLBACK[key]), ''


def _section_orders(key):
    # The FC2PPV channel has its own menu and doesn't support release dates.
    return [order for order in SORT_LABELS if key != 'fc2' or order != 'releaseday']


def _section_target(key, order):
    if key == 'best':
        return _abs(order + '/')
    base = _abs(FALLBACK[key])
    if key == 'fc2':
        return base + '?' + parse.urlencode({'o': order})
    return base if order == 'recent' else _abs(order + '/', base)


def _section_state(route):
    if not route.startswith('section:'):
        return '', '', route
    key, _, rest = route[len('section:'):].partition(':')
    order, _, target = rest.partition(':')
    default = SORT_DEFAULTS.get(key)
    if not default:
        return '', '', ''
    if order not in _section_orders(key):
        order, target = default, ''
    return key, order, target if _onsite(target) else _section_target(key, order)


def _section_route(key, order, target=''):
    return 'section:{}:{}:{}'.format(key, order, target)


def _video_path(url):
    path = parse.urlsplit(url).path.lower().strip('/')
    # Video URLs use /<numeric id>/<slug>/; navigation and filters do not.
    return bool(re.fullmatch(r'(?:[a-z]{2}/)?\d{4,}/[^/]+/?', path))


def _search_results(url, page):
    """The search page renders its cards via a JSON request with ajax=1."""
    if 'id="search-results"' not in page and "id='search-results'" not in page:
        return page
    parts = parse.urlsplit(url)
    params = [(key, value) for key, value in parse.parse_qsl(parts.query, keep_blank_values=True)
              if key != 'ajax']
    params.append(('ajax', '1'))
    target = parse.urlunsplit((parts.scheme, parts.netloc, parts.path,
                              parse.urlencode(params), parts.fragment))
    body = _fetch(target)
    try:
        data = json.loads(body)
    except (TypeError, ValueError):
        return ''
    if not isinstance(data, dict):
        return ''
    return (data.get('html') or '') + (data.get('pagination') or '') or '<div class="no-results"></div>'


def _listing_results(url, page):
    """Retrieve video cards inserted by JavaScript on category listings."""
    if re.search(r'<li\b[^>]*\bid=["\']video-\d+["\']', page, re.I):
        return page
    parts = parse.urlsplit(url)
    params = [(key, value) for key, value in parse.parse_qsl(parts.query, keep_blank_values=True)
              if key != 'ajax']
    browse = re.search(r'[?&]ajax=browse_videos\b', page, re.I)
    if browse:
        current = re.search(r'\bcurrentPage\s*=\s*(\d+)\b', page)
        path_page = re.search(r'/(\d+)/?$', parts.path)
        number = current or path_page
        request_params = [(key, value) for key, value in params if key != 'page']
        request_params.extend((('ajax', 'browse_videos'),
                               ('page', dict(params).get('page') or (number[1] if number else '1'))))
        requests = [request_params]
    else:
        # Other templates may name their listing request in the page source.
        candidates = ['1']
        for value in re.findall(r'[?&]ajax=([a-z_]+)', page, re.I):
            if value not in candidates and value not in ('related', 'comments', 'fp_section'):
                candidates.append(value)
        requests = [params + [('ajax', value)] for value in candidates]
    for request_params in requests:
        target = parse.urlunsplit((parts.scheme, parts.netloc, parts.path,
                                  parse.urlencode(request_params), ''))
        body = _fetch(target)
        try:
            data = json.loads(body)
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict):
            html = data.get('html') or data.get('videos') or data.get('results')
            if isinstance(html, str) and html:
                pagination = data.get('pagination') or ''
                next_url = data.get('next_url')
                if isinstance(next_url, str) and next_url:
                    pagination += '<a rel="next" href="{}">Next</a>'.format(escape(next_url))
                return html + pagination
    return page


def _remove_ajax(url):
    parts = parse.urlsplit(url)
    params = [(key, value) for key, value in parse.parse_qsl(parts.query, keep_blank_values=True)
              if key != 'ajax']
    return parse.urlunsplit((parts.scheme, parts.netloc, parts.path,
                             parse.urlencode(params), parts.fragment))


def _card_title(anchor):
    # The thumbnail link can wrap badges and counters as well as the title.
    field = re.search(r'<(\w+)\b[^>]*class=["\'][^"\']*\bvideo-title\b[^"\']*["\'][^>]*>'
                      r'(.*?)</\1\s*>', anchor['body'], re.I | re.S)
    for value in (field.group(2) if field else '', _attr(anchor['tag'], 'title'),
                  anchor['image_alt'], anchor['label']):
        name = _title(value)
        if len(name) >= 3 and _norm(name) not in ('read more', 'watch', 'play', 'thumbnail'):
            return name
    return ''


def _videos(page, url):
    """Prefer actual post cards; use illustrated anchors for other layouts."""
    blocks = re.findall(r'<article\b[^>]*>.*?</article\s*>', page or '', re.I | re.S)
    if not blocks:
        blocks = re.findall(r'<(?:div|li)\b[^>]*class=["\'][^"\']*'
                            r'(?:video-item|video-card|post-item|thumb-block|item-video|video_block)'
                            r'[^"\']*["\'][^>]*>.*?</(?:div|li)\s*>', page or '', re.I | re.S)
    if not blocks:
        blocks = [page]
    seen = set()
    for block in blocks:
        entries = list(_anchors(block, url))
        if blocks == [page]:
            entries = [a for a in entries if a['image'] or re.search(r'\b(?:video|post)\b',
                                                                        a['tag'], re.I)]
        for a in entries:
            link = a['url']
            if not _video_path(link) or link.rstrip('/') == url.rstrip('/'):
                continue
            key = parse.urlsplit(link).path.rstrip('/').lower()
            if key in seen:
                continue
            title = _card_title(a)
            if not title:
                heading = re.search(r'<h[1-6]\b[^>]*>(.*?)</h[1-6]>', block, re.I | re.S)
                title = _title(heading.group(1)) if heading else ''
            if not title:
                title = parse.unquote(key.rsplit('/', 1)[-1]).replace('-', ' ').strip()
            if len(title) < 3 or _norm(title) in ('read more', 'watch', 'play'):
                continue
            seen.add(key)
            yield title, link, a['image']


def _next(page, url):
    for a in _anchors(page, url):
        label = _norm(a['label'])
        if (label in ('next', 'next page', 'older', 'next posts')
                or re.search(r'\bnext\b', _attr(a['tag'], 'rel') + ' ' + _attr(a['tag'], 'class'), re.I)
                or '»' in a['label'] or '›' in a['label']):
            if a['url'] != url:
                return _remove_ajax(a['url'])
    return ''


def _route(mode, url):
    return sys.argv[0] + '?' + parse.urlencode({'mode': site.get_full_mode(mode), 'url': url})


def _command(mode, url, update=False):
    return '{}({})'.format('Container.Update' if update else 'RunPlugin', _route(mode, url))


def _add_video(name, target, image):
    site.add_download_link(name, target, 'Playvid', image or site.img_movies, name,
                           contextm=[('[COLOR white]Lookup Info[/COLOR]',
                                      _command('LookupInfo', target)),
                                     ('[COLOR white]Related Video[/COLOR]',
                                      _command('Related', target, update=True))])


def _list(page, url, section='', order=''):
    count = 0
    for name, target, image in _videos(page, url):
        _add_video(name, target, image)
        count += 1
    following = _next(page, url)
    if following:
        if section == 'fc2':
            parts = parse.urlsplit(following)
            params = dict(parse.parse_qsl(parts.query, keep_blank_values=True))
            params['o'] = order
            following = parse.urlunsplit(parts._replace(query=parse.urlencode(params)))
        if section:
            following = _section_route(section, order, following)
        site.add_dir('Next Page...', following, 'List', site.img_next)
    return count


def _taxonomy_links(page, url, group):
    prefixes = TAXONOMY[group]
    found = []
    seen = set()
    for a in _anchors(page, url):
        path = parse.urlsplit(a['url']).path.lower().strip('/').split('/')
        if (len(path) < 2 or path[0] not in prefixes or not a['label']
                or a['url'] in seen):
            continue
        seen.add(a['url'])
        found.append((a['label'], a['url']))
    return found


def _directory_content(page):
    """Keep a directory's main content, excluding the shared menu and footer."""
    content = re.search(r'<(?:main|div)\b[^>]*\bid=["\']content["\'][^>]*>',
                        page, re.I)
    if not content:
        return ''
    region = page[content.end():]
    footer = re.search(r'<footer\b', region, re.I)
    if footer:
        region = region[:footer.start()]
    return region


def _category_links(page, url):
    """Read the category directory, excluding the shared menu and footer."""
    region = _directory_content(page)
    entries = []
    for a in _anchors(region, url):
        parts = parse.urlsplit(a['url'])
        path = parts.path.lower().strip('/').split('/')
        if (not a['label'] or parts.query or a['url'].rstrip('/') == url.rstrip('/')
                or _video_path(a['url'])):
            continue
        # This site's categories use root slugs (e.g. /amateur/), while
        # other page versions may use /category/slug/ or /tag/slug/.
        if len(path) == 1:
            if path[0] in ('', 'categories', 'category', 'tags', 'tag',
                           'pornstar', 'channel', 'channels', 'search',
                           'popular', 'news', 'static', 'videos', 'video'):
                continue
        elif len(path) != 2 or path[0] not in ('category', 'categories', 'tag'):
            continue
        entries.append((a['label'], a['url']))
    return entries


def _studio_links(page, url):
    """Use the studio card's name instead of its name and description."""
    entries = []
    for a in _anchors(_directory_content(page), url):
        parts = parse.urlsplit(a['url'])
        path = parts.path.lower().strip('/').split('/')
        channel = len(path) == 2 and path[0] in ('channel', 'channels') and not parts.query
        search = path == ['search', 'video'] and parse.parse_qs(parts.query).get('s')
        if channel or search:
            name = re.search(r'<span\b[^>]*class=["\'][^"\']*\bnamec\b[^"\']*["\'][^>]*>'
                             r'(.*?)</span\s*>', a['body'], re.I | re.S)
            label = _text(name[1]) if name else ''
            if not label:
                body = re.split(r'<(?:div|span)\b[^>]*class=["\'][^"\']*'
                                r'\b(?:detail-channel|des_channel)\b', a['body'], maxsplit=1,
                                flags=re.I)[0]
                label = _text(body) or _attr(a['tag'], 'title') or a['image_alt']
            if label:
                entries.append((label, a['url']))
    return entries


def _idol_links(page, url):
    """Only actress profile links from the directory, never the site menu."""
    entries = []
    for a in _anchors(_directory_content(page), url):
        parts = parse.urlsplit(a['url'])
        path = parts.path.lower().strip('/').split('/')
        if (len(path) == 2 and path[0] == 'pornstar' and len(path[1]) > 1
                and not parts.query):
            name = re.sub(r'(?:^\d+\s+|\s+\d+$)', '', a['label']).strip()
            if name:
                entries.append((name, a['url']))
    return entries


def _lookup_groups(page, url):
    # Metadata rows follow the video's title. Taxonomy links elsewhere on the
    # page (notably the site menu) must never count as its cast or tags.
    title = re.search(r'<h1\b[^>]*>.*?</h1>', page, re.I | re.S)
    detail = page[title.end():] if title else ''
    end = re.search(r'\bDescription\s*:|<div\b[^>]*class=["\'][^"\']*content-title[^>]*>\s*Share\s*:',
                    detail, re.I)
    if end:
        detail = detail[:end.start()]
    result = []
    for group in ('Starring', 'Studio', 'Label', 'Tags'):
        # Each field lives in its own detail row. The studio row additionally
        # contains a search link labelled "By Keyword", which isn't a studio.
        match = re.search(r'\b{}\s*:\s*(.*?)(?=</div\s*>|<hr\b|<div\b|$)'
                          .format(re.escape(group)), detail, re.I | re.S)
        row = match.group(1) if match else ''
        if group == 'Studio':
            row = re.split(r'\s*-\s*By Keyword\s*:', row, maxsplit=1, flags=re.I)[0]
        links = {}
        for a in _anchors(row, url):
            if a['label']:
                links.setdefault(a['url'], a['label'])
        result.append((group, [(name, target) for target, name in links.items()]))
    return result


def _related(page, url):
    if re.search(r'[?&]ajax=related\b', page, re.I):
        parts = parse.urlsplit(url)
        params = [(key, value) for key, value in parse.parse_qsl(parts.query) if key != 'ajax']
        target = parse.urlunsplit(parts._replace(query=parse.urlencode(params + [('ajax', 'related')]),
                                                 fragment=''))
        try:
            data = json.loads(_fetch(target))
        except (TypeError, ValueError):
            data = None
        if isinstance(data, dict) and isinstance(data.get('html'), str):
            return list(_videos(data['html'], url))
    marker = re.search(r'<h[1-6]\b[^>]*>[^<]*(?:related|similar|recommended)', page, re.I)
    if not marker:
        marker = re.search(r'<(?:section|div)\b[^>]*(?:id|class)=["\'][^"\']*related', page, re.I)
    if not marker:
        return []
    tail = page[marker.start():]
    end = re.search(r'<footer\b', tail, re.I)
    return [v for v in _videos(tail[:end.start()] if end else tail, url)
            if v[1].rstrip('/') != url.rstrip('/')]


def _hosters(page, url):
    """Collect the server buttons and embedded players in their page order."""
    buttons = {}
    for tag in re.findall(r'<button\b[^>]*>', page or '', re.I | re.S):
        if 'button_choice_server' not in _attr(tag, 'class').split():
            continue
        name = _attr(tag, 'data-name').strip()
        encoded = _attr(tag, 'data-embeds') or _attr(tag, 'data-embed')
        if not name or not encoded:
            continue
        try:
            decoded = base64.b64decode(encoded + '=' * (-len(encoded) % 4)).decode('utf-8')
            links = json.loads(decoded) if _attr(tag, 'data-embeds') else [decoded]
            if not isinstance(links, list):
                continue
            links = [link for link in links if isinstance(link, str)
                     and parse.urlsplit(link).scheme in ('http', 'https')
                     and parse.urlsplit(link).hostname]
            if links:
                buttons[name] = links[0]
        except (ValueError, UnicodeError, TypeError):
            continue
    if buttons:
        return buttons

    # Older pages may expose regular server links instead of encoded buttons.
    sources = []
    for match in re.finditer(r'<(?:a|button|li|iframe|source|video|div)\b[^>]*>', page or '', re.I | re.S):
        tag = match.group(0)
        candidate = next((_attr(tag, field) for field in
                          ('data-link', 'data-embed', 'data-iframe', 'data-player',
                           'data-href', 'data-url', 'data-video', 'data-src',
                           'src', 'href') if _attr(tag, field)), '')
        cls = ' '.join(_attr(tag, field) for field in ('class', 'id'))
        kind = re.match(r'<(\w+)', tag).group(1).lower()
        has_server_data = any(_attr(tag, field) for field in
                              ('data-link', 'data-embed', 'data-iframe', 'data-player',
                               'data-video', 'data-server'))
        if kind in ('a', 'button', 'li', 'div') and not has_server_data and not re.search(
                r'player|server|hoster|embed|source|watch|stream|cloud', cls, re.I):
            continue
        if not candidate or candidate.startswith(('#', 'javascript:', 'data:')):
            onclick = _attr(tag, 'onclick')
            found = re.search(r'''(?:https?://|/embed/|/player/|/stream/)[^\s"'<>]+''', onclick, re.I)
            candidate = found.group(0) if found else ''
        if not candidate:
            continue
        if re.match(r'^https?%3a', candidate, re.I):
            candidate = parse.unquote(candidate)
        target = _abs(candidate, url)
        if not target.startswith(('http://', 'https://')) or target == url:
            continue
        if re.search(r'\.(?:jpg|jpeg|png|gif|js|css|svg)(?:\?|$)', target, re.I):
            continue
        if _onsite(target) and not re.search(r'/embed/|/player/|/stream/|/watch/', target, re.I):
            continue
        label = (_attr(tag, 'data-name') or _attr(tag, 'title') or
                 _attr(tag, 'aria-label') or _attr(tag, 'data-server'))
        if not label and kind in ('a', 'button', 'li'):
            closing = re.search(r'</{}\s*>'.format(kind), page[match.end():match.end() + 1000], re.I)
            if closing:
                label = _text(page[match.end():match.end() + closing.start()])
        label = re.sub(r'^(?:(?:VIP|NOADS|HOST|LIVE)\s+)+', '', label, flags=re.I).strip()
        host = parse.urlsplit(target).hostname or ''
        if not label or len(label) > 40:
            label = next((friendly for domain, friendly in HOSTS.items() if domain in host), host)
        sources.append((label, target))
    for match in re.finditer(r'(?:file|source|embed_url|video_url)\s*[:=]\s*(["\'])(https?[^"\']+)\1',
                             page or '', re.I):
        target = _abs(match.group(2), url)
        if not re.search(r'\.(?:jpg|png|gif|js|css)(?:\?|$)', target, re.I):
            host = parse.urlsplit(target).hostname or ''
            label = next((friendly for domain, friendly in HOSTS.items() if domain in host), host)
            sources.append((label, target))
    unique = {}
    for label, target in sources:
        if target in unique.values():
            continue
        name = label or 'Source'
        index = 2
        while name in unique:
            name = '{} {}'.format(label or 'Source', index)
            index += 1
        unique[name] = target
    return unique


@site.register(default_mode=True)
def Main():
    for label, key, _ in SECTIONS:
        icon = site.img_models if key == 'idols' else site.img_cat
        site.add_dir('[COLOR hotpink]{}[/COLOR]'.format(label), 'section:' + key,
                     'Directory' if key in ('genre', 'studios', 'idols') else 'List', icon)
    site.add_dir('[COLOR hotpink]Search[/COLOR]', BASE, 'Search', site.img_search)
    page = _fetch(RECENT)
    if not page or not _list(_listing_results(RECENT, page), RECENT):
        utils.notify(TITLE, 'Unable to load recent videos')
    utils.eod()


@site.register()
def List(url):
    key, order, url = _section_state(url)
    if key:
        site.add_dir('[COLOR white]Sort: {}[/COLOR]'.format(SORT_LABELS[order]),
                     _section_route(key, order), 'ChooseSort', site.img_filters, Folder=False)
    page = _fetch(url) if url else ''
    if page:
        if '/search/video' in parse.urlsplit(url).path:
            page = _search_results(url, page)
        else:
            page = _listing_results(url, page)
    if not page:
        utils.notify(TITLE, 'Unable to load video list')
    elif not _list(page, url, key, order):
        utils.notify(TITLE, 'No videos found')
    utils.eod(cache=not key)


@site.register()
def ChooseSort(url):
    key, order, _ = _section_state(url)
    if not key:
        return
    orders = _section_orders(key)
    choice = utils.dialog.select('Sort by', [SORT_LABELS[value] for value in orders],
                                 preselect=orders.index(order))
    if choice >= 0 and orders[choice] != order:
        xbmc.executebuiltin(_command('List', _section_route(key, orders[choice]), update=True))


@site.register()
def Directory(url):
    key = ''
    page = ''
    if url.startswith('section:'):
        key = url.split(':', 1)[1]
        url, page = _section(key)
    if key == 'idols':
        # The site has a separate page for every letter. Show the alphabet
        # directly, without downloading its large unfiltered actress index.
        for letter in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ':
            site.add_dir(letter, _abs('pornstar/{}/'.format(letter.lower())),
                         'Directory', site.img_models)
        utils.eod()
        return
    page = page or _fetch(url)
    if not page:
        utils.notify(TITLE, 'Unable to load directory')
        utils.eod()
        return
    directory_path = parse.urlsplit(url).path
    if re.match(r'^/pornstar(?:/|$)', directory_path):
        if re.fullmatch(r'/pornstar/[a-z]/?', directory_path, re.I):
            sorted_url = _sort_url(_directory_content(page), url, 'alphabetical')
            if (sorted_url != url and parse.urlsplit(sorted_url).path == directory_path):
                sorted_page = _fetch(sorted_url)
                if sorted_page:
                    url, page = sorted_url, sorted_page
        seen = set()
        for name, target in sorted(_idol_links(page, url), key=lambda pair: pair[0].casefold()):
            if target not in seen:
                seen.add(target)
                site.add_dir(name, target, 'List', site.img_models)
        following = _next(_directory_content(page), url)
        if following:
            site.add_dir('Next Page...', following, 'Directory', site.img_next)
        if not seen:
            utils.notify(TITLE, 'No idols found')
        utils.eod()
        return
    if (key in ('genre', 'studios') or re.match(r'^/(?:categories|channels)(?:/|$)',
                                                directory_path)):
        entries = (_studio_links(page, url) if key == 'studios'
                   or re.match(r'^/channels(?:/|$)', directory_path)
                   else _category_links(page, url))
        seen = set()
        for name, target in sorted(entries, key=lambda pair: pair[0].casefold()):
            if target not in seen:
                seen.add(target)
                site.add_dir(name, target, 'List', site.img_cat)
        following = _next(page, url)
        if following:
            site.add_dir('Next Page...', following, 'Directory', site.img_next)
        if not seen:
            utils.notify(TITLE, 'No genres found')
        utils.eod()
        return
    groups = ('Starring',) if key == 'idols' or '/idol' in url else (
        ('Studio',) if key == 'studios' or '/studio' in url else ('Tags',))
    entries = []
    for group in groups:
        entries.extend(_taxonomy_links(page, url, group))
    if not entries:
        # Some genre pages use a root-level slug rather than /category/slug/.
        # Limit this fallback to page content so the global navigation is omitted.
        content = re.search(r'<(?:main|div)\b[^>]*id=["\']content["\'][^>]*>', page, re.I)
        region = page[content.end():] if content else ''
        footer = re.search(r'<footer\b', region, re.I)
        if footer:
            region = region[:footer.start()]
        entries = [(a['label'], a['url']) for a in _anchors(region, url)
                   if a['label'] and len(a['label']) > 2 and a['url'] != url
                   and not _video_path(a['url'])
                   and not parse.urlsplit(a['url']).query]
    seen = set()
    for name, target in sorted(entries, key=lambda pair: pair[0].casefold()):
        if target in seen:
            continue
        seen.add(target)
        site.add_dir(name, target, 'List', site.img_models if groups == ('Starring',)
                     else site.img_cat)
    following = _next(page, url)
    if following:
        site.add_dir('Next Page...', following, 'Directory', site.img_next)
    if not seen:
        utils.notify(TITLE, 'No entries found')
    utils.eod()


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(url, 'Search')
        return
    home = _fetch(BASE)
    form = re.search(r'<form\b[^>]*>.*?</form>', home, re.I | re.S)
    target = _abs('/?s=' + parse.quote_plus(keyword))
    if form and re.search(r'search', form.group(0), re.I):
        action = _abs(_attr(form.group(0).split('>', 1)[0], 'action') or BASE)
        field = re.search(r'<input\b[^>]*\bname=["\'](s|q|search|query)["\']', form.group(0), re.I)
        if field and _onsite(action):
            target = action + ('&' if '?' in action else '?') + parse.urlencode({field.group(1): keyword})
    List(target)


@site.register()
def LookupInfo(url):
    page = _fetch(url)
    if not page:
        utils.notify(TITLE, 'Unable to load video information')
        return
    labels, destinations = [], []
    for heading, links in _lookup_groups(page, url):
        labels.append('[B]' + heading + '[/B]')
        destinations.append(None)
        for label, target in links or [('None listed', None)]:
            labels.append('    ' + label)
            destinations.append(target)
    while True:
        choice = utils.dialog.select(TITLE + ' - Lookup Info', labels)
        if choice < 0:
            return
        if destinations[choice]:
            xbmc.executebuiltin(_command('List', destinations[choice], update=True))
            return


@site.register()
def Related(url):
    page = _fetch(url)
    videos = _related(page, url) if page else []
    for name, target, image in videos:
        _add_video(name, target, image)
    if not videos:
        utils.notify(TITLE, 'No related videos found' if page else 'Unable to load video information')
    utils.eod(cache=False)


@site.register()
def Playvid(url, name, download=None):
    page = _fetch(url)
    if not page:
        utils.notify(TITLE, 'Unable to load video page')
        return
    sources = _hosters(page, url)
    chosen = utils.selector('Select Hoster', sources) if sources else None
    if sources and not chosen:
        return
    vp = utils.VideoPlayer(name, download)
    vp.progress.update(35, '[CR]Loading selected hoster[CR]')
    if chosen:
        vp.play_from_link_to_resolve(chosen)
    else:
        vp.play_from_html(page, url)
