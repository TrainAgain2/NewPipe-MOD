# -*- coding: utf-8 -*-
"""My YouTube screen: a YouTube-app style window.

Top: big preview of the focused video. Middle: a row of videos.
Bottom: a fixed bar with the sections (Home, Shorts, Subscriptions...).
Videos come from the locally saved account snapshot, so the screen opens
instantly; the background service keeps that snapshot fresh.
"""
import os
import re
import threading
import time
import unicodedata
from urllib.parse import urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from tulip.log import log

from . import skin_layout
from . import storage
from . import ui
from . import youtube_sync

_ADDON_ID = 'plugin.video.newpipe'
_PLUGIN = 'plugin://plugin.video.newpipe/'
_HERO_URL = 'https://i.ytimg.com/vi/{0}/hqdefault.jpg'
_CARD_URL = 'https://i.ytimg.com/vi/{0}/mqdefault.jpg'
_MAX_VIDEOS = 120
# Seconds a card must stay focused before its preview starts in the big frame.
_PREVIEW_DELAY = 5.0   # seconds standing on a card before it plays

_ROW = 200
_BAR = 300
_ACTION_BACK = (9, 10, 92, 216)
_CHAT = 400
_CHAT_MAX = 40
_ACTION_SELECT = (7, 100)
_ACTION_CONTEXT = (117, 101)

# Short promotional cards YouTube TV mixes into Home.
_AD_WORDS = ('youtube premium', 'no premium', 'with premium', 'mit premium',
             'black week', 'black friday', 'rabatt', 'desconto', 'oferta')


def _t(string_id, fallback):
    return ui.text(string_id, fallback)


def _media(name):
    path = xbmcvfs.translatePath(xbmcaddon.Addon(_ADDON_ID).getAddonInfo('path'))
    return os.path.join(path, 'resources', 'media', name)


def _norm(title):
    title = unicodedata.normalize('NFKC', str(title or '')).casefold()
    return re.sub(r'\s+', ' ', title).strip()


def clean_videos(entries):
    """Drop ads, duplicate ids and duplicate titles, keeping YouTube's order."""
    result, ids, titles = [], set(), set()
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        video_id = str(entry.get('video_id') or entry.get('url') or '')[-11:]
        title = _norm(entry.get('title'))
        if not video_id or video_id in ids or not title or title in titles:
            continue
        try:
            duration = int(entry.get('duration') or 0)
        except (TypeError, ValueError):
            duration = 0
        if any(word in title for word in _AD_WORDS):
            continue
        if 0 < duration <= 35 and not entry.get('is_live'):
            continue  # 15-30 s promo clips; Shorts have their own tab
        ids.add(video_id)
        titles.add(title)
        result.append(entry)
    return result


# Home changes on every opening, like the YouTube app: videos already watched
# or already shown at the start of recent openings move to the back.
_SEEN_STATE = 'my_youtube_seen'
_SEEN_PER_OPEN = 8
_SEEN_CAP = 80


def _video_key(entry):
    return str(entry.get('video_id') or entry.get('url') or '')[-11:]


def _fresh_first(entries):
    seen = list(storage.get_local_state(_SEEN_STATE).get('ids') or [])
    seen_set = set(seen)
    watched = {_video_key(item) for item in storage.get_history() if isinstance(item, dict)}
    fresh = [e for e in entries if _video_key(e) not in seen_set and _video_key(e) not in watched]
    shown = [e for e in entries if _video_key(e) in seen_set and _video_key(e) not in watched]
    old = [e for e in entries if _video_key(e) in watched]
    # Least recently shown first among the already-shown ones.
    order = {vid: index for index, vid in enumerate(seen)}
    shown.sort(key=lambda e: order.get(_video_key(e), 0))
    return fresh + shown + old


def _lives_first(entries):
    """Channels live right now open the row, like the YouTube app."""
    return ([e for e in entries if e.get('is_live')] +
            [e for e in entries if not e.get('is_live')])


def remember_shown(entries):
    """Record the first cards of this opening so the next one starts elsewhere."""
    ids = [_video_key(e) for e in entries[:_SEEN_PER_OPEN] if _video_key(e)]
    if not ids:
        return
    seen = [vid for vid in storage.get_local_state(_SEEN_STATE).get('ids') or [] if vid not in ids]
    storage.set_local_state(_SEEN_STATE, {'ids': (seen + ids)[-_SEEN_CAP:]})


_CARD_LINE = 27   # characters per card line (text drawn at 72 %, 280 px)


def _card_title(title, width=_CARD_LINE, lines=2):
    """Two short lines that fit the card, so Kodi never scrolls the text."""
    words = str(title or '').split()
    out, current = [], ''
    for word in words:
        if len(word) > width:
            word = word[:width - 1] + '…'
        candidate = (current + ' ' + word).strip()
        if len(candidate) <= width:
            current = candidate
            continue
        out.append(current)
        current = word
        if len(out) == lines:
            break
    if len(out) < lines and current:
        out.append(current)
        current = ''
    used = len(' '.join(out).split())
    if used < len(words) and out:
        last = out[-1]
        out[-1] = (last[:width - 1].rstrip() + '…') if len(last) >= width else last + '…'
    return '[CR]'.join(out[:lines])


def _duration_text(seconds):
    try:
        seconds = int(seconds or 0)
    except (TypeError, ValueError):
        seconds = 0
    if seconds <= 0:
        return ''
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return '{0}:{1:02d}:{2:02d}'.format(hours, minutes, secs)
    return '{0}:{1:02d}'.format(minutes, secs)


def _folder_listitem(entry):
    """A channel or playlist card (opens inside the screen)."""
    title = entry.get('title') or ''
    image = entry.get('image') or ''
    li = xbmcgui.ListItem(label=title)
    li.setArt({'thumb': image, 'fanart': image})
    li.setProperty('title', title)
    li.setProperty('card_title', _card_title(title))
    li.setProperty('image', image)
    li.setProperty('badge', '')
    li.setProperty('badge_label', '')
    li.setProperty('channel', '')
    li.setProperty('meta', entry.get('meta') or '')
    return li


def _from_listing(entry, channel_url='', channel_title=''):
    """Turn a NewPipe listing entry (dict or tuple) into a card entry."""
    item = entry[0] if isinstance(entry, (tuple, list)) and entry else entry
    if not isinstance(item, dict):
        return None
    video_id = str(item.get('video_id') or item.get('url') or '')[-11:]
    if not video_id:
        return None
    return {'video_id': video_id, 'title': item.get('title') or video_id,
            'image': item.get('image') or '', 'duration': item.get('duration'),
            'is_live': bool(item.get('is_live')),
            'channel_url': item.get('channel_url') or channel_url,
            'channel_title': item.get('channel_title') or channel_title}


def _video_listitem(entry):
    if entry.get('kind') in ('channel', 'playlist'):
        return _folder_listitem(entry)
    video_id = str(entry.get('video_id') or entry.get('url') or '')[-11:]
    title = entry.get('title') or video_id
    live = bool(entry.get('is_live'))
    badge = _t(30225, 'LIVE') if live else _duration_text(entry.get('duration'))
    image = entry.get('image') or _CARD_URL.format(video_id)
    li = xbmcgui.ListItem(label=title)
    li.setArt({'thumb': image, 'fanart': _HERO_URL.format(video_id)})
    li.setProperty('video_id', video_id)
    li.setProperty('title', title)
    li.setProperty('card_title', _card_title(title))
    li.setProperty('image', image)
    colored = '[COLOR FFFF3B30][B]{0}[/B][/COLOR]'.format(badge) if live else badge
    li.setProperty('badge', badge)
    li.setProperty('badge_label', colored)
    li.setProperty('live', 'true' if live else '')
    li.setProperty('channel', entry.get('channel_title') or '')
    li.setProperty('channel_url', entry.get('channel_url') or '')
    li.setProperty('meta', colored)
    return li


# (id, label id, fallback, icon, kind)
#   kind 'videos' -> shown in the row; 'folder' -> opens the plugin folder
_TABS = (
    ('home', 30216, 'Home', 'trending.png', 'videos'),
    ('shorts', 30017, 'Shorts', 'shorts.png', 'videos'),
    ('subs', 30217, 'Subscriptions', 'feed.png', 'videos'),
    ('channels', 30218, 'Channels', 'subscriptions.png', 'videos'),
    ('later', 30224, 'Watch later', 'bookmarks.png', 'videos'),
    ('playlists', 30219, 'Playlists', 'bookmarks.png', 'videos'),
    ('history', 30220, 'History', 'history.png', 'videos'),
    ('account', 30221, 'Account', 'youtube_connect_3d.png', 'account'),
)
_FOLDER_ACTION = {'channels': 'subscription_channels', 'playlists': 'saved_playlists'}


class MyYouTubeWindow(xbmcgui.WindowXML):
    """A real Kodi window (not a dialog): fullscreen video and plugin folders
    open on top of it, and Back always returns here."""

    def __init__(self, *args, **kwargs):
        self.shorts_loader = kwargs.pop('shorts_loader', None)
        self.session = kwargs.pop('session', None) or {}
        self.wait_sync = kwargs.pop('wait_sync', False)
        self._stack = []            # inside a channel/playlist: where Back returns
        self._chat_id = ''          # live whose chat is shown next to the frame
        self.tab = self.session.get('tab') or 'home'
        self.position = int(self.session.get('position') or 0)
        self.result = None          # ('run', url) when Kodi must act after closing
        self._entries = []
        self._shorts = None
        self._token = 0
        self._active = False
        self._initialized = False
        self._wid = 0
        self._preview_id = ''       # video playing in the big frame
        self._preview_lock = threading.Lock()
        self._want_full = ''        # video to send to fullscreen once it plays
        self._user_full = False     # fullscreen asked by a card click
        self._snapshot = 0
        self.watcher = None
        super(MyYouTubeWindow, self).__init__(*args, **kwargs)

    # -- setup ---------------------------------------------------------------
    def onInit(self):
        self._wid = xbmcgui.getCurrentWindowId()
        if self._initialized:
            # Back from fullscreen video or from a plugin folder.
            self._user_full = False
            if not xbmc.Player().isPlayingVideo():
                with self._preview_lock:
                    self._preview_id = ''
                self.setProperty('previewing', '')
            self.setProperty('message', '')
            self._restore_focus()
            return
        self._initialized = True
        bar = self.getControl(_BAR)
        bar.reset()
        for tab_id, label_id, fallback, icon, _kind in _TABS:
            li = xbmcgui.ListItem(label=_t(label_id, fallback))
            li.setArt({'icon': _media(icon), 'thumb': _media(icon)})
            li.setProperty('tab', tab_id)
            bar.addItem(li)
        self._active = True
        if self.wait_sync:
            # Fill the screen once, with the fresh copy: wait for the
            # background refresh instead of showing old videos and
            # swapping them a few seconds later.
            self.setProperty('message', _t(30222, 'Loading…'))
            self.setFocusId(_BAR)
            starter = threading.Thread(target=self._first_fill, args=(True,),
                                       name='NewPipeFirstFill')
            starter.daemon = True
            starter.start()
        else:
            self._first_fill(False)

    def _first_fill(self, wait):
        if wait:
            before = storage.youtube_library_updated_at()
            monitor = xbmc.Monitor()
            for _ in range(48):   # up to 12 s
                if not self._active or monitor.waitForAbort(0.25):
                    break
                if storage.youtube_library_updated_at() != before:
                    xbmc.sleep(300)   # let the save finish
                    break
            if not self._active:
                return
            self.setProperty('message', '')
        self._show_tab(self.tab, self.position)
        self.setFocusId(_ROW if self._entries else _BAR)
        self.watcher = threading.Thread(target=self._preview_watcher, name='NewPipePreview')
        self.watcher.daemon = True
        self.watcher.start()

    def _restore_focus(self):
        """Put the highlight back on the current card (Kodi drops focus when
        it switches away from this window and back)."""
        def worker():
            for _ in range(10):
                xbmc.sleep(150)
                if not self._active or not self._on_screen():
                    continue
                try:
                    if self._entries and self.getFocusId() != _BAR:
                        row = self.getControl(_ROW)
                        if row.getSelectedPosition() != self.position:
                            row.selectItem(self.position)
                        self.setFocusId(_ROW)
                        if self.getFocusId() == _ROW:
                            return
                    elif not self._entries:
                        self.setFocusId(_BAR)
                        return
                except Exception:
                    pass
        thread = threading.Thread(target=worker, name='NewPipeFocus')
        thread.daemon = True
        thread.start()

    def _on_screen(self):
        return xbmcgui.getCurrentWindowId() == self._wid

    # -- in-screen preview -------------------------------------------------
    def _selected_entry(self):
        try:
            index = self.getControl(_ROW).getSelectedPosition()
        except Exception:
            return -1, None
        if 0 <= index < len(self._entries):
            return index, self._entries[index]
        return -1, None

    def _preview_watcher(self):
        monitor = xbmc.Monitor()
        last_key, since, orphan = None, time.time(), 0
        while self._active and not monitor.abortRequested():
            if monitor.waitForAbort(0.25):
                break
            if not self._on_screen():
                last_key, since = None, time.time()   # fullscreen / folder open
                continue
            if self._orphan_playing():
                orphan += 1
                if orphan >= 8:   # 2 s
                    orphan = 0
                    log('NewPipe My YouTube: vídeo de fundo parado')
                    _safe_stop()
                    self.setProperty('previewing', '')
            else:
                orphan = 0
            index, entry = self._selected_entry()
            if index >= 0 and self.getFocusId() == _ROW:
                self.position = index
            key = (self.tab, self._token, index)
            if key != last_key:
                last_key, since = key, time.time()
                if self._want_full:
                    self._want_full = ''
                    self.setProperty('message', '')
                if self._preview_id:
                    self.stop_preview()
            elif (entry and not entry.get('kind') and not self._preview_id and
                  self.getFocusId() == _ROW and
                  time.time() - since >= _PREVIEW_DELAY and
                  not xbmc.Player().isPlaying()):
                self._start_preview(entry, key)

    def _play_video(self, entry, video_id, profile):
        try:
            from . import player as playback
            return playback.play(video_id, title=entry.get('title') or '',
                                 image=entry.get('image') or '',
                                 profile=profile, preview=True)
        except Exception as exc:
            log('NewPipe My YouTube: reprodução falhou: {0}'.format(exc))
            return False

    def _start_preview(self, entry, key):
        video_id = _video_key(entry)
        if not video_id:
            return
        with self._preview_lock:
            self._preview_id = video_id
        slow = video_id in (storage.get_local_state(_SLOW_STATE).get('ids') or [])
        profile = 'compat' if slow else ('default' if self.tab == 'shorts' else 'subscription')
        ok = self._play_video(entry, video_id, profile)
        # Kodi starts the video a moment after play() returns: wait for it,
        # then keep it only if this card is still the one selected.
        started = ok is not False and _wait_video_start(10)
        index, _entry = self._selected_entry()
        current = (self._active and (self.tab, self._token, index) == key and
                   self._preview_id == video_id)
        if not started or not current:
            with self._preview_lock:
                if self._preview_id == video_id:
                    self._preview_id = ''
            self.setProperty('previewing', '')
            if self._want_full == video_id or ok is False:
                self.setProperty('message', '')
            if started:
                _safe_stop()   # never leave a video playing behind the screen
                log('NewPipe My YouTube: reprodução descartada (card mudou)')
            return
        if not slow and not entry.get('is_live') and not _wait_real_start(12):
            # YouTube's HLS audio is stuck for this video (it can take ~30 s).
            # Play the combined file instead and remember the video.
            index, _entry = self._selected_entry()
            if (self._active and self._preview_id == video_id and
                    (self.tab, self._token, index) == key):
                log('NewPipe My YouTube: arranque lento, a usar ficheiro compatível para {0}'.format(video_id))
                _remember_slow(video_id)
                if self._play_video(entry, video_id, 'compat') is False or not _wait_video_start(10):
                    with self._preview_lock:
                        if self._preview_id == video_id:
                            self._preview_id = ''
                    self.setProperty('previewing', '')
                    self.setProperty('message', '')
                    return
        self.setProperty('previewing', 'true')
        if entry.get('is_live'):
            self._start_chat(entry, video_id)
        if self._want_full == video_id:
            self._go_fullscreen_when_playing(entry, video_id)
        else:
            guard = threading.Thread(target=self._keep_in_frame, args=(video_id,),
                                     name='NewPipeKeepInFrame')
            guard.daemon = True
            guard.start()

    def _keep_in_frame(self, video_id):
        """Kodi switches to fullscreen by itself when a video starts in a
        normal window. A preview must stay in the frame: switch back unless
        the person clicked the card."""
        monitor = xbmc.Monitor()
        for _ in range(150):   # first 15 s of the preview
            if (not self._active or self._preview_id != video_id or
                    self._user_full or self._want_full == video_id):
                return
            if xbmcgui.getCurrentWindowId() == 12005:
                xbmc.executebuiltin('Action(FullScreen)')   # back to this window
                log('NewPipe My YouTube: pré-visualização mantida no quadro')
                self._restore_focus()
                if monitor.waitForAbort(0.6):
                    return
            if monitor.waitForAbort(0.1):
                return

    def _go_fullscreen_when_playing(self, entry, video_id):
        monitor = xbmc.Monitor()
        for _ in range(80):   # up to 20 s for the first frame
            if not self._active or self._want_full != video_id:
                return
            if xbmc.Player().isPlayingVideo():
                self._go_fullscreen(entry)
                return
            if monitor.waitForAbort(0.25):
                return
        self._want_full = ''
        self.setProperty('message', '')

    def _go_fullscreen(self, entry):
        """Fullscreen opens on top of this window; Back/stop returns here."""
        self._user_full = True
        self._want_full = ''
        self.setProperty('message', '')
        video_id = _video_key(entry)
        try:
            storage.add_history({'video_id': video_id, 'title': entry.get('title') or video_id,
                                 'image': entry.get('image') or ''})
        except Exception:
            pass
        xbmc.executebuiltin('ActivateWindow(fullscreenvideo)')

    def _play_now(self, entry, index):
        """OK on a card: start it in the frame at once and go fullscreen."""
        video_id = _video_key(entry)
        self.position = index
        self._want_full = video_id
        self.setProperty('message', _t(30222, 'Loading…'))
        if self._preview_id == video_id:
            return  # already resolving: the running preview will go fullscreen
        if self._preview_id:
            self.stop_preview()
        key = (self.tab, self._token, index)
        worker = threading.Thread(target=self._start_preview, args=(entry, key),
                                  name='NewPipePlayNow')
        worker.daemon = True
        worker.start()

    # -- live chat -----------------------------------------------------------
    def _start_chat(self, entry, video_id):
        self._chat_id = video_id
        thread = threading.Thread(target=self._chat_loop, args=(entry, video_id),
                                  name='NewPipeLiveChat')
        thread.daemon = True
        thread.start()

    def _stop_chat(self):
        self._chat_id = ''
        self.setProperty('chat', '')
        try:
            self.getControl(_CHAT).reset()
        except Exception:
            pass

    def _chat_running(self, video_id):
        return (self._active and self._chat_id == video_id and
                self._preview_id == video_id)

    def _chat_loop(self, entry, video_id):
        from . import live_chat
        monitor = xbmc.Monitor()
        chat = live_chat.LiveChat(video_id)
        try:
            messages = chat.start()
        except Exception as exc:
            log('NewPipe My YouTube: chat indisponível: {0}'.format(exc))
            return
        if not chat.continuation or not self._chat_running(video_id):
            log('NewPipe My YouTube: este direto não tem chat')
            return
        self.setProperty('chat_title', entry.get('title') or '')
        self.setProperty('chat_header', _t(30227, 'Live chat'))
        try:
            self.getControl(_CHAT).reset()
        except Exception:
            return
        self._add_chat(messages)
        log('NewPipe My YouTube: chat do direto aberto')
        wait, errors = 2.0, 0
        while self._chat_running(video_id) and not monitor.abortRequested():
            # Chat only in the frame: hidden and paused in fullscreen.
            on_screen = self._on_screen() and not self._user_full
            self.setProperty('chat', 'true' if on_screen else '')
            if monitor.waitForAbort(wait if on_screen else 1.0):
                break
            if not on_screen or not self._chat_running(video_id):
                continue
            try:
                messages, wait = chat.poll()
                errors = 0
            except Exception as exc:
                errors += 1
                wait = 5.0
                if errors >= 5:
                    log('NewPipe My YouTube: chat parado: {0}'.format(exc))
                    break
                continue
            if self._chat_running(video_id):
                self._add_chat(messages)
        if self._chat_id == video_id:
            self._stop_chat()

    def _add_chat(self, messages):
        if not messages:
            return
        try:
            control = self.getControl(_CHAT)
        except Exception:
            return
        items = []
        for author, text in messages[-_CHAT_MAX:]:
            text = text if len(text) <= 140 else text[:139] + '…'
            items.append(xbmcgui.ListItem(
                label='[COLOR FFAAAAAA]{0}[/COLOR]  {1}'.format(author, text)))
        control.addItems(items)
        extra = control.size() - _CHAT_MAX
        if extra > 0:
            # Keep the list short: rebuild with the newest messages only.
            keep = [control.getListItem(i).getLabel() for i in range(extra, control.size())]
            control.reset()
            control.addItems([xbmcgui.ListItem(label=label) for label in keep])
        control.selectItem(control.size() - 1)

    def stop_preview(self):
        self._stop_chat()
        with self._preview_lock:
            was = self._preview_id
            self._preview_id = ''
        self.setProperty('previewing', '')
        if was:
            _safe_stop()

    def _orphan_playing(self):
        """A video playing here that no card owns (started for a card the
        person already left)."""
        if self._preview_id or self._want_full or self._user_full:
            return False
        try:
            return xbmc.Player().isPlayingVideo()
        except Exception:
            return False

    def preview_is_playing(self, video_id):
        return self._preview_id == video_id and xbmc.Player().isPlayingVideo()

    # -- content -------------------------------------------------------------
    def _mark_active(self, tab_id):
        bar = self.getControl(_BAR)
        for index in range(bar.size()):
            item = bar.getListItem(index)
            item.setProperty('active', 'true' if item.getProperty('tab') == tab_id else '')
            if item.getProperty('tab') == tab_id:
                bar.selectItem(index)

    def _videos_for(self, tab_id):
        account = youtube_sync.status()
        connected = account.get('connected')
        if tab_id == 'home':
            if not connected:
                return []
            snapshot = storage.youtube_library_updated_at()
            if self.session.get('home'):
                return self.session['home']   # same videos for this whole visit
            home = _lives_first(_fresh_first(clean_videos(
                list(storage.get_youtube_library('home_feed')) +
                list(storage.get_youtube_library('subscription_feed')))))
            self.session.update({'home': home, 'snapshot': snapshot})
            return home
        if tab_id == 'subs':
            source = storage.get_youtube_library('subscription_feed') if connected else []
            return _lives_first(clean_videos(source))
        if tab_id == 'later':
            return clean_videos(list(storage.get_youtube_library('watch_later')) +
                                list(storage.get_watch_later()))
        if tab_id == 'history':
            remote = storage.get_youtube_library('remote_history')
            return clean_videos(remote or storage.get_history())
        if tab_id == 'channels':
            return [{'kind': 'channel', 'url': sub.get('url'), 'title': sub.get('title') or sub.get('url'),
                     'image': sub.get('image') or ''}
                    for sub in storage.get_subscriptions() if sub.get('url')]
        if tab_id == 'playlists':
            seen, result = set(), []
            for entry in (list(storage.get_youtube_library('saved_playlists')) +
                          list(storage.get_bookmarks())):
                url = entry.get('url', '')
                if url and url not in seen:
                    seen.add(url)
                    result.append({'kind': 'playlist', 'url': url,
                                   'title': entry.get('title') or url,
                                   'image': entry.get('image') or ''})
            return result
        return []

    def _show_tab(self, tab_id, position=0):
        if self._preview_id:
            self.stop_preview()
        self._stack = []
        self.tab = tab_id
        self._token += 1
        self._mark_active(tab_id)
        label = next((_t(l, f) for t, l, f, _i, _k in _TABS if t == tab_id), '')
        self.setProperty('section', label)
        if tab_id == 'shorts' and self._shorts is None:
            self._fill([], _t(30222, 'Loading…'))
            token = self._token
            worker = threading.Thread(target=self._load_shorts, args=(token,))
            worker.daemon = True
            worker.start()
            return
        self._snapshot = storage.youtube_library_updated_at()
        entries = self._shorts if tab_id == 'shorts' else self._videos_for(tab_id)
        self._fill(entries, '' if entries else self._empty_message(), position)

    def _open_inside(self, entry):
        """Show a channel's or playlist's videos in the row, inside this
        screen. Back returns to the list it came from."""
        if self._preview_id:
            self.stop_preview()
        index, _e = self._selected_entry()
        self._stack.append((list(self._entries), max(index, 0),
                            self.getProperty('section')))
        self._token += 1
        token = self._token
        title = entry.get('title') or ''
        self.setProperty('section', title)
        self._fill([], _t(30222, 'Loading…'))
        worker = threading.Thread(target=self._load_inside, args=(entry, token),
                                  name='NewPipeInside')
        worker.daemon = True
        worker.start()

    def _load_inside(self, entry, token):
        from . import yt
        url = entry.get('url') or ''
        videos = []
        try:
            if entry.get('kind') == 'playlist':
                source = yt.playlist_videos(url, limit=60) or []
                videos = [_from_listing(e) for e in source]
            else:
                title = entry.get('title') or ''
                lives = []
                try:
                    lives = [_from_listing(e, url, title)
                             for e in (yt.channel_videos(url, tab='streams', limit=10) or [])]
                    lives = [e for e in lives if e and e.get('is_live')]
                except Exception:
                    lives = []
                normal = [_from_listing(e, url, title)
                          for e in (yt.channel_videos(url, tab='videos', limit=40) or [])]
                videos = lives + normal
        except Exception as exc:
            log('NewPipe My YouTube: conteúdo falhou: {0}'.format(exc))
        seen, clean = set(), []
        for video in videos:
            if video and video['video_id'] not in seen:
                seen.add(video['video_id'])
                clean.append(video)
        if token != self._token or not self._active:
            return
        self._fill(clean, '' if clean else _t(30223, 'Nothing here yet'))
        if clean:
            self.setFocusId(_ROW)

    def _back_inside(self):
        if self._preview_id:
            self.stop_preview()
        entries, position, section = self._stack.pop()
        self._token += 1
        self.setProperty('section', section)
        self._fill(entries, '' if entries else self._empty_message(), position)
        self.setFocusId(_ROW if entries else _BAR)

    def _empty_message(self):
        if not youtube_sync.status().get('connected') and self.tab in ('home', 'subs'):
            return _t(30226, 'Connect your YouTube account in Account')
        return _t(30223, 'Nothing here yet')

    def _load_shorts(self, token):
        try:
            entries = [entry[0] if isinstance(entry, tuple) else entry
                       for entry in (self.shorts_loader(40) if self.shorts_loader else [])]
            shorts = []
            for item in entries:
                video_id = str(item.get('url') or '')[-11:]
                if video_id:
                    shorts.append({'video_id': video_id, 'title': item.get('title') or video_id,
                                   'image': item.get('image') or '', 'duration': item.get('duration'),
                                   'channel_title': item.get('channel_title') or ''})
            self._shorts = shorts
        except Exception as exc:
            log('NewPipe My YouTube: Shorts falharam: {0}'.format(exc))
            self._shorts = []
        if token == self._token and self.tab == 'shorts':
            self._fill(self._shorts, '' if self._shorts else _t(30223, 'Nothing here yet'))

    def _fill(self, entries, message='', position=0):
        self._entries = list(entries or [])[:_MAX_VIDEOS]
        row = self.getControl(_ROW)
        row.reset()
        row.addItems([_video_listitem(entry) for entry in self._entries])
        self.setProperty('message', message)
        if self._entries:
            row.selectItem(max(0, min(position, len(self._entries) - 1)))

    # -- input ---------------------------------------------------------------
    def close(self):
        self._active = False
        if self._preview_id:
            self.stop_preview()
        elif not self._user_full and xbmc.Player().isPlayingVideo():
            _safe_stop()   # leaving My YouTube: no video left in the background
        self.setProperty('previewing', '')
        super(MyYouTubeWindow, self).close()

    def onAction(self, action):
        action_id = action.getId()
        if action_id in _ACTION_BACK:
            if self._stack:
                self._back_inside()
                return
            if self.getFocusId() == _BAR:
                self.close()
            else:
                self.setFocusId(_BAR)
            return
        if action_id in _ACTION_CONTEXT and self.getFocusId() == _ROW:
            self._context_menu()

    def onClick(self, control_id):
        if control_id == _ROW:
            index, entry = self._selected_entry()
            if entry is None:
                return
            self.position = index
            if entry.get('kind') in ('channel', 'playlist'):
                self._open_inside(entry)
                return
            if self.preview_is_playing(_video_key(entry)):
                self._go_fullscreen(entry)   # same video: continue fullscreen
            else:
                self._play_now(entry, index)
        elif control_id == _BAR:
            tab_id = self.getControl(_BAR).getSelectedItem().getProperty('tab')
            kind = next((k for t, _l, _f, _i, k in _TABS if t == tab_id), 'videos')
            if kind == 'videos':
                self._show_tab(tab_id)
                if self._entries:
                    self.setFocusId(_ROW)
            elif kind == 'folder':
                self._open_folder(_PLUGIN + '?' + urlencode({'action': _FOLDER_ACTION[tab_id]}))
            else:
                self._account()

    def _open_folder(self, url):
        """Close this screen and open the folder; open_screen() brings My
        YouTube back when the person leaves the folder with Back."""
        if self._preview_id:
            self.stop_preview()
        self.session.update({'tab': self.tab, 'position': self.position,
                             'shorts': self._shorts})
        self.result = ('folder', url)
        self.close()

    def _account(self):
        account = youtube_sync.status()
        if account.get('connected'):
            if xbmcgui.Dialog().yesno('NewPipe MOD', _t(30062, 'Disconnect YouTube account') + '?'):
                self.result = ('run', _PLUGIN + '?action=youtube_disconnect')
                self.close()
        else:
            self._open_folder(_PLUGIN + '?action=youtube_connect')

    def _context_menu(self):
        index, entry = self._selected_entry()
        if entry is None:
            return
        options, actions = [], []
        if entry.get('channel_url'):
            options.append(_t(30026, 'Go to channel'))
            actions.append(('channel', {'kind': 'channel', 'url': entry['channel_url'],
                                        'title': entry.get('channel_title') or ''}))
        options.append(_t(30088, 'Add to Watch Later'))
        actions.append(('later', entry))
        choice = xbmcgui.Dialog().contextmenu(options)
        if choice < 0:
            return
        kind, value = actions[choice]
        if kind == 'later':
            video_id = _video_key(value)
            storage.add_watch_later({
                'video_id': video_id, 'url': video_id, 'title': value.get('title') or video_id,
                'image': value.get('image') or _CARD_URL.format(video_id),
                'channel_url': value.get('channel_url') or '',
                'channel_title': value.get('channel_title') or '',
            })
            xbmcgui.Dialog().notification('NewPipe MOD', _t(30088, 'Add to Watch Later'), time=2500)
        elif kind == 'channel':
            self._open_inside(value)
        else:
            self._open_folder(value)


def _safe_stop():
    """Stop the preview without hanging Kodi: stopping a stream that is still
    opening can block InputStream Adaptive, so wait for the first frame (max
    8 s) before stopping."""
    player = xbmc.Player()
    monitor = xbmc.Monitor()
    for _ in range(32):
        try:
            if not player.isPlaying():
                return
            if player.isPlayingVideo() and player.getTime() > 0:
                break
        except Exception:
            break
        if monitor.waitForAbort(0.25):
            return
    try:
        if player.isPlaying():
            player.stop()
    except Exception:
        pass


_SLOW_STATE = 'my_youtube_slow_hls_v2'


def _remember_slow(video_id):
    ids = [v for v in storage.get_local_state(_SLOW_STATE).get('ids') or [] if v != video_id]
    storage.set_local_state(_SLOW_STATE, {'ids': (ids + [video_id])[-200:]})


def _wait_real_start(seconds):
    """True once picture and sound really run (not just the stream open)."""
    player = xbmc.Player()
    monitor = xbmc.Monitor()
    for _ in range(int(seconds * 4)):
        try:
            if not player.isPlaying():
                return True   # stopped/replaced: nothing to rescue
            # Kodi's clock only advances once picture AND sound run (while
            # the HLS audio is stuck it stays at 0). Player.HasAudio is not
            # usable here: it is only true for music files.
            if player.getTime() >= 1.0:
                return True
        except Exception:
            return True
        if monitor.waitForAbort(0.25):
            return True
    return False


def _wait_video_start(seconds):
    player = xbmc.Player()
    monitor = xbmc.Monitor()
    for _ in range(int(seconds * 4)):
        try:
            if player.isPlayingVideo():
                return True
        except Exception:
            pass
        if monitor.waitForAbort(0.25):
            return False
    return False


# Windows that belong to a folder opened from My YouTube (the folder list,
# fullscreen video and its OSD); any open dialog also counts as still there.
_FOLDER_WINDOWS = (10025, 12005, 12006, 12901)


def _wait_folder_closed(url):
    """Open the folder and wait until the person leaves it with Back.
    Returns True when My YouTube must come back."""
    monitor = xbmc.Monitor()
    xbmc.executebuiltin('ActivateWindow(Videos,{0},return)'.format(url))
    for _ in range(40):   # up to 10 s for the folder to open
        if monitor.waitForAbort(0.25):
            return False
        if xbmcgui.getCurrentWindowId() == 10025:
            break
    else:
        return True
    away = 0
    while not monitor.abortRequested():
        if monitor.waitForAbort(0.25):
            return False
        wid = xbmcgui.getCurrentWindowId()
        if (wid in _FOLDER_WINDOWS or xbmcgui.getCurrentWindowDialogId() != 9999 or
                xbmc.getCondVisibility('Window.IsActive(videos)')):
            away = 0
            continue
        away += 1
        if away >= 2:   # really left the folder (Back to Home)
            return True
    return False


def open_screen(shorts_loader=None, wait_sync=False):
    addon_path = xbmcvfs.translatePath(xbmcaddon.Addon(_ADDON_ID).getAddonInfo('path'))
    session = {}
    result = None
    try:
        while True:
            window = MyYouTubeWindow(skin_layout.window_file(addon_path), addon_path,
                                     'Default', '1080i', shorts_loader=shorts_loader,
                                     session=session, wait_sync=wait_sync)
            if session.get('shorts') is not None:
                window._shorts = session['shorts']
            wait_sync = False
            window.doModal()
            result = window.result
            if window.watcher is not None:
                window.watcher.join(10)
            del window
            if not result or result[0] != 'folder':
                break
            if not _wait_folder_closed(result[1]):
                result = None
                break
            log('NewPipe My YouTube: regresso da pasta')
    finally:
        if session.get('home'):
            try:
                remember_shown(session['home'])
            except Exception:
                pass
    if result and result[0] == 'run':
        xbmc.executebuiltin('RunPlugin({0})'.format(result[1]))
