"""법령 검색의 채점(v0.4 결정 5와 8): 순위를 읽어 지표를 셈하고, 방법들을 문항끼리 견준다.

정답은 기관이 적은 조문의 번호이고(search_questions/), 순위는 검색하는 쪽(search/)이 쓴 파일이다. 여기서는 둘을 견주는
일만 한다. DB와 모델을 부르지 않고 요금이 없다.

    rankings.py   순위 한 줄의 모양과 줄을 세우는 규칙
    runs.py       실행 하나가 results/<판>/에 남기는 파일과 그 조건
    metrics.py    recall@k와 nDCG@10
    compare.py    두 방법의 차이: 순열 검정, Holm 보정, 부트스트랩 구간, v1.0에 붙일 방법
    selfcheck.py  답을 아는 가짜 순위로 채점기를 먼저 확인한다
    summary.py    요약 글
    __main__.py   명령(check, grade)
"""

from __future__ import annotations

# 판정에 드는 방법과 숫자만 적는 방법(RRF)의 이름. 순위 파일의 method에 적는 글자다.
KEYWORD = "keyword"
EMBEDDING = "embedding"
HYBRID = "hybrid"
RRF = "rrf"
METHOD_NAMES = {KEYWORD: "키워드", EMBEDDING: "임베딩", HYBRID: "하이브리드", RRF: "RRF"}

# 시험에서 재는 방법. dev에서는 설정을 바꾼 것을 다른 이름으로 얼마든지 더 적을 수 있지만, 시험은 dev에서 고른 것만 잰다.
TEST_METHODS = (KEYWORD, EMBEDDING, HYBRID, RRF)


def method_name(method: str) -> str:
    """사람이 읽는 이름. dev에서 설정을 바꾼 방법처럼 이름을 붙여 두지 않은 것은 적힌 글자 그대로다."""
    return METHOD_NAMES.get(method, method)
