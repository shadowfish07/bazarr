import os

import pytest

from subliminal.exceptions import ServiceUnavailable
from subliminal.video import Episode, Movie
from subliminal_patch.exceptions import TooManyRequests
from subliminal_patch.extensions import provider_registry
from subliminal_patch.providers.xunlei import XunleiProvider
from subliminal_patch.score import compute_score
from subzero.language import Language

API = 'https://api-shoulei-ssl.xunlei.com/oracle/subtitle'
URL = 'https://subtitle.v.geilijiasu.com/test.srt'
SHOW = 'Slow.Horses.S02E01.Last.Stop.1080p.ATVP.WEB-DL.DDP5.1.H.264-NTb'
FILM = 'Inception.2010.1080p.BluRay.x264-Felony'
ZH = Language('zho')
TW = Language('zho', 'TW')
EN = Language('eng')


@pytest.fixture
def provider():
    assert provider_registry['xunlei'] is XunleiProvider
    with XunleiProvider() as instance:
        yield instance


def item(name, labels=None, ext='srt'):
    return dict(name=name, languages=labels or [], ext=ext, url=URL)


@pytest.mark.skipif(not os.getenv('XUNLEI_LIVE'), reason='Requires the live Xunlei service')
@pytest.mark.parametrize('video', [Episode.fromname(SHOW + '.mkv'), Movie.fromname(FILM + '.mkv')])
def test_live(provider, video):
    subtitles = provider.list_subtitles(video, {ZH})
    assert subtitles
    score, index = max((compute_score(sub.get_matches(video), sub, video)[0], i)
                       for i, sub in enumerate(subtitles))
    sub = subtitles[index]
    print(video, len(subtitles), score, sub.release_info, sub.matches)
    provider.download_subtitle(sub)
    text = sub.content.decode('utf-8')
    assert '\r' not in text
    assert any('\u4e00' <= char <= '\u9fff' for char in text)
    assert sub.is_valid()


def test_episode(provider, requests_mock):
    names = ['Slow.Horses.S02E02', 'Slow.Horses.S01E01', 'Slow.Horses.S02E01E02',
             'Slow.Horses', 'Other.Show.S02E01', SHOW]
    data = [item(name + '.简体.srt') for name in names]
    requests_mock.get(API, json={'code': 0, 'data': data})
    video = Episode.fromname(SHOW + '.mkv')
    sub, = provider.list_subtitles(video, {ZH})
    assert requests_mock.last_request.qs['name'] == ['slow horses s02e01']
    assert sub.release_info == SHOW + '.简体.srt'
    assert {'series', 'season', 'episode', 'source', 'release_group'} <= sub.get_matches(video)


@pytest.mark.parametrize('label, expected', [
    ('简体&英语', ZH), ('chs', ZH), ('zh-CN', ZH), ('zh-Hans', ZH), ('简', ZH),
    ('繁体&英语', TW), ('CHT', TW), ('zh-TW', TW), ('zh-Hant', TW), ('繁', TW),
    ('英语', EN), ('eng', EN),
])
def test_movie(provider, requests_mock, label, expected):
    data = [item('Inception.2011.srt', [label]), item('Other.2010.srt', [label]),
            item('Inception.S01E01.srt', [label]), item(FILM + '.zip', [label], 'zip'),
            item(FILM + '.srt', ['法语']), item(FILM + '.srt', [label])]
    requests_mock.get(API, json={'code': 0, 'data': data})
    video = Movie.fromname(FILM + '.mkv')
    sub, = provider.list_subtitles(video, provider.languages)
    assert requests_mock.last_request.qs['name'] == ['inception 2010']
    assert sub.language == expected
    assert sub.release_info == FILM + '.srt'
    assert {'title', 'year', 'release_group'} <= sub.get_matches(video)
    assert not provider.list_subtitles(video, provider.languages - {expected})


@pytest.mark.parametrize('encoding', ['gbk', 'gb18030', 'big5', 'utf-8', 'utf-8-sig', 'utf-16'])
def test_download(provider, requests_mock, encoding):
    requests_mock.get(API, json={'code': 0, 'data': [item(FILM + '.chs.srt', ['英语'])]})
    sub, = provider.list_subtitles(Movie.fromname(FILM + '.mkv'), {ZH})
    requests_mock.get(URL, content='中文字幕\r\n第二行\r'.encode(encoding))
    provider.download_subtitle(sub)
    assert sub.content == '中文字幕\n第二行\n'.encode()


@pytest.mark.parametrize('status, error', [(429, TooManyRequests), (503, ServiceUnavailable),
                                           (200, ServiceUnavailable)])
def test_errors(provider, requests_mock, status, error):
    requests_mock.get(API, status_code=status, text='not JSON')
    with pytest.raises(error):
        provider.list_subtitles(Movie.fromname(FILM + '.mkv'), {ZH})


def test_configuration():
    from app.get_providers import get_providers_auth, provider_throttle_map

    assert XunleiProvider(**get_providers_auth()['xunlei']).endpoint == API
    assert TooManyRequests in provider_throttle_map()['xunlei']
