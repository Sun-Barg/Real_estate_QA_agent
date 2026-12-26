"""평가용 질문 세트를 만들고 확인한다(v0.2 결정 6, 7과 v0.3 결정 1, 2, 3, 8, 10).

    uv run python -m real_estate_qa_agent.questions build    # 문항과 정답을 만들어 questions/v0.3/에 쓴다
    uv run python -m real_estate_qa_agent.questions check    # 정답 SQL을 다시 돌려 파일의 정답과 같은지 본다
    uv run python -m real_estate_qa_agent.questions review   # 사람이 검수할 Markdown을 쓴다

문항 하나는 '틀' 하나에서 나온다. 틀은 구, 동, 단지, 기간 같은 빈칸이 있는 질문과 그 정답 SQL의 한 벌이고
templates/에 세트마다 있다(v0.2는 84개, v0.3은 80개). 빈칸의 값은 seed를 고정한 난수로 DB에서 뽑고(draw.py),
정한 규칙에 걸리는 값은 버리고 다시 뽑는다(build.py). 정답은 정답 SQL을 DB에 돌린 결과다. 모델이 낸 답을 정답으로
쓰지 않는다.

세트는 판마다 하나다. 앞 판의 세트는 굳힌 파일을 그대로 두고 다시 만들지 않는다. check와 review는 --set으로 앞 판의
파일도 읽는다.

모델 API와 공공데이터포털에 요청하지 않는다. DB는 에이전트의 읽기 전용 계정으로만 읽는다.
"""

from __future__ import annotations

from pathlib import Path

# 세트의 판. 맨 뒤가 지금 만드는 세트다.
SET_VERSIONS = ("v0.2", "v0.3")
SET_VERSION = SET_VERSIONS[-1]
# 세트마다 문항을 뽑기 전에 정한 seed. 나온 문항을 보고 바꾸지 않는다. v0.2는 2026-12-22에, v0.3은 2026-12-26에 정했다.
SEEDS = {"v0.2": "20261222", "v0.3": "20261226"}
SEED = SEEDS[SET_VERSION]
# 세트에 드는 틀을 가리는 틀 번호의 첫 글자.
SET_LETTERS = {"v0.2": "ABCDEF", "v0.3": "GHIJK"}

# dev는 프롬프트와 도구 설명을 고칠 때 보는 문항, test는 README의 숫자를 낼 문항이다.
SPLITS = ("dev", "test")


def questions_dir(version: str = SET_VERSION) -> Path:
    return Path("questions") / version


QUESTIONS_DIR = questions_dir()


def questions_path(folder: Path, split: str) -> Path:
    return folder / f"{split}.jsonl"


def record_path(folder: Path, split: str) -> Path:
    """문항을 만든 기록. dev와 시험을 따로 쓴다. 프롬프트를 고치는 쪽은 dev의 것만 본다.

    v0.2의 기록은 questions/v0.2/build.json 하나에 함께 있다. 그 파일은 굳힌 그대로 둔다.
    """
    return folder / f"build_{split}.json"
