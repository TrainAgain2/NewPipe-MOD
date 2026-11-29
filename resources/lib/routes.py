# -*- coding: utf-8 -*-
# NewPipe Addon
# Author Twilight0
# SPDX-License-Identifier: GPL-3.0-only
# See LICENSES/GPL-3.0-only for more information.
# All routes registered on urldispatcher; main.py only dispatches.
import os
import re
import threading
import time
import unicodedata
from random import Random, SystemRandom
from urllib.parse import parse_qs, urlencode, urlparse

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from scrapetube import get_search
from tulip import directory, kodi
from tulip.log import log
from urldispatcher import urldispatcher

from . import player as playback
from . import qr_login
from . import random_music as music_radio
from . import storage
from . import yt
from . import youtube_sync
from . import localization
from . import ui
from . import trace_tv


_STATE_PREFIX = 'np:'
# YouTube hqdefault is 480x360 (4:3), which leaves vertical black bars in
# landscape cards. mqdefault is 320x180 (16:9) and exists reliably for videos.
_THUMBNAIL_URL = 'https://i.ytimg.com/vi/{0}/mqdefault.jpg'
# Fanart is used as a full-screen background by Arctic Fuse. maxresdefault is
# YouTube's native 1280x720 frame when it is supplied by the upload, while the
# 320x180 thumbnail above remains the reliable compact-card image.
_FANART_URL = 'https://i.ytimg.com/vi/{0}/maxresdefault.jpg'
# The visible labels are translated by ui.py; the query term itself is converted
# at request time by localization.py according to the content language.
TRENDING_CATEGORIES = [
    ('music', 30160, 'music'),
    ('gaming', 30161, 'gaming'),
    ('news', 30162, 'news'),
    ('movies', 30163, 'movies'),
    ('live', 30164, 'live'),
]
LIVE_CATEGORIES = [
    ('news', 30162, 'news'),
    ('music', 30160, 'music'),
    ('games', 30161, 'gaming'),
    ('sports', 30165, 'sports'),
    ('podcasts', 30166, 'podcasts'),
]
_LEGACY_TRENDING_QUERIES = {
    'Music': 'Música', 'Gaming': 'Jogos', 'News': 'Notícias',
    'Movies': 'Filmes', 'Live': 'Ao vivo',
}
_LEGACY_LIVE_QUERIES = {
    'News': 'Notícias ao vivo', 'Music': 'Música ao vivo',
    'Gaming': 'Jogos ao vivo', 'Sports': 'Esportes ao vivo',
    'Podcasts': 'Podcasts ao vivo',
}
_TRAILER_QUERIES = {
    'pt_dubbed': 'trailer oficial filme dublado em português',
    'pt_subtitled': 'trailer oficial filme legendado em português',
    'en_original': 'official movie trailer',
    'es': 'tráiler oficial película español',
    'ro': 'trailer oficial film română',
}
_TRAILER_SEARCH_SUFFIXES = {
    'pt_dubbed': 'trailer oficial dublado em português',
    'pt_subtitled': 'trailer oficial legendado em português',
    'en_original': 'official movie trailer',
    'es': 'tráiler oficial película español',
    'ro': 'trailer oficial film română',
}
_RANDOM_MUSIC_DISCOVERY_QUERIES = (
    'official music video',
    'new song official video',
    'live acoustic music session',
    'independent artist music video',
    'electronic music official video',
    'music performance official',
)
_RANDOM_MUSIC_REJECTED_TITLE_PARTS = (
    'playlist', ' mix ', ' megamix', '1 hour', '2 hour', '3 hour',
    'relaxing music', 'study music', 'lofi', 'ambient',
)
_SHORTS_MAX_SECONDS = 180


def _text(value, fallback=''):
    """Resolve numeric labels through the selected NewPipe MOD UI language."""
    if isinstance(value, int):
        return ui.text(value, fallback)
    return value or fallback


def _item(entry):
    entry = dict(entry)
    if 'title' in entry:
        entry['title'] = _text(entry['title'], _text(30186, 'Unknown'))
    if isinstance(entry.get('cm'), list):
        fixed = []
        for cm in entry['cm']:
            cm = dict(cm)
            cm['title'] = _text(cm.get('title'), '')
            fixed.append(cm)
        entry['cm'] = fixed
    # A string query is the compact route state handled by main.py. Tulip
    # serializes it as one parameter, then main.py restores its key/value data.
    if 'query' in entry and not isinstance(entry['query'], str):
        entry.pop('query')
    return entry


def _build(items, **kwargs):
    # Mark video rows explicitly. Arctic Fuse uses ``ListItem.DBType=video``
    # to choose the landscape-card layout.
    if kwargs.get('content') == 'videos' and 'mediatype' not in kwargs:
        kwargs['mediatype'] = 'video'
    # Kodi otherwise writes plugin folders to its own disc cache, defeating the
    # fresh public YouTube request even when the add-on's FunctionCache is not
    # used. Every NewPipe navigation view is therefore non-persistent.
    kwargs.setdefault('cacheToDisc', False)
    directory.builder([_item(i) for i in items if i], **kwargs)


def _setting(key, default=''):
    try:
        value = kodi.setting(key)
        return value if value not in (None, '') else default
    except Exception:
        return default


def _limit(default_key='results_per_page', fallback=25):
    try:
        return max(1, int(_setting(default_key, fallback)))
    except (TypeError, ValueError):
        return fallback


def _configured_category(setting_id, categories, fallback):
    """Return the category selected in settings, without showing a dialog."""
    selected = str(_setting(setting_id, '')).strip()
    for identifier, _label, query in categories:
        if selected == identifier:
            return query
    return fallback


def _trailer_query():
    """Return the language-specific trailer query selected in settings."""
    return _TRAILER_QUERIES.get(
        str(_setting('trailer_language', 'en_original')).strip(),
        _TRAILER_QUERIES['en_original'])


def _trailer_search_query(query):
    """Add the configured trailer language/version to a user search."""
    suffix = _TRAILER_SEARCH_SUFFIXES.get(
        str(_setting('trailer_language', 'en_original')).strip(),
        _TRAILER_SEARCH_SUFFIXES['en_original'])
    return '{0} {1}'.format((query or '').strip(), suffix).strip()


def _page_number(page):
    try:
        return max(1, int(page))
    except (TypeError, ValueError):
        return 1


def _state(**params):
    """Encode route parameters through Tulip's supported ``query`` field."""
    values = [(key, str(value)) for key, value in params.items() if value is not None]
    return _STATE_PREFIX + urlencode(values)


def _icon(name):
    try:
        return kodi.addonmedia(name + '.png')
    except Exception:
        return ''


def _account_icon(name, fallback='subscriptions'):
    """Return a dedicated modern YouTube account icon with a safe fallback."""
    return _icon('youtube_{0}_3d'.format(name)) or _icon(fallback)


def _artwork(image):
    """Make list cards use item artwork and deliberately clear fanart."""
    if not image:
        return {'fanart': ''}
    return {
        'icon': image,
        'thumb': image,
        'poster': image,
        'landscape': image,
        'banner': image,
        'fanart': '',
    }


def _video_artwork(image, fanart=''):
    """Expose a YouTube frame as landscape art, never as a poster.

    Arctic Fuse selects landscape video art only when thumb differs from (or
    has no) poster. Do not set icon either: matching icon and fanart would
    cause the skin to reject the landscape candidate.
    """
    if not image:
        return {'fanart': ''}
    return {
        'thumb': image,
        'landscape': image,
        'banner': image,
        'fanart': fanart or image,
    }


def _video_id(url):
    if not url:
        return ''
    if url.startswith('http'):
        query = parse_qs(urlparse(url).query)
        if 'v' in query:
            return query['v'][0]
        tail = url.rstrip('/').rsplit('/', 1)[-1]
        return tail[:11] if len(tail) >= 11 else tail
    return url


def _video_thumbnail(item):
    """Always prefer YouTube's stable per-video thumbnail endpoint."""
    # Shorts supply their own portrait frame thumbnail.  Do not replace it
    # with hqdefault.jpg, which is a landscape crop and hides the actual reel.
    if item.get('is_short') and item.get('image'):
        return item.get('image')
    video_id = _video_id(item.get('url', ''))
    if video_id:
        return _THUMBNAIL_URL.format(video_id)
    return item.get('image', '')


def _video_fanart(item):
    """Return the high-resolution YouTube backdrop for a video card."""

    video_id = _video_id(item.get('url', ''))
    if video_id:
        return _FANART_URL.format(video_id)
    return item.get('image', '')


def _route_folder(title, action, image='', **params):
    return {
        'title': title,
        'action': action,
        'query': _state(**params),
        'image': image or _icon('search'),
        'artwork': _artwork(image or _icon('search')),
        'fanart': '',
        'isFolder': 'True',
        'isPlayable': 'False',
    }


def _next_page(action, current_page, **params):
    next_params = dict(params)
    next_params['page'] = _page_number(current_page) + 1
    return _route_folder(
        '{0} {1}'.format(_text(30034, 'Next page'), next_params['page']),
        action,
        _icon('next'),
        **next_params
    )


def _entry_video(entry):
    """Return the video dictionary from a NewPipe listing entry."""
    if isinstance(entry, (tuple, list)):
        return entry[0] if entry else {}
    return entry if isinstance(entry, dict) else {}


def _random_music_enabled():
    return str(_setting('random_music_autoplay', 'true')).lower() != 'false'


_MUSIC_EXCLUSIONS = (
    'trailer', 'teaser', 'film clip', 'movie clip', 'episode',
    'documentary', 'gameplay', 'walkthrough',
)


def _music_text(value):
    """Fold YouTube's varied Unicode whitespace before music matching."""
    return re.sub(r'\s+', ' ', unicodedata.normalize(
        'NFKC', str(value or '')).casefold()).strip()


def _music_excluded(item):
    item = item or {}
    return bool(item.get('is_live')) or any(
        token in _music_text(item.get('title', '')) for token in _MUSIC_EXCLUSIONS)


def _is_music_video(item, search_hint=''):
    """Conservatively identify music cards outside the dedicated music folder.

    YouTube search does not expose a reliable public category field through
    Scrapetube. Use clear music-specific metadata in title/query instead of
    making every ordinary video a radio item. Trailers and live streams always
    remain ordinary playback.
    """
    item = item or {}
    if _music_excluded(item):
        return False
    # YouTube commonly inserts a non-breaking space in labels such as
    # "Official Video". Normalize every Unicode whitespace variant before
    # matching; otherwise those clearly musical cards incorrectly use action
    # ``play`` and never arm the Random music session.
    title = _music_text(item.get('title', ''))
    hint = _music_text(search_hint)
    text = '{0} {1}'.format(title, hint)
    # Artist - Track (Video) is YouTube's normal music-video title format.
    # It covers catalogue clips which do not include "Official" or "Music"
    # in their title (for example Modern Talking - Geronimo's Cadillac).
    if re.search(r'\s[-–—]\s.+\(\s*(?:official\s+)?(?:music\s+)?video\s*\)', title):
        return True
    markers = (
        'music video', 'official video', 'official audio', 'official lyric',
        'lyric video', 'lyrics', 'audio oficial', 'vídeo musical',
        'video musical', 'música', 'musica', 'canción', 'cancion', 'song',
        'bachata', 'reggaeton', 'reggaetón', 'salsa', 'merengue', 'remix',
        'mix ', ' mix', 'dj set', 'album completo', 'full album',
    )
    return any(marker in text for marker in markers)


def _save_music_pool(source, predicate):
    """Save only candidate music cards for a future native Kodi playlist."""
    candidates = []
    for entry in source:
        item = _entry_video(entry)
        try:
            included = bool(predicate(entry))
        except Exception:
            included = False
        if included and item:
            candidates.append({
                'url': _video_id(item.get('url', '')),
                'title': item.get('title', ''),
                'image': _video_thumbnail(item),
            })
    music_radio.save_pool(candidates)


def _build_paged(fetch, item_builder, action, route_params=None, page=1, content='videos',
                 music_filter=None):
    """Build one page of results, loading one extra item to detect a next page."""
    page = _page_number(page)
    per_page = _limit()
    requested = page * per_page + 1
    try:
        source = list(fetch(requested) or [])
    except Exception as exc:
        log('NewPipe page {0} failed: {1}'.format(page, exc))
        source = []

    if music_filter and _random_music_enabled():
        _save_music_pool(source, music_filter)

    xbmc.log('[NewPipePagina] pagina={0} setare={1} cerut={2} primit={3}'.format(
        page, per_page, requested, len(source)), xbmc.LOGINFO)

    start = (page - 1) * per_page
    end = start + per_page
    items = [item_builder(entry) for entry in source[start:end]]
    if len(source) > end:
        items.append(_next_page(action, page, **(route_params or {})))
    _build(items, content=content)


def _channel_cm(channel_url, channel_title=''):
    if not channel_url:
        return []
    return [{
        'title': 30026,
        'query': {'action': 'channel', 'url': channel_url, 'title': channel_title or ''},
    }]


def _video_item(item, channel_url='', channel_title='', profile='default', music_random=False):
    video_id = _video_id(item.get('url', ''))
    title = item.get('title') or _text(30186, 'Unknown')
    if item.get('is_live'):
        title = '[LIVE] ' + title
    cm = _channel_cm(channel_url, channel_title)
    if video_id:
        cm.append({
            'title': 30088,
            'query': {
                'action': 'watch_later_add',
                'url': video_id,
                'title': title,
                'image': _video_thumbnail(item),
                'channel_url': channel_url or '',
                'channel_title': channel_title or '',
            },
        })
    if channel_url:
        known = any(s.get('url') == channel_url for s in storage.get_subscriptions())
        cm.append({
            'title': 30015 if known else 30013,
            'query': {'action': 'unsubscribe' if known else 'subscribe',
                      'url': channel_url, 'title': channel_title or ''},
        })
    image = _video_thumbnail(item)
    fanart = _video_fanart(item)
    entry = {
        'title': title,
        # A dedicated action, instead of a nested query flag, is necessary on
        # Android Kodi/skin combinations that resolve a playable row without
        # retaining its ``query`` field.
        'action': 'random_music_play' if music_random else 'play',
        'url': video_id,
        'image': image,
        # Video cards are landscape artwork. No poster is sent: forcing a
        # 16:9 YouTube image into poster is what creates black side bars in
        # Arctic Fuse's wide-card view.
        'artwork': _video_artwork(image, fanart),
        'fanart': fanart,
        'duration': item.get('duration') or 0,
        # Music cards remain normal playable video cards. The radio session is
        # armed by its route and the first stream is resolved through this same
        # click, so Kodi never falls back to a folder/search window.
        'isFolder': 'False',
        'isPlayable': 'True',
        'cm': cm,
    }
    if profile != 'default':
        entry['query'] = _state(profile=profile)
    return entry


def _channel_thumb(item):
    try:
        thumbs = item.get('thumbnail', {}).get('thumbnails') or []
        return thumbs[-1].get('url', '') if thumbs else ''
    except (AttributeError, IndexError):
        return ''


def _channel_title(item):
    title = item.get('title', '')
    if isinstance(title, dict):
        return title.get('simpleText') or ''
    return title if isinstance(title, str) else ''


def _channel_id(item):
    return item.get('channelId') or item.get('browseId') or ''


@urldispatcher.register('root')
def root():
    _build([
        {'title': 30001, 'action': 'search', 'icon': _icon('search'), 'image': _icon('search'),
         'isFolder': 'True', 'isPlayable': 'False'},
        {'title': 30025, 'action': 'trending', 'icon': _icon('trending'), 'image': _icon('trending'),
         'isFolder': 'True', 'isPlayable': 'False'},
        {'title': 30017, 'action': 'shorts', 'icon': _icon('shorts'), 'image': _icon('shorts'),
         'isFolder': 'True', 'isPlayable': 'False'},
        {'title': 30191, 'action': 'random_music', 'icon': _icon('music'), 'image': _icon('music'),
         'isFolder': 'True', 'isPlayable': 'False'},
        {'title': 30018, 'action': 'live', 'icon': _icon('live'), 'image': _icon('live'),
         'isFolder': 'True', 'isPlayable': 'False'},
        {'title': 30211, 'action': 'trace_tv', 'icon': _icon('trace_tv2'), 'image': _icon('trace_tv2'),
         'isFolder': 'True', 'isPlayable': 'False'},
        {'title': 30051, 'action': 'trailers', 'icon': _icon('trailers'), 'image': _icon('trailers'),
         'isFolder': 'True', 'isPlayable': 'False'},
        # My YouTube opens its own YouTube-style screen (not a folder list).
        {'title': 30084, 'action': 'my_youtube', 'icon': _icon('subscriptions'),
         'image': _icon('subscriptions'), 'isFolder': 'False', 'isPlayable': 'False'},
        {'title': 30005, 'action': 'open_settings', 'icon': _icon('settings'), 'image': _icon('settings'),
         'isFolder': 'False', 'isPlayable': 'False'},
    ])


@urldispatcher.register('open_settings')
def open_settings():
    kodi.openSettings()


@urldispatcher.register('search', kwargs=['query'])
def search(query=None):
    if not query:
        history = [{
            'title': 30006, 'action': 'search_input', 'icon': _icon('search'), 'image': _icon('search'),
            'isFolder': 'True', 'isPlayable': 'False',
        }]
        history += [
            {'title': q, 'action': 'search_results', 'url': q, 'isFolder': 'True', 'isPlayable': 'False',
             'cm': [{'title': 30008, 'query': {'action': 'forget_search', 'url': q}}]}
            for q in storage.get_searches()
        ]
        _build(history)
        return
    search_results(query)


@urldispatcher.register('search_input')
def search_input():
    query = kodi.dialog.input(heading=_text(30001, 'Search'))
    if query:
        storage.add_search(query)
        search_results(query)
    else:
        kodi.close_all()


@urldispatcher.register('clear_searches')
def clear_searches():
    storage.clear_searches()
    kodi.refresh()


@urldispatcher.register('clear_cache')
def clear_cache():
    from .constants import reset_cache
    ok = bool(reset_cache())
    kodi.infoDialog(_text(30032 if ok else 30033))
    kodi.refresh()


@urldispatcher.register('trending', kwargs=['query', 'page'])
def trending(query=None, page=1):
    if not query:
        query = _configured_category(
            'trending_category', TRENDING_CATEGORIES, 'music')
    else:
        # Links made with version 1.0.2 must not preserve the old global
        # English query after this localized-category update.
        query = _LEGACY_TRENDING_QUERIES.get(query, query)
    music_context = str(query).strip().lower() == 'music' and _random_music_enabled()
    query = localization.category_query(query)
    _build_paged(
        lambda limit: yt.fresh_trending_videos(query, limit=limit),
        lambda entry: _video_item(*entry, music_random=music_context),
        'trending',
        {'query': query},
        page=page,
        music_filter=(lambda entry: music_context),
    )


@urldispatcher.register('random_music', kwargs=['page'])
def random_music(page=1):
    """Show a rotating discovery mix, deliberately independent of Trending."""
    page = _page_number(page)
    per_page = _limit()
    requested = max(page * per_page + 1, 60)
    try:
        source = _random_music_discovery_results(requested)
    except Exception as exc:
        log('NewPipe random music failed: {0}'.format(exc))
        source = []
    music_radio.save_pool([
        {'url': _video_id(entry[0].get('url', '')),
         'title': entry[0].get('title', ''),
         'image': _video_thumbnail(entry[0])}
        for entry in source if entry and entry[0]
    ])
    start = (page - 1) * per_page
    end = start + per_page
    items = [_video_item(*entry, music_random=True) for entry in source[start:end]]
    if len(source) > end:
        items.append(_next_page('random_music', page))
    _build(items, content='videos')


def _normalised_music_title(item):
    """Return a comparison key that prevents duplicate songs in one pool."""
    title = str((item or {}).get('title') or '')
    title = unicodedata.normalize('NFKD', title).encode('ascii', 'ignore').decode('ascii')
    title = re.sub(r'[^a-z0-9]+', ' ', title.lower())
    return ' '.join(title.split())


def _random_music_discovery_results(requested):
    """Build a fresh discovery pool from ordinary music search.

    Trending uses a separate endpoint and regional category query. This source
    combines official videos and live sessions, rejects long compilation/spam
    results, then removes duplicate IDs and matching titles before shuffling.
    """
    requested = max(1, int(requested or 1))
    batch_size = max(25, (requested + 2) // 3)
    randomizer = SystemRandom()
    seed = randomizer.randrange(0, 2 ** 63)
    offset = randomizer.randrange(len(_RANDOM_MUSIC_DISCOVERY_QUERIES))
    query_count = min(
        len(_RANDOM_MUSIC_DISCOVERY_QUERIES),
        max(3, (requested + batch_size - 1) // batch_size))
    source = []
    seen_ids = set()
    seen_titles = set()

    for index in range(query_count):
        query = _RANDOM_MUSIC_DISCOVERY_QUERIES[
            (offset + index) % len(_RANDOM_MUSIC_DISCOVERY_QUERIES)]
        for entry in yt.fresh_search_videos(query, limit=batch_size, sort='upload_date') or []:
            if not entry or not isinstance(entry[0], dict):
                continue
            item = entry[0]
            video_id = _video_id(item.get('url', ''))
            title_key = _normalised_music_title(item)
            rejected = any(
                part in (' ' + title_key + ' ')
                for part in _RANDOM_MUSIC_REJECTED_TITLE_PARTS)
            if (not video_id or not title_key or video_id in seen_ids or
                    title_key in seen_titles or rejected):
                continue
            seen_ids.add(video_id)
            seen_titles.add(title_key)
            source.append(entry)

    # Each opening receives an independent shuffled mix.  The search calls
    # above are also deliberately uncached, so newly uploaded tracks can
    # appear without waiting for a timed rotation.
    Random(seed).shuffle(source)
    return source


def _live_results(query, limit, base_query=None):
    """Only streams broadcasting right now; never fall back to recordings."""
    try:
        items = yt.fresh_live_videos(query, limit=limit)
    except Exception as exc:
        log('NewPipe live search failed: {0}'.format(exc))
        items = []
    if not items and base_query and base_query != query:
        # The live filter already limits results to live streams, so the
        # bare category (without the "ao vivo" suffix) widens the pool.
        try:
            items = yt.fresh_live_videos(base_query, limit=limit)
        except Exception as exc:
            log('NewPipe live search failed: {0}'.format(exc))
            items = []
    return items


def _shorts_results(limit):
    """Return genuine reel items from the public YouTube Shorts surface."""
    candidates = yt.fresh_shorts_videos(limit=limit) or []
    result = []
    seen = set()
    for entry in candidates:
        item = _entry_video(entry)
        video_id = _video_id(item.get('url', ''))
        try:
            duration = int(item.get('duration') or 0)
        except (TypeError, ValueError):
            duration = 0
        # The source is exclusively reelWatchEndpoint content. Preserve the
        # defensive length cap in case YouTube injects a non-Short card later.
        if (not video_id or video_id in seen or item.get('is_live') or
                duration > _SHORTS_MAX_SECONDS):
            continue
        seen.add(video_id)
        result.append(entry)
        if len(result) >= limit:
            break
    return result


@urldispatcher.register('shorts', kwargs=['page'])
def shorts(page=1):
    """Browse short-form YouTube clips from the new main-menu section."""
    _build_paged(
        _shorts_results,
        lambda entry: _video_item(*entry),
        'shorts',
        page=page,
    )


@urldispatcher.register('live', kwargs=['query', 'page'])
def live(query=None, page=1):
    if not query:
        query = _configured_category(
            'live_category', LIVE_CATEGORIES, 'news')
    else:
        query = _LEGACY_LIVE_QUERIES.get(query, query)
    # Category ids become "<term> <live word> <country>" in the language of
    # the Live country chosen in settings; free text stays untouched.
    base_query = localization.live_query(query, with_suffix=False)
    query = localization.live_query(query)
    _build_paged(
        lambda limit: _live_results(query, limit, base_query),
        lambda entry: _video_item(*entry),
        'live',
        {'query': query},
        page=page,
    )


@urldispatcher.register('trace_tv')
def trace_tv_menu():
    """List the Trace live music channels."""
    items = []
    for channel_id, label, logo, _urls in trace_tv.CHANNELS:
        image = _icon(logo)
        items.append({
            'title': label,
            'action': 'trace_play',
            'url': channel_id,
            'icon': image,
            'image': image,
            'artwork': _artwork(image),
            'fanart': '',
            'plot': _text(30212, 'Live music channel'),
            'isFolder': 'False',
            'isPlayable': 'True',
        })
    _build(items, content='videos')


@urldispatcher.register('trace_play', kwargs=['url'])
def trace_play(url):
    entry = trace_tv.channel(url)
    stream = trace_tv.stream_url(url)
    if not entry or not stream:
        from tulip.init import syshandle
        kodi.resolve(syshandle, False, xbmcgui.ListItem())
        return
    image = _icon(entry[2])
    # InputStream Adaptive opens only the one quality it plays. Kodi's native
    # HLS reader probes every variant of the master playlist first, which made
    # Trace Latina/Brasil take 6-12 s to show the first frame.
    use_adaptive = playback._inputstream_adaptive_available()
    directory.resolve(
        stream,
        meta={'title': entry[1], 'mediatype': 'video'},
        icon={'icon': image, 'thumb': image, 'poster': image},
        headers={'User-Agent': trace_tv.USER_AGENT},
        dash=use_adaptive,
        manifest_type='hls' if use_adaptive else None,
        inputstream_type='adaptive',
        mimetype='application/x-mpegURL' if use_adaptive else 'application/vnd.apple.mpegurl',
        inputstream_properties=playback._inputstream_quality_properties(1080) if use_adaptive else None,
        # Tulip's live flag adds a YouTube-only DASH update parameter
        # (&start_seq=...) that would corrupt these plain HLS addresses.
        live=not use_adaptive,
    )


@urldispatcher.register('trailers', kwargs=['page'])
def trailers(page=1):
    """List trailers in the configured language without a selection dialog."""
    query = _trailer_query()
    _build_paged(
        lambda limit: yt.fresh_trailer_videos(query, limit=limit),
        lambda entry: _video_item(*entry, profile='trailer'),
        'trailers',
        page=page,
    )


@urldispatcher.register('forget_search', kwargs=['url'])
def forget_search(url):
    storage.remove_search(url)
    kodi.refresh()


def _list_channels(query, page=1):
    # This route calls Scrapetube directly, so initialize the same explicit
    # NewPipe-style ``hl``/``gl`` content locale used by the yt adapter.
    yt.configure()

    def make_item(raw):
        channel_id = _channel_id(raw)
        if not channel_id:
            return None
        url = 'https://www.youtube.com/channel/' + channel_id
        title = _channel_title(raw) or channel_id
        image = _channel_thumb(raw)
        return {
            'title': title,
            'action': 'channel',
            'query': _state(url=url, title=title),
            'image': image,
            'artwork': _artwork(image),
            'fanart': '',
            'isFolder': 'True',
            'isPlayable': 'False',
            'cm': [{'title': 30013, 'query': {'action': 'subscribe', 'url': url, 'title': title}}],
        }

    _build_paged(
        lambda limit: get_search(query, limit=limit, sleep=0, results_type='channel'),
        make_item,
        'search_results',
        {'url': query, 'kind': 'channel'},
        page=page,
    )


def _list_playlist_results(query, page=1):
    _build_paged(
        lambda limit: yt.search_playlists(query, limit=limit),
        _playlist_item,
        'search_results',
        {'url': query, 'kind': 'playlist'},
        page=page,
    )


@urldispatcher.register('search_results', kwargs=['url', 'kind', 'page'])
def search_results(url, kind=None, page=1):
    if kind not in ('video', 'channel', 'playlist', 'trailer'):
        kinds = [_text(30010), _text(30011), _text(30012), _text(30051)]
        choice = kodi.selectDialog(kinds, heading=_text(30001, 'Search'))
        if choice < 0:
            kodi.close_all()
            return
        kind = ('video', 'channel', 'playlist', 'trailer')[choice]

    storage.add_search(url)
    if kind == 'channel':
        _list_channels(url, page=page)
    elif kind == 'playlist':
        _list_playlist_results(url, page=page)
    elif kind == 'trailer':
        trailer_query = _trailer_search_query(url)
        _build_paged(
            lambda limit: yt.fresh_trailer_videos(trailer_query, limit=limit),
            lambda entry: _video_item(*entry, profile='trailer'),
            'search_results',
            {'url': url, 'kind': 'trailer'},
            page=page,
        )
    else:
        music_search = {'active': False}

        def fetch_search(limit):
            results = list(yt.search_videos(url, limit=limit) or [])
            # Searches for artists often contain plain ``Artist - Track
            # (Video)`` catalogue titles. Once two clear music cards are
            # found, make the remaining non-trailer results part of the same
            # Random music session instead of leaving the selected track as a
            # one-off video that returns to the search-type menu.
            clear_music_cards = sum(
                1 for entry in results
                if _is_music_video(_entry_video(entry), search_hint=url)
            )
            music_search['active'] = clear_music_cards >= 2
            return results

        def is_music_result(entry):
            item = _entry_video(entry)
            if not _random_music_enabled() or _music_excluded(item):
                return False
            return music_search['active'] or _is_music_video(item, search_hint=url)

        _build_paged(
            fetch_search,
            lambda entry: _video_item(*entry, music_random=is_music_result(entry)),
            'search_results',
            {'url': url, 'kind': 'video'},
            page=page,
            music_filter=is_music_result,
        )


def _playlist_item(item):
    title = item.get('title') or 'Untitled playlist'
    url = item.get('url', '')
    marked = any(mark.get('url') == url for mark in storage.get_bookmarks())
    image = item.get('image', '')
    return {
        'title': title,
        'action': 'playlist',
        'query': _state(url=url),
        'image': image,
        'artwork': _artwork(image),
        'fanart': '',
        'isFolder': 'True',
        'isPlayable': 'False',
        'cm': [{
            'title': 30029 if marked else 30028,
            'query': {'action': 'unbookmark' if marked else 'bookmark',
                      'url': url, 'title': title, 'image': image},
        }],
    }


@urldispatcher.register('channel', kwargs=['url', 'title'])
def channel(url, title=''):
    subscriptions = storage.get_subscriptions()
    known = next((sub for sub in subscriptions if sub.get('url') == url), None)
    name = title or (known.get('title') if known else '') or url
    toggle = {'title': 30015, 'query': {'action': 'unsubscribe', 'url': url}} if known else \
        {'title': 30013, 'query': {'action': 'subscribe', 'url': url, 'title': name}}
    _build([
        _route_folder(30016, 'channel_videos', _icon('search'), url=url, tab='videos'),
        _route_folder(30017, 'channel_videos', _icon('search'), url=url, tab='shorts'),
        _route_folder(30018, 'channel_videos', _icon('live'), url=url, tab='streams'),
        _route_folder(30012, 'channel_playlists', _icon('bookmarks'), url=url),
        dict(toggle, action='unsubscribe' if known else 'subscribe', isFolder='False', isPlayable='False'),
    ])


@urldispatcher.register('channel_videos', kwargs=['url', 'tab', 'page', 'query'])
def channel_videos(url, tab='videos', page=1, query=None):
    # ``query`` keeps links made by pre-pagination NewPipe builds working.
    tab = query or tab or 'videos'
    subscriptions = storage.get_subscriptions()
    known = next((sub for sub in subscriptions if sub.get('url') == url), None)

    def is_music_result(entry):
        return _random_music_enabled() and _is_music_video(_entry_video(entry))

    _build_paged(
        lambda limit: yt.channel_videos(url, tab=tab, limit=limit),
        lambda video: _video_item(video, channel_url=url,
                                  channel_title=known.get('title') if known else '',
                                  music_random=is_music_result(video)),
        'channel_videos',
        {'url': url, 'tab': tab},
        page=page,
        music_filter=is_music_result,
    )


@urldispatcher.register('channel_playlists', kwargs=['url', 'page'])
def channel_playlists(url, page=1):
    _build_paged(
        lambda limit: yt.channel_playlists(url, limit=limit),
        _playlist_item,
        'channel_playlists',
        {'url': url},
        page=page,
    )


@urldispatcher.register('playlist', kwargs=['url', 'page'])
def playlist(url, page=1):
    def is_music_result(entry):
        return _random_music_enabled() and _is_music_video(_entry_video(entry))

    _build_paged(
        lambda limit: yt.playlist_videos(url, limit=limit),
        lambda entry: _video_item(entry, music_random=is_music_result(entry)),
        'playlist',
        {'url': url},
        page=page,
        music_filter=is_music_result,
    )


@urldispatcher.register('subscribe', kwargs=['url', 'title'])
def subscribe(url, title=''):
    storage.subscribe(title or url, url)
    kodi.infoDialog(kodi.i18n(30014))
    kodi.refresh()


@urldispatcher.register('unsubscribe', kwargs=['url'])
def unsubscribe(url):
    storage.unsubscribe(url)
    kodi.refresh()


@urldispatcher.register('bookmark', kwargs=['url', 'title', 'image'])
def bookmark(url, title='', image=''):
    storage.bookmark(title or url, url, image)
    kodi.infoDialog(kodi.i18n(30030))
    kodi.refresh()


@urldispatcher.register('unbookmark', kwargs=['url'])
def unbookmark(url):
    storage.unbookmark(url)
    kodi.refresh()


@urldispatcher.register('bookmarks', kwargs=['page'])
def bookmarks(page=1):
    _build_paged(
        lambda limit: storage.get_bookmarks(),
        _playlist_item,
        'bookmarks',
        page=page,
    )


# The account snapshot is refreshed by the background service, never while a
# folder is opening. Entering any My YouTube folder with a snapshot older than
# this asks the service for a silent refresh; it then reloads the open folder.
_ACCOUNT_REFRESH_AFTER = 10 * 60


def _request_account_refresh(account=None, max_age=None):
    try:
        account = account if account is not None else youtube_sync.status()
        if not account.get('connected') or account.get('pending'):
            return
        age = int(time.time()) - storage.youtube_library_updated_at()
        # Snapshots saved before 1.4.64 have no Home feed yet.
        limit = _ACCOUNT_REFRESH_AFTER if max_age is None else max_age
        # Language/country changed in the settings: fetch the titles again.
        locale_changed = storage.youtube_library_locale() != localization.cache_key()
        if locale_changed or age >= limit or not storage.get_youtube_library('home_feed'):
            storage.request_youtube_sync()
            log('NewPipe My YouTube: cópia com {0}s; atualização pedida ao serviço'.format(age))
            return True
    except Exception as exc:
        log('NewPipe My YouTube: pedido de atualização falhou: {0}'.format(exc))
    return False


# My YouTube opens like the YouTube app: the Home videos come first and the
# sections (Shorts, Subscriptions, Library...) sit at the bottom of the list.
_MY_YOUTUBE_MAX_VIDEOS = 100


def _my_youtube_sections(account):
    sections = [
        _route_folder(30085, 'subscription_feed', _icon('feed')),
        _route_folder(30083, 'subscription_channels', _icon('subscriptions')),
        _route_folder(30086, 'watch_later', _icon('bookmarks')),
        _route_folder(30087, 'saved_playlists', _icon('bookmarks')),
        _route_folder(30004, 'account_history', _icon('history')),
    ]
    if account.get('pending'):
        sections.append({
            'title': 30064, 'action': 'youtube_connect', 'image': _account_icon('wait'),
            'artwork': _artwork(_account_icon('wait')), 'isFolder': 'True', 'isPlayable': 'False',
        })
    elif not account.get('connected'):
        sections.append({
            'title': 30060, 'action': 'youtube_connect', 'image': _account_icon('connect'),
            'artwork': _artwork(_account_icon('connect')), 'isFolder': 'True', 'isPlayable': 'False',
        })
    else:
        sections.append({
            'title': 30062, 'action': 'youtube_disconnect', 'image': _account_icon('cancel', 'history'),
            'artwork': _artwork(_account_icon('cancel', 'history')), 'isFolder': 'False', 'isPlayable': 'False',
        })
    return sections


@urldispatcher.register('my_youtube')
def my_youtube():
    """YouTube-app style screen: preview, video row and bottom section bar."""
    from . import my_youtube as screen
    # Every opening asks for fresh recommendations (at most once a minute);
    # the screen reloads itself when they arrive.
    wait = _request_account_refresh(max_age=60)
    try:
        screen.open_screen(shorts_loader=_shorts_results, wait_sync=wait)
    except Exception as exc:
        log('NewPipe My YouTube screen failed, using folder view: {0}'.format(exc))
        xbmc.executebuiltin('ActivateWindow(Videos,plugin://plugin.video.newpipe/?action=subscriptions,return)')


@urldispatcher.register('subscriptions')
def subscriptions():
    account = youtube_sync.status()
    _request_account_refresh(account)
    # Folder fallback of the My YouTube screen: sections only.
    _build(_my_youtube_sections(account), content='files')


def _subscription_channel_item(sub):
    image = sub.get('image') or _icon('subscriptions')
    return {
        'title': sub.get('title') or sub.get('url'), 'action': 'channel', 'url': sub.get('url'),
        'image': image, 'artwork': _artwork(image), 'fanart': '',
        'isFolder': 'True', 'isPlayable': 'False',
        'cm': [{'title': 30015, 'query': {'action': 'unsubscribe', 'url': sub.get('url')}}],
    }


@urldispatcher.register('subscription_channels', kwargs=['page'])
def subscription_channels(page=1):
    """List the imported/local channel cards in their own NewPipe MOD-style folder."""
    _request_account_refresh()
    _build_paged(
        lambda limit: storage.get_subscriptions(),
        _subscription_channel_item,
        'subscription_channels',
        page=page,
        content='videos',
    )


def _account_video_item(entry, remove_watch_later=False, profile='default'):
    item = _video_item(
        entry,
        entry.get('channel_url', ''),
        entry.get('channel_title', ''), profile=profile,
    )
    if remove_watch_later:
        item['cm'] = [menu for menu in item.get('cm', [])
                      if menu.get('query', {}).get('action') != 'watch_later_add']
        item['cm'].append({
            'title': 30089,
            'query': {'action': 'watch_later_remove',
                      'url': entry.get('video_id') or entry.get('url', '')},
        })
    return item


@urldispatcher.register('subscription_feed', kwargs=['page'])
def subscription_feed(page=1):
    """Display the saved authenticated TV feed, with a local-feed fallback."""
    _request_account_refresh()
    source = storage.get_youtube_library('subscription_feed')
    if not source:
        # Existing manual channel subscriptions still work without a TV login.
        feed(page)
        return
    _build_paged(
        lambda limit: source,
        lambda entry: _account_video_item(entry, profile='subscription'),
        'subscription_feed',
        page=page,
    )


def _unique_videos(*collections):
    found = {}
    for collection in collections:
        for entry in collection or []:
            video_id = entry.get('video_id') or entry.get('url') or ''
            if video_id and video_id not in found:
                found[video_id] = dict(entry)
    return list(found.values())


@urldispatcher.register('watch_later', kwargs=['page'])
def watch_later(page=1):
    """Account Watch Later snapshot plus the private local fallback list."""
    _request_account_refresh()
    source = _unique_videos(
        storage.get_youtube_library('watch_later'), storage.get_watch_later())
    _build_paged(
        lambda limit: source,
        lambda entry: _account_video_item(entry, remove_watch_later=True),
        'watch_later',
        page=page,
    )


@urldispatcher.register('watch_later_add', kwargs=['url', 'title', 'image', 'channel_url', 'channel_title'])
def watch_later_add(url, title='', image='', channel_url='', channel_title=''):
    video_id = _video_id(url)
    storage.add_watch_later({
        'video_id': video_id,
        'url': video_id,
        'title': title or video_id,
        'image': image or _THUMBNAIL_URL.format(video_id),
        'channel_url': channel_url,
        'channel_title': channel_title,
    })
    kodi.infoDialog(_text(30088, 'Add to Watch Later'))
    kodi.refresh()


@urldispatcher.register('watch_later_remove', kwargs=['url'])
def watch_later_remove(url):
    storage.remove_watch_later(_video_id(url))
    kodi.refresh()


@urldispatcher.register('saved_playlists', kwargs=['page'])
def saved_playlists(page=1):
    """Saved account playlists followed by the old local bookmark list."""
    _request_account_refresh()
    remote = storage.get_youtube_library('saved_playlists')
    local = storage.get_bookmarks()
    seen = set()
    source = []
    for entry in list(remote) + list(local):
        url = entry.get('url', '')
        if url and url not in seen:
            seen.add(url)
            source.append(entry)
    _build_paged(lambda limit: source, _playlist_item, 'saved_playlists', page=page)


@urldispatcher.register('account_history', kwargs=['page'])
def account_history(page=1):
    """Use the account-history snapshot when present; retain local history offline."""
    _request_account_refresh()
    source = storage.get_youtube_library('remote_history')
    if not source:
        history(page)
        return
    _build_paged(lambda limit: source, _account_video_item, 'account_history', page=page)


@urldispatcher.register('youtube_connect')
def youtube_connect():
    existing = youtube_sync.status()
    if existing.get('pending'):
        _open_youtube_activation_panel()
        return
    elif existing.get('connected'):
        kodi.infoDialog(_text(30079, 'YouTube account is already connected'))
        return
    else:
        try:
            pending = youtube_sync.start_device_link()
        except Exception as exc:
            kodi.text_viewer(_text(30060, 'Connect YouTube account'),
                             '{0}\n\n{1}'.format(_text(30067, 'Connection setup failed'), exc))
            return
    _open_youtube_activation_panel()


@urldispatcher.register('youtube_new_code')
def youtube_new_code():
    """Discard an old device code and open the refreshed QR panel."""
    youtube_sync.cancel_device_link()
    try:
        youtube_sync.start_device_link()
    except Exception as exc:
        kodi.text_viewer(_text(30060, 'Connect YouTube account'),
                         '{0}\n\n{1}'.format(
                             _text(30067, 'Connection setup failed'), exc))
        return
    _open_youtube_activation_panel()


@urldispatcher.register('youtube_login_menu')
def youtube_login_menu():
    """Keep compatibility with old URLs while opening the QR panel."""
    _open_youtube_activation_panel()


def _format_activation_time(pending):
    """Show the true YouTube code lifetime as a compact MM:SS countdown."""
    try:
        seconds = max(0, int(pending.get('expires_at', 0)) - int(time.time()))
    except (AttributeError, TypeError, ValueError):
        seconds = 0
    return '{0:02d}:{1:02d}'.format(seconds // 60, seconds % 60)


class _YouTubeActivationDialog(xbmcgui.WindowXMLDialog):
    """Skin-backed panel with a deterministic background/QR/control order."""

    _CLOSE_ACTIONS = (9, 10, 51, 92, 216)
    _SELECT_ACTIONS = (7,)

    def __init__(self, *args, **kwargs):
        self._active = True
        self._pending = kwargs.pop('pending', {}) or {}
        self._qr_path = kwargs.pop('qr_path', '') or ''
        self._fanart_path = kwargs.pop('fanart_path', '') or ''
        super(_YouTubeActivationDialog, self).__init__(*args, **kwargs)

    def onInit(self):
        """Controls exist only here; set all dynamic artwork after creation."""
        self._set_pending(self._pending, self._qr_path)
        try:
            self.getControl(100).setImage(self._fanart_path)
            self.getControl(105).setLabel(_text(
                30208, 'Scan the QR with your phone, or open yt.be/activate and enter the code shown below.'))
            self.getControl(106).setLabel(_text(
                30198, 'YouTube authorization is checked automatically. Sync starts as soon as access is approved.'))
            self.getControl(107).setLabel(_text(30210, 'OK: new code   •   Back: close'))
        except Exception as exc:
            log('NewPipe QR panel failed to initialize: {0}'.format(exc))
        worker = threading.Thread(target=self._watch_expiry, name='NewPipeYouTubeQR')
        worker.daemon = True
        worker.start()

    def _set_pending(self, pending, qr_path):
        self._pending = pending or {}
        self._qr_path = qr_path or self._qr_path
        try:
            self.getControl(101).setImage(self._qr_path)
            self.getControl(102).setLabel(_text(30202, 'Code: {0}').format(''))
            self.getControl(103).setLabel(str(self._pending.get('user_code', '')))
            self.getControl(104).setLabel(_text(30203, 'Expires in: {0}').format(
                _format_activation_time(self._pending)))
        except Exception:
            # Controls only exist after onInit and may be gone when the
            # background service accepts the YouTube authorization.
            pass

    def _refresh_code(self):
        try:
            youtube_sync.cancel_device_link()
            pending = youtube_sync.start_device_link()
            qr_path = qr_login.create(pending.get('qr_url', ''))
            self._set_pending(pending, qr_path)
        except Exception as exc:
            kodi.infoDialog(_text(30209, 'Connection setup failed: {0}').format(exc))

    def _watch_expiry(self):
        """Update the code lifetime while keeping the QR, time and code fixed."""
        while self._active:
            try:
                current = youtube_sync.pending_device_link()
                if not current:
                    self._active = False
                    self.close()
                    return
                self._set_pending(current, self._qr_path)
            except Exception:
                pass
            xbmc.sleep(1000)

    def onAction(self, action):
        action_id = action.getId()
        if action_id in self._SELECT_ACTIONS:
            self._refresh_code()
        elif action_id in self._CLOSE_ACTIONS:
            self._active = False
            self.close()

    def show(self):
        self.doModal()
        self._active = False


def _open_youtube_activation_panel():
    """Open one compact panel instead of a directory whose preview changes."""
    pending = youtube_sync.pending_device_link()
    if not pending:
        youtube_connect()
        return

    try:
        qr_path = qr_login.create(pending.get('qr_url', ''))
    except Exception as exc:
        log('NewPipe QR image failed: {0}'.format(exc))
        kodi.text_viewer(_text(30060, 'Connect YouTube account'),
                         '{0}\n\n{1}\n\n{2}\n[B]{3}[/B]\n\n{4}'.format(
                             _text(30065, 'Open this address in a browser:'),
                             pending.get('verification_url', 'https://yt.be/activate'),
                             _text(30066, 'Enter this code:'),
                             pending.get('user_code', ''),
                             _text(30068, 'After authorization, NewPipe synchronizes automatically.')))
        return

    try:
        addon_path = xbmcvfs.translatePath(
            xbmcaddon.Addon('plugin.video.newpipe').getAddonInfo('path'))
        dialog = _YouTubeActivationDialog(
            'newpipe_youtube_activation.xml', addon_path, 'Default', '1080i',
            pending=pending, qr_path=qr_path,
            fanart_path=os.path.join(addon_path, 'fanart.jpg'))
    except Exception as exc:
        log('NewPipe QR XML panel failed to load: {0}'.format(exc))
        kodi.text_viewer(_text(30060, 'Connect YouTube account'),
                         '{0}\n\n{1}\n\n{2}\n[B]{3}[/B]'.format(
                             _text(30065, 'Open this address in a browser:'),
                             pending.get('verification_url', 'https://yt.be/activate'),
                             _text(30066, 'Enter this code:'),
                             pending.get('user_code', '')))
        return
    dialog.show()
    del dialog


@urldispatcher.register('youtube_show_qr', kwargs=['url'])
def youtube_show_qr(url):
    """Keep an old QR action compatible with the fixed activation panel."""
    _open_youtube_activation_panel()


@urldispatcher.register('youtube_show_code')
def youtube_show_code():
    """Keep an old code action compatible with the fixed activation panel."""
    _open_youtube_activation_panel()


@urldispatcher.register('youtube_cancel_login')
def youtube_cancel_login():
    youtube_sync.cancel_device_link()
    kodi.refresh()


@urldispatcher.register('youtube_sync_now')
def youtube_sync_now():
    def open_account_menu():
        """Replace the transient QR submenu with the linked-account hub."""
        try:
            xbmc.executebuiltin(
                'Container.Update(plugin://plugin.video.newpipe/?action=subscriptions,replace)')
        except Exception as exc:
            log('NewPipe não abriu o menu de sincronização: {0}'.format(exc))

    def refresh_library():
        # DialogProgress is not available in some Android Kodi builds. Use the
        # native notification API instead: it is displayed immediately, does
        # not block the request and works with the installed Estuary skin.
        try:
            xbmcgui.Dialog().notification(
                'NewPipe MOD',
                _text(30184, 'Synchronizing YouTube subscriptions…'), time=10000)
        except Exception as exc:
            log('NewPipe não mostrou aviso de sincronização: {0}'.format(exc))
        summary = youtube_sync.sync_library()
        message = _text(30183, '{0} channels, {1} videos').format(
            summary.get('channels', 0), summary.get('videos', 0))
        kodi.infoDialog(_text(30069, 'YouTube subscriptions synchronized: {0}').format(message))

    result = youtube_sync.poll_pending_once()
    if result.get('state') == 'authorized':
        try:
            refresh_library()
            open_account_menu()
            return
        except Exception as exc:
            kodi.infoDialog(_text(30070, 'YouTube sync failed: {0}').format(exc))
    elif result.get('state') == 'waiting':
        kodi.infoDialog(_text(30064, 'YouTube authorization is pending'))
    elif result.get('state') == 'expired':
        kodi.infoDialog(_text(30071, 'The YouTube authorization code expired. Start again.'))
    elif result.get('state') == 'failed':
        kodi.infoDialog(_text(30070, 'YouTube sync failed: {0}').format(
            result.get('message', _text(30185, 'Unknown error'))))
    else:
        try:
            refresh_library()
            open_account_menu()
            return
        except Exception as exc:
            kodi.infoDialog(_text(30070, 'YouTube sync failed: {0}').format(exc))
    kodi.refresh()


@urldispatcher.register('youtube_disconnect')
def youtube_disconnect():
    if kodi.yesnoDialog(_text(30072, 'Disconnect from YouTube? Local subscriptions remain.')):
        youtube_sync.disconnect()
        kodi.infoDialog(_text(30073, 'YouTube account disconnected'))
        kodi.refresh()


def _feed_item(entry):
    video, channel_url, channel_title = entry
    item = _video_item(video, channel_url, channel_title)
    item['title'] = '{0} - {1}'.format(channel_title, item['title'])
    return item


@urldispatcher.register('feed', kwargs=['page'])
def feed(page=1):
    per_channel = _limit(default_key='feed_per_channel', fallback=5)
    items = []
    for subscription in storage.get_subscriptions():
        try:
            videos = yt.channel_videos(subscription.get('url'), limit=per_channel)[:per_channel]
            items.extend((video, subscription.get('url'), subscription.get('title') or '') for video in videos)
        except Exception as exc:
            log('NewPipe feed error for {0}: {1}'.format(subscription.get('url'), exc))
    _build_paged(lambda limit: items, _feed_item, 'feed', page=page)


def _history_item(entry):
    item = _video_item({
        'url': entry.get('video_id'),
        'title': entry.get('title') or entry.get('video_id'),
        'image': entry.get('image', ''),
    })
    item['cm'].append({
        'title': 30057,
        'query': {'action': 'remove_history', 'url': entry.get('video_id', '')},
    })
    return item


def _clear_history_item():
    image = _icon('history')
    return {
        'title': 30056,
        'action': 'clear_history',
        'image': image,
        'artwork': _artwork(image),
        'fanart': '',
        'isFolder': 'False',
        'isPlayable': 'False',
    }


@urldispatcher.register('history', kwargs=['page'])
def history(page=1):
    page = _page_number(page)
    per_page = _limit()
    source = storage.get_history()
    start = (page - 1) * per_page
    end = start + per_page
    items = [_history_item(entry) for entry in source[start:end]]
    if page == 1:
        items.insert(0, _clear_history_item())
    if len(source) > end:
        items.append(_next_page('history', page))
    _build(items, content='videos')


@urldispatcher.register('clear_history')
def clear_history():
    if kodi.yesnoDialog(_text(30058), heading=_text(30004)):
        storage.clear_history()
        kodi.refresh()


@urldispatcher.register('remove_history', kwargs=['url'])
def remove_history(url):
    storage.remove_history(url)
    kodi.refresh()


@urldispatcher.register('play', kwargs=['url', 'title', 'image', 'profile', 'music_random'])
def play(url, title='', image='', profile='default', music_random=''):
    # A normal video click deliberately closes the private music queue preview.
    music_radio.cancel()
    video_id = _video_id(url)
    storage.add_history({'video_id': video_id, 'title': title or video_id, 'image': image or ''})
    playback.play(video_id, title=title, image=image, profile=profile)


@urldispatcher.register('random_music_queue_play', kwargs=['url', 'title', 'image', 'profile'])
def random_music_queue_play(url, title='', image='', profile='default'):
    """Resolve one native-Kodi Random music queue item without clearing it.

    The private music profile prefers Android's combined MP4 response, so a
    Stop action is not held by a pseudo-live HLS segment. Normal videos,
    trailers and live streams retain their existing profile unchanged.
    """
    video_id = _video_id(url)
    storage.add_history({'video_id': video_id, 'title': title or video_id, 'image': image or ''})
    playback.play(video_id, title=title, image=image, profile='music')


@urldispatcher.register('random_music_play', kwargs=['url', 'title', 'image', 'profile'])
def random_music_play(url, title='', image='', profile='default'):
    """Prepare one native Kodi playlist from a recognised music card."""
    video_id = _video_id(url)
    enabled = _random_music_enabled()
    if enabled:
        try:
            queued = music_radio.start(video_id)
            if queued >= 2:
                # The service starts the native playlist after this playable
                # plugin route finishes. Calling Player.play here is what
                # previously reopened the source card and returned Kodi to
                # the search/folder window between tracks.
                log('NewPipe Random music: playlist preparada com {0} faixas'.format(queued))
                return
            log('NewPipe Random music: pool insuficiente; reprodução individual')
        except Exception as exc:
            log('NewPipe Random music: não iniciou playlist: {0}'.format(exc))
    # The setting remains an explicit opt-out: a card in the folder can still
    # be watched normally without creating any playlist.
    music_radio.cancel()
    storage.add_history({'video_id': video_id, 'title': title or video_id, 'image': image or ''})
    playback.play(video_id, title=title, image=image, profile=profile)
