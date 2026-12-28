# SheeshFans 1.0.2 — EvelK

Install `custom-sheeshfans-evelk-1.0.2.zip` through **Cumination → Settings →
Custom sites → Install custom site**, then select the ZIP. Menu wording can
vary with your Cumination version. This is a custom-site package.

Open **SheeshFans** to see the latest videos beneath the navigation entries.

| Entry | Options |
| --- | --- |
| Latest | Latest videos |
| Top Rated | All Time, This Week, Today |
| Most Viewed | All Time, This Week, Today |
| Categories | Alphabetically, Most Viewed, Top Rated, Most Videos |
| Models | Model listing and separate Search Models button |
| Playlists | Video playlists |
| Tags | A–Z and # selector, 150 tags per page |
| Search | Video search |

Use the **Period**, **Sort** and **A–Z** buttons to change a filter. The next-page
entry preserves the current filter or model search.

Right-click or long-press a video for **Lookup Info** or **Related Porn Videos**.
Lookup Info shows Model, Tags and Categories in one grouped window; selecting
an item opens its videos.

The package contains the original site wordmark as a standard PNG. Thumbnail
handling checks file signatures, keeps JPEG images as JPEG, and corrects WebP
images served with a `.jpg` name. Playback requests a fresh video page for
each attempt so saved or cached stream tokens are not reused.

Validation uses the supplied saved pages and Cumination's current custom-site
importer and routing classes with mocked Kodi services. Live playback and
on-device behavior must still be checked in Windows Kodi and Fire TV Kodi.

Version 1.0.2 plays MP4 videos through **InputStream FFmpeg Direct** with
`open_mode=ffmpeg` and `is_realtime_stream=false`. The latter keeps the videos
in on-demand playback mode with seeking. This replaces the native Kodi HTTP
playback path used by 1.0.0 and 1.0.1, which continued stalling even after the
server passed its byte-range checks. Video quality is unchanged.

InputStream FFmpeg Direct must be installed and enabled on each device under
**Kodi → Add-ons → My add-ons → VideoPlayer InputStream**. If it is missing,
the site displays a message. Downloads retain Cumination's existing path.

Media preparation retains the site's player cache-buster, uncompressed HTTP,
and byte-range checks. Cookies passed to FFmpeg retain domain and path scope.
The normal Kodi log identifies the selected engine without logging signed URLs
or cookie values from this module. Live seeking requires device verification.
