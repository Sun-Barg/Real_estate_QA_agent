# Real_estate_QA_agent

국토교통부 아파트 매매 실거래가와 부동산 관련 법령을 근거로 답하는 질의응답 에이전트를 만드는 개인 과제입니다. 지금은 첫 단계인 v0.1(실거래가 적재)을 만들고 있습니다.

## 먼저 알려 둘 것

- 데이터 출처: 공공데이터포털의 「국토교통부_아파트 매매 실거래가 상세 자료」 OpenAPI(<https://www.data.go.kr/data/15126468/openapi.do>)입니다.
- 이 저장소는 국토교통부, 한국부동산원, 공공데이터포털과 관계없는 개인 과제입니다.
- 이 도구가 내는 숫자와 답은 틀릴 수 있습니다. 중요한 판단에는 원문 자료를 직접 확인하세요.
- 법률·세무 자문이나 투자 권유가 아닙니다.
- API 원본 응답과 데이터베이스는 저장소에 올리지 않습니다. 직접 돌려 보려면 공공데이터포털에서 활용신청을 하고 자기 인증키를 받아야 합니다.

## v0.1이 하는 일

서울 25개 구의 아파트 매매 신고 자료(계약월 2020-01 ~ 2026-10)를 받아 PostgreSQL에 넣습니다. 일은 두 명령으로 나뉩니다.

- `fetch`: API에서 (지역코드, 계약월) 단위로 받아 `data/raw/`에 저장합니다. 저장된 단위는 다시 요청하지 않습니다. 요청 사이에 1초 이상 쉬고, 오류가 나면 재시도하지 않고 멈춥니다. 한 번 실행에 보낼 요청 수 상한은 9,000건입니다(`--max-requests`로 바꿀 수 있습니다).
- `load`: `data/raw/`의 저장본을 읽어 단위마다 그 단위의 행을 모두 지우고 새로 넣습니다. 같은 단위를 몇 번 넣어도 한 벌만 남습니다. 네트워크와 인증키를 쓰지 않습니다.

둘을 나눈 것은 넣는 쪽(XML 읽기와 형식 확인)을 고칠 때 API 트래픽을 다시 쓰지 않기 위해서입니다. 설계와 이유는 [docs/design.md](docs/design.md)에 있습니다.

데이터베이스에는 표 세 개와 뷰 하나가 있습니다.

| 이름 | 내용 |
|---|---|
| `apt_trade` | 거래 한 건이 한 행. 해제된 거래도 행으로 남깁니다(`cdeal_type = 'O'`). 아파트 동(`aptDong`)은 넣지 않습니다. |
| `region` | 지역코드와 구 이름 |
| `load_log` | 단위를 넣을 때마다 남기는 기록(받은 때, API가 알려 준 전체 건수, 넣은 행 수, 원본 해시) |
| `apt_trade_not_cancelled` | 집계용 뷰. 해제된 거래를 뺍니다. |

## 준비

필요한 것: Docker Desktop, [uv](https://docs.astral.sh/uv/), 공공데이터포털 인증키. 명령은 Windows PowerShell 기준입니다.

```powershell
Copy-Item .env.example .env   # .env를 열어 인증키와 DB 비밀번호를 적는다
docker compose up -d          # PostgreSQL 18 + pgvector
uv sync
uv run pytest
```

`uv run pytest`는 `.env`의 데이터베이스에 임시 스키마를 만들어 시험하고 끝나면 지웁니다. 데이터베이스가 떠 있지 않으면 DB 시험은 건너뛰고, 끝에 건너뛴 이유를 보여 줍니다.

## 실행

처음에는 한 구, 한 달만 받아서 값의 모양을 확인합니다.

```powershell
uv run python -m real_estate_qa_agent.ingest fetch --from 2024-07 --to 2024-07 --region 11110
uv run python -m real_estate_qa_agent.ingest load --from 2024-07 --to 2024-07 --region 11110
docker compose exec db psql -U reqa -d reqa -f /sql/examples/03_value_shapes.sql
```

기간과 지역을 주지 않으면 v0.1의 전체 범위(서울 25개 구, 2020-01 ~ 2026-10)를 받습니다. 단위가 2,050개(82개월 × 25개 구)이고 단위마다 요청이 한 번 이상이므로, 요청 사이 1초만 쳐도 34분 넘게 걸립니다.

```powershell
uv run python -m real_estate_qa_agent.ingest fetch
uv run python -m real_estate_qa_agent.ingest load
docker compose exec db psql -U reqa -d reqa -f /sql/examples/02_load_check.sql
```

`fetch`가 한도 오류로 멈추면 받은 단위는 저장되어 있으니, 한도가 풀린 뒤 같은 명령을 다시 실행하면 이어서 받습니다. 받은 단위를 새로 받고 싶으면 `data/raw/<지역코드>/<계약월>/` 폴더를 지우고 다시 실행합니다. psql 출력의 한글이 깨져 보이면 PowerShell에서 먼저 `chcp 65001`을 실행해 보세요.

예시 SQL은 [sql/examples/](sql/examples/)에 있습니다.

## 결과

v0.1의 결과(적재한 건수와 점검 결과)는 첫 전체 적재를 마친 뒤 조건과 함께 여기에 적습니다. 아직 없습니다.

## 라이선스

코드는 [MIT](LICENSE)입니다. 데이터의 이용 조건은 공공데이터포털의 해당 데이터 페이지를 따릅니다.
