# NewPipe MOD for Kodi

![NewPipe MOD fanart](fanart.jpg)

> Privacy-first YouTube client for Kodi — original upstream by [Twilight0](https://github.com/Twilight0/plugin.video.newpipe), maintained here as **NewPipe MOD** by **@TrainAgain2**.

NewPipe MOD lets Kodi browse and play publicly available YouTube content without an API key or a mandatory account. Search history, watch history, bookmarks and locally stored subscriptions stay on the device.

## My YouTube — YouTube TV style screen (new in 1.4.61 – 1.4.87)

![My YouTube screen](docs/images/my-youtube-live-chat.jpg)

- **YouTube-TV-like layout:** a big frame with the focused video, a row of cards and a fixed bottom bar (Home, Shorts, Subscriptions, Channels, Watch later, Playlists, History, Account). Thumbnails keep their real 16:9 shape on wide phone screens too.
- **Plays in the frame:** stay ~5 s on a card and the video plays inside the big frame. Click the card to continue in fullscreen; Back returns to My YouTube. Leaving a card or the screen stops the video, nothing keeps playing in the background.
- **Time left:** next to the frame, the remaining time counts down while the video plays.
- **Lives first, in red:** channels live right now open the row, with a red **LIVE** badge.
- **Live chat:** while a live plays in the frame, its chat is shown on the right (read-only, updates by itself). Hidden in fullscreen.
- **Channels and Playlists inside the screen:** your channels and playlists are cards in the row; open one to see its videos (lives first) without leaving the screen. Back goes back to the list.
- **Refreshes once on entry:** the account videos are synced when you open My YouTube (and again whenever the content language/country changes), never while you browse.
- **Audio fixes:** silent starts are fixed automatically (1 s step back for videos, audio-track reopen for lives); videos whose YouTube audio is stuck switch to a combined file and play at once.
- **Real lives only:** the Live menu lists channels broadcasting right now (no recordings), with a new **Live country** setting.
- **Translated:** the screen follows the add-on language (Portuguese BR/PT, Spanish, French, Italian, German, Dutch, Romanian, Turkish, Japanese, Korean, English).

## Trace TV

![Trace TV in the NewPipe MOD main menu](docs/images/trace-tv-menu.jpg)

![Trace TV channels: Urban, Toca, Latina and Brasil](docs/images/trace-tv-channels.jpg)

- **New Trace TV menu:** a main-menu entry with its own icon, in the same style as the other menus, for the live channels **Trace Urban, Trace Toca, Trace Latina (FR) and Trace Brasil (BR)**.
- When a channel has more than one stream source, a working mirror is chosen automatically.

![YouTube QR activation screen](docs/images/youtube-qr-activation.jpg)

- **Shorts menu:** a dedicated main-menu entry that reads the real public YouTube Shorts surface rather than running a text search for “Shorts”.
- **Fresh discovery menus:** Trending, Live, Trailers, Random Music and Shorts request fresh data whenever opened. Kodi on-disc folder caching is disabled for these views.
- **Random Music:** each opening creates a new shuffled discovery mix from separate official-video, new-release, live-session and independent-artist queries; duplicate songs and long mix/playlist spam are filtered.
- **Trailer defaults:** English/original trailer search and a configurable resolution ceiling up to **4K**. Direct playback defaults to **1080p** while preserving the available 360p, 480p, 720p, 1440p and 4K options.
- **YouTube account linking:** a dedicated Kodi QR panel over the add-on fanart, with the QR code, activation code and a **60-second** live countdown in a fixed layout. Authorization is checked automatically and subscriptions synchronize after approval.
- **Original audio for subscriptions:** when a subscribed video provides multiple HLS audio tracks, the add-on selects the track explicitly labelled **original** (for example, Spanish – original). All other YouTube-provided audio languages remain available from Kodi's **Audio stream** menu.
- **No external resolver dependency:** bundled libraries resolve a direct YouTube stream locally; no `plugin.video.youtube` or external `script.module.*` package is required.

## Installation

1. Download `plugin.video.newpipe-1.4.87.zip` from the [latest release](../../releases/latest).
2. In Kodi, select **Add-ons → Install from zip file** and choose the downloaded ZIP.
3. Open **NewPipe MOD** from Video add-ons.
4. Optional: open **YouTube account** to link an account using the QR code. The subscription import begins automatically after approval.

> Install this MOD over an older NewPipe MOD release to retain preferences. Existing settings can remain in the Kodi profile; choose **Defaults** in the add-on settings if the new trailer/direct-quality defaults should be restored.

## Requirements

- Kodi **20+** (tested on Kodi 21.3 / Android ARM64).
- `inputstream.adaptive` is used automatically for HLS playback when installed and enabled.
- Network access to public YouTube endpoints.

## Privacy and account data

- Anonymous browsing does not use an account.
- Optional YouTube linking stores its session token only inside the local Kodi add-on profile.
- Local subscriptions, bookmarks and history are JSON files in the same local profile. Removing the add-on/profile removes them.

## Attribution and license

This repository preserves the original author credit, upstream link and licensing notices. See [MOD-ATTRIBUTION.md](MOD-ATTRIBUTION.md) and the bundled [LICENSES](LICENSES/) directory. The add-on is distributed under **GPL-3.0-only**.

## Changelog

Full version history: [changelog.txt](changelog.txt).
