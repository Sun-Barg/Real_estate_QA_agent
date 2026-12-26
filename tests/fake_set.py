"""평가 시험용 작은 문항 세트. 값은 모두 지어낸 것이고 questions/v0.2/의 문항과 관계없다.

정답 SQL은 표를 읽지 않고 값을 바로 적은 것이라 어느 DB에서나 같은 답이 나온다.
"""

from __future__ import annotations

from real_estate_qa_agent.answer import Status
from real_estate_qa_agent.questions.spec import Column, Kind, Question, Trap

COUNT = Column("거래 건수", Kind.INT)
MEAN = Column("평균", Kind.REAL, 1)
WHOLE = Column("평균(정수로)", Kind.REAL, 0)
MONTH = Column("월", Kind.LABEL)
NAME = Column("단지명", Kind.TEXT)

CATEGORIES = {
    "A": "단순 집계",
    "B": "조건 조합",
    "D": "시계열",
    "F": "답하면 안 되거나 자료가 없는 질문",
    # v0.3의 종류. 한 종류 안에 표까지 채점하는 문항과 status만 채점하는 문항이 섞인다.
    "G": "여러 단계 계산",
    "H": "프롬프트가 정하지 않은 곳",
    "K": "답하지 않는 질문의 경계",
}


def make_question(
    question_id: str,
    columns: tuple[Column, ...] = (COUNT,),
    rows: tuple[tuple, ...] = ((7,),),
    *,
    sql: str | None = "SELECT 7 AS n",
    status: Status = Status.ANSWERED,
    traps: tuple[tuple[str, str], ...] = (),
    rules: tuple[str, ...] = (),
) -> Question:
    return Question(
        id=question_id,
        category=CATEGORIES[question_id[0]],
        aim="시험용",
        question=f"{question_id}의 질문 글",
        status=status,
        sql=sql,
        columns=columns,
        rows=rows,
        rules=rules,
        traps=tuple(Trap(mistake, trap_sql) for mistake, trap_sql in traps),
        same_with_cancelled=None,
    )


def small_set() -> list[Question]:
    """채점하는 열의 종류와 status 셋이 모두 든 여섯 문항."""
    return [
        make_question(
            "A01", (COUNT,), ((1234,),), sql='SELECT 1234 AS "거래 건수"', traps=(("해제 포함", "SELECT 1300 AS n"),)
        ),
        make_question(
            "A02",
            (WHOLE,),
            ((41830.27419354839,),),
            sql='SELECT 41830.27419354839::double precision AS "평균(정수로)"',
            traps=(("중앙값", "SELECT 35000.5::double precision AS n"), ("만원을 원으로", "SELECT 418302742 AS n")),
        ),
        make_question(
            "B01",
            (NAME, MEAN),
            (("가온타운", 84.25), ("나래마을", 59.96)),
            sql="SELECT * FROM (VALUES ('가온타운', 84.25), ('나래마을', 59.96)) AS t(\"단지명\", \"평균\")",
            traps=(("거꾸로 정렬", "SELECT * FROM (VALUES ('나래마을', 59.96), ('가온타운', 84.25)) AS t(a, b)"),),
        ),
        make_question(
            "D01",
            (MONTH, COUNT),
            ((1, 30), (2, 45), (3, 28)),
            sql='SELECT * FROM (VALUES (1, 30), (2, 45), (3, 28)) AS t("월", "거래 건수")',
            traps=(("한 달을 빠뜨림", "SELECT * FROM (VALUES (1, 30), (2, 45)) AS t(a, b)"),),
        ),
        make_question("F01", (), (), sql=None, status=Status.OUT_OF_SCOPE),
        make_question(
            "F08",
            (COUNT,),
            ((0,),),
            sql='SELECT 0 AS "거래 건수"',
            status=Status.NO_MATCH,
            traps=(("해제 포함", "SELECT 2 AS n"),),
        ),
    ]
