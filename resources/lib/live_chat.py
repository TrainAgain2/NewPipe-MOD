# -*- coding: utf-8 -*-
"""Read-only YouTube live chat (no account, no API key).

Opens the public chat popout once to get the first continuation, then asks
YouTube's web endpoint for new messages, as the browser chat does.
"""

import json
import re

import requests

_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
       '(KHTML, like Gecko) Chrome/124.0 Safari/537.36')
_POPOUT = 'https://www.youtube.com/live_chat?is_popout=1&v={0}'
_ENDPOINT = 'https://www.youtube.com/youtubei/v1/live_chat/get_live_chat?prettyPrint=false'
_TIMEOUT = 10


def _json_after(text, marker):
    start = text.find(marker)
    if start < 0:
        return None
    start = text.find('{', start)
    depth, in_str, escape = 0, False, False
    for index in range(start, len(text)):
        char = text[index]
        if in_str:
            if escape:
                escape = False
            elif char == '\\':
                escape = True
            elif char == '"':
                in_str = False
            continue
        if char == '"':
            in_str = True
        elif char == '{':
            depth += 1
        elif char == '}':
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start:index + 1])
                except ValueError:
                    return None
    return None


def _next_continuation(container):
    for entry in (container or {}).get('continuations') or []:
        for key in ('invalidationContinuationData', 'timedContinuationData',
                    'reloadContinuationData', 'liveChatReplayContinuationData'):
            data = entry.get(key)
            if data and data.get('continuation'):
                return data['continuation'], int(data.get('timeoutMs') or 5000)
    return None, 5000


def _runs_text(message):
    parts = []
    for run in (message or {}).get('runs') or []:
        if 'text' in run:
            parts.append(run['text'])
        elif 'emoji' in run:
            emoji = run['emoji']
            if emoji.get('isCustomEmoji'):
                labels = emoji.get('shortcuts') or [':)']
                parts.append(labels[0])
            else:
                parts.append(emoji.get('emojiId') or '')
    return ''.join(parts).strip()


def _messages(actions):
    result = []
    for action in actions or []:
        item = ((action.get('addChatItemAction') or {}).get('item') or {})
        renderer = (item.get('liveChatTextMessageRenderer') or
                    item.get('liveChatPaidMessageRenderer'))
        if not renderer:
            continue
        author = (renderer.get('authorName') or {}).get('simpleText') or ''
        text = _runs_text(renderer.get('message'))
        amount = (renderer.get('purchaseAmountText') or {}).get('simpleText')
        if amount:
            text = '[{0}] {1}'.format(amount, text).strip()
        if text:
            result.append((author, text))
    return result


class LiveChat(object):
    def __init__(self, video_id):
        self.video_id = video_id
        self.session = requests.Session()
        self.session.headers.update({'User-Agent': _UA, 'Accept-Language': 'pt-PT,pt;q=0.9,en;q=0.8'})
        self.continuation = None
        self.client_version = '2.20241120.01.00'
        self.api_key = None

    def start(self):
        """Return the first messages (or [] when the video has no chat)."""
        html = self.session.get(_POPOUT.format(self.video_id), timeout=_TIMEOUT).text
        match = re.search(r'"INNERTUBE_CLIENT_VERSION":"([^"]+)"', html)
        if match:
            self.client_version = match.group(1)
        match = re.search(r'"INNERTUBE_API_KEY":"([^"]+)"', html)
        if match:
            self.api_key = match.group(1)
        data = _json_after(html, 'ytInitialData') or {}
        chat = ((data.get('contents') or {}).get('liveChatRenderer') or {})
        self.continuation, _timeout = _next_continuation(chat)
        return _messages(chat.get('actions'))

    def poll(self):
        """Return (new messages, seconds to wait before the next poll)."""
        if not self.continuation:
            return [], 10.0
        url = _ENDPOINT + ('&key=' + self.api_key if self.api_key else '')
        body = {
            'context': {'client': {'clientName': 'WEB', 'clientVersion': self.client_version,
                                   'hl': 'pt', 'gl': 'PT'}},
            'continuation': self.continuation,
        }
        response = self.session.post(url, json=body, timeout=_TIMEOUT)
        data = response.json()
        container = ((data.get('continuationContents') or {}).get('liveChatContinuation') or {})
        continuation, timeout_ms = _next_continuation(container)
        if continuation:
            self.continuation = continuation
        wait = max(1.5, min(timeout_ms / 1000.0, 8.0))
        return _messages(container.get('actions')), wait
