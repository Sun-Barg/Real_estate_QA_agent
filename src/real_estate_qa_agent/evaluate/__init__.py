"""질문 세트로 에이전트를 돌리고 채점한다(v0.2 결정 7~11, 2026-12-22와 2026-12-24에 정한 일곱 가지씩, v0.3 결정 4,
5, 7, 9와 2026-12-26에 정한 것 둘).

시험 세트를 돌리기 전에 굳힌 조건과 규칙은 docs/evaluation_v0.3.md에 있고, 규칙을 그렇게 정한 까닭은 docs/design_v0.3.md의
'채점 규칙'에 있다. v0.2의 것은 docs/evaluation_v0.2.md이고, 그 규칙 그대로 채점하는 코드는 태그 v0.2의 것이다.

    uv run python -m real_estate_qa_agent.evaluate check                           # 요금 없음
    uv run python -m real_estate_qa_agent.evaluate run pilot --set pilot --max-usd 3   # 요금이 나온다
    uv run python -m real_estate_qa_agent.evaluate grade pilot                     # 요금 없음
    uv run python -m real_estate_qa_agent.evaluate compare 기준-실행 새-실행       # 요금 없음

- check: 답을 미리 정해 둔 가짜 모델로 실행기와 채점기를 끝까지 돌려 본다. 정답을 내면 모두 맞고, 빈 답과 상수 답과
  함정 SQL의 답을 내면 모두 틀려야 한다(selfcheck.py). 돌릴 수 있는 질문 세트(v0.2와 v0.3)를 모두 본다.
- run: 세트의 문항을 회차 수만큼 돌리고 한 번 돌 때마다 기록 한 줄을 쓴다(runner.py). 모델을 부르기 전에 정답 SQL을
  다시 돌려 파일의 정답과 견주고, 위의 check를 이번에 돌릴 문항으로 한다. 멈췄으면 같은 명령을 다시 돌려 잇는다.
  시스템 프롬프트의 옛 판으로 돌리려면 --prompt-version N을 준다(prompt.py). 적지 않으면 가장 새 판이다.
- grade: 기록만 읽어 채점하고(grade.py) 요약을 쓴다(summary.py). 손으로 붙인 세부 원인이 있으면 합친다(causes.py).
  모델을 부르지 않으므로 몇 번이든 다시 할 수 있다. --without에 문항 번호를 적으면 그 문항들을 뺀 숫자도 함께 적는다.
- compare: 끝난 두 실행을 지금의 채점기로 다시 채점해 문항끼리 견준다(paired.py). 프롬프트의 판을 견줄 때 쓴다. 새 판의
  프롬프트에 적어 준 정답 규칙을 묻는 문항과 나머지를 나눠 적는다.

실행 하나가 폴더 하나다: data/runs/v0.3/<실행 이름>/ (저장소 맨 위에서 구한다. paths.py)
    conditions.json   시작할 때의 조건. 이어 할 때 하나라도 다르면 시작하지 않는다(conditions.py)
    records.jsonl     실행 기록(records.py)
    grades.jsonl      채점 결과. grade를 돌릴 때마다 새로 쓴다
    summary.md        요약. grade를 돌릴 때마다 새로 쓴다
    compare_<기준 실행>.md    기준 실행과 견준 글. compare를 돌릴 때마다 새 실행의 폴더에 새로 쓴다

시험 문항의 글과 정답은 화면에 찍지 않는다. 번호, 끝난 모양, 비용만 찍는다. 프롬프트를 고치는 사람(과 모델)이 화면에서
시험 문항을 보게 되면 시험 점수가 실제보다 높게 나온다.
"""

from __future__ import annotations

from collections.abc import Sequence

from ..questions import SET_VERSION
from ..questions.spec import Question

# --set에 적는 이름마다 (질문 세트의 판, 그 문항이 든 파일). pilot, dev, test는 지금 세트의 문항이고, v0.2-dev와
# v0.2-test는 v0.2의 문항을 다시 묻는 것이다. 시범(pilot)은 dev 파일에서 종류마다 맨 앞 문항을 하나씩 고른다.
SETS: dict[str, tuple[str, str]] = {
    "pilot": (SET_VERSION, "dev"),
    "dev": (SET_VERSION, "dev"),
    "test": (SET_VERSION, "test"),
    "v0.2-dev": ("v0.2", "dev"),
    "v0.2-test": ("v0.2", "test"),
}
# 명령에 따로 적지 않으면 도는 회차 수. v0.2의 dev는 세 번씩, v0.2의 시험은 한 번이다(v0.3 결정 7).
REPEATS: dict[str, int] = {"pilot": 1, "dev": 3, "test": 3, "v0.2-dev": 3, "v0.2-test": 1}


def asks_test_questions(name: str) -> bool:
    """세트 name이 시험 문항을 묻는지. 그런 실행은 커밋 하나에 묶고(conditions.py), 요약에는 비용 어림 대신 통과 기준에
    대한 말을 적는다(summary.py)."""
    return SETS[name][1] == "test"


def set_label(name: str) -> str:
    """요약에 적을 세트의 이름. 질문 세트의 판을 함께 적는다. 숫자가 어느 문항에서 나왔는지는 판이 말해 준다."""
    return f"{name}(질문 세트 {SETS[name][0]})"


def pick(name: str, questions: Sequence[Question]) -> list[Question]:
    """세트 name에 드는 문항. questions는 SETS[name]이 가리키는 파일의 문항 전체다."""
    if name != "pilot":
        return list(questions)
    first: dict[str, Question] = {}
    for question in questions:
        first.setdefault(question.category, question)
    return list(first.values())
