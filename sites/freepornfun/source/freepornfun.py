"""Free PornFun custom site for Cumination. Author: EvelK."""

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import cached_property
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
from operator import attrgetter
from string import ascii_uppercase
from typing import Optional, Sequence
from unicodedata import normalize
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit

from kodi_six import xbmc
from resources.lib import utils
from resources.lib.customsite import CustomSite


SITE_NAME = 'Free PornFun'
ROOT = 'https://freepornfun.com'
POSTS = ROOT + '/posts'
HOSTS = ('freepornfun.com', 'www.freepornfun.com')
site = CustomSite('EvelK', 'freepornfun')

DIRECTORIES = {
    '/actors': 'Actors',
    '/producers': 'Studios',
    '/categories': 'Categories',
}
DIRECTORY_NAMES = {
    '/actors': 'actor',
    '/producers': 'producer',
    '/categories': 'category',
}
DIRECTORY_PAGE_SIZE = 30
VIDEO_FILTERS = {
    'sort': ('Sort', 'sort', {
        'Recent': ('', 'Sort by Most Recent'),
        'Rated': ('rating', 'Sort by Most Rated'),
        'Viewed': ('views', 'Sort by Most Viewed'),
    }),
    'time': ('Time', 'date', {
        'All': ('', 'Filter by All Time'),
        '1d': ('today', 'Filter by Today'),
        '7d': ('week', 'Filter by Last 7 days'),
        '30d': ('month', 'Filter by Last 30 days'),
        '1y': ('year', 'Filter by Last Year'),
    }),
    'duration': ('Duration', 'duration', {
        'All': ('', 'Filter by All Durations'),
        '<5m': ('under_5m', 'Filter by Under 5 mins'),
        '5-20m': ('5_20m', 'Filter by 5 - 20 mins'),
        '20-45m': ('20_45m', 'Filter by 20 - 45 mins'),
        '>45m': ('over_45m', 'Filter by Over 45 mins'),
    }),
}
DIRECTORY_SORTS = {
    'count': 'Video Count',
    'views': 'Most Viewed',
    'likes': 'Most Liked',
    'name': 'Name (A–Z)',
    'name-desc': 'Name (Z–A)',
}
METADATA_GROUPS = {
    '/producers': 'Studio',
    '/actors': 'Actor',
    '/categories': 'Categories',
}

VOID = frozenset('area base br col embed hr img input link meta param source track wbr'.split())
FLIGHT_PUSH = 'self.__next_f.push([1,'
STREAM_COMPLETION = re.compile(r'\$RC\(\s*"(B:[\da-f]+)"\s*,\s*"(S:[\da-f]+)"\s*\)', re.I)
STREAM_DIVS = re.compile(
    r'<!--.*?-->|<(?P<raw>script|style)\b[^>]*>.*?</(?P=raw)\s*>'
    r'|(?P<div><(?P<closing>/)?div(?=[\s/>])[^>]*>)',
    re.I | re.S,
)
FLIGHT_ITEM_LIST = re.compile(
    r'(?:^|\n)[\da-f]+:T[\da-f]+,(\{)(?=[^\n]{0,160}"@type"\s*:\s*"ItemList")'
)
FLIGHT_DIRECTORY_ITEMS = re.compile(r'"items"\s*:\s*(?=\[)')
DURATION_TEXT = re.compile(r'(?:\d+:)?\d{1,2}:\d{2}\Z')
ISO_DURATION = re.compile(r'PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?\Z', re.I)
COUNT_TEXT = re.compile(r'([\d.,]+)\s*([KMB]?)\s*(videos|views|likes)\b', re.I)
SOURCE_KEYS = re.compile(
    r'"(?:embed_?url|iframe_?(?:url|src)|content_?url|stream_?url|video_?url)"'
    r'\s*:\s*("(?:[^"\\]|\\.)*")',
    re.I,
)
MEDIA_ENDINGS = ('.mp4', '.m3u8', '.webm', '.mpd')


def white(text):
    return '[COLOR white]{}[/COLOR]'.format(text)


def _compact(text):
    return ' '.join(text.split())


def _json(value):
    try:
        return json.loads(value)
    except (ValueError, TypeError):
        return None


def _decode_flight(markup):
    decoder = json.JSONDecoder()
    chunks = []
    start = 0
    while (offset := markup.find(FLIGHT_PUSH, start)) >= 0:
        start = offset + len(FLIGHT_PUSH)
        if not markup.startswith('"', start):
            continue
        try:
            chunk, end = decoder.raw_decode(markup, start)
        except ValueError:
            continue
        if markup.startswith('])', end):
            chunks.append(chunk)
            start = end + 2
    return ''.join(chunks)


def _http_url(value, base=ROOT):
    if not isinstance(value, str) or not value.strip():
        return ''
    try:
        url = urljoin(base, unescape(value.strip()))
        parts = urlsplit(url)
        if parts.scheme in ('http', 'https') and parts.hostname and not parts.username:
            return url
    except ValueError:
        pass
    return ''


def _site_url(value, base=ROOT):
    url = _http_url(value, base)
    if url and urlsplit(url).hostname in HOSTS:
        parts = urlsplit(url)
        return urlunsplit(('https', 'freepornfun.com', parts.path or '/', parts.query, ''))
    return ''


def _query(url, **updates):
    parts = urlsplit(url)
    values = dict(parse_qsl(parts.query))
    for key, value in updates.items():
        if value:
            values[key] = value
        else:
            values.pop(key, None)
    return urlunsplit(parts._replace(query=urlencode(values)))


def _post_url(value, base):
    url = _site_url(value, base)
    parts = urlsplit(url)
    segments = parts.path.strip('/').split('/')
    if len(segments) >= 2 and segments[0] == 'post' and re.fullmatch(r'[\w-]+', segments[1]):
        return urlunsplit(parts._replace(query=''))
    return ''


def _post_id(url):
    return urlsplit(url).path.split('/')[2]


def _entity_url(value, base, kind):
    url = _site_url(value, base)
    parts = urlsplit(url)
    path = parts.path.rstrip('/')
    if path.startswith(kind + '/') and path.count('/') == 2:
        return urlunsplit(parts._replace(path=path, query=''))
    return ''


def _image_url(value, base):
    url = _http_url(value, base)
    parts = urlsplit(url)
    if parts.hostname in HOSTS and parts.path == '/api/images':
        # The original image is usable by Kodi without browser image negotiation.
        return _http_url(dict(parse_qsl(parts.query)).get('src'), base)
    return url


def _number(value, suffix=''):
    if not suffix and type(value) in (int, float):
        return value
    scale = {'': 1, 'K': 1000, 'M': 1000000, 'B': 1000000000}
    try:
        return float(str(value).replace(',', '')) * scale[suffix.upper()]
    except (ValueError, KeyError):
        return 0


def _seconds(value):
    if not isinstance(value, str):
        return None
    match = ISO_DURATION.fullmatch(value)
    if match:
        hours, minutes, seconds = (int(group or '0') for group in match.groups())
        return hours * 3600 + minutes * 60 + seconds
    if DURATION_TEXT.fullmatch(value):
        return sum(int(part) * 60 ** index for index, part in enumerate(reversed(value.split(':'))))
    return None


def _timestamp(value):
    try:
        date = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return date if date.tzinfo else date.replace(tzinfo=timezone.utc)
    except (AttributeError, ValueError):
        return None


class _Node:
    def __init__(self, tag='', attrs=(), parent=None):
        self.tag = tag
        self.attrs = dict(attrs)
        self.parent = parent
        self.children = []

    def nodes(self, tag=None):
        for child in self.children:
            if isinstance(child, _Node):
                if tag is None or child.tag == tag:
                    yield child
                yield from child.nodes(tag)

    def first(self, tag=None, test=None):
        return next((node for node in self.nodes(tag) if test is None or test(node)), None)

    def text(self):
        return _compact(' '.join(
            child.text() if isinstance(child, _Node) else child for child in self.children
            if not isinstance(child, _Node) or child.tag not in ('script', 'style')
        ))


class _Page(HTMLParser):
    def __init__(self, markup, url):
        super().__init__(convert_charrefs=True)
        self.url = url
        self.root = _Node()
        self._stack = [self.root]
        self.feed(markup)
        self.close()
        completed = STREAM_COMPLETION.findall(markup)
        if completed:
            self._attach_streamed_sections(completed)
        self.main = self.root.first('main') or self.root

    def _attach_streamed_sections(self, completed):
        # React sends these completed sections after their placeholders in the initial HTML.
        identifiers = {identifier for pair in completed for identifier in pair}
        nodes = {node.attrs['id']: node for node in self.root.nodes() if node.attrs.get('id') in identifiers}
        for boundary_id, section_id in completed:
            marker, section = nodes.get(boundary_id), nodes.get(section_id)
            if marker is None or marker.tag != 'template' or marker.parent is None:
                continue
            if section is None or 'hidden' not in section.attrs or section.parent is None:
                continue
            parent = marker.parent
            ancestor = parent
            while ancestor is not None and ancestor is not section:
                ancestor = ancestor.parent
            if ancestor is section:
                continue

            section.parent.children.remove(section)
            index = parent.children.index(marker)
            parent.children[index:index + 1] = section.children
            for child in section.children:
                if isinstance(child, _Node):
                    child.parent = parent
            section.children = []
            section.parent = marker.parent = None

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, attrs, self._stack[-1])
        self._stack[-1].children.append(node)
        if tag not in VOID:
            self._stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self._stack.pop()

    def handle_endtag(self, tag):
        for index in range(len(self._stack) - 1, 0, -1):
            if self._stack[index].tag == tag:
                del self._stack[index:]
                break

    def handle_data(self, data):
        if self._stack[-1].tag != 'style' and data.strip():
            self._stack[-1].children.append(data)

    @cached_property
    def scripts(self):
        return [
            (node.attrs.get('type', ''), ''.join(child for child in node.children if isinstance(child, str)))
            for node in self.root.nodes('script') if node.children
        ]

    @cached_property
    def schema(self):
        objects = []
        for script_type, script in self.scripts:
            if script_type == 'application/ld+json':
                data = _json(script)
                items = data if isinstance(data, list) else [data]
                for item in items:
                    if isinstance(item, dict):
                        objects.append(item)
                        objects.extend(node for node in (item.get('@graph') or []) if isinstance(node, dict))
        return objects

    @cached_property
    def flight(self):
        return ''.join(
            _decode_flight(script) for _, script in self.scripts if FLIGHT_PUSH in script
        )

    @cached_property
    def video_lists(self):
        lists = [item for item in self.schema if item.get('@type') == 'ItemList']
        if lists or urlsplit(self.url).path != '/posts':
            return lists
        # A streamed Next.js page can send the video list before adding the grid to the DOM.
        flight = self.flight
        decoder = json.JSONDecoder()
        record = 0
        while record >= 0:
            match = FLIGHT_ITEM_LIST.match(flight, record)
            record = flight.find('\n', record + 1)
            if match is None:
                continue
            try:
                item, _ = decoder.raw_decode(flight, match.start(1))
            except ValueError:
                continue
            lists.append(item)
        return lists


@dataclass
class _Video:
    url: str
    title: str
    image: str = ''
    seconds: Optional[int] = None
    uploaded: Optional[datetime] = None
    views: float = 0
    rating: float = 0
    description: str = ''


def _video_schema(row, page):
    if not isinstance(row, dict):
        return None
    row = row.get('item', row)
    if not isinstance(row, dict):
        return None
    url = _post_url(row.get('url') or row.get('@id'), page.url)
    title = row.get('name')
    if not url or not isinstance(title, str) or not title.strip():
        return None
    images = row.get('thumbnailUrl') or []
    if isinstance(images, str):
        images = [images]
    image = next((candidate for value in images if (candidate := _image_url(value, page.url))), '')
    stats = row.get('interactionStatistic') or []
    if isinstance(stats, dict):
        stats = [stats]
    counters = {}
    for stat in stats:
        if isinstance(stat, dict):
            action = stat.get('interactionType', '')
            if isinstance(action, dict):
                action = action.get('@type', '')
            counters[str(action).rsplit('/', 1)[-1]] = _number(stat.get('userInteractionCount'))
    aggregate = row.get('aggregateRating')
    rating = _number(aggregate.get('ratingValue')) if isinstance(aggregate, dict) else 0
    return _Video(
        url, _compact(title), image, _seconds(row.get('duration')),
        _timestamp(row.get('uploadDate')), counters.get('WatchAction', 0),
        rating or counters.get('LikeAction', 0),
        row.get('description') or '',
    )


def _node_image(node, base):
    attributes = node.attrs
    for key in ('src', 'data-src', 'data-original'):
        value = attributes.get(key)
        if value and (value.startswith(('https://', 'http://', '//', '/'))):
            return _image_url(value, base)
    return ''


def _card_video(card, page):
    url = _post_url(card.attrs.get('data-href'), page.url)
    title = card.attrs.get('data-title') or ''
    if not url or not title:
        return None
    images = _json(card.attrs.get('data-images')) or []
    image = next((candidate for value in images if (candidate := _image_url(value, page.url))), '')
    if not image:
        picture = card.first('img')
        image = _node_image(picture, page.url) if picture else ''
    duration = next((seconds for span in card.nodes('span') if (seconds := _seconds(span.text())) is not None), None)
    date = card.first('time')
    counts = {}
    for node in card.nodes():
        label = node.attrs.get('aria-label') or node.attrs.get('title') or ''
        match = re.fullmatch(r'(Rating|Views):\s*([\d.,]+)([KMB]?)', label, re.I)
        if match:
            counts[match[1].lower()] = _number(match[2], match[3])
    return _Video(
        url, _compact(title), image, duration,
        _timestamp(date.attrs.get('datetime')) if date else None,
        counts.get('views', 0), counts.get('rating', 0),
    )


def _anchor_video(anchor, page):
    url = _post_url(anchor.attrs.get('href'), page.url)
    if not url:
        return None
    heading = anchor.first('h2') or anchor.first('h3')
    image = anchor.first('img')
    if heading is None and image is None:
        return None
    title = (heading.text() if heading else '') or anchor.attrs.get('aria-label') or (
        image.attrs.get('alt', '') if image else ''
    )
    if not title:
        return None
    duration = next((seconds for span in anchor.nodes('span') if (seconds := _seconds(span.text())) is not None), None)
    thumb = _node_image(image, page.url) if image else ''
    return _Video(url, title, thumb, duration)


def _videos(page, scope=None, *, read_ratings=False):
    rows = {}
    if scope is None:
        for listing in page.video_lists:
            for item in listing.get('itemListElement') or []:
                video = _video_schema(item, page)
                if video:
                    rows.setdefault(_post_id(video.url), video)
    scope = scope or page.main
    cards = {}
    for card in scope.nodes():
        if 'data-href' in card.attrs:
            video = _card_video(card, page)
            if video:
                cards.setdefault(_post_id(video.url), video)
    if cards:
        for key, video in cards.items():
            other = rows.get(key)
            if other:
                video.image = video.image or other.image
                video.seconds = video.seconds if video.seconds is not None else other.seconds
                video.uploaded = video.uploaded or other.uploaded
                video.views = video.views or other.views
                video.rating = video.rating or other.rating
                video.description = other.description
            rows[key] = video
    if read_ratings and rows and not cards and urlsplit(page.url).path == '/posts':
        # Ratings are also present in the streamed card props when the grid is still loading.
        fragments = re.split(r'"data-href"\s*:\s*"([^"]+)"', page.flight)
        for path, card in zip(fragments[1::2], fragments[2::2]):
            url = _post_url(path, page.url)
            rating = re.search(r'"aria-label"\s*:\s*"Rating:\s*([\d.]+)"', card)
            if url and rating and _post_id(url) in rows:
                rows[_post_id(url)].rating = _number(rating[1])
    if not rows:
        for anchor in scope.nodes('a'):
            video = _anchor_video(anchor, page)
            if video:
                rows.setdefault(_post_id(video.url), video)
    return list(rows.values())


@dataclass
class _Entity:
    url: str
    title: str
    images: Sequence[str] = ()
    videos: float = 0
    views: float = 0
    likes: float = 0


def _entity_counts(card):
    labelled = COUNT_TEXT.findall(card.text())
    if labelled:
        return {metric.lower(): _number(count, suffix) for count, suffix, metric in labelled}
    # Studio cards can render just the three counts alongside their icons.
    for group in card.nodes('div'):
        cells = [node.text() for node in group.children if isinstance(node, _Node) and node.tag == 'div']
        values = [re.fullmatch(r'([\d.,]+)([KMB]?)', cell, re.I) for cell in cells]
        if len(values) == 3 and all(values):
            return dict(zip(('videos', 'views', 'likes'), (_number(value[1], value[2]) for value in values)))
    return {}


def _entities(page, kind):
    rows = {}
    for anchor in page.main.nodes('a'):
        if 'data-item-circle-link' in anchor.attrs:
            continue
        url = _entity_url(anchor.attrs.get('href'), page.url, kind)
        if not url:
            continue
        label = anchor.first('h2') or anchor.first('h3')
        picture = anchor.first('img')
        if label is None and picture is None:
            continue
        if url not in rows:
            title = label.text() if label else (picture.attrs.get('alt') or '').strip()
            if not title:
                continue
            rows[url] = _Entity(url, title)
        row = rows[url]
        if label:
            row.title = label.text() or row.title
        if picture and not row.images:
            image = _node_image(picture, page.url)
            if image:
                row.images = (image,)
        for metric, count in _entity_counts(anchor.parent).items():
            setattr(row, metric, count)
    return list(rows.values())


def _catalog_rows(flight, kind):
    # The site sends the directory to its browser component before it renders the first 30 cards.
    decoder = json.JSONDecoder()
    name_field = DIRECTORY_NAMES[kind]
    for match in FLIGHT_DIRECTORY_ITEMS.finditer(flight):
        try:
            items, _ = decoder.raw_decode(flight, match.end())
        except ValueError:
            continue
        rows = []
        for item in items:
            if not isinstance(item, dict) or 'count' not in item:
                continue
            slug = item.get('slug')
            name = item.get(name_field)
            if not isinstance(name, str) or not name.strip() or not isinstance(slug, str) or not slug.strip():
                continue
            rows.append(item)
        if rows:
            return rows
    return []


def _catalog_entity(item, kind):
    url = ROOT + kind + '/' + quote(item['slug'].strip(), safe='')
    pictures = item.get('thumbs_urls') or ()
    if isinstance(pictures, str):
        pictures = (pictures,)
    return _Entity(
        url, _compact(item[DIRECTORY_NAMES[kind]]), pictures, _number(item.get('count')),
        _number(item.get('views')), _number(item.get('likes')),
    )


def _fold(value):
    folded = value.casefold()
    if folded.isascii():
        return folded
    return ''.join(char for char in normalize('NFKD', folded) if not '\u0300' <= char <= '\u036f')


def _video_filter_state(url):
    settings = dict(parse_qsl(urlsplit(url).query))
    state = {}
    for key, (_, parameter, choices) in VIDEO_FILTERS.items():
        choice = settings.get(key)
        if choice not in choices:
            value = settings.get(parameter, '')
            choice = next((label for label, (wire, _) in choices.items() if wire == value), next(iter(choices)))
        state[key] = choice
    return state


def _applied_video_filters(page, state):
    selected_buttons = {
        node.attrs.get('aria-label') for node in page.main.nodes('button')
        if node.attrs.get('aria-pressed') == 'true'
    }
    return {
        key for key, choice in state.items()
        if VIDEO_FILTERS[key][2][choice][1] in selected_buttons
    }


def _filter_videos(rows, state, now=None, *, applied=()):
    if state['time'] != 'All' and 'time' not in applied:
        days = 365 if state['time'] == '1y' else int(state['time'][:-1])
        threshold = (now or datetime.now(timezone.utc)) - timedelta(days=days)
        rows = [row for row in rows if row.uploaded and row.uploaded >= threshold]
    lower, upper = {'<5m': (0, 299), '5-20m': (300, 1199),
                    '20-45m': (1200, 2700), '>45m': (2701, float('inf'))}.get(
        state['duration'], (None, None)
    )
    if lower is not None and 'duration' not in applied:
        rows = [row for row in rows if row.seconds is not None and lower <= row.seconds <= upper]
    metric = {'Rated': 'rating', 'Viewed': 'views'}.get(state['sort'])
    if metric and 'sort' not in applied:
        rows = sorted(rows, key=lambda row: getattr(row, metric), reverse=True)
    return rows


def _filter_entities(rows, url, *, title_of=attrgetter('title'), metric_of=getattr):
    params = dict(parse_qsl(urlsplit(url).query))
    words = _fold(params.get('search', '')).split()
    letter = _fold(params.get('letter', ''))
    sort = params.get('sort', 'count')
    if letter or words:
        rows = [row for row in rows if (name := _fold(title_of(row))).startswith(letter)
                and all(word in name for word in words)]
    if sort in ('name', 'name-desc'):
        return sorted(rows, key=lambda row: _fold(title_of(row)), reverse=sort == 'name-desc')
    metric = {'count': 'videos', 'views': 'views', 'likes': 'likes'}.get(sort, 'videos')
    return sorted(rows, key=lambda row: metric_of(row, metric), reverse=True)


def _related_videos(page):
    section = page.main.first(test=lambda node: node.attrs.get('id') in ('related-videos', 'related-posts'))
    if section:
        return _videos(page, section)
    heading = page.main.first(test=lambda node: (
        node.tag in ('h2', 'h3') and node.text().casefold() in ('related videos', 'related porn videos')
    ))
    while heading and heading not in (page.main, page.root):
        siblings = heading.parent.children
        for sibling in siblings[siblings.index(heading) + 1:]:
            if isinstance(sibling, _Node):
                rows = _videos(page, sibling)
                if rows:
                    return rows
        heading = heading.parent
    return []


def _lookup_page(markup, url):
    # A completed video grid can be omitted when its placeholder is outside the credits.
    for completion in reversed(list(STREAM_COMPLETION.finditer(markup))):
        boundary_id, section_id = completion.groups()
        end = completion.start() - len('<script>')
        if not (markup.startswith('</div><script>', end - len('</div>'))
                and markup.startswith('</script>', completion.end())):
            continue
        opening = '<div hidden id="{}">'.format(section_id)
        start = markup.rfind(opening, 0, end)
        if start < 0 or markup.find('data-href=', start, end) < 0:
            continue
        if (markup.find('<div hidden id="S:', start + len(opening), end) >= 0
                or STREAM_COMPLETION.search(markup, start, end)):
            continue
        if not _is_complete_stream_div(markup, start, end):
            continue

        page = _Page(markup[:start] + markup[end:], url)
        primary = page.main.first(test=lambda node: node.attrs.get('id') == 'primary')
        boundary = page.main.first('template', lambda node: node.attrs.get('id') == boundary_id)
        if primary and boundary and not boundary.children:
            if primary.first('template', lambda node: node is boundary) is None:
                return page
        break
    return _Page(markup, url)


def _is_complete_stream_div(markup, start, end):
    depth = 0
    for tag in STREAM_DIVS.finditer(markup, start, end):
        if tag['div'] and not tag[0].endswith('/>'):
            depth += -1 if tag['closing'] else 1
            if depth == 0:
                return tag.end() == end
    return False


def _metadata(page):
    primary = page.main.first(test=lambda node: node.attrs.get('id') == 'primary') or page.main
    groups = {kind: {} for kind in METADATA_GROUPS}
    for anchor in primary.nodes('a'):
        if 'data-item-circle-link' in anchor.attrs:
            continue
        for kind, entries in groups.items():
            url = _entity_url(anchor.attrs.get('href'), page.url, kind)
            if not url:
                continue
            spans = [span.text() for span in anchor.nodes('span') if span.text()]
            picture = anchor.first('img')
            image_alt = picture.attrs.get('alt') if picture else ''
            name = image_alt or (spans[0] if spans else anchor.text())
            if name:
                entries.setdefault(url, name)
    return [
        (label, [(name, url) for url, name in groups[kind].items()])
        for kind, label in METADATA_GROUPS.items()
    ]


def _is_direct(url):
    return urlsplit(url).path.lower().endswith(MEDIA_ENDINGS)


def _sources(page):
    links = {}
    post_url = _post_url(page.url, ROOT)

    def add(value, direct_only=False):
        url = _http_url(value, page.url)
        if url and not urlsplit(url).path.lower().endswith(('.js', '.css', '.png', '.jpg', '.webp')):
            if not direct_only or _is_direct(url):
                links[url] = None

    for obj in page.schema:
        if obj.get('@type') == 'VideoObject':
            schema_url = _post_url(obj.get('url') or obj.get('@id'), page.url)
            if post_url and schema_url and _post_id(post_url) != _post_id(schema_url):
                continue
            add(obj.get('embedUrl'))
            add(obj.get('contentUrl'), direct_only=True)

    # Resolve only embed URLs the site publishes in its player markup or player data.
    primary = page.main.first(test=lambda node: node.attrs.get('id') == 'primary') or page.main
    for node in primary.nodes():
        if node.tag == 'iframe':
            add(node.attrs.get('src') or node.attrs.get('data-src'))
        elif node.tag in ('video', 'source'):
            if node.tag == 'video' or node.parent.tag == 'video':
                if 'controls' in node.attrs or 'controls' in node.parent.attrs:
                    add(node.attrs.get('src'), direct_only=True)
        elif node.tag in ('button', 'a'):
            add(node.attrs.get('data-embed-url') or node.attrs.get('data-iframe-url'))
            label = (node.attrs.get('title') or node.text()).strip().lower()
            if node.tag == 'a' and label in ('doodstream', 'mixdrop', 'streamtape'):
                add(node.attrs.get('href'))

    for markup in [page.flight] + [
        script for script_type, script in page.scripts
        if script_type != 'application/ld+json' and '__next_f' not in script
    ]:
        for value in SOURCE_KEYS.findall(markup):
            add(_json(value))
    return list(links)


def _request_url(url):
    if urlsplit(url).path.rstrip('/') != '/posts':
        return _query(url, _rsc=None)
    state = _video_filter_state(url)
    # Kodi requests the HTML document. The browser's RSC cache key is for its router.
    base = _query(url, _rsc=None, sort=None, time=None, date=None, duration=None)
    return _query(base, **{
        parameter: choices[state[key]][0]
        for key, (_, parameter, choices) in VIDEO_FILTERS.items()
    })


def _fetch_markup(url):
    try:
        body = utils.getHtml(_request_url(url), ROOT)
        if isinstance(body, bytes):
            body = body.decode('utf-8', 'replace')
    except (OSError, ValueError) as error:
        utils.kodilog('{} request failed ({})'.format(SITE_NAME, type(error).__name__))
        body = None
    if not body or not isinstance(body, str) or 'Site Unavailable</title>' in body[:1500]:
        utils.notify(SITE_NAME, 'The site could not be reached.')
        return None
    return body


def _get_page(url, parse=_Page):
    url = _site_url(url)
    if not url:
        return None
    markup = _fetch_markup(url)
    return parse(markup, url) if markup else None


def _page_number(url):
    try:
        return max(1, int(dict(parse_qsl(urlsplit(url).query)).get('page', 1)))
    except ValueError:
        return 1


def _next_url(page, row_count):
    settings = dict(parse_qsl(urlsplit(page.url).query))
    for node in page.root.nodes():
        if node.tag in ('a', 'link') and 'next' in (node.attrs.get('rel') or '').split():
            url = _site_url(node.attrs.get('href'), page.url)
            if url and url != page.url and urlsplit(url).path == urlsplit(page.url).path:
                return _query(url, **{key: value for key, value in settings.items() if key != 'page'})

    button = page.main.first('button', lambda item: (
        (item.attrs.get('aria-label') or '').lower() == 'next page'
        or item.text().casefold() in ('load more', 'load more videos')
    ))
    count = max((_number(item.get('numberOfItems')) for item in page.video_lists), default=0)
    current = _page_number(page.url)
    if button:
        if 'disabled' in button.attrs or (button.attrs.get('aria-disabled') or '').lower() == 'true':
            return ''
    elif count <= current * row_count:
        return ''
    return _query(page.url, page=current + 1)


def _signature(urls):
    return sha256('\n'.join(sorted(urls)).encode('utf-8')).hexdigest()[:20]


def _add_next(page, urls, signature, mode):
    next_url = _next_url(page, len(urls))
    if next_url:
        label = 'Next Page ({})'.format(_page_number(page.url) + 1)
        site.add_dir(white(label), next_url, mode, site.img_next, channel=signature)


def _plugin_url(mode, url):
    return utils.addon_sys + '?' + urlencode({'mode': site.get_full_mode(mode), 'url': url})


def _open(mode, url):
    xbmc.executebuiltin('Container.Update({})'.format(_plugin_url(mode, url)))


def _select(title, labels, selected=None):
    options = [white(label) for label in labels]
    preselect = labels.index(selected) if selected in labels else -1
    chosen = utils.dialog.select(title, options, preselect=preselect)
    return labels[chosen] if 0 <= chosen < len(labels) else None


def _duration_label(seconds):
    if seconds is None:
        return ''
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return '{}:{:02d}:{:02d}'.format(hours, minutes, seconds)
    return '{}:{:02d}'.format(minutes, seconds)


def _add_videos(rows):
    for row in rows:
        context = [
            (white('Lookup Info'), 'RunPlugin({})'.format(_plugin_url('LookupInfo', row.url))),
            (white('Related Porn Videos'), 'Container.Update({})'.format(_plugin_url('Related', row.url))),
        ]
        site.add_download_link(
            white(row.title), row.url, 'Playvid', row.image or site.image or '',
            desc=row.description or row.title, duration=_duration_label(row.seconds), contextm=context,
        )


def _show_videos(url, mode, previous):
    page = _get_page(url)
    if not page:
        return
    state = _video_filter_state(page.url)
    applied = _applied_video_filters(page, state)
    rows = _videos(page, read_ratings=state['sort'] == 'Rated' and 'sort' not in applied)
    ids = [_post_id(row.url) for row in rows]
    signature = _signature(ids)
    if previous and signature == previous:
        utils.notify(SITE_NAME, 'The site returned the previous page again.')
        return
    visible = _filter_videos(rows, state, applied=applied)
    _add_videos(visible)
    if rows:
        _add_next(page, ids, signature, mode)
    if not visible:
        utils.notify(SITE_NAME, 'No videos match on this page.')


@site.register(default_mode=True)
def Main(url=POSTS, channel=None):
    url = _site_url(url) or POSTS
    for path, label in DIRECTORIES.items():
        icon = {'/actors': site.img_models, '/producers': site.img_channels}.get(path, site.img_cat)
        site.add_dir(white(label), ROOT + path, 'Directory', icon)
    site.add_dir(white('Search'), POSTS, 'Search', site.img_search)
    state = _video_filter_state(url)
    site.add_dir(
        white('Front Page Filter · {}'.format(' / '.join(state.values()))),
        url, 'FrontFilters', site.img_filters, Folder=False,
    )
    _show_videos(url, 'Main', channel)
    utils.eod(cache=False)


@site.register()
def FrontFilters(url):
    state = _video_filter_state(url)
    labels = [
        '{} · {}'.format(title, state[key])
        for key, (title, _, _) in VIDEO_FILTERS.items()
    ]
    selected = _select('Front Page Filter', labels)
    if selected is None:
        return
    key = list(VIDEO_FILTERS)[labels.index(selected)]
    title, _, options = VIDEO_FILTERS[key]
    value = _select(title, list(options), state[key])
    if value is not None:
        _open('Main', _query(url, page=None, **{key: value}))


@site.register()
def Search(url, keyword=None):
    term = '' if keyword is None else str(keyword).strip()
    if term:
        Videos(_query(POSTS, search=term))
    else:
        site.search_dir(POSTS, 'Search')


@site.register()
def Videos(url, channel=None):
    _show_videos(url, 'Videos', channel)
    utils.eod(cache=False)


def _add_entities(rows):
    for row in rows:
        image = next((candidate for value in row.images if (candidate := _image_url(value, ROOT))), '')
        site.add_dir(white(row.title), row.url, 'Videos', image or site.image)


def _show_directory(url, kind, previous):
    base_url = ROOT + kind
    markup = _fetch_markup(base_url)
    if not markup:
        return
    catalog = _catalog_rows(_decode_flight(markup), kind)
    if catalog:
        name_field = DIRECTORY_NAMES[kind]
        matches = _filter_entities(
            catalog, url, title_of=lambda item: _compact(item[name_field]),
            metric_of=lambda item, field: _number(item.get('count' if field == 'videos' else field)),
        )
        current = _page_number(url)
        stop = current * DIRECTORY_PAGE_SIZE
        visible = matches[stop - DIRECTORY_PAGE_SIZE:stop]
        _add_entities(_catalog_entity(item, kind) for item in visible)
        if stop < len(matches):
            site.add_dir(white('Next Page ({})'.format(current + 1)),
                         _query(url, page=current + 1), 'Directory', site.img_next)
        if not visible:
            utils.notify(SITE_NAME, 'No matching {}.'.format(DIRECTORIES[kind].lower()))
        return

    # Keep the HTML pagination path for directory responses without a serialized catalog.
    page = _get_page(url) if urlsplit(url).query else _Page(markup, base_url)
    if not page:
        return
    rows = _entities(page, kind)
    urls = [row.url for row in rows]
    signature = _signature(urls)
    if previous and signature == previous:
        utils.notify(SITE_NAME, 'The site returned the previous page again.')
        return
    visible = _filter_entities(rows, url)
    _add_entities(visible)
    if rows:
        _add_next(page, urls, signature, 'Directory')
    if not visible:
        utils.notify(SITE_NAME, 'No matching {} on this page.'.format(DIRECTORIES[kind].lower()))


@site.register()
def Directory(url, channel=None):
    kind = urlsplit(url).path.rstrip('/')
    if kind not in DIRECTORIES:
        utils.eod(cache=False)
        return
    params = dict(parse_qsl(urlsplit(url).query))
    keyword = params.get('search', '')
    sort = DIRECTORY_SORTS.get(params.get('sort'), 'Video Count')
    letter = params.get('letter') or 'All'
    site.add_dir(
        white('Search · ' + keyword if keyword else 'Search'), url, 'DirectorySearch', site.img_search,
    )
    site.add_dir(white('Sort by · ' + sort), url, 'DirectorySort', site.img_filters, Folder=False)
    site.add_dir(white('A–Z Filter · ' + letter), url, 'DirectoryLetter', site.img_filters, Folder=False)
    _show_directory(url, kind, channel)
    utils.eod(cache=False)


@site.register()
def DirectorySearch(url, keyword=None):
    scope = _query(url, search=None, page=None)
    term = '' if keyword is None else str(keyword).strip()
    if term:
        Directory(_query(scope, search=term))
    else:
        if dict(parse_qsl(urlsplit(url).query)).get('search'):
            site.add_dir(white('Clear Search'), scope, 'Directory', site.img_search)
        site.search_dir(scope, 'DirectorySearch')


@site.register()
def DirectorySort(url):
    current = dict(parse_qsl(urlsplit(url).query)).get('sort', 'count')
    label = _select('Sort by', list(DIRECTORY_SORTS.values()), DIRECTORY_SORTS.get(current))
    if label:
        key = next(key for key, value in DIRECTORY_SORTS.items() if value == label)
        _open('Directory', _query(url, sort=key, page=None))


@site.register()
def DirectoryLetter(url):
    current = dict(parse_qsl(urlsplit(url).query)).get('letter', 'All')
    letter = _select('A–Z Filter', ['All'] + list(ascii_uppercase), current)
    if letter:
        _open('Directory', _query(url, letter=None if letter == 'All' else letter, page=None))


@site.register()
def LookupInfo(url):
    page = _get_page(url, _lookup_page)
    if not page:
        return
    rows = []
    for heading, links in _metadata(page):
        rows.append(('[B]{}[/B]'.format(heading), None))
        rows.extend(('    ' + name, destination) for name, destination in (links or [('None listed', None)]))
    labels = [label for label, _ in rows]
    while True:
        index = utils.dialog.select(SITE_NAME + ' - Lookup Info', labels)
        if not 0 <= index < len(rows):
            return
        destination = rows[index][1]
        if destination:
            _open('Videos', destination)
            return


@site.register()
def Related(url):
    page = _get_page(url)
    if page:
        rows = [row for row in _related_videos(page) if _post_id(row.url) != _post_id(url)]
        _add_videos(rows)
        if not rows:
            utils.notify(SITE_NAME, 'No related videos found.')
    utils.eod(cache=False)


@site.register()
def Playvid(url, name, download=None):
    page = _get_page(url)
    if not page:
        return
    sources = _sources(page)
    mirrors = [link for link in sources if not _is_direct(link)]
    direct = [link for link in sources if _is_direct(link)]
    download = str(download) == '1'
    if not sources:
        utils.notify(SITE_NAME, 'No public playback sources were found on this page.')
        return
    if direct and not mirrors:
        selected = direct[0]
        if len(direct) > 1:
            index = utils.dialog.select('Select source', [
                white('Direct stream {}'.format(index)) for index in range(1, len(direct) + 1)
            ])
            if index < 0:
                return
            selected = direct[index]
        utils.playvid(selected + '|' + urlencode({'Referer': url, 'User-Agent': utils.USER_AGENT}), name, download)
        return
    player = utils.VideoPlayer(name, download)
    try:
        player.play_from_link_list(mirrors)
    finally:
        player.progress.close()
