"""
验证繁体字幕识别与默认字幕语言标记。
"""

from pathlib import Path

import pytest

from app.modules.filemanager.transhandler import TransHandler
from app.runtime.config import settings
from app.schemas.file import FileItem


@pytest.fixture
def _restore_subtitle_setting():
    """
    在字幕命名用例结束后恢复默认字幕语言，避免影响后续测试。
    """
    original = settings.DEFAULT_SUB
    try:
        yield
    finally:
        settings.DEFAULT_SUB = original


def _rename_subtitle(sub_name: str, default_sub: str) -> Path:
    """
    直接调用字幕重命名逻辑，覆盖语言标签识别与默认字幕标记。
    """
    settings.DEFAULT_SUB = default_sub
    sub_item = FileItem(
        storage="local",
        type="file",
        path=f"/source/{sub_name}.srt",
        name=sub_name,
        extension="srt",
    )
    target_file = Path("/target/24 Hours.2001.S02E01.[tmdbid=14064].srt")
    return TransHandler._TransHandler__rename_subtitles(sub_item, target_file)


@pytest.mark.usefixtures("_restore_subtitle_setting")
def test_traditional_chinese_subtitle_is_not_misclassified_as_simplified() -> None:
    """
    issue #5703: “繁体中文” 不应命中简中兜底规则，也不应被打上默认简中标签。
    """
    renamed = _rename_subtitle("24.Hours.S02E01.繁体中文", default_sub="zh-cn")
    assert renamed.name == "24 Hours.2001.S02E01.[tmdbid=14064].zh-tw.srt"


@pytest.mark.usefixtures("_restore_subtitle_setting")
def test_traditional_chinese_subtitle_can_be_marked_as_default() -> None:
    """
    当默认字幕设置为繁中时，仍应保留正确的繁中语言后缀并追加 default 标记。
    """
    renamed = _rename_subtitle("24.Hours.S02E01.繁体中文", default_sub="zh-tw")
    assert renamed.name == "24 Hours.2001.S02E01.[tmdbid=14064].default.zh-tw.srt"


@pytest.mark.usefixtures("_restore_subtitle_setting")
@pytest.mark.parametrize(
    ("sub_name", "default_sub", "expected_tag"),
    [
        ("Example.Show.S01E03.eng.srt", "zh-cn", ".eng"),
        ("Example.Show.S01E03.en.srt", "zh-cn", ".eng"),
        ("Example.Show.S01E03.en.srt", "eng", ".default.eng"),
        ("Example.Show.S01E03.English.srt", "zh-cn", ".eng"),
        ("Mieux.en.France.S01E03.srt", "eng", ""),
        ("Example.Show.S01E03.zh.en.srt", "zh-cn", ".default.chi.zh-cn"),
    ],
)
def test_english_subtitle_tag_before_extension(sub_name: str, default_sub: str, expected_tag: str) -> None:
    """
    扩展名前的 en/english 标记应与 eng 等价；片名中的 en 不视为语言标记，中文标记仍优先。
    """
    renamed = _rename_subtitle(sub_name, default_sub=default_sub)
    assert renamed.name == f"24 Hours.2001.S02E01.[tmdbid=14064]{expected_tag}.srt"


@pytest.mark.usefixtures("_restore_subtitle_setting")
@pytest.mark.parametrize(
    ("simplified", "traditional"),
    [
        ("zh-Hans", "zh-Hant"),
        ("zh_Hans_CN", "zh_Hant_TW"),
        ("zh-Hans-SG", "zh-Hant-HK"),
        ("简体中文", "繁體中文"),
        ("簡體", "繁體"),
        ("简中字幕", "繁中字幕"),
        ("简日双语", "繁日双语"),
        ("简英", "繁英"),
    ],
)
def test_simplified_and_traditional_subtitles_keep_separate_targets(simplified: str, traditional: str) -> None:
    """
    同一集的简体与繁体字幕应得到各自的语言标记；目标同名时后整理的字幕会覆盖先整理的字幕。

    :param simplified: 字幕文件名中的简体标记
    :param traditional: 字幕文件名中的繁体标记
    """
    names = [
        _rename_subtitle(f"Example.Show.S01E03.{tag}.srt", default_sub="zh-cn").name
        for tag in (simplified, traditional)
    ]
    assert names == [
        "24 Hours.2001.S02E01.[tmdbid=14064].default.chi.zh-cn.srt",
        "24 Hours.2001.S02E01.[tmdbid=14064].zh-tw.srt",
    ]


@pytest.mark.usefixtures("_restore_subtitle_setting")
@pytest.mark.parametrize(
    ("sub_name", "expected_tag"),
    [
        ("[Group] Example Show [03][简繁日双语].sc.srt", ".default.chi.zh-cn"),
        ("[Group] Example Show [03][简繁日双语].tc.srt", ".zh-tw"),
        ("[Group] Example Show [03][简繁中字].chs.srt", ".default.chi.zh-cn"),
        ("[Group] Example Show [03][简繁中字].cht.srt", ".zh-tw"),
        ("Dear.Hans.2024.srt", ""),
    ],
)
def test_release_name_does_not_override_subtitle_tag(sub_name: str, expected_tag: str) -> None:
    """
    发布名标注简繁都有时以文件自身标记为准；人名 Hans 没有 zh 前缀，不识别为简体。

    :param sub_name: 带发布名的字幕文件名
    :param expected_tag: 目标文件名应追加的语言标记，未识别时为空
    """
    renamed = _rename_subtitle(sub_name, default_sub="zh-cn")
    assert renamed.name == f"24 Hours.2001.S02E01.[tmdbid=14064]{expected_tag}.srt"
