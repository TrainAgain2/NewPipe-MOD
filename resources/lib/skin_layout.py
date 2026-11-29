# -*- coding: utf-8 -*-
"""Layout of the My YouTube window adapted to the real screen shape.

Kodi stretches the 1920x1080 skin to fill the screen. On a wide phone
(19.5:9, 20:9...) everything is stretched sideways, so a 16:9 box becomes
wider than 16:9 and the thumbnails get their top and bottom cut. The window
is written here with box heights corrected for the screen, so every picture
shows whole on any screen.
"""

import os

import xbmc

from tulip.log import log

_BASE = 'newpipe_my_youtube.xml'
_TEMPLATE = 'newpipe_my_youtube.template'
_ZOOM = 72          # card text drawn at 72 % (smaller and narrower)
_CARD_W = 280
_LINE = 34          # one line of the card text before the zoom


def screen_ratio():
    """How much wider than 16:9 the screen is (1.0 on a TV)."""
    try:
        width = float(xbmc.getInfoLabel('System.ScreenWidth') or 0)
        height = float(xbmc.getInfoLabel('System.ScreenHeight') or 0)
        if width > 0 and height > 0:
            ratio = (width / height) / (16.0 / 9.0)
            return max(0.75, min(1.5, ratio))
    except (TypeError, ValueError):
        pass
    return 1.0


def values(ratio=1.0):
    zoom = _ZOOM / 100.0
    card_h = int(round(_CARD_W * 9 / 16.0 * ratio))
    title_t = 8 + card_h + 6
    title_zh = int(round(_LINE * 2 / zoom))
    badge2_t = title_t + int(round(_LINE * 2 * zoom)) + 4
    item_h = badge2_t + int(round(_LINE * zoom)) + 8
    row_t = 945 - item_h
    section_t = row_t - 48
    hero_t = 50 if ratio > 1.02 else 60
    hero_h = min(540, section_t - 12 - hero_t)
    hero_w = int(round(hero_h * 16 / 9.0 / ratio))
    text_l = 80 + hero_w + 50
    text_w = 1860 - text_l
    chat_t = hero_t + 70
    chat_h = hero_t + hero_h - chat_t
    return {
        'CHAT_T': chat_t, 'CHAT_H': chat_h, 'CHAT_L': text_l + 24,
        'CHAT_HEAD_T': chat_t + 12, 'CHAT_LIST_T': chat_t + 62,
        'CHAT_LIST_H': int((chat_h - 74) / zoom), 'CHAT_ZW': int((text_w - 44) / zoom),
        'CHAT_ROW': 44,
        'HERO_T': hero_t, 'HERO_W': hero_w, 'HERO_H': hero_h,
        'BADGE_L': 80 + hero_w - 136, 'BADGE_T': hero_t + hero_h - 52,
        'TEXT_L': text_l, 'TEXT_W': text_w, 'TEXT_T': hero_t + 10,
        'CHAN_T': hero_t + 280, 'META_T': hero_t + 330,
        'SECTION_T': section_t, 'ROW_T': row_t, 'ITEM_H': item_h,
        'CARD_H': card_h, 'FOCUS_H': card_h + 14,
        'TITLE_T': title_t, 'TITLE_ZH': title_zh, 'BADGE2_T': badge2_t,
        'TEXT_ZW': int(round(_CARD_W / zoom)), 'ZOOM': _ZOOM,
    }


def render(template_text, ratio=1.0):
    return template_text.format(**values(ratio))


def window_file(addon_path):
    """Name of the window file for this screen (written on first use)."""
    skin_dir = os.path.join(addon_path, 'resources', 'skins', 'Default')
    template = os.path.join(skin_dir, _TEMPLATE)
    ratio = round(screen_ratio(), 3)
    if abs(ratio - 1.0) < 0.02 or not os.path.exists(template):
        return _BASE
    name = 'newpipe_my_youtube_{0}.xml'.format(int(round(ratio * 1000)))
    target = os.path.join(skin_dir, '1080i', name)
    try:
        with open(template, 'r', encoding='utf-8') as handle:
            text = render(handle.read(), ratio)
        current = ''
        if os.path.exists(target):
            with open(target, 'r', encoding='utf-8') as handle:
                current = handle.read()
        if current != text:
            with open(target, 'w', encoding='utf-8') as handle:
                handle.write(text)
            log('NewPipe My YouTube: ecrã ajustado à proporção {0}'.format(ratio))
        return name
    except Exception as exc:
        log('NewPipe My YouTube: não foi possível ajustar o ecrã: {0}'.format(exc))
        return _BASE
