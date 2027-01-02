"""API 원본 응답 저장소(data/raw/).

한 단위는 (지역코드, 계약월)이고 폴더 하나에 저장한다.

    data/raw/11110/202001/page_001.xml
    data/raw/11110/202001/page_002.xml
    data/raw/11110/202001/meta.json

받은 쪽들을 먼저 '<계약월>.tmp' 폴더에 다 쓰고 meta.json을 마지막에 쓴 뒤 폴더 이름을 바꾼다.
그래서 meta.json이 있는 단위 폴더는 끝까지 받은 것이고, 받다가 멈춘 단위는 폴더가 생기지 않는다.
단위 폴더는 있는데 meta.json이 없으면 이 코드가 만든 모양이 아니다. 없는 것으로 보지 않고 CacheError로 알린다.

오류로 끝난 응답은 단위로 저장하지 않고, 원문을 따로 '_errors' 폴더에 파일 하나씩 남긴다(api.py).

    data/raw/_errors/20261222T004755Z_11110_202407_p001.json
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .errors import CacheError

META_FILE = "meta.json"
# 오류 응답의 원문을 남기는 폴더. 단위 폴더는 숫자 5자리라 이름이 겹치지 않는다.
ERROR_FOLDER = "_errors"
_LAWD_CD = re.compile(r"[0-9]{5}")
_DEAL_YM = re.compile(r"[0-9]{4}(0[1-9]|1[0-2])")


@dataclass(frozen=True, order=True)
class UnitKey:
    """적재 단위. 폴더 이름으로도 쓰므로 숫자 모양만 받는다."""

    lawd_cd: str
    deal_ym: str

    def __post_init__(self) -> None:
        if not _LAWD_CD.fullmatch(self.lawd_cd):
            raise ValueError(f"지역코드는 숫자 5자리여야 합니다: {self.lawd_cd!r}")
        if not _DEAL_YM.fullmatch(self.deal_ym):
            raise ValueError(f"계약월은 YYYYMM 모양이어야 합니다: {self.deal_ym!r}")

    def __str__(self) -> str:
        return f"{self.lawd_cd}/{self.deal_ym}"


@dataclass(frozen=True)
class UnitMeta:
    lawd_cd: str
    deal_ym: str
    fetched_at: datetime  # API에서 받은 때(UTC)
    total_count: int  # API가 알려 준 전체 건수
    rows_per_page: int
    page_files: tuple[str, ...]


@dataclass(frozen=True)
class CachedUnit:
    meta: UnitMeta
    pages: tuple[bytes, ...]

    def sha256(self) -> str:
        """쪽들을 순서대로 이은 해시. 적재 기록에 남겨 어떤 원본에서 넣었는지 가린다."""
        digest = hashlib.sha256()
        for body in self.pages:
            digest.update(len(body).to_bytes(8, "big"))
            digest.update(body)
        return digest.hexdigest()


class RawCache:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def unit_dir(self, key: UnitKey) -> Path:
        return self.root / key.lawd_cd / key.deal_ym

    def has(self, key: UnitKey) -> bool:
        """끝까지 받은 저장본이 있는지. 폴더는 있는데 meta.json이 없으면 CacheError를 낸다.

        손으로 meta.json만 지웠거나 폴더를 덜 지웠을 때 그렇게 된다. 저장본이 없는 것으로 보고 받으면, 쪽을 모두 받은
        뒤에야 write()가 폴더가 있다고 거절하고 다시 돌릴 때마다 같은 요청이 나간다.
        """
        folder = self.unit_dir(key)
        if (folder / META_FILE).is_file():
            return True
        if folder.exists():
            raise CacheError(
                f"{key}: 저장본 폴더는 있는데 {META_FILE}이 없어 끝까지 받은 것인지 알 수 없습니다({folder}). "
                "폴더를 지운 뒤 fetch로 다시 받으세요."
            )
        return False

    def read(self, key: UnitKey) -> CachedUnit:
        folder = self.unit_dir(key)
        meta_path = folder / META_FILE
        if not meta_path.is_file():
            raise CacheError(f"{key}: 저장본이 없습니다({meta_path}).")
        try:
            raw = json.loads(meta_path.read_text(encoding="utf-8"))
            meta = UnitMeta(
                lawd_cd=raw["lawd_cd"],
                deal_ym=raw["deal_ym"],
                fetched_at=datetime.fromisoformat(raw["fetched_at"]),
                total_count=int(raw["total_count"]),
                rows_per_page=int(raw["rows_per_page"]),
                page_files=tuple(raw["page_files"]),
            )
            pages = tuple((folder / name).read_bytes() for name in meta.page_files)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise CacheError(f"{key}: 저장본을 읽지 못했습니다({folder}): {exc}") from None
        if (meta.lawd_cd, meta.deal_ym) != (key.lawd_cd, key.deal_ym):
            raise CacheError(f"{key}: meta.json의 단위가 폴더와 다릅니다({folder}).")
        return CachedUnit(meta=meta, pages=pages)

    def write_error(self, name: str, record: dict[str, object]) -> Path:
        """오류 응답 기록 하나를 JSON 파일로 쓴다. 인증키를 가리는 일은 부르는 쪽(api.py)이 한다."""
        folder = self.root / ERROR_FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def write(
        self,
        key: UnitKey,
        pages: list[bytes],
        *,
        total_count: int,
        rows_per_page: int,
        fetched_at: datetime,
    ) -> CachedUnit:
        final = self.unit_dir(key)
        if final.exists():
            raise CacheError(f"{key}: 저장본 폴더가 이미 있습니다({final}). 온전하지 않으면 지우고 다시 받으세요.")
        tmp = final.with_name(final.name + ".tmp")
        if tmp.exists():
            shutil.rmtree(tmp)  # 지난번에 받다가 멈춘 흔적. 이 코드가 만든 임시 폴더다.
        tmp.mkdir(parents=True)

        names = []
        for number, body in enumerate(pages, start=1):
            name = f"page_{number:03d}.xml"
            (tmp / name).write_bytes(body)
            names.append(name)
        meta = UnitMeta(
            lawd_cd=key.lawd_cd,
            deal_ym=key.deal_ym,
            fetched_at=fetched_at,
            total_count=total_count,
            rows_per_page=rows_per_page,
            page_files=tuple(names),
        )
        meta_json = {
            "lawd_cd": meta.lawd_cd,
            "deal_ym": meta.deal_ym,
            "fetched_at": meta.fetched_at.isoformat(),
            "total_count": meta.total_count,
            "rows_per_page": meta.rows_per_page,
            "page_files": list(meta.page_files),
        }
        (tmp / META_FILE).write_text(json.dumps(meta_json, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, final)
        return CachedUnit(meta=meta, pages=tuple(pages))
