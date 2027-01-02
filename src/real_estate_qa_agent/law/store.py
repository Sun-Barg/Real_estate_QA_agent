"""법제처 응답의 저장본. 요청 하나가 폴더 하나다.

    data/raw/law/list/주택법/response.xml                  이름으로 찾은 목록
    data/raw/law/list/주택법/meta.json                     청한 것, 받은 때
    data/raw/law/body/001234_567890_20260101/response.xml  법령 하나의 본문(법령ID_법령일련번호_시행일자)
    data/raw/law/body/001234_567890_20260101/meta.json
    data/raw/law/_errors/                                  오류로 끝난 응답(requester.py)

폴더를 쓰고 알아보는 규칙은 거래의 저장본과 같다(cache.save_folder, cache.is_saved). 응답은 인증키를 가린 것을 저장한다.

법령이 개정되었는지 다시 보려면 list/ 폴더만 치우고 fetch를 돌린다. 본문의 폴더 이름에 법령일련번호와 시행일자가 들어 있어,
바뀐 법령의 본문만 새로 받는다.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..cache import META_FILE, is_saved, save_folder
from ..errors import CacheError
from .parse import ListedLaw

RESPONSE_FILE = "response.xml"


@dataclass(frozen=True)
class Saved:
    body: bytes
    fetched_at: datetime


class LawStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def list_dir(self, name: str) -> Path:
        return self.root / "list" / name

    def body_dir(self, law: ListedLaw) -> Path:
        return self.root / "body" / f"{law.law_id}_{law.mst}_{law.effective_on:%Y%m%d}"

    def read(self, folder: Path) -> Saved | None:
        """저장본. 받은 적이 없으면 None이고, 폴더가 온전하지 않으면 CacheError를 낸다."""
        what = self._name(folder)
        if not is_saved(folder, what):
            return None
        try:
            meta = json.loads((folder / META_FILE).read_text(encoding="utf-8"))
            return Saved((folder / RESPONSE_FILE).read_bytes(), datetime.fromisoformat(meta["fetched_at"]))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise CacheError(f"{what}: 저장본을 읽을 수 없습니다({folder}): {type(exc).__name__}") from None

    def write(self, folder: Path, saved: Saved, request: Mapping[str, str | int]) -> None:
        meta = {"request": dict(request), "fetched_at": saved.fetched_at.isoformat()}
        save_folder(folder, {RESPONSE_FILE: saved.body}, meta, self._name(folder))

    def _name(self, folder: Path) -> str:
        return folder.relative_to(self.root).as_posix()
