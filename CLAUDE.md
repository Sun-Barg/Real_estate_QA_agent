# 이 저장소에서 일할 때

## 키와 데이터

- 인증키(공공데이터포털, 법제처, 모델 API)와 DB 비밀번호는 환경 변수나 `.env`에서만 읽는다. 저장소, 테스트, 문서의 예시, 커밋 메시지에 키 값을 적지 않는다. 테스트에는 `tests/fakes.py`의 가짜 키만 쓴다.
- 모델 API 키는 이 과제만의 이름 `REQA_ANTHROPIC_API_KEY`로만 읽는다. `ANTHROPIC_API_KEY`는 다른 과제의 키가 터미널에 남아 있을 수 있어 읽지 않고, 새 이름이 없을 때 그 이름으로 넘어가 읽는 코드도 두지 않는다. `.env`는 저장소 맨 위의 것만 읽는다.
- 데이터는 공식 API로만 받는다. 받은 응답은 `data/raw/`에 저장하고(법령은 그 아래 `law/`) 같은 요청을 다시 보내지 않는다. 요청 사이에 1초 이상 두고, 한도 오류(22, 23)를 받으면 재시도하지 않고 멈춘다. 요청 간격, 재시도하지 않기, 요청 수 상한, 키 가리기, 오류 응답 남기기는 `src/real_estate_qa_agent/requester.py` 한 곳에 있다. 새 API를 받는 코드도 이것을 쓴다.
- 받을 법령은 `src/real_estate_qa_agent/law/laws.txt`에만 적는다. 세법은 넣지 않는다(작성자). 법제처의 목록 조회 응답에는 제3자의 권리가 들어 있다고 적혀 있어, 법령의 번호를 찾는 데만 쓰고 저장소와 답에 싣지 않는다. 법령의 글을 보이는 자리에는 출처(법제처 국가법령정보센터)와 받은 날을 적는다.
- 테스트용 XML은 가짜 값으로 만든다. 실제 응답을 테스트 파일로 옮기지 않는다.
- 응답 형식에 대한 가정(정상 결과코드, 해제여부 값 등)을 바꾸면 `src/real_estate_qa_agent/parse.py`, `schema.sql`, 테스트를 함께 고치고 `docs/design_v0.1.md`의 변경 기록에 적는다(태그를 단 판의 본문은 고치지 않는다. 규칙은 `docs/design.md`). 법제처 응답에 대한 가정은 `src/real_estate_qa_agent/law/parse.py`와 테스트에 있고 `docs/design_v0.4.md`에 적는다.
- `data/`, `.env`, `claude/`는 올리지 않는다(.gitignore).

## 판과 경로

- 코드는 한 벌이고 지금 판(v0.4)의 규칙으로 고쳐 쓴다. v0.2와 v0.3의 숫자는 태그 `v0.2`와 `v0.3`의 코드에 묶여 있다. 그 숫자를 다시 내야 하면 태그를 체크아웃한다.
- 판마다 따로 두는 것은 문항(`questions/<판>/`), 실행 기록(`data/runs/<판>/`), 결과(`results/<판>/`), 평가 계획(`docs/evaluation_<판>.md`), 설계 문서(`docs/design_<판>.md`)다. 지금 판의 것은 `questions/v0.4/`, `data/runs/v0.4/`, `results/v0.4/`, `docs/evaluation_v0.4.md`, `docs/design_v0.4.md`다. v0.4는 법령 검색을 재는 판이라, 에이전트에 묻는 질문 세트와 시스템 프롬프트, 도구, 에이전트의 채점 규칙은 v0.3의 것 그대로다.
- 코드가 스스로 정하는 경로(실행 기록, 결과, 문항, `.env`, `RAW_DIR`에 적은 상대 경로, 명령의 기본 폴더, git을 부르는 자리)는 `src/real_estate_qa_agent/paths.py`가 구한 저장소 맨 위를 기준으로 한다. 명령을 돌린 폴더를 기준으로 하는 것은 명령줄에 적은 경로뿐이다. 코드에 새 경로를 둘 때도 `paths.from_root()`를 거친다.
- `paths`의 함수는 `paths.runs_dir()`처럼 모듈을 거쳐 부른다. `from .paths import runs_dir`로 가져오면 테스트가 그 자리를 임시 폴더로 바꾸지 못해 진짜 기록 폴더에 쓰게 된다.
- 판을 올릴 때는 실행 기록과 결과의 판(`paths.RUN_VERSION`), 그 판의 상한(`records.TOTAL_LIMIT_USD`), 이 파일에 적힌 경로를 함께 고친다. 질문 세트를 새로 만들면 세트의 판과 seed와 틀 번호의 첫 글자(`questions/__init__.py`의 `SET_VERSIONS`, `SEEDS`, `SET_LETTERS`), dev로 나누는 묶음(`questions/build.py`의 `dev_groups`, `_GROUP_SIZES`), 평가 명령이 고르는 세트와 회차(`evaluate/__init__.py`의 `SETS`, `REPEATS`)도 함께 고친다. 지난 판의 평가 계획을 코드와 견주는 `tests/test_evaluation_plan.py`는 새 판에서 프롬프트나 도구, 채점 규칙을 고치기 시작할 때 지운다. v0.4에서는 그것들을 고치지 않으므로 두고, 판 이름과 상한만 v0.3의 값을 적어 견준다.

## 테스트와 검사

- 커밋 전에 `uv run pytest`와 함께 `uv run ruff check`, `uv run ruff format --check`를 돌린다. DB 시험이 건너뛰어졌으면 그 사실을 함께 알린다. 규칙과 줄 길이(120)는 `pyproject.toml`에 있다. 규칙을 따르지 않을 곳은 그 줄에 `# noqa: 규칙 번호`와 까닭을 적는다.
- 푸시하면 GitHub Actions(`.github/workflows/ci.yml`)가 같은 검사를 돌린다. 워크플로 파일에 키와 비밀번호를 적지 않는다.

## 프롬프트와 질문 세트

- 시스템 프롬프트는 판마다 파일 하나다(`src/real_estate_qa_agent/prompts/system_prompt_v<N>.md`). 본문을 고칠 때는 가장 새 판의 파일을 다음 번호의 이름으로 복사해 고치고 `tests/test_prompt.py`의 `KNOWN_VERSIONS`에 새 해시를 더한다. 실행 기록에 쓰인 판의 파일과 해시는 고치지 않는다. 새 판에 정답 규칙을 새로 적었으면 `evaluate/paired.py`의 `WRITTEN_RULES`에도 그 규칙의 이름을 적는다. 새로 적은 것이 없으면 빈 묶음을 적는다.
- 다음 프롬프트 판의 효과는 새로 만든 시험 문항으로 잰다. v0.3의 시험 문항은 다시 묻더라도 전보다 나빠지지 않았는지 보는 데만 쓴다.
- 법령 검색의 방법과 설정(낱말을 나누는 법, 임베딩 모델, 점수를 합치는 무게)은 v0.4의 dev 질문만 보고 고른다. 그 일을 하는 세션은 v0.4의 시험 질문이 든 아래를 열지 않는다. dev의 `questions/v0.4/dev.jsonl`과 `questions/v0.4/build_dev.json`은 열어도 된다.
  - `questions/v0.4/test.jsonl`, 시험 질문을 만든 기록 `questions/v0.4/build_test.json`, `data/review/v0.4/test.md`, 질문을 받은 API의 응답을 저장한 폴더(`data/raw/easylaw/`, `data/qna_check/`), 시험 질문으로 낸 순위와 결과(`results/v0.4/`에서 이름이 `test`로 시작하는 파일. dev의 것은 `dev`로 시작하고 열어도 된다).
- 시스템 프롬프트와 도구 설명은 dev 문항만 보고 고친다. 그 일을 하는 세션은 아래를 열지 않는다. 시험 문항의 글이나 정답, 틀의 성질이 들어 있다.
  - v0.2: `questions/v0.2/test.jsonl`, `data/review/v0.2/test.md`, 시험 세트를 돌린 기록과 채점 결과(`data/runs/v0.2/`와 `results/v0.2/` 아래), 정답과 견주려고 따로 쓴 SQL과 그 결과(`questions/v0.2_crosscheck/`), `docs/questions_v0.2.md`, 문항을 만든 기록 `questions/v0.2/build.json`.
  - v0.3: `questions/v0.3/test.jsonl`, 시험 문항을 만든 기록 `questions/v0.3/build_test.json`, `data/review/v0.3/test.md`, 시험 세트를 돌린 기록과 채점 결과(`data/runs/v0.3/`와 `results/v0.3/` 아래. v0.2의 시험 문항을 다시 물은 실행도 든다), 정답과 견주려고 따로 쓴 SQL과 그 결과(`questions/v0.3_crosscheck/`), `docs/questions_v0.3.md`, `docs/evaluation_v0.3.md`의 282행부터 끝까지(맨 아래 절 '실행 뒤에 알게 된 것'. 시험 문항의 번호가 적혀 있다. 이 파일도 줄 범위를 주고 읽는다). dev 문항을 만든 기록 `questions/v0.3/build_dev.json`은 열어도 된다.
  - 여러 판에 걸친 것: 시험 문항의 틀이 든 `src/real_estate_qa_agent/questions/templates/`, 문항을 만드는 코드 `src/real_estate_qa_agent/questions/build.py`, 틀이 묻는 경계값이 적힌 `tests/fake_city.py`, `tests/recount*.py`, `tests/test_questions*.py`.
  - `docs/evaluation_v0.2.md`의 171 ~ 188행('실행 뒤에 알게 된 것'의 두 소절 '모두 맞은 결과를 다시 확인한 것'과 '규칙의 글과 코드가 다른 곳'). v0.2 시험 문항의 번호가 적혀 있다. 이 파일은 줄 범위를 주고 읽는다.
  - GitHub Actions의 로그. 실패한 테스트의 글과 ruff가 짚은 코드 줄이 찍힌다. 프롬프트를 고치는 세션은 작업과 단계의 성공, 실패만 본다.
  - 위 파일의 글이 섞여 나오는 명령의 출력. `grep`, `ruff`, `git show`, `git log -p`는 볼 파일의 이름을 주고 돌리고, `pytest`는 `--tb=no -rN`으로 돌린다.
- `questions/v0.2/`의 파일은 `python -m real_estate_qa_agent.questions build`가 쓴다. 손으로 고치지 않고, 커밋한 뒤에는 다시 만들지도 않는다. `questions/v0.2_crosscheck/`의 두 파일도 정답과 견주기 전에 굳힌 것이라 고치지 않는다.
- `questions/v0.3/`의 파일도 `questions build`가 쓰고 손으로 고치지 않는다. 틀을 고쳐 다시 만들 때도 seed(`SEEDS`)는 바꾸지 않는다. 바꾸면 고치지 않은 틀의 문항과 dev 나누기까지 달라진다. 평가 계획(`docs/evaluation_v0.3.md`)을 굳힐 때부터는 다시 만들지 않는다. 문항을 만든 기록은 dev의 것(`build_dev.json`)과 시험의 것(`build_test.json`)으로 나눠 쓴다. `questions/v0.3_crosscheck/`의 두 파일도 정답과 견줄 때 쓴 그대로 두고 고치지 않는다.
- 질문 틀의 글을 고치면 질문을 읽어 다시 세는 정규식도 함께 고치고 원본 XML과 다시 견준다. v0.2의 정규식은 `tests/recount.py`에 있고 `uv run python tests/recount.py`로 견준다. v0.3의 정규식은 종류마다의 테스트 파일(`tests/test_questions_v03*.py`)에 있고 `uv run python tests/recount_v03.py`로 견준다.

## 유료 실행과 기록

- `python -m real_estate_qa_agent.ask`와 `python -m real_estate_qa_agent.evaluate run`은 모델 API를 불러 요금이 나온다. 작성자가 PC에서만 돌린다. `evaluate check`, `evaluate grade`, `evaluate compare`는 요금이 없다. 법령 검색을 채점하는 `python -m real_estate_qa_agent.search_eval`의 `check`와 `grade`도 요금이 없고 DB를 쓰지 않는다. 테스트는 가짜 모델만 쓰고 실제 API에 나가지 않는다.
- `data/runs/<판>/`의 기록은 돈을 내고 얻은 것이고 그 판에 쓴 돈의 합도 여기서 센다. 지우거나 고치지 않는다. 지금 코드는 `data/runs/v0.4/`에 쓰고 상한은 20달러다. 지난 판의 기록(`data/runs/v0.2/`, `data/runs/v0.3/`)과 상한(30달러, 80달러)은 따로이고 지금 코드는 그 폴더를 읽지 않는다. v0.4에는 유료 실행의 계획이 없다. 생기면 돌리기 전에 작성자에게 묻는다.
- 위 규칙의 예외는 하나다. 기록의 줄이 깨져 명령이 멈추면 작성자의 확인을 받고 이렇게 한다. `records.jsonl`을 같은 폴더에 `records_broken_<날짜>.jsonl`로 복사해 두고, `records.jsonl`에서 깨진 줄만 뺀다. 그 줄에 쓴 돈은 `data/runs/<판>/lost/records.jsonl`에 `{"cost_usd": 금액, "note": "날짜, 실행 이름, 까닭"}` 한 줄로 적어 상한에 계속 들게 한다(그래서 `lost`는 실행 이름으로 쓰지 못한다). 금액은 깨진 줄에 남은 `cost_usd`이고, 남아 있지 않으면 Console의 금액에서 다른 기록의 합을 뺀 값이다. 뺀 문항은 같은 명령을 다시 돌리면 새로 묻는다. 결과를 보고 고른 것이 아니므로 시험 세트에서도 그렇게 한다.
- 가격표(`src/real_estate_qa_agent/pricing.py`)를 고치면 확인한 날짜(`PRICES_READ_ON`)도 함께 고친다.

## 평가 계획과 채점 규칙

- 평가 계획과 채점 규칙은 판마다 굳힌다. v0.2의 평가 계획(`docs/evaluation_v0.2.md`의 본문)은 고치지 않는다. v0.2의 숫자를 낸 채점 규칙과 통과 기준은 태그 `v0.2`의 코드에 있다.
- v0.3의 평가 계획은 `docs/evaluation_v0.3.md`다. 채점 규칙과 통과 기준(`questions/compare.py`, `questions/spec.py`의 `RowOrder`와 `MAX_ANY_ORDER_ROWS`, `evaluate/grade.py`, `evaluate/summary.py`의 `PASS_`로 시작하는 값과 `BROKEN`, `evaluate/causes.py`의 `CAUSES`), 두 실행을 견주는 규칙(`evaluate/paired.py`의 `ALPHA`, `RESAMPLES`, `SEED`, `TAIL`, `WRITTEN_RULES`와 판정하는 조건 `not_judged`)은 v0.3의 규칙으로 고쳐 쓴다. 시험 세트를 2026-12-30에 돌렸으므로 계획의 본문과 이 규칙들은 이제 고치지 않는다.
- 값 하나가 같은지 가리는 규칙은 두 곳에 있다. 채점기의 `questions/compare.py`의 `same_value`와, 가짜 답 시험이 상수를 고르는 `evaluate/selfcheck.py`의 `_apart`다. 채점기가 틀렸을 때 시험까지 함께 틀리지 않게 일부러 따로 적은 것이므로, 규칙을 바꾸면 두 곳을 함께 고치고 하나로 합치지 않는다.
- 법령 검색의 채점 규칙은 `src/real_estate_qa_agent/search_eval/`에 있다. 지표(`metrics.py`의 `CUTOFFS`, `MAIN_CUTOFF`, `NDCG_CUTOFF`와 셈하는 식), 줄을 세우는 규칙과 빠진 문항의 처리(`rankings.py`), 판정과 v1.0에 붙일 방법을 고르는 규칙(`compare.py`의 `ALPHA`, `RESAMPLES`, `SEED`, `TAIL`, `HYBRID_BASELINE`, `better_single`, `method_for_v1`), 판정하는 조건과 낱말이 겹치는 정도를 나누는 자리(`summary.py`의 `not_judged`, `OVERLAP_EDGES`)다. 평가 계획(`docs/evaluation_v0.4.md`)을 굳힌 때부터 계획의 본문과 함께 고치지 않는다. 시험은 한 번만 잰다.
- 법령 검색의 지표의 규칙도 같은 까닭으로 두 곳에 있다. `search_eval/metrics.py`와, 가짜 순위가 받아야 하는 값을 따로 셈하는 `search_eval/selfcheck.py`다.
- 시험 세트를 돌린 뒤의 예외는 코드가 평가 계획과 다르게 동작하는 것이 드러났을 때뿐이다. 작성자의 확인을 받아 코드를 계획에 맞추고, 고치기 전과 뒤의 숫자를 함께 적는다.

## 숫자와 문서

- 측정하지 않은 숫자를 문서에 쓰지 않는다. 숫자에는 조건(판, 데이터의 지역과 기간, 실행한 날)을 붙인다.
- README의 결과 숫자는 `python -m real_estate_qa_agent.report`, `python -m real_estate_qa_agent.law report`, `python -m real_estate_qa_agent.evaluate`의 `grade`, `compare`(`--out`)가 쓴 `results/` 아래 파일에서 옮긴다. 법령 검색의 숫자는 `search_eval grade`가 쓴 `results/v0.4/<실행 이름>_summary.md`에서 옮긴다. 채점이 보지 않는 답 글을 읽어 센 수는 평가 계획의 맨 아래 절('실행 뒤에 알게 된 것')에 적고 거기서 옮긴다. 결과 파일은 손으로 고치지 않는다. 손으로 쓰는 것은 틀린 답의 세부 원인을 적는 `results/<판>/<실행 이름>_causes.jsonl`뿐이다. `report`와 `law report`는 쓸 파일을 `--out`으로 받고 이미 있는 파일은 덮어쓰지 않는다. 지난 판의 결과 파일(`results/v0.1/`, `results/v0.2/`, `results/v0.3/`)은 다시 만들지 않는다.
- 답이나 문서가 법률·세무 판단이나 투자 권유로 읽히지 않게 한다. 특정 개인을 찾거나 모아 보는 기능은 만들지 않는다.
