"""국토교통부 아파트 매매 실거래가와 부동산 법령을 근거로 답하는 질의응답 에이전트(개인 과제).

v0.1은 실거래가 적재다.
- fetch: 공공데이터포털 API에서 (지역코드, 계약월) 단위로 받아 data/raw/에 저장한다.
- load: data/raw/의 원본을 읽어 PostgreSQL에 단위째 바꿔 넣는다.
- report: DB를 요약 SQL로 세어 --out에 적은 결과 파일을 쓴다(v0.1의 결과는 results/v0.1/load_summary.md).

v0.2는 그 DB에 SQL을 실행해 거래 질문에 답하는 에이전트다.
- role: 에이전트가 쓰는 읽기 전용 DB 계정을 만들고 확인한다.
- ask: 질문 하나에 답 하나를 낸다. Claude API를 부른다.
- questions: 평가용 질문과 정답을 만들고 확인한다.
- evaluate: 질문 세트로 에이전트를 돌려 기록하고 채점한다. run만 Claude API를 부른다.

v0.3은 에이전트를 그대로 두고 더 어려운 질문 세트로 다시 잰다.
- questions: v0.3의 문항(questions/v0.3/)을 만들고 확인한다. v0.2의 문항도 그대로 다룬다.
- evaluate: compare가 끝난 두 실행을 문항끼리 견준다. 프롬프트의 판은 run의 --prompt-version으로 고른다.

__version__은 태그를 단 판을 따른다. 다음 판의 태그를 달 때 올린다.
"""

__version__ = "0.3.0"
