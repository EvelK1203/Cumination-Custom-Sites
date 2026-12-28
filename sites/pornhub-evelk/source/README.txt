Pornhub custom site for Cumination — v1.1.8
Author: EvelK

CHANGES IN 1.1.8
- DuckDuckGo playlist searches use the site:pornhub.com/playlist prefix,
  Canada (English), and Moderate Safe Search to match the browser
  settings used to verify the results.

CHANGES IN 1.1.7
- Open Playlists, Search Playlists, then Search DuckDuckGo in Kodi. This
  uses Cumination's saved search terms and the existing SerpApi key.
- Select Next Page for more matches when the first page is sparse.
  Each page uses one SerpApi search and follows the provider's offset.

CHANGES IN 1.1.6
- Search Google in Kodi reads Google /goto redirect destinations and
  shows the ones that point to a playlist. Each selected page still uses
  one SerpApi search. The Kodi log counts redirects checked and recovered.

CHANGES IN 1.1.5
- Search Google in Kodi uses the request settings from 1.1.3 and also
  reads playlist links from Google redirects and sitelinks. Select Try
  Broader Playlist Search when a search returns few or no playlists.
  It uses the same keyword and sends one request per selected page.
- Profile, Playlists opens the full Favourites view on entry.

CHANGES IN 1.1.4
- Search Google in Kodi uses Canadian English settings and requests
  results that Google's similar-results filter may have omitted.
- The add-on reads page links from Google and SerpApi. If the first page
  has fewer than ten playlists and no page link, select Try Next Results
  Page in Kodi. Each selection requests one page.
- The SerpApi timeout is 25 seconds. Kodi's log records the number of
  search results and matched playlists without recording the API key.

CHANGES IN 1.1.3
- Search Google in Kodi and Search Google in Browser both use Cumination's
  shared saved keywords. Select a saved keyword, use One time search, or
  add a keyword to the shared list.
- To import a key, save just the SerpApi key on one line in a UTF-8 .txt
  file. Open Playlists, Search Playlists, SerpApi Key, then Import key
  from text file. Paste key remains available.

CHANGES IN 1.1.2
- Open Playlists and select Search Playlists. Enter a keyword, such as
  milf. The add-on searches for site:pornhub.com/playlist/ milf.
- For results in Kodi, set your own key under SerpApi Key, then select
  Search Google in Kodi. SerpApi receives the query and returns Google's
  results. Only indexed Pornhub playlist links are listed. Selecting a
  result opens the playlist in Cumination.
- For browser search, select Search Google in Browser. Open a result in
  the browser, then return to Kodi and choose Open Playlist Link. Enter
  the playlist's URL or numeric ID. This path needs no SerpApi key and
  requires a browser installed on the device.
- Manage your key at https://serpapi.com/manage-api-key. The add-on keeps
  the key in Kodi's local profile and sends it to SerpApi over HTTPS.

CHANGES IN 1.1.1
- While signed in, right-click a playlist and choose Add to Favourites
  (Pornhub) or Like. These actions are available in Playlists, Profile
  playlists, and playlists related to a video.
- Kodi remembers playlist likes it confirms. Votes made in a browser can
  be stored in that browser's local data.

CHANGES IN 1.1.0
- Browser Access / Login supports email and password and imports a signed-in
  browser session. Profile shows Playlists, Subscriptions, Favourites and
  Liked for the account identified by the site.
- Profile listings show the site's sort menus when available. The captured
  Favourites page offers Newest, Oldest, Most Recent, Most Viewed, Top Rated
  and Longest. Subscriptions offers Recent Subscriptions, Recent Users and
  Recent Logged In.
- Right-click a video and select Lookup Info to add it to Favourites, like
  it, dislike it or subscribe to its uploader.

SIGNING IN
Open Browser Access / Login and select Sign in with email and password.
If the site asks for CAPTCHA or two-step verification, finish signing in
on the website and use Import browser session file or Paste browser session.

For a session file, use a browser cookie export in Netscape TXT or JSON
format. JSON can contain cookies and userAgent fields. In TXT, put the
matching browser User-Agent on a separate line starting with User-Agent:.
Kodi prompts for the User-Agent separately when the export omits it. Paste
browser session also accepts a Cookie header copied from a signed-in request.
Keep the export private because it can grant access to your account.

Kodi saves the verified session locally. Sign out of Kodi removes the saved
session. When the site session expires, sign in again or import a fresh one.

CHANGES IN 1.0.3
- HLS playback uses a loopback relay running in an independent Kodi script.
  Kodi receives the already validated master playlist; the relay fetches
  child playlists, audio, keys and video segments through the same Python
  HTTP client and saved browser identity. This addresses the gap shown in
  the log: Python validation succeeded, then Kodi's separate request got 410.
- The relay streams data in 64 KiB buffers, supports byte ranges, retries
  temporary upstream failures, and cleans up its session files after playback.
- Keeps a stable User-Agent across site invocations and preserves the normal
  cookie jar, rather than replacing the session Cookie header with age flags.
- Refreshes the playlist page token in the current session before fetching
  later chunks, including the __m header when the live page supplies it.
- Accepts playlist HTML fragments without the first page's outer card class,
  and nested JSON/HTML fragment arrays. Empty playlist responses no longer
  claim that the user's filters caused the problem.

CHANGES IN 1.0.2
- Added the current /playlist/viewChunked endpoint with the page's playlistId,
  token and itemsCount. The first batch contains 36 videos and later batches
  contain up to 40. Next Page and Jump to page now support this endpoint.
  The previous resolver rejected it because the numeric ID is in the query,
  rather than in the endpoint's path.
- Recognizes playlist loading URLs declared as object properties as well as
  JavaScript assignments, and stops at the declared final page.
- Retains the final CDN URL reached during stream validation, including its
  replacement signature parameters, instead of passing the original URL to
  Kodi after validating a different destination.
- Checks the selected HLS child playlist and separate audio playlist before
  playback. Temporary child-playlist failures get one retry.
- If no source can be prepared, refreshes the playback page and media URLs
  once automatically. Quality is selected once; cancelling does not retry.

CHANGES IN 1.0.1
- Playlist videos follow the site's lazyloadUrl, with Next Page and Jump to
  page, instead of stopping at the first 36 videos. Each batch is fetched
  when opened. Empty/repeated responses stop pagination. Videos explicitly
  marked hidden/private/deleted are omitted.
- Playback pages and the MP4 media API bypass Cumination's page cache so
  signed media URLs are resolved fresh.
- HLS master streams without a single numeric quality are accepted. Literal
  JavaScript string/variable concatenations are read without executing code.
- MP4 and HLS alternatives are retained. A short GET checks the chosen source
  before playback; an unreachable source can fall back to another format.
  Requests include the site's root Referer and Origin headers.
- Resolver diagnostics log stages and HTTP errors without signed URLs.

INSTALL
Use Cumination's Custom Sites installer and select this ZIP without extracting
it. This is a Cumination custom-site package, not a standalone Kodi add-on.
Enable custom sites in Cumination if they are currently disabled.

FEATURES
- Videos appear immediately when entering the site.
- Orientation: Straight, Trans, Gay and Sapphic (Beta).
- Persistent Production: All, Professional and Homemade.
- Persistent Sort by: Most Relevant, Most Recent, Most Viewed, Top Rated,
  and Longest. Search uses the site's corresponding search sort values.
- Categories: Straight/Gay/Sapphic and category-language controls, with a
  separate Spoken Languages directory.
- Pornstars: popularity, Pornstars/Amateur Models/both, timeframe, ethnicity,
  and Type (All/Male/Female/Trans Woman/Trans Man).
- Channels: popularity and a separate A–Z selector.
- Playlists: orientation, popularity and timeframe.
- Popular Homemade: popularity and timeframe, always using Homemade videos.
- Search history through Cumination and Add Included Categories (up to two).
- Lookup Info: Model, Categories and Tags together in one selectable window.
- Separate Related / Recommended / Playlists video context menu.
- Next Page and Jump to page on paginated listings.
- The front-page logo is bundled as a standard RGB PNG. Cumination installs
  it directly through the image entry in meta.json.
- Thumbnail cache checks the actual JPEG/PNG/WebP/GIF byte signature and
  saves the matching extension. Requests do not advertise JPEG XL or AVIF.
  Expired images are removed and the cache is trimmed periodically.
- Playback refreshes the page's media URLs on every attempt, resolves the
  normal MP4 media API, and falls back to the supplied HLS streams. Cookies
  are restricted to Pornhub destinations when preparing playback headers.

USING FILTERS
Select a filter row to choose a value. Cancelling preserves the current value.
Production and Sort by apply to the main page, category video listings,
profile/channel videos, playlist videos and searches. Popular Homemade keeps
its own popularity/timeframe controls. Directory filters are stored separately.

Selecting a channel letter opens the site's alphabetic index and shows that
initial. Selecting a popularity sort returns to the ranked channel list.

In search results, Add Included Categories offers a selectable category list.
Choose All Categories to clear it. Choosing more than two preserves the
previous selection and displays a message.

VALIDATION
The playlist search menus were checked against Cumination's shared keyword
database. Tests cover key file import, paste, cancellation, and validation.

Playlist search was checked with mocked SerpApi responses and browser-launch
commands. A live search in Kodi requires a valid SerpApi key.

Playlist context menus and requests were checked with saved pages and mocked
responses, including repeat likes and already-favourited playlists.

Version 1.1 account checks use the supplied login, watch, and profile captures.
Mock requests exercise login and session import, account-page scopes, native
sort selection, session preservation, and each video action. Live account
sign-in and actions require on-device testing.

Checked against all seven supplied saved pages, with header previews excluded
and repeated links removed. The fixtures contain 61 front-page videos, 31
Homemade videos, 105 unique categories, 56 performers, 36 channels, 36
playlists, 35 related videos, 36 recommended videos and four video playlists.

50 automated checks cover the captured listings, persistent filters,
URL encoding and page selection, context menus, media extraction, thumbnail
signatures/cache, and a round trip through Cumination's actual native custom-
site installer. They also cover cached-versus-fresh requests, HLS master
streams, MP4-to-HLS fallback, JavaScript data expressions and multiple
synthetic playlist pages using the site's lazy-load protocol. Python
compilation and the bundled PNG were also checked.

The new checks exercise redirected CDN destinations, transient HLS child
timeouts, separate audio, automatic refresh after HTTP 410, quality-dialog
cancellation, and viewChunked pagination with its 36/40 batch sizes.

Local HTTP integration checks exercise master/child/segment playback paths,
headers and exact signed query strings, byte ranges, audio/key URI rewriting,
relay retries, and loopback access restrictions. A separate Python process
checks the standalone Kodi-script entry path and session cleanup. Python 3.8
syntax was checked for compatibility with the Kodi version in the supplied log.
The relay preserves the caller's existing TLS-verification policy; independent
relay contexts use certificate verification by default.

The newly supplied playlist HTML and JavaScript were read. The snapshot has
36 initial videos, itemsCount=1979 and a 50-page chunk sequence; its loader
adds the account-context header conditionally. The update uses freshly fetched
page metadata rather than embedding snapshot tokens or account identifiers.

Live requests from the build environment returned Site Unavailable. Live
search/category combinations, uncaptured directory/orientation variants,
stream playback and on-device Windows/Fire TV behavior still need runtime
testing. The supplied kodi.zip was read: it shows an HTTP 410 on one HLS
master, a timeout on a child playlist, successful later attempts, and playlist
entries limited to 36 with lazy=False. These failure patterns informed the
changes and are covered by simulated HTTP responses in the offline checks.
The later kodi(1).zip shows that 1.0.2 still passed Python validation while
Kodi's own HLS fetch failed, and that chunk page 2 returned no parsed entries.
Version 1.0.3 changes the playback transport and session handling accordingly.

SOURCE AND LICENSE
Based on the stock Cumination Pornhub integration by Whitecream, anton40 and
Team Cumination, and the supplied saved Pornhub pages. GPL-3.0-or-later.
The source module and license are included in the ZIP.

The playlist loading mechanism was cross-checked against JDownloader's
PornHubComVideoCrawler.java, and playback layouts/headers against yt-dlp's
Pornhub extractor:
https://github.com/mirror/jdownloader/blob/master/src/jd/plugins/decrypter/PornHubComVideoCrawler.java
https://github.com/yt-dlp/yt-dlp/blob/master/yt_dlp/extractor/pornhub.py
