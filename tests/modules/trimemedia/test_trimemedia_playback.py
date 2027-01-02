"""
验证飞牛混合库的原始偏移和文件播放会话，所有上游请求都使用本地替身。
"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.modules.trimemedia import api as fnapi
from app.modules.trimemedia.trimemedia import TrimeMedia


@pytest.fixture
def server() -> TrimeMedia:
    """
    构造登录成功的飞牛客户端，内网接口与网页播放页位于不同来源。

    :return: 无真实连接的测试客户端
    """
    client = TrimeMedia.__new__(TrimeMedia)
    client._host = "https://nas.test:5666"
    client._playhost = "https://player.test/v"
    client._username = "viewer"
    client._password = "fixture"
    client._userinfo = fnapi.User(guid="member", username="viewer")
    client._api = Mock(host="https://nas.test:5666/v", token="test-auth")
    return client


def test_mixed_library_uses_raw_page_offset(server: TrimeMedia) -> None:
    """
    目录与缺少标题的条目被过滤后，下一页仍然从原始偏移 30 开始。

    :param server: 模拟飞牛客户端
    """
    movies = [fnapi.Item(guid=str(i), type=fnapi.Type.MOVIE, title="电影") for i in range(27)]
    show = fnapi.Item(guid="show", type=fnapi.Type.TV, title="剧集")
    directory = fnapi.Item(guid="folder", type=fnapi.Type.DIRECTORY, title="目录")
    missing = fnapi.Item(guid="missing", type=fnapi.Type.MOVIE)
    server._api.item_list.side_effect = [movies + [show, directory, missing], [show]]
    page = server.browse_items(library_id="mix", item_type="movie, Series ,MusicAlbum")
    assert len(page.items) == 28
    assert page.items[-1].item_type == "Series"
    assert page.has_more and page.next_start_index == 30 and page.total_count == 31
    last = server.browse_items(library_id="mix", item_type="电视剧", start_index=page.next_start_index)
    assert [card.item_id for card in last.items] == ["show"]
    assert not last.has_more and last.next_start_index is None
    server._api.item_list.assert_called_with(guid="mix", page=2, page_size=30)


def test_unaligned_offset_and_keyword_pagination(server: TrimeMedia) -> None:
    """
    非整页偏移跨页读取不重复，关键词命中页的下一次请求也不能复用筛选后长度。

    :param server: 模拟飞牛客户端
    """
    items = [fnapi.Item(guid=str(i), type=fnapi.Type.MOVIE, title="电影") for i in range(5)]
    server._api.item_list.side_effect = [items[:3], items[3:]]
    result = server.browse_items(library_id="mix", start_index=2, limit=3)
    assert [item.item_id for item in result.items] == ["2", "3", "4"]
    assert not result.has_more
    server._api.search_list.return_value = items
    result = server.browse_items(keyword="电影", item_type="Series", limit=3)
    assert not result.items and result.has_more and result.next_start_index == 3


def test_series_and_season_parent_browse(server: TrimeMedia) -> None:
    """
    剧集父节点返回分季卡片，季父节点返回分集卡片。

    :param server: 模拟飞牛客户端
    """
    season = fnapi.Item(guid="season-1", type=fnapi.Type.SEASON, title="第 1 季", season_number=1)
    server._api.season_list.return_value = [season]
    page = server.browse_items(parent_id="show")
    assert [card.item_id for card in page.items] == ["season-1"]
    assert page.items[0].item_type == "Season"

    server._api.season_list.return_value = []
    episode = fnapi.Item(
        guid="episode-1", type=fnapi.Type.EPISODE, title="第 1 集", season_number=1, episode_number=1
    )
    server._api.episode_list.return_value = [episode]
    page = server.browse_items(parent_id="season-1")
    assert [card.item_id for card in page.items] == ["episode-1"]
    assert page.items[0].item_type == "Episode"


def test_browse_without_library_lists_all_media(server: TrimeMedia) -> None:
    """
    未指定媒体库与父节点时省略祖先条件，返回全部媒体库下的电影与剧集。

    :param server: 模拟飞牛客户端
    """
    movie = fnapi.Item(guid="movie-1", type=fnapi.Type.MOVIE, title="电影")
    server._api.item_list.return_value = [movie]
    page = server.browse_items()
    assert [card.item_id for card in page.items] == ["movie-1"]
    server._api.item_list.assert_called_with(types=[fnapi.Type.MOVIE, fnapi.Type.TV], page=1, page_size=30)


def test_stream_session_uses_only_internal_origin(server: TrimeMedia) -> None:
    """
    文件清单中的播放网址不能接收凭据，原始流地址也不能带访问令牌。

    :param server: 模拟飞牛客户端
    """
    server._api.request.return_value = SimpleNamespace(success=True, data={"files": [
        {"guid": "blocked", "can_play": False},
        {"guid": "legacy"},
        {"guid": "file-2", "can_play": True, "url": "https://other.test/play"},
        {"guid": "file-3", "can_play": 1},
    ]})
    assert server.get_stream_url("movie", "Movie") == "https://nas.test:5666/v/api/v1/media/range/file-2"
    server._api.request.assert_called_once_with("/stream/list/movie", suppress_log=True)
    server._access_code = "enabled"
    server._api.cookies = {"access": "fixture"}
    session = server.prepare_playback_session("movie", media_source_id="file-3", username="private")
    assert session == {
        "play_session_id": None,
        "media_source_id": "file-3",
        "stream_url": "https://nas.test:5666/v/api/v1/media/range/file-3",
        "stream_headers": {"Authorization": "test-auth", "Cookie": "access=fixture"},
        "sync_mode": "userdata",
    }
    server._api.request.assert_called_with(
        "/stream", method="post", suppress_log=True,
        data={"media_guid": "file-3", "ip": "127.0.0.1", "header": {"User-Agent": ["Mozilla/5.0"]}},
    )


@pytest.mark.parametrize("source", ["missing", "blocked", "../other", "foo?token=unsafe", ""])
def test_invalid_selection_never_falls_back(server: TrimeMedia, source: str) -> None:
    """
    指定版本不存在、不可播或路径非法时不替换版本，不登记会话。

    :param server: 模拟飞牛客户端
    :param source: 被拒绝的版本
    """
    server._api.request.return_value = SimpleNamespace(success=True, data={"files": [
        {"guid": "valid", "can_play": True},
        {"guid": "blocked", "can_play": 0},
        {"guid": "../other"},
        {"guid": "foo?token=unsafe"},
    ]})
    assert server.get_stream_url("item", media_source_id=source) is None
    assert server.prepare_playback_session("item", media_source_id=source) is None
    assert all(call.args[0] == "/stream/list/item" for call in server._api.request.call_args_list)


def test_no_cross_account_or_external_requests(server: TrimeMedia) -> None:
    """
    账号凭据、主机及条目标识必须在向飞牛请求版本前校验。

    :param server: 模拟飞牛客户端
    """
    assert server.get_stream_url("item", user_token="another-account") is None
    assert server.prepare_playback_session("item", user_token="another-account") is None
    assert server.prepare_playback_session("../item") is None
    server._api.host = "https://another.test"
    assert server.get_stream_url("item") is None
    server._api.host = "https://nas.test:5666/v?token=test"
    assert server.get_stream_url("item") is None
    server._api.request.assert_not_called()


def test_session_rejected_on_login_change_or_post_failure(server: TrimeMedia) -> None:
    """
    列表读取后登录变更或登记失败时不能返回授权头。

    :param server: 模拟飞牛客户端
    """
    candidates = SimpleNamespace(success=True, data={"files": [{"guid": "valid"}]})
    server._api.request.side_effect = [candidates, SimpleNamespace(success=False)]
    assert server.prepare_playback_session("movie") is None

    def rotate_login(*_args: object, **_kwargs: object) -> SimpleNamespace:
        """
        模拟读取版本列表的同时切换飞牛登录令牌。

        :param _args: 当前请求的位置参数
        :param _kwargs: 当前请求的关键字参数
        :return: 旧账号获得的版本列表
        """
        server._api.token = "changed"
        return candidates

    server._api.request.side_effect = rotate_login
    assert server.prepare_playback_session("movie") is None


def test_get_item_detail_populates_media_sources_and_handles_missing_stream_list(server: TrimeMedia) -> None:
    """
    飞牛可播放条目详情会尽最大努力回填流文件版本列表，接口不可用时仍保留 can_play 并优雅降级为空列表。

    :param server: 模拟飞牛客户端
    """
    server._api.item.return_value = fnapi.Item(
        guid="movie-1", type=fnapi.Type.MOVIE, title="测试电影", duration=7200
    )
    server._api.request.return_value = SimpleNamespace(
        success=True,
        data={
            "files": [
                {"guid": "blocked", "can_play": False, "path": "/media/blocked.mkv"},
                {"guid": "file-1", "can_play": True, "path": "/media/Test.Movie.2160p.mkv", "size": 4096},
            ]
        },
    )
    detail = server.get_item_detail("movie-1")
    assert detail is not None and detail.can_play is True
    assert len(detail.media_sources) == 1
    assert detail.media_sources[0].id == "file-1"
    assert detail.media_sources[0].container == "mkv"
    assert detail.media_sources[0].name == "Test.Movie.2160p.mkv"

    server._api.request.side_effect = RuntimeError("stream list unavailable")
    fallback_detail = server.get_item_detail("movie-1")
    assert fallback_detail is not None and fallback_detail.can_play is True
    assert fallback_detail.media_sources == []


def test_report_progress_uses_play_record(server: TrimeMedia) -> None:
    """
    进度回传写入飞牛观看记录，并在接近片尾停止时标记已看。

    :param server: 模拟飞牛客户端
    """
    server._api.play_record.return_value = True
    server._api.set_watched.return_value = True

    playing = server.report_progress(
        "episode-1",
        position_ms=60_000,
        media_source_id="file-1",
        duration_ms=120_000,
        state="playing",
    )
    assert playing["reported"] is True
    assert playing["mode"] == "userdata"
    server._api.play_record.assert_called_with(
        "episode-1", media_guid="file-1", ts=60, duration=120
    )
    server._api.set_watched.assert_not_called()

    stopped = server.report_progress(
        "episode-1",
        position_ms=115_000,
        media_source_id="file-1",
        duration_ms=120_000,
        state="stopped",
    )
    assert stopped["reported"] is True
    server._api.set_watched.assert_called_once_with("episode-1", True)


def test_report_progress_skips_zero_position_and_unsupported(
    server: TrimeMedia,
) -> None:
    """
    起播零点不能覆盖断点；缺少播放文件或非法条目标识时回执不支持。

    :param server: 模拟飞牛客户端
    """
    started = server.report_progress("episode-1", position_ms=0, media_source_id="file-1")
    assert started["reported"] is True
    server._api.play_record.assert_not_called()

    missing_file = server.report_progress("episode-1", position_ms=5_000, media_source_id=None)
    assert missing_file["reported"] is False
    assert missing_file["mode"] == "unsupported"

    invalid_item = server.report_progress("../episode", position_ms=5_000, media_source_id="file-1")
    assert invalid_item["reported"] is False


def test_episode_without_title_falls_back_to_episode_number(server: TrimeMedia) -> None:
    """
    飞牛部分分集没有标题，仍要能出现在选集里，标题以集号兜底。

    :param server: 模拟飞牛客户端
    """
    episode = fnapi.Item(
        guid="episode-1", type=fnapi.Type.EPISODE, title="", season_number=1, episode_number=3
    )
    server._api.episode_list.return_value = [episode]
    episodes = server.get_season_episodes("show", season_id="season-1")
    assert episodes is not None
    assert [item.title for item in episodes] == ["第 3 集"]
