# -*- coding: utf-8 -*-
"""YouTube content country/language support.

This mirrors the NewPipe Extractor approach: every YouTube request receives an
explicit content language (``hl``) and content country (``gl``), rather than
leaving the result selection to an exit-node/IP location.
"""
import re

from tulip import kodi
import scrapetube.scrapetube as _scrapetube


_DEFAULT_LANGUAGE = 'pt'
_DEFAULT_COUNTRY = 'BR'
_LANGUAGE_RE = re.compile(r'^[a-z]{2,3}(?:-[A-Z]{2})?$')
# YouTube silently answers with a truncated first page (no usable continuation
# token) when ``gl`` is not a real country, so accept only ISO 3166-1 alpha-2.
_COUNTRY_CODES = frozenset((
    'AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI '
    'BJ BL BM BN BO BQ BR BS BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN '
    'CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK '
    'FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM '
    'HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN '
    'KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK '
    'ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP '
    'NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW '
    'SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF '
    'TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI '
    'VN VU WF WS YE YT ZA ZM ZW'
).split())

_original_get_session = None
_original_get_ajax_data = None
_active_language = _DEFAULT_LANGUAGE
_active_country = _DEFAULT_COUNTRY
_COUNTRY_CATEGORY_SUFFIX = {
    # Portuguese is a shared language. YouTube's search relevance still sends
    # the generic Portuguese category words to Brazil even with gl=PT. Add a
    # country qualifier only to built-in browse categories; normal user
    # searches remain untouched.
    'PT': 'Portugal',
    'AO': 'Angola',
    'MZ': 'Moçambique',
    'CV': 'Cabo Verde',
}

# Labels in the Kodi interface stay in the interface language, but a category
# search must use the *configured YouTube content language*. Sending ``Música``
# while requesting ``hl=ro&gl=RO`` still asks YouTube for Portuguese content.
# These are the exact query terms sent for every language offered in settings.
_CATEGORY_TERMS = {
    'pt': {'music': 'Música', 'gaming': 'Jogos', 'news': 'Notícias',
           'movies': 'Filmes', 'live': 'Ao vivo', 'sports': 'Esportes',
           'podcasts': 'Podcasts'},
    'en': {'music': 'Music', 'gaming': 'Gaming', 'news': 'News',
           'movies': 'Movies', 'live': 'Live', 'sports': 'Sports',
           'podcasts': 'Podcasts'},
    'es': {'music': 'Música', 'gaming': 'Videojuegos', 'news': 'Noticias',
           'movies': 'Películas', 'live': 'En vivo', 'sports': 'Deportes',
           'podcasts': 'Pódcasts'},
    'fr': {'music': 'Musique', 'gaming': 'Jeux', 'news': 'Actualités',
           'movies': 'Films', 'live': 'En direct', 'sports': 'Sports',
           'podcasts': 'Podcasts'},
    'de': {'music': 'Musik', 'gaming': 'Gaming', 'news': 'Nachrichten',
           'movies': 'Filme', 'live': 'Live', 'sports': 'Sport',
           'podcasts': 'Podcasts'},
    'it': {'music': 'Musica', 'gaming': 'Giochi', 'news': 'Notizie',
           'movies': 'Film', 'live': 'Dal vivo', 'sports': 'Sport',
           'podcasts': 'Podcast'},
    'nl': {'music': 'Muziek', 'gaming': 'Games', 'news': 'Nieuws',
           'movies': 'Films', 'live': 'Live', 'sports': 'Sport',
           'podcasts': 'Podcasts'},
    'ro': {'music': 'Muzică', 'gaming': 'Jocuri', 'news': 'Știri',
           'movies': 'Filme', 'live': 'Live', 'sports': 'Sport',
           'podcasts': 'Podcasturi'},
    'tr': {'music': 'Müzik', 'gaming': 'Oyunlar', 'news': 'Haberler',
           'movies': 'Filmler', 'live': 'Canlı', 'sports': 'Spor',
           'podcasts': 'Podcastler'},
    'ja': {'music': '音楽', 'gaming': 'ゲーム', 'news': 'ニュース',
           'movies': '映画', 'live': 'ライブ', 'sports': 'スポーツ',
           'podcasts': 'ポッドキャスト'},
    'ko': {'music': '음악', 'gaming': '게임', 'news': '뉴스',
           'movies': '영화', 'live': '라이브', 'sports': '스포츠',
           'podcasts': '팟캐스트'},
}
_LIVE_SUFFIX = {
    'pt': 'ao vivo', 'en': 'live', 'es': 'en vivo', 'fr': 'en direct',
    'de': 'live', 'it': 'dal vivo', 'nl': 'live', 'ro': 'live',
    'tr': 'canlı', 'ja': 'ライブ', 'ko': '라이브',
}


# --- Live country ---------------------------------------------------------
# YouTube's "Live" search filter is global: ``gl`` alone barely changes it, so
# a Portuguese/Brazilian user got mostly South-Asian/Arabic broadcasts. The
# Live folder therefore uses its own country: the query is written in that
# country's language, qualified with the country name, and sent with the
# matching ``hl``/``gl``.
_LIVE_EXTRA_TERMS = {
    'sv': {'music': 'Musik', 'gaming': 'Spel', 'news': 'Nyheter',
           'sports': 'Sport', 'podcasts': 'Poddar'},
    'no': {'music': 'Musikk', 'gaming': 'Spill', 'news': 'Nyheter',
           'sports': 'Sport', 'podcasts': 'Podkaster'},
    'da': {'music': 'Musik', 'gaming': 'Spil', 'news': 'Nyheder',
           'sports': 'Sport', 'podcasts': 'Podcasts'},
    'fi': {'music': 'Musiikki', 'gaming': 'Pelit', 'news': 'Uutiset',
           'sports': 'Urheilu', 'podcasts': 'Podcastit'},
    'pl': {'music': 'Muzyka', 'gaming': 'Gry', 'news': 'Wiadomości',
           'sports': 'Sport', 'podcasts': 'Podcasty'},
    'el': {'music': 'Μουσική', 'gaming': 'Παιχνίδια', 'news': 'Ειδήσεις',
           'sports': 'Αθλητικά', 'podcasts': 'Podcasts'},
    'id': {'music': 'Musik', 'gaming': 'Game', 'news': 'Berita',
           'sports': 'Olahraga', 'podcasts': 'Podcast'},
}
_LIVE_EXTRA_SUFFIX = {
    'sv': 'live', 'no': 'direkte', 'da': 'live', 'fi': 'suora',
    'pl': 'na żywo', 'el': 'live', 'id': 'live',
}
# country -> (YouTube hl, term language, country qualifier or '')
_LIVE_COUNTRIES = {
    'BR': ('pt-BR', 'pt', 'Brasil'), 'PT': ('pt-PT', 'pt', 'Portugal'),
    'AO': ('pt-PT', 'pt', 'Angola'), 'MZ': ('pt-PT', 'pt', 'Moçambique'),
    'CV': ('pt-PT', 'pt', 'Cabo Verde'),
    'US': ('en-US', 'en', 'USA'), 'CA': ('en-CA', 'en', 'Canada'),
    'GB': ('en-GB', 'en', 'UK'), 'IE': ('en-IE', 'en', 'Ireland'),
    'IN': ('en-IN', 'en', 'India'), 'PH': ('en-PH', 'en', 'Philippines'),
    'AU': ('en-AU', 'en', 'Australia'), 'NZ': ('en-NZ', 'en', 'New Zealand'),
    'ZA': ('en-ZA', 'en', 'South Africa'),
    'ES': ('es-ES', 'es', 'España'), 'MX': ('es-MX', 'es', 'México'),
    'AR': ('es-AR', 'es', 'Argentina'), 'CL': ('es-CL', 'es', 'Chile'),
    'CO': ('es-CO', 'es', 'Colombia'), 'PE': ('es-PE', 'es', 'Perú'),
    'FR': ('fr-FR', 'fr', 'France'), 'BE': ('fr-BE', 'fr', 'Belgique'),
    'DE': ('de-DE', 'de', 'Deutschland'), 'AT': ('de-AT', 'de', 'Österreich'),
    'CH': ('de-CH', 'de', 'Schweiz'),
    'IT': ('it-IT', 'it', 'Italia'), 'NL': ('nl-NL', 'nl', 'Nederland'),
    'SE': ('sv-SE', 'sv', 'Sverige'), 'NO': ('no-NO', 'no', 'Norge'),
    'DK': ('da-DK', 'da', 'Danmark'), 'FI': ('fi-FI', 'fi', 'Suomi'),
    'PL': ('pl-PL', 'pl', 'Polska'), 'RO': ('ro-RO', 'ro', 'România'),
    'TR': ('tr-TR', 'tr', 'Türkiye'), 'GR': ('el-GR', 'el', 'Ελλάδα'),
    'JP': ('ja-JP', 'ja', ''), 'KR': ('ko-KR', 'ko', ''),
    'ID': ('id-ID', 'id', 'Indonesia'),
}
# Term languages written in Latin script: titles that are mostly in another
# script (Bengali, Arabic, Devanagari...) are not from the chosen country.
_LATIN_LIVE_LANGUAGES = frozenset((
    'pt', 'en', 'es', 'fr', 'de', 'it', 'nl', 'sv', 'no', 'da', 'fi', 'pl',
    'ro', 'tr', 'id'))


def live_country():
    """Country for the Live folder ('auto' follows the content country)."""
    value = str(_setting('live_country', 'auto')).strip().upper()
    if value in _LIVE_COUNTRIES:
        return value
    country = content_country()
    return country if country in _LIVE_COUNTRIES else _DEFAULT_COUNTRY


def live_locale():
    """Return ``(hl, gl, term_language)`` used by the Live folder."""
    country = live_country()
    hl, term_language, _qualifier = _LIVE_COUNTRIES[country]
    return hl, country, term_language


def live_query(category, with_suffix=True):
    """Build the Live search query for a built-in category in the live country."""
    original = str(category or '').strip()
    identifier = _category_identifier(original)
    if not identifier:
        return original  # free-text query: leave untouched
    country = live_country()
    _hl, language, qualifier = _LIVE_COUNTRIES[country]
    terms = _CATEGORY_TERMS.get(language) or _LIVE_EXTRA_TERMS.get(language) or _CATEGORY_TERMS['en']
    term = terms.get(identifier) or _CATEGORY_TERMS['en'].get(identifier, original)
    suffix = _LIVE_SUFFIX.get(language) or _LIVE_EXTRA_SUFFIX.get(language, 'live')
    parts = [term]
    if with_suffix and identifier != 'live' and suffix.casefold() not in term.casefold():
        parts.append(suffix)
    if qualifier:
        parts.append(qualifier)
    return ' '.join(parts)


def _non_latin_ratio(text):
    letters = [ch for ch in str(text or '') if ch.isalpha()]
    if not letters:
        return 0.0
    foreign = sum(1 for ch in letters if ord(ch) > 0x024F)
    return foreign / float(len(letters))


def live_title_matches(title):
    """Reject titles mostly written in a script foreign to the live country."""
    _hl, _gl, language = live_locale()
    if language not in _LATIN_LIVE_LANGUAGES:
        return True
    return _non_latin_ratio(title) < 0.3


def configure_live():
    """Apply the Live country's locale to Scrapetube for this request."""
    global _active_language, _active_country
    configure()
    hl, gl, _language = live_locale()
    _active_language = hl
    _active_country = gl
    return '{0}:{1}'.format(hl, gl)


def _setting(name, default):
    try:
        value = kodi.setting(name)
    except Exception:
        value = ''
    return str(value or default).strip()


def content_language():
    """Return a safe YouTube ``hl`` code; default to Portuguese."""
    custom = _setting('content_language_custom', '')
    value = (custom or _setting('content_language', _DEFAULT_LANGUAGE)).replace('_', '-')
    # Old installations store the generic ``pt`` value. Make it regional so
    # changing just the country from Brazil to Portugal also changes YouTube's
    # language preference to pt-PT rather than leaving Brazilian Portuguese.
    if not custom and value.lower() == 'pt':
        country = content_country()
        if country == 'PT':
            value = 'pt-PT'
        elif country == 'BR':
            value = 'pt-BR'
    if not _LANGUAGE_RE.match(value):
        return _DEFAULT_LANGUAGE
    return value


def content_country():
    """Return a safe YouTube ``gl`` country code; default to Brazil."""
    for setting_name in ('content_country_custom', 'content_country'):
        value = str(_setting(setting_name, '')).strip().upper()
        if value in _COUNTRY_CODES:
            return value
    return _DEFAULT_COUNTRY


def cache_key():
    """A locale-sensitive cache key so a setting change never reuses old results."""
    return '{0}:{1}'.format(content_language(), content_country())


def _category_identifier(value):
    """Resolve category ids and old localized route terms to one stable id."""
    text = str(value or '').strip()
    if text in _CATEGORY_TERMS['en']:
        return text
    normalized = text.casefold()
    for terms in _CATEGORY_TERMS.values():
        for identifier, label in terms.items():
            label = label.casefold()
            # Handles persisted routes from previous versions, such as
            # ``Música`` and ``Notícias ao vivo``.
            if normalized == label or normalized.startswith(label + ' '):
                return identifier
    return ''


def category_query(category, live=False):
    """Return a category query in the selected YouTube content language.

    A free-text query is deliberately left untouched; only internal category
    ids/labels are translated. This lets a user search any phrase manually.
    """
    original = str(category or '').strip()
    identifier = _category_identifier(original)
    if not identifier:
        return original

    language = content_language().split('-', 1)[0].lower()
    terms = _CATEGORY_TERMS.get(language, _CATEGORY_TERMS['en'])
    query = terms.get(identifier, original)
    if live and identifier != 'live':
        suffix = _LIVE_SUFFIX.get(language, 'live')
        if suffix.casefold() not in query.casefold():
            query = '{0} {1}'.format(query, suffix)
    return query


def regional_category_query(query):
    """Disambiguate built-in category words for small shared-language markets."""
    text = str(query or '').strip()
    suffix = _COUNTRY_CATEGORY_SUFFIX.get(content_country(), '')
    if not suffix or not text or suffix.casefold() in text.casefold():
        return text
    return '{0} {1}'.format(text, suffix)


def _accept_language(language):
    base = language.split('-', 1)[0]
    return '{0},{1};q=0.9,en;q=0.5'.format(language, base)


def _localized_session(proxies=None, cookies=None):
    session = _original_get_session(proxies, cookies)
    session.headers['Accept-Language'] = _accept_language(_active_language)
    params = dict(getattr(session, 'params', None) or {})
    params.update({'hl': _active_language, 'gl': _active_country})
    session.params = params
    return session


def _localized_ajax_data(session, api_endpoint, api_key, next_data, client):
    # Scrapetube forwards the client it parsed from the first page. Force the
    # same locale in every continuation request, matching NewPipe Extractor's
    # InnerTube ``context.client.hl`` / ``context.client.gl`` behavior.
    localized_client = dict(client or {})
    localized_client['hl'] = _active_language
    localized_client['gl'] = _active_country
    return _original_get_ajax_data(
        session, api_endpoint, api_key, next_data, localized_client
    )


def configure():
    """Apply the active Kodi content locale to Scrapetube safely and idempotently."""
    global _original_get_session, _original_get_ajax_data
    global _active_language, _active_country

    _active_language = content_language()
    _active_country = content_country()

    if _original_get_session is None:
        _original_get_session = _scrapetube.get_session
        _scrapetube.get_session = _localized_session
    if _original_get_ajax_data is None:
        _original_get_ajax_data = _scrapetube.get_ajax_data
        _scrapetube.get_ajax_data = _localized_ajax_data

    return '{0}:{1}'.format(_active_language, _active_country)
