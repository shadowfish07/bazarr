import re

import chardet
from guessit import guessit
from requests import RequestException, Session
from subliminal.exceptions import ProviderError, ServiceUnavailable
from subliminal.video import Episode, Movie
from subliminal_patch.exceptions import TooManyRequests
from subliminal_patch.providers import Provider
from subliminal_patch.providers.mixins import ProviderRetryMixin
from subliminal_patch.subtitle import Subtitle, guess_matches
from subzero.language import Language

BASE_URL = 'https://api-shoulei-ssl.xunlei.com'
FORMATS = {'srt', 'ass', 'ssa', 'vtt'}
SIMPLIFIED = Language('zho')
TRADITIONAL = Language('zho', 'TW')
ENGLISH = Language('eng')
LANGUAGE_SUFFIX = re.compile(
    r'(?:[. _-](?:[简繁]体?(?:&英[文语])?|英语|chs|cht|eng|zh-(?:cn|tw|hans|hant)))+'
    r'(?=\.(?:srt|ass|ssa|vtt)$)', re.I
)


def _language(labels, name):
    text = ' '.join([*labels, name]).lower()
    if '简' in text or re.search(r'(?<![a-z])(?:chs|zh-cn|zh-hans)(?![a-z])', text):
        return SIMPLIFIED
    if '繁' in text or re.search(r'(?<![a-z])(?:cht|zh-tw|zh-hant)(?![a-z])', text):
        return TRADITIONAL
    if '英语' in text or re.search(r'(?<![a-z])eng(?![a-z])', text):
        return ENGLISH


def _decode(content):
    for encoding in ('utf-8-sig', 'utf-8', 'gb18030', 'big5', 'utf-16'):
        try:
            text = content.decode(encoding)
            # Most Big5 sequences are also valid GB18030, but yield unrelated characters.
            if encoding == 'gb18030' and chardet.detect(content[:8192])['encoding'] == 'Big5':
                try:
                    text = content.decode('big5')
                except UnicodeDecodeError:
                    pass
        except UnicodeError:
            continue
        if text.strip() and '\x00' not in text:
            return text.replace('\r\n', '\n').replace('\r', '\n').encode('utf-8')
    raise ProviderError('Empty or undecodable Xunlei subtitle')


class XunleiSubtitle(Subtitle):
    provider_name = 'xunlei'

    def __init__(self, language, item):
        super().__init__(language, page_link=item['url'], encoding='utf-8')
        self.release_info = item['name']
        self.download_link = item['url']
        self.ext = self.format = item['ext'].lower()
        self.languages = item.get('languages') or []
        self._id = str(item.get('gcid') or item.get('cid') or self.download_link)

    @property
    def id(self):
        return self._id

    def get_matches(self, video):
        episode = isinstance(video, Episode)
        # GuessIt otherwise treats "NTb.简体" as the entire release group.
        release = LANGUAGE_SUFFIX.sub('', self.release_info)
        guess = guessit(release, {'type': 'episode' if episode else 'movie'})
        self.matches = set()
        if episode:
            if guess.get('season') != video.season or guess.get('episode') != video.episode:
                return self.matches
        elif 'season' in guess or 'episode' in guess or (video.year and guess.get('year', video.year) != video.year):
            return self.matches

        if not isinstance(guess.get('title'), str):
            return self.matches
        matches = guess_matches(video, guess)
        if ('series' if episode else 'title') in matches:
            self.matches = matches
        return self.matches


class XunleiProvider(ProviderRetryMixin, Provider):
    video_types = (Episode, Movie)
    languages = {SIMPLIFIED, TRADITIONAL, ENGLISH}
    subtitle_class = XunleiSubtitle

    def __init__(self, base_url=BASE_URL):
        self.endpoint = (base_url or BASE_URL).rstrip('/') + '/oracle/subtitle'

    def initialize(self):
        self.session = Session()
        self.session.headers.update({'User-Agent': 'Bazarr/Xunlei'})

    def terminate(self):
        self.session.close()

    def _get(self, url, **kwargs):
        try:
            response = self.session.get(url, timeout=15, **kwargs)
            if response.status_code == 429:
                raise TooManyRequests('Xunlei rate limit')
            response.raise_for_status()
            return response
        except RequestException as exc:
            raise ServiceUnavailable('Xunlei request failed') from exc

    def list_subtitles(self, video, languages):
        if isinstance(video, Episode):
            name = f'{video.series} S{video.season:02d}E{video.episode:02d}'
        else:
            name = f'{video.title} {video.year}' if video.year else video.title
        response = self._get(self.endpoint, params={'name': name})
        try:
            payload = response.json()
        except ValueError as exc:
            raise ServiceUnavailable('Invalid Xunlei JSON') from exc
        if not isinstance(payload, dict) or payload.get('code') != 0 or not isinstance(payload.get('data'), list):
            raise ServiceUnavailable('Unexpected Xunlei search response')

        results = []
        seen = set()
        for item in payload['data']:
            if not isinstance(item, dict) or str(item.get('ext')).lower() not in FORMATS:
                continue
            title, url = item.get('name'), item.get('url')
            if not isinstance(title, str) or not title or not isinstance(url, str) or not url.startswith('https://'):
                continue
            labels = item.get('languages') or []
            if isinstance(labels, str):
                labels = [labels]
            if not isinstance(labels, list) or not all(isinstance(label, str) for label in labels):
                continue
            language = _language(labels, title)
            if language not in languages:
                continue
            subtitle = self.subtitle_class(language, item)
            if subtitle.id not in seen and subtitle.get_matches(video):
                results.append(subtitle)
                seen.add(subtitle.id)
        return results

    def download_subtitle(self, subtitle):
        subtitle.content = _decode(self._get(subtitle.download_link).content)
