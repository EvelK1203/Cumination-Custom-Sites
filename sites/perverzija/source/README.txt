Perverzija 1.0.8
Custom site by EvelK

INSTALL
Open Cumination > Settings > Custom Sites > Install custom site.
Select this ZIP. When upgrading, choose Replace and keep your favorites
and custom list items. Open the white Perverzija entry. The built-in site
has a separate entry. You can check the version under About site.

Recent WordPress listings are reused for five minutes per Kodi session.
Successful player links are reused for up to 20 minutes, with fresh
stream tokens requested each time. First opens can still require FlareSolverr.
If verified Stars links are missing, Stars (search) lists names taken
from matching video titles and opens a search instead of a performer page.

PLAYBACK
Enable InputStream Adaptive in Kodi on each device. InputStream Helper
is a Cumination dependency. Installation instructions:
https://kodi.wiki/view/Add-on:InputStream_Adaptive

BROWSING
Videos appear below Tags, Studios, Stars, Full Movies and Search.
Stars opens the site's A-Z and # groups. Right-click or long-press a video
for Lookup Info or Related Porn Videos. In Lookup Info choose an indented
entry. More Videos appears when the video page provides a star or studio group.
Lookup Info uses terms saved from the listing when available. For old
favorites or uncached videos, it can request details for the individual
post. Groups appear only when the site provides terms for them.

With Cumination 1.1.212's shared session support, the site tries direct
access first with the saved user agent and cookies. It allows one solver
fallback for a site action and pauses repeat calls for 75 seconds.
Browsing, playback and Lookup Info have separate timers, so opening the
listing will not pause playback or Lookup Info. Direct requests remain
available during the pause. If the site rejects
the saved session, repeated browser solves will not make it reusable.
Older builds without the shared session functions use their usual
Cumination request policy.

When the video page has no player, the site checks its WordPress post
and the public SASWP VideoObject metadata where available. The metadata
must match the selected video's permalink. Playback normally continues
through Cumination and InputStream Adaptive. If neither source provides
a player, a message reports the problem before InputStream Adaptive is used.

See Kodi log lines starting with "Perverzija:" for the response type,
item count and whether a solver fallback was attempted.

DEVELOPERS
The root module is the installable custom site. The optional built-in
variant and its patch against Cumination 1.1.212 are under developer/.
See developer/validation.txt for coverage and device-test limits.
