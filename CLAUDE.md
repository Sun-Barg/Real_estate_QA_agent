# 이 저장소에서 일할 때

- 인증키(공공데이터포털, 법제처, 모델 API)와 DB 비밀번호는 환경 변수나 `.env`에서만 읽는다. 저장소, 테스트, 문서의 예시, 커밋 메시지에 키 값을 적지 않는다. 테스트에는 `tests/fakes.py`의 가짜 키만 쓴다.
- 데이터는 공식 API로만 받는다. 받은 응답은 `data/raw/`에 저장하고 같은 요청을 다시 보내지 않는다. 요청 사이에 1초 이상 두고, 한도 오류(22, 23)를 받으면 재시도하지 않고 멈춘다.
- 테스트용 XML은 가짜 값으로 만든다. 실제 응답을 테스트 파일로 옮기지 않는다.
- `data/`, `.env`, `claude/`는 올리지 않는다(.gitignore).
- 커밋 전에 `uv run pytest`를 돌린다. DB 시험이 건너뛰어졌으면 그 사실을 함께 알린다.
- 응답 형식에 대한 가정(정상 결과코드, 해제여부 값 등)을 바꾸면 `src/real_estate_qa_agent/parse.py`, `schema.sql`, 테스트를 함께 고치고 `docs/design_v0.1.md`의 변경 기록에 적는다(태그를 단 판의 본문은 고치지 않는다. 규칙은 `docs/design.md`).
- 시스템 프롬프트(`src/real_estate_qa_agent/system_prompt.md`)의 본문을 고치면 판 번호를 올리고 `tests/test_prompt.py`의 `KNOWN_VERSIONS`에 새 해시를 더한다. 실행 기록에 쓰인 판의 해시는 고치지 않는다.
- 시스템 프롬프트와 도구 설명은 dev 문항만 보고 고친다. 그 일을 하는 세션은 `questions/v0.2/test.jsonl`과 `data/review/v0.2/test.md`, 시험 세트를 돌린 기록과 채점 결과(`data/runs/v0.2/`와 `results/v0.2/` 아래)를 열지 않는다. 정답과 견주려고 따로 쓴 SQL과 그 결과(`questions/v0.2_crosscheck/`), 시험 문항의 틀이 든 `src/real_estate_qa_agent/questions/templates/`, `tests/recount.py`, `tests/test_questions*.py`, `docs/questions_v0.2.md`도 열지 않는다. 문항을 만든 기록 `questions/v0.2/build.json`과 문항을 만드는 코드 `src/real_estate_qa_agent/questions/build.py`에도 시험 문항 틀의 성질이 적혀 있어 열지 않는다.
- `questions/v0.2/`의 파일은 `python -m real_estate_qa_agent.questions build`가 쓴다. 손으로 고치지 않고, 커밋한 뒤에는 다시 만들지도 않는다. `questions/v0.2_crosscheck/`의 두 파일도 정답과 견주기 전에 굳힌 것이라 고치지 않는다. 질문 틀의 글을 고치면 `tests/recount.py`의 정규식도 함께 고치고 `uv run python tests/recount.py`로 원본 XML과 다시 견준다.
- `python -m real_estate_qa_agent.ask`와 `python -m real_estate_qa_agent.evaluate run`은 모델 API를 불러 요금이 나온다. 작성자가 PC에서만 돌린다. `evaluate check`와 `evaluate grade`는 요금이 없다. 테스트는 가짜 모델만 쓰고 실제 API에 나가지 않는다.
- `data/runs/v0.2/`의 기록은 돈을 내고 얻은 것이고 쓴 돈의 합도 여기서 센다. 지우거나 고치지 않는다.
- 위 규칙의 예외는 하나다. 기록의 줄이 깨져 명령이 멈추면 작성자의 확인을 받고 이렇게 한다. `records.jsonl`을 같은 폴더에 `records_broken_<날짜>.jsonl`로 복사해 두고, `records.jsonl`에서 깨진 줄만 뺀다. 그 줄에 쓴 돈은 `data/runs/v0.2/lost/records.jsonl`에 `{"cost_usd": 금액, "note": "날짜, 실행 이름, 까닭"}` 한 줄로 적어 상한에 계속 들게 한다. 금액은 깨진 줄에 남은 `cost_usd`이고, 남아 있지 않으면 Console의 금액에서 다른 기록의 합을 뺀 값이다. 뺀 문항은 같은 명령을 다시 돌리면 새로 묻는다. 결과를 보고 고른 것이 아니므로 시험 세트에서도 그렇게 한다.
- 시험 세트를 돌린 뒤에는 평가 계획(`docs/evaluation_v0.2.md`의 본문)과, 채점 규칙과 통과 기준(`questions/compare.py`, `evaluate/grade.py`, `evaluate/summary.py`의 `PASS_`로 시작하는 값과 `BROKEN`, `evaluate/causes.py`의 `CAUSES`)을 고치지 않는다. 예외는 코드가 평가 계획과 다르게 동작하는 것이 드러났을 때뿐이다. 작성자의 확인을 받아 코드를 계획에 맞추고, 고치기 전과 뒤의 숫자를 함께 적는다.
- 가격표(`src/real_estate_qa_agent/pricing.py`)를 고치면 확인한 날짜(`PRICES_READ_ON`)도 함께 고친다.
- 측정하지 않은 숫자를 문서에 쓰지 않는다. 숫자에는 조건(판, 데이터의 지역과 기간, 실행한 날)을 붙인다.
- README의 결과 숫자는 `python -m real_estate_qa_agent.report`와 `python -m real_estate_qa_agent.evaluate grade`(`--out`)가 쓴 `results/` 아래 파일에서 옮긴다. 결과 파일은 손으로 고치지 않는다. 손으로 쓰는 것은 틀린 답의 세부 원인을 적는 `results/v0.2/<실행 이름>_causes.jsonl`뿐이다.
- 답이나 문서가 법률·세무 판단이나 투자 권유로 읽히지 않게 한다. 특정 개인을 찾거나 모아 보는 기능은 만들지 않는다.
