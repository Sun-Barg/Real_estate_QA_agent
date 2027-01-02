"""저장본(data/raw/) 시험: 단위의 모양, 온전하지 않은 폴더 알아보기, 있는 폴더를 덮어쓰지 않기.

받기와 넣기가 저장본을 쓰는 모습은 test_api.py와 test_ingest.py에 있다.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fakes import FETCHED_AT, items_for, make_page

from real_estate_qa_agent.cache import RawCache, UnitKey
from real_estate_qa_agent.errors import CacheError

KEY = UnitKey("11110", "202407")
OTHER = UnitKey("11140", "202408")


@pytest.fixture
def cache(tmp_path: Path) -> RawCache:
    return RawCache(tmp_path / "raw")


def save(cache: RawCache, key: UnitKey, items: int = 1) -> Path:
    """가짜 단위 하나를 저장하고 그 폴더를 돌려준다."""
    cache.write(key, [make_page(items_for(key, items))], total_count=items, rows_per_page=1000, fetched_at=FETCHED_AT)
    return cache.unit_dir(key)


@pytest.mark.parametrize(
    "lawd_cd", ["", "1111", "111100", "1111a", "11 10", "../..", "11110\n", "\uff11\uff11\uff11\uff11\uff10"]
)
def test_region_code_must_be_five_digits(lawd_cd: str) -> None:
    """지역코드와 계약월은 저장본 폴더의 이름이 된다. 숫자가 아닌 것이 섞이면 다른 폴더를 가리킬 수 있다."""
    with pytest.raises(ValueError, match="지역코드"):
        UnitKey(lawd_cd, "202407")


@pytest.mark.parametrize("deal_ym", ["", "20247", "2024-07", "202400", "202413", "2024071", "../../x", "202407\n"])
def test_month_must_be_yyyymm(deal_ym: str) -> None:
    with pytest.raises(ValueError, match="계약월"):
        UnitKey("11110", deal_ym)


def test_saved_unit_is_read_back(cache: RawCache) -> None:
    assert cache.has(KEY) is False
    save(cache, KEY, items=3)
    assert cache.has(KEY) is True
    unit = cache.read(KEY)
    assert (unit.meta.total_count, unit.meta.fetched_at, unit.pages) == (
        3,
        FETCHED_AT,
        (make_page(items_for(KEY, 3)),),
    )


def test_folder_without_meta_is_neither_saved_nor_missing(cache: RawCache) -> None:
    (save(cache, KEY) / "meta.json").unlink()
    with pytest.raises(CacheError, match=r"^11110/202407: .*meta\.json이 없어"):
        cache.has(KEY)


def test_folder_left_by_an_interrupted_fetch_counts_as_missing(cache: RawCache) -> None:
    """받다가 멈추면 이름이 '<계약월>.tmp'인 폴더만 남는다. 저장본이 없는 것이고 다시 받을 때 지운다."""
    leftover = cache.unit_dir(KEY).with_name("202407.tmp")
    leftover.mkdir(parents=True)
    (leftover / "page_009.xml").write_bytes(b"old")
    assert cache.has(KEY) is False
    folder = save(cache, KEY)
    assert not leftover.exists()
    assert sorted(path.name for path in folder.iterdir()) == ["meta.json", "page_001.xml"]


def test_meta_of_another_unit_is_refused(cache: RawCache) -> None:
    """폴더를 손으로 옮기거나 이름을 바꾼 경우다. 그대로 넣으면 다른 구나 다른 달의 행이 바뀐다."""
    folder = save(cache, KEY)
    target = cache.unit_dir(OTHER)
    target.parent.mkdir(parents=True)
    folder.rename(target)
    with pytest.raises(CacheError, match=r"^11140/202408: meta\.json의 단위가 폴더와 다릅니다"):
        cache.read(OTHER)


@pytest.mark.parametrize("text", ["", '{"lawd_cd": "11110", ', "[]", "{}", "null"])
def test_broken_meta_is_a_cache_error(cache: RawCache, text: str) -> None:
    (save(cache, KEY) / "meta.json").write_text(text, encoding="utf-8")
    with pytest.raises(CacheError, match="^11110/202407: 저장본을 읽지 못했습니다"):
        cache.read(KEY)


def test_lost_page_is_a_cache_error(cache: RawCache) -> None:
    (save(cache, KEY) / "page_001.xml").unlink()
    with pytest.raises(CacheError, match="^11110/202407: 저장본을 읽지 못했습니다"):
        cache.read(KEY)


def test_saved_unit_is_never_overwritten(cache: RawCache) -> None:
    folder = save(cache, KEY, items=3)
    before = (folder / "page_001.xml").read_bytes()
    with pytest.raises(CacheError, match="이미 있습니다"):
        save(cache, KEY, items=1)
    assert (folder / "page_001.xml").read_bytes() == before
