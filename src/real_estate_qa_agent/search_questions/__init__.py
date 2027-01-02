"""법령 검색을 견줄 질문과 정답 조문(v0.4 결정 3 ~ 6).

질문은 기관이 공개한 것을 쓰고, 정답은 그 기관이 답에 근거로 적은 조문의 번호다. 모델이 질문을 쓰거나 정답을 붙이지
않는다. 질문 파일의 모양은 spec.py에 있고, 검색 방법을 돌리는 쪽과 채점하는 쪽도 그 모양으로 읽는다.

dev는 방법을 고를 때 쓰고 시험은 한 번만 잰다. 검색 방법을 고르고 고치는 동안에는 시험 질문을 열지 않는다.
"""

from __future__ import annotations

from pathlib import Path

from .. import paths

# 질문 세트의 판. 파일은 questions/<판>/ 아래에 있다.
SET_VERSION = "v0.4"
# dev는 검색 방법과 그 설정을 고를 때 보는 질문, test는 README의 숫자를 낼 질문이다.
SPLITS = ("dev", "test")


def questions_dir() -> Path:
    return paths.from_root(Path("questions") / SET_VERSION)


def questions_path(split: str) -> Path:
    """질문 파일의 자리. 저장소 맨 위에서 구한다(paths.py)."""
    if split not in SPLITS:
        raise ValueError(f"질문 세트는 {', '.join(SPLITS)} 가운데 하나입니다: {split!r}")
    return questions_dir() / f"{split}.jsonl"
