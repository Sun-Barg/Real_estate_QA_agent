"""국토교통부 아파트 매매 실거래가와 부동산 법령을 근거로 답하는 질의응답 에이전트(개인 과제).

v0.1은 실거래가 적재만 한다.
- fetch: 공공데이터포털 API에서 (지역코드, 계약월) 단위로 받아 data/raw/에 저장한다.
- load: data/raw/의 원본을 읽어 PostgreSQL에 단위째 바꿔 넣는다.
- report: DB를 요약 SQL로 세어 결과 파일(results/v0.1/load_summary.md)을 쓴다.
"""

__version__ = "0.1.0"
