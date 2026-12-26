"""v0.3 세트의 정답을 원본 XML에서 SQL 없이 다시 세어 견준다.

    uv run python tests/recount_v03.py    # data/raw/와 questions/v0.3/만 읽는다. DB와 네트워크를 쓰지 않는다

질문 글을 읽는 정규식과 다시 세는 함수는 종류마다 그 테스트 파일에 있고 여기서는 모아서 부르기만 한다. 거래 장부와 XML
읽기, 견주는 규칙은 recount.py의 것이다. 질문 틀의 글을 고치면 그 종류의 테스트 파일에서 정규식도 함께 고친다.
"""

from __future__ import annotations

import sys
from types import ModuleType

import test_questions_v03
import test_questions_v03_g
import test_questions_v03_i
import test_questions_v03_j
import test_questions_v03_k
from recount import Book, compare_with_xml

from real_estate_qa_agent.questions.spec import Question

KINDS: dict[str, ModuleType] = {
    "G": test_questions_v03_g,
    "H": test_questions_v03,
    "I": test_questions_v03_i,
    "J": test_questions_v03_j,
    "K": test_questions_v03_k,
}
# 질문 글을 읽어 자료와 견줄 수 있는 문항. 정답 SQL이 없는 K의 앞 여섯은 자료에 정말 없는 것을 묻는지 본다.
READABLE = {template_id for module in KINDS.values() for template_id in module.READERS} | set(
    test_questions_v03_k.ASKED
)


def differences(question: Question, book: Book) -> list[str]:
    """질문 글을 읽어 다시 센 값과 파일의 정답이 다른 곳. 같으면 빈 목록."""
    return KINDS[question.id[0]].differences(question, book)


if __name__ == "__main__":
    sys.exit(compare_with_xml("v0.3", differences, READABLE))
