Rule34 Video custom site v1.1.3 - EvelK

INSTALL
1. Download custom-rule34video-1.1.3.zip onto your Kodi device.
2. In Cumination, open Settings > Custom Sites > Install Custom Site.
3. Select this ZIP, then enable Rule34 Video from the custom-sites list.
4. Open the white Rule34 Video custom entry. It is separate from the built-in entry.

This is a custom-site ZIP, not a Kodi add-on ZIP. Install it inside Cumination.
When replacing an earlier version, accept the replacement prompt. Existing favorites can be kept.

The package targets Kodi 19+ / Python 3, including Kodi 21 on Windows and Fire TV.
It requires a current Cumination version with the CustomSite and shared KVS player interfaces.

LOGIN AND ACCOUNT
Choose Login in the site's main menu and enter your site username/email and password.
The password input is hidden. Only the resulting cookies and User-Agent are saved
in the add-on profile; the password is not saved. Logout clears this saved session.
If the site requires a CAPTCHA/browser verification step, the login reports that it
cannot finish in Kodi. Failed/cancelled login does not replace an existing saved session.

The saved login is checked with the server whenever you enter the site, before
the account menus are shown. If another login or expiry invalidates this device's
session, it is cleared locally and Login is shown again. You do not need to log
out manually first. The automatic check does not send a logout request to the site.
Account pages and writes also check the session and reject signed-out fallback data.
If the server check cannot be completed, the saved session is kept, account menus
are hidden, and Check Login lets you retry without entering your password again.

After login, the main menu includes Favourites, My Playlists, Subscriptions and Logout.
Open a playlist to view its videos. Subscriptions defaults to Members. Select
View > New Videos to show Sort and Duration controls. Sort offers Newest, Oldest,
Most Viewed, Top Rated, Longest and A-Z; A-Z also offers the existing letter selector.
Duration offers Any, Under 1 min, 1-5 min, 5-20 min and Over 20 min.
Pagination and Jump to Page retain the view, letter, sort and duration choices.

In a video's Lookup Info, Add to Favourites saves that video to your website account.
This account action is separate from Cumination's own local favourites.
Selecting Artist or Uploaded By opens Browse Videos/Subscribe options.
Subscribe resolves the user/model ID from the fresh profile page. Account changes
are only reported as successful after the site accepts the protected POST request.

PUBLIC PLAYLISTS
Playlists in the main menu opens the public playlist directory without requiring login.
Use Sort to choose Recently Updated, Most Viewed, Top Rated, Most Commented or
Most Videos. Open a playlist to browse its videos. Next Page and Jump to Page
preserve the selected sort. Your account playlists remain under My Playlists.

Top Artists shows the top ten. Artists A-Z opens the complete artist directory.
Select A-Z in Categories, Artists or Characters to show the same Letter control
used by Tags. Choose All or a letter; changing the letter resets pagination.
Characters opens the site's franchise groups, then the characters in the selected franchise.

Use Jump to Page beside Next Page, or right-click Next Page > Jump to Page.
Enter the desired page number with the numeric keypad. The selected letter,
sorting and filters are retained. Jump to Page also remains available on the last page.
When a letter is selected, page numbers refer to the pages for that letter.

On video entries, use Lookup Info for all five metadata groups in one window,
or Related Videos for the separate related listing.

Search retains Cumination's shared keyword/history menu. Search results have
Sort and Search Filters controls. Filters stay attached to that search's URL.
Cancel closes a filter window without changing the current results.

The original homepage logo is embedded in rule34video.png. Thumbnail files are
cached in the add-on profile using their actual JPEG/WebP/PNG/GIF format.
Unreachable thumbnails fall back to their remote URL with request headers.
Cached thumbnails are checked before starting download threads. Authenticated
pages reuse one HTML tree for login validation and content extraction.

Testing used the supplied HTML/image archives and simulated Kodi/account actions.
Live login, account changes and device playback remain unverified. The search
screenshot was not included.

See About Site for features and the changelog from v1.0.0.
Source is included in rule34video.py. No global Cumination files are replaced.
