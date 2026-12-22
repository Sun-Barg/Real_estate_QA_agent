"""평가용 질문 세트를 만들고 확인한다(v0.2 결정 6, 7).

    uv run python -m real_estate_qa_agent.questions build    # 문항과 정답을 만들어 questions/v0.2/에 쓴다
    uv run python -m real_estate_qa_agent.questions check    # 정답 SQL을 다시 돌려 파일의 정답과 같은지 본다
    uv run python -m real_estate_qa_agent.questions review   # 사람이 검수할 Markdown을 쓴다

문항 하나는 '틀' 하나에서 나온다. 틀은 구, 동, 단지, 기간 같은 빈칸이 있는 질문과 그 정답 SQL의 한 벌이고
templates/에 84개가 있다. 빈칸의 값은 seed를 고정한 난수로 DB에서 뽑고(draw.py), 정한 규칙에 걸리는 값은 버리고
다시 뽑는다(build.py). 정답은 정답 SQL을 DB에 돌린 결과다. 모델이 낸 답을 정답으로 쓰지 않는다.

모델 API와 공공데이터포털에 요청하지 않는다. DB는 에이전트의 읽기 전용 계정으로만 읽는다.
"""

from __future__ import annotations

from pathlib import Path

SET_VERSION = "v0.2"
# 2026-12-22에 문항을 뽑기 전에 정했다. 나온 문항을 보고 바꾸지 않는다.
SEED = "20261222"

QUESTIONS_DIR = Path("questions") / SET_VERSION
# dev는 프롬프트와 도구 설명을 고칠 때 보는 문항, test는 README의 숫자를 낼 문항이다.
SPLITS = ("dev", "test")
BUILD_RECORD = "build.json"


def questions_path(folder: Path, split: str) -> Path:
    return folder / f"{split}.jsonl"
