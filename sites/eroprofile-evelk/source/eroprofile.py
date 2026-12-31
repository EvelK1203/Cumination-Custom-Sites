'''CuMination custom-site provider for EroProfile.

Target: CuMination 1.1.200+ on Kodi 19+ / Python 3.
'''

import html
import re
import sys
import xbmc
import xbmcgui

from six.moves import urllib_parse

from resources.lib import utils
from resources.lib.customsite import CustomSite


AUTHOR = 'EvelK'
SITE_NAME = 'eroprofile_evelk'
BASE_URL = 'https://www.eroprofile.com/'
LATEST_URL = urllib_parse.urljoin(BASE_URL, 'm/videos/home')
POPULAR_URL = urllib_parse.urljoin(BASE_URL, 'm/videos/popular')
ALBUMS_URL = urllib_parse.urljoin(BASE_URL, 'm/videos/albums')
SEARCH_URL = urllib_parse.urljoin(BASE_URL, 'm/videos/search?text=')

site = CustomSite(AUTHOR, SITE_NAME)


def _absolute(value):
    return urllib_parse.urljoin(BASE_URL, html.unescape(value or '').strip())


def _clean(value):
    value = re.sub(r'<[^>]+>', ' ', value or '')
    return re.sub(r'\s+', ' ', html.unescape(value)).strip()


def _fetch(url, referer=BASE_URL):
    headers = {
        'User-Agent': utils.USER_AGENT,
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.9',
    }
    return utils.getHtml(url, referer, headers=headers)


def _page_url(url, page_number):
    parsed = urllib_parse.urlparse(url)
    query = urllib_parse.parse_qs(parsed.query, keep_blank_values=True)
    if int(page_number) > 1:
        query['pnum'] = [str(page_number)]
    else:
        query.pop('pnum', None)
    return urllib_parse.urlunparse((
        parsed.scheme,
        parsed.netloc,
        parsed.path,
        parsed.params,
        urllib_parse.urlencode(query, doseq=True),
        parsed.fragment,
    ))


def _extract_videos(page_html):
    videos = []
    seen = set()
    blocks = re.split(
        r'(?=<div\b[^>]+class=["\'][^"\']*grid-tile-video)',
        page_html or '',
        flags=re.IGNORECASE,
    )

    for block in blocks:
        link_match = re.search(
            r'<a\b[^>]+href=["\']([^"\']*/m/videos/view/[^"\']+)["\'][^>]*>'
            r'([\s\S]{0,1800}?)</a>',
            block,
            re.IGNORECASE,
        )
        if not link_match:
            continue

        video_url = _absolute(link_match.group(1))
        if not video_url or video_url in seen:
            continue

        anchor_body = link_match.group(2)
        image_tag_match = re.search(r'<img\b[^>]*>', anchor_body, re.IGNORECASE)
        image_tag = image_tag_match.group(0) if image_tag_match else ''

        # EroProfile lazy-loads the real image in data-src while src may be a
        # transparent placeholder. Check the lazy-load attributes first.
        image_match = None
        for image_attribute in ('data-src', 'data-original', 'src'):
            image_match = re.search(
                r'\b{}=["\']([^"\']+)["\']'.format(image_attribute),
                image_tag,
                re.IGNORECASE,
            )
            if image_match:
                break
        title_match = re.search(
            r'\b(?:alt|title)=["\']([^"\']+)["\']',
            image_tag,
            re.IGNORECASE,
        )
        if not title_match:
            title_match = re.search(
                r'<div\b[^>]*class=["\'][^"\']*(?:title|videoTtl)[^"\']*["\'][^>]*>'
                r'([\s\S]*?)</div>',
                block,
                re.IGNORECASE,
            )

        duration_match = re.search(
            r'<(?:div|span)\b[^>]*class=["\'][^"\']*(?:duration|videoDur)[^"\']*["\'][^>]*>'
            r'([\s\S]*?)</(?:div|span)>',
            block,
            re.IGNORECASE,
        )
        niche_match = re.search(
            r'<a\b[^>]+href=["\'][^"\']*/m/videos/search\?niche=\d+[^"\']*["\'][^>]*>'
            r'([\s\S]*?)</a>',
            block,
            re.IGNORECASE,
        )

        title = _clean(title_match.group(1) if title_match else '')
        duration = _clean(duration_match.group(1) if duration_match else '')
        niche = _clean(niche_match.group(1) if niche_match else '')
        if not title:
            continue

        label = title
        if niche:
            label += ' [COLOR white][{}][/COLOR]'.format(niche)

        image_url = _absolute(image_match.group(1)) if image_match else ''
        if image_url:
            thumbnail_headers = urllib_parse.urlencode({
                'User-Agent': utils.USER_AGENT,
                'Referer': BASE_URL,
            })
            image_url = '{}|{}'.format(image_url, thumbnail_headers)
        seen.add(video_url)
        videos.append((label, video_url, image_url, title, duration))

    return videos


def _next_page_exists(page_html, next_page):
    pattern = r'href=["\'][^"\']*(?:[?&]|&amp;)pnum={}(?:[&"\'])'.format(next_page)
    return bool(re.search(pattern, page_html or '', re.IGNORECASE))


@site.register(default_mode=True)
def Main():
    site.add_dir('[COLOR white]Albums[/COLOR]', ALBUMS_URL, 'Albums', site.img_cat, page=1)
    site.add_dir('[COLOR white]Search Albums[/COLOR]', ALBUMS_URL, 'AlbumSearch', site.img_search)
    site.add_dir('[COLOR white]Popular Videos[/COLOR]', POPULAR_URL, 'List', site.img_next, page=1)
    site.add_dir('[COLOR white]Categories / Niches[/COLOR]', LATEST_URL, 'Categories', site.img_cat)
    site.add_dir('[COLOR white]Search[/COLOR]', SEARCH_URL, 'Search', site.img_search)
    # Populate the home screen with the newest videos beneath the navigation.
    List(LATEST_URL, 1)


@site.register()
def List(url, page=1):
    page = int(page or 1)
    target_url = _page_url(url, page)
    page_html = _fetch(target_url)
    if not page_html:
        utils.eod()
        return

    if urllib_parse.urlparse(url).path == '/m/videos/popular':
        _filter_entry(url, page_html)

    for label, video_url, image_url, title, duration in _extract_videos(page_html):
        site.add_download_link(
            label,
            video_url,
            'Playvid',
            image_url,
            title,
            duration=duration,
            contextm=[('Lookup Info', _command('LookupInfo', video_url))],
        )

    next_page = page + 1
    if _next_page_exists(page_html, next_page):
        site.add_dir(
            '[COLOR white]Next Page...[/COLOR] ({})'.format(next_page),
            url,
            'List',
            site.img_next,
            page=next_page,
        )
    utils.eod()


@site.register()
def Categories(url):
    page_html = _fetch(url or LATEST_URL)
    categories = {}
    for match in re.finditer(
        r'<a\b[^>]*href=["\']([^"\']*/m/videos/search\?niche=\d+[^"\']*)["\'][^>]*>'
        r'([\s\S]*?)</a>',
        page_html or '',
        re.IGNORECASE,
    ):
        category_url = _absolute(match.group(1))
        category_name = _clean(match.group(2))
        if category_name and category_name.lower() not in ('all', 'all (non-extreme)'):
            categories[category_name] = category_url

    for category_name in sorted(categories, key=str.lower):
        site.add_dir(category_name, categories[category_name], 'List', site.img_cat, page=1)
    utils.eod()


@site.register()
def Search(url, keyword=None):
    if not keyword:
        site.search_dir(url, 'Search')
        return
    query_url = url + urllib_parse.quote_plus(keyword.strip())
    List(query_url, 1)



def _command(mode, url, update=False):
    target = sys.argv[0] + '?' + urllib_parse.urlencode({
        'mode': site.get_full_mode(mode), 'url': url})
    return '{}({})'.format('Container.Update' if update else 'RunPlugin', target)


def _query(url, **values):
    parts = urllib_parse.urlparse(url)
    query = dict(urllib_parse.parse_qsl(parts.query, keep_blank_values=True))
    query.pop('pnum', None)
    query.update(values)
    return urllib_parse.urlunparse(parts._replace(query=urllib_parse.urlencode(query)))


def _filter_entry(url, markup):
    niche = dict(urllib_parse.parse_qsl(urllib_parse.urlparse(url).query)).get('niche', 'Default')
    niche = next((name for name, value in _niches(markup) if value == niche), niche)
    site.add_dir('[COLOR white]Niche: {}[/COLOR]'.format(niche), url,
                 'Niches', site.img_cat)


def _links(markup):
    return [(_clean(label), _absolute(href)) for href, label in re.findall(
        r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>([\s\S]*?)</a>', markup or '', re.I)
        if _clean(label)]


def _niches(markup):
    # Use the sidebar only; individual cards and navigation contain niche links too.
    match = re.search(r'id=["\']divVideo(?:Albums|List)Niches["\'][^>]*>([\s\S]*?)</div>\s*</div>', markup or '', re.I)
    section = match.group(1) if match else ''
    return [(name, dict(urllib_parse.parse_qsl(urllib_parse.urlparse(url).query)).get('niche'))
            for name, url in _links(section) if 'niche=' in url]


@site.register()
def Niches(url):
    choices = _niches(_fetch(url))
    if not choices:
        xbmcgui.Dialog().ok('EroProfile', 'No niche filters were found on this page.')
        return
    selected = xbmcgui.Dialog().select('EroProfile - Niche', [x[0] for x in choices])
    if selected >= 0:
        target = _query(url, niche=choices[selected][1])
        mode = 'Albums' if '/m/videos/albums' in url else 'List'
        xbmc.executebuiltin(_command(mode, target, update=True))


def _extract_albums(markup):
    albums, seen = [], set()
    for block in re.split(r'(?=<div\b[^>]*class=["\']grid-tile-video-album["\'])', markup or '', flags=re.I)[1:]:
        link = re.search(r'<a\b[^>]*href=["\']([^"\']*/m/videos/album/[^"\']+)', block, re.I)
        title = re.search(r'<div\b[^>]*class=["\'][^"\']*\btitle\b[^"\']*["\'][^>]*>([\s\S]*?)</div>', block, re.I)
        if not link or not title:
            continue
        url = _absolute(link.group(1))
        if url in seen:
            continue
        seen.add(url)
        image = re.search(r'<img\b[^>]*>', block, re.I)
        image = image.group(0) if image else ''
        src = re.search(r'\bdata-src=["\']([^"\']+)', image, re.I) or re.search(r'\bsrc=["\']([^"\']+)', image, re.I)
        count = re.search(r'(\d+) video\(s\)', block, re.I)
        label = _clean(title.group(1))
        if count:
            label += ' ({} videos)'.format(count.group(1))
        thumb = _absolute(src.group(1)) if src else ''
        if thumb:
            thumb += '|' + urllib_parse.urlencode({'User-Agent': utils.USER_AGENT, 'Referer': BASE_URL})
        albums.append((label, url, thumb))
    return albums


def _private(markup):
    text = _clean(re.sub(r'<script\b[\s\S]*?</script>', '', markup or '', flags=re.I))
    return bool(re.search(r'(?:profile|user|member|albums?|videos?)\s+(?:is|are|has been)\s+(?:set to\s+)?private|private\s+(?:profile|account)|only\s+(?:visible|available)\s+to\s+friends|friends\s+only', text, re.I))


@site.register()
def Albums(url, page=1):
    page = int(page or 1)
    markup = _fetch(_page_url(url, page))
    if _private(markup):
        xbmcgui.Dialog().ok('EroProfile', 'This user is private. Their albums are not available.')
        utils.eod()
        return
    _filter_entry(url, markup)
    items = _extract_albums(markup)
    for label, target, thumb in items:
        site.add_dir(label, target, 'List', thumb, page=1)
    if not items:
        utils.notify('EroProfile', 'No public albums found.')
    if _next_page_exists(markup, page + 1):
        site.add_dir('Next Page... ({})'.format(page + 1), url, 'Albums', site.img_next, page=page + 1)
    utils.eod()


@site.register()
def AlbumSearch(url, keyword=None):
    if not keyword:
        site.search_dir(url or ALBUMS_URL, 'AlbumSearch')
        return
    Albums(_query(url or ALBUMS_URL, text=keyword.strip()), 1)


def _lookup_groups(markup):
    groups = []
    for heading in ('Uploaded By', 'Album', 'Niche'):
        row = re.search(r'<tr\b[^>]*>\s*<td\b[^>]*>\s*' + re.escape(heading) +
                        r'\s*</td>\s*<td\b[^>]*>([\s\S]*?)</td>', markup or '', re.I)
        links = _links(row.group(1)) if row else []
        if heading == 'Uploaded By':
            links = [(label, _absolute('m/videos/albums/' + urllib_parse.quote(
                urllib_parse.unquote(urllib_parse.urlparse(url).path.strip('/')), safe='')))
                for label, url in links]
        groups.append((heading, links))
    return groups


@site.register()
def LookupInfo(url):
    labels, destinations = [], []
    for heading, links in _lookup_groups(_fetch(url)):
        labels.append('[B]{}[/B]'.format(heading))
        destinations.append(None)
        for label, target in links or [('None listed', None)]:
            labels.append('    ' + label)
            destinations.append(target)
    while True:
        choice = xbmcgui.Dialog().select('EroProfile - Lookup Info', labels)
        if choice < 0:
            return
        target = destinations[choice]
        if target:
            mode = 'Albums' if '/m/videos/albums/' in target else 'List'
            xbmc.executebuiltin(_command(mode, target, update=True))
            return


def _extract_sources(page_html):
    sources = {}
    for source_tag in re.findall(r'<source\b[^>]*>', page_html or '', re.IGNORECASE):
        source_match = re.search(r'\bsrc=["\']([^"\']+)["\']', source_tag, re.IGNORECASE)
        if not source_match:
            continue

        source_url = _absolute(source_match.group(1).replace('\\/', '/'))
        if not re.search(r'\.(?:mp4|m4v)(?:\?|$)', source_url, re.IGNORECASE):
            continue

        quality_match = re.search(
            r'\b(?:label|res|quality)=["\']([^"\']+)["\']',
            source_tag,
            re.IGNORECASE,
        )
        quality = _clean(quality_match.group(1)) if quality_match else '0p'
        sources[quality or '0p'] = source_url

    if not sources:
        fallback = re.search(
            r'(?:video_url|video_alt_url\d*)\s*[:=]\s*["\']([^"\']+\.(?:mp4|m4v)(?:\?[^"\']*)?)["\']',
            page_html or '',
            re.IGNORECASE,
        )
        if fallback:
            sources['0p'] = _absolute(fallback.group(1).replace('\\/', '/'))
    return sources


def _quality_number(label):
    match = re.search(r'\d+', label or '')
    return int(match.group(0)) if match else 0


@site.register()
def Playvid(url, name, download=None):
    player = utils.VideoPlayer(name, download)
    player.progress.update(25, '[CR]Loading video page[CR]')
    page_html = _fetch(url, BASE_URL)
    sources = _extract_sources(page_html)
    if not sources:
        utils.notify('Oh oh', 'No video stream found')
        player.progress.close()
        return

    if len(sources) == 1:
        stream_url = list(sources.values())[0]
    else:
        stream_url = utils.prefquality(sources, sort_by=_quality_number, reverse=True)
    if not stream_url:
        player.progress.close()
        return

    play_headers = urllib_parse.urlencode({
        'User-Agent': utils.USER_AGENT,
        'Referer': url,
        'Origin': BASE_URL.rstrip('/'),
    })
    player.progress.update(90, '[CR]Playing video[CR]')
    player.play_from_direct_link('{}|{}'.format(stream_url, play_headers))
