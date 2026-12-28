PORNONE CUSTOM SITE 1.1.1
Author: EvelK

INSTALL
1. Download custom-pornone-1.1.1.zip without extracting it.
2. Open Cumination Settings > Custom Sites.
3. Enable Custom Sites, choose Install Custom Site and select the ZIP.
4. Choose Enable Custom Sites and select PornOne by EvelK.
5. Reopen Cumination and use the white PornOne entry in the custom sites list.

UPGRADE FROM 1.0.0 OR 1.1.0
Install the new ZIP through the same Custom Sites installer and accept replacement.
Choose to keep existing Cumination favourites when prompted.
The author and site identity remain EvelK / pornone, preserving saved routes.

LOGIN AND ACCOUNT FEATURES
- Choose Login in PornOne and enter your username or email and password using the Kodi keyboard. The password field is hidden.
- Login is verified against a fresh authenticated page. The account username and numeric user ID are discovered automatically; no personal account is hardcoded.
- A successful login saves session cookies on this Kodi device. The password is not saved.
- Favourites (Account), Playlists (Account) and Subscriptions appear after login.
- Subscriptions defaults to Users. Its filter switches to Videos or Pornstars.
- Account Favourites are stored by PornOne. Cumination's existing Add to favorites context action continues to manage Kodi favourites separately.
- In a video's Lookup Info window, select Add to Favourites (Account) or Subscribe to Uploader. Their labels change to Remove / Unsubscribe when the returned video page reports those states.
- Logout clears this site's saved account session. Expired logins are detected before account actions and must be renewed.
- Cancelling login or entering incorrect credentials leaves an existing saved session intact.
- If PornOne returns a verification challenge, login reports the failure without saving an unverified session.

This is a separate custom site. It does not overwrite the built-in PornOne module.
If both entries are visible, use the custom entry by EvelK.

USE
- The front page opens immediately with regular videos. PornOne Shorts, cams and external advertisements are excluded from video listings.
- Orientation defaults to Straight. Trans uses the site's /shemale/ route; Gay uses /gay/.
- Sort and Time controls also appear on search results, categories, performers, uploaders and channel video listings.
- All Time is the default time range.
- Pornstars A-Z follows /pornstars/alphabetic/<letter>/. Changing sort returns to the chosen sort's full catalog, as on the website.
- Right-click / long-press a video for Lookup Info, Related Videos or Select Quality.
- Lookup Info displays all four groups in one window. Choose an item to browse its videos.
- Normal playback uses Cumination's preferred quality. If Cumination is set to Ask, a quality window opens. Select Quality lets you override your preference for one video.
- Stream links are refreshed when playback starts. The ZIP contains no saved video files or expiring stream tokens.
- Go to Page appears where the website exposes pagination. It is also available by right-clicking / long-pressing Next Page.
- Page changes preserve the listing's orientation, sorting, time range, search terms, catalog letter or account identity.
- Playlist video metadata is fetched in pages of 25. Related Videos also supports Go to Page across the site's initial page and five additional related batches.

VALIDATION
37 automated checks passed. They cover the original five public-page exports, the four new account/login exports, actual Cumination route registration and preferred-quality behavior, simulated login/session expiry, favourite and uploader-subscription writes, populated playlist/subscription examples and page navigation.
The supplied thumbnail samples have matching JPEG, WebP and PNG file signatures.
The logo is a bundled 512 x 512 RGB PNG rendered from the supplied copy of the requested logo-dark.svg, for Windows and Fire TV compatibility.
The supplied account collections were empty. Populated layouts were checked with simulated entries based on the site's markup and JavaScript.
No live account writes were made during the build. Live login and account operations still need Windows / Fire TV Kodi verification.

Source and changelog are included in pornone.py and about.txt.
Based on Cumination's PornOne integration. License: GPL-3.0-or-later.
