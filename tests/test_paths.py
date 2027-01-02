"""경로의 기준 시험: 저장소 맨 위 폴더 하나에서 구하는지, 명령을 돌린 폴더에 따라 달라지지 않는지.

.env를 읽는 시험도 여기에 둔다. 임시 폴더를 저장소 맨 위로 삼고 거기에 가짜 .env를 쓴다. 실제 .env는 열지 않는다.
"""

from __future__ import annotations

import re
from pathlib import Path

import httpx
import psycopg
import pytest
from conftest import AgentDb
from fakes import (
    FAKE_DOTENV_MODEL_KEY,
    FAKE_KEY,
    FAKE_MODEL_KEY,
    FAKE_OTHER_MODEL_KEY,
    FakeTime,
    make_item,
    make_page,
)

from real_estate_qa_agent import ingest, paths, scope
from real_estate_qa_agent.api import RtmsClient
from real_estate_qa_agent.cache import RawCache
from real_estate_qa_agent.config import MODEL_KEY_ENV, load_settings
from real_estate_qa_agent.errors import IngestError, RepoRootError

# 이 파일을 읽을 때의 함수다. 시험이 도는 동안에는 conftest가 paths.runs_dir와 paths.results_dir를 임시 폴더로 바꾼다.
from real_estate_qa_agent.paths import results_dir as repository_results_dir
from real_estate_qa_agent.paths import runs_dir as repository_runs_dir
from real_estate_qa_agent.questions import QUESTIONS_DIR, SET_VERSION
from real_estate_qa_agent.questions import __main__ as questions_cli

REPO = Path(__file__).resolve().parents[1]
SOURCES = REPO / "src" / "real_estate_qa_agent"


# ---- 저장소 맨 위와 판의 폴더


def test_root_is_the_folder_of_this_repository() -> None:
    assert paths.repo_root() == REPO


def test_decided_folders_of_this_version() -> None:
    """v0.3 결정 10. 기록과 결과는 판마다 폴더가 따로이고 쓴 돈도 따로 센다. 바꾸면 돈을 세는 곳이 바뀐다."""
    assert paths.RUN_VERSION == "v0.4"
    assert repository_runs_dir() == REPO / "data" / "runs" / "v0.4"
    assert repository_results_dir() == REPO / "results" / "v0.4"


def test_folders_do_not_follow_the_folder_the_command_runs_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """상대 경로면 다른 폴더에서 돌린 명령이 장부를 따로 만들고, 거기에 쓴 돈이 상한에서 빠진다."""
    monkeypatch.chdir(tmp_path)
    assert repository_runs_dir() == REPO / "data" / "runs" / paths.RUN_VERSION
    assert repository_results_dir() == REPO / "results" / paths.RUN_VERSION
    assert paths.from_root("questions/v0.3") == REPO / "questions" / "v0.3"
    assert paths.from_root(Path("sql/examples")) == REPO / "sql" / "examples"


def test_absolute_path_is_left_as_it_is(tmp_path: Path) -> None:
    assert paths.from_root(tmp_path / "raw") == tmp_path / "raw"
    assert paths.from_root(str(tmp_path)) == tmp_path


def test_install_outside_the_repository_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """편집 가능한 설치가 아니면 코드 파일의 두 단계 위는 저장소가 아니다. 거기에 기록 폴더를 만들지 않고 멈춘다."""
    installed = tmp_path / "lib" / "site-packages" / "real_estate_qa_agent" / "paths.py"
    installed.parent.mkdir(parents=True)
    monkeypatch.setattr(paths, "__file__", str(installed))
    for ask in (paths.repo_root, repository_runs_dir, repository_results_dir, lambda: paths.from_root("data/raw")):
        with pytest.raises(RepoRootError, match=r"pyproject\.toml이 없습니다"):
            ask()
    assert issubclass(RepoRootError, IngestError)  # 명령줄들이 잡아 한 줄로 알리는 오류다
    (tmp_path / "lib" / "pyproject.toml").write_text("", encoding="utf-8")
    assert paths.repo_root() == tmp_path / "lib"


def test_folders_are_always_asked_through_the_module() -> None:
    """runs_dir나 results_dir를 이름으로 가져다 쓰면 conftest가 임시 폴더로 바꾼 것이 닿지 않는다.

    그러면 테스트의 가짜 기록이 실제 기록 폴더(쓴 돈의 근거)에 쓰인다. 판 이름(RUN_VERSION)만 이름으로 가져다 쓴다.
    """
    taken = re.compile(r"^\s*from \.+paths import (.+)$", re.MULTILINE)
    for path in sorted(SOURCES.rglob("*.py")):
        for names in taken.findall(path.read_text(encoding="utf-8")):
            assert names.strip() == "RUN_VERSION", path.name


# ---- .env


def write_env(folder: Path, **values: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    text = "".join(f"{name}={value}\n" for name, value in values.items())
    (folder / ".env").write_text(text, encoding="utf-8")


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """임시 폴더를 저장소 맨 위로 삼는다. 설정 읽기가 실제 .env 대신 이 폴더의 .env를 본다."""
    folder = tmp_path / "repository"
    folder.mkdir()
    monkeypatch.setattr(paths, "repo_root", lambda: folder)
    for name in ("POSTGRES_USER", "POSTGRES_DB", "RAW_DIR"):
        monkeypatch.delenv(name, raising=False)
    return folder


def test_dotenv_of_the_repository_is_read_wherever_the_command_runs(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """v0.2까지는 명령을 돌린 폴더에서 위로 올라가며 .env를 찾았다. 다른 과제의 폴더에서 돌리면 그 과제의 것을 읽었다."""
    write_env(root, POSTGRES_USER="from_the_repository")
    other_project = tmp_path / "other_project"
    write_env(other_project, POSTGRES_USER="from_another_project", **{MODEL_KEY_ENV: FAKE_OTHER_MODEL_KEY})
    (other_project / "src").mkdir()
    monkeypatch.delenv(MODEL_KEY_ENV)
    for folder in (other_project, other_project / "src", root, tmp_path):
        monkeypatch.chdir(folder)
        settings = load_settings()
        assert (settings.db.user, settings.model_key) == ("from_the_repository", None)


def test_environment_wins_over_dotenv(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_env(root, POSTGRES_DB="from_dotenv", **{MODEL_KEY_ENV: FAKE_DOTENV_MODEL_KEY})
    assert load_settings().db.dbname == "from_dotenv"
    monkeypatch.setenv("POSTGRES_DB", "from_the_environment")
    settings = load_settings()
    assert settings.db.dbname == "from_the_environment"
    # conftest가 환경 변수에 넣은 가짜 키다. PC의 .env에 실제 키가 있어도 테스트가 읽지 않는 것이 이 차례 덕이다.
    assert settings.model_key == FAKE_MODEL_KEY
    monkeypatch.delenv(MODEL_KEY_ENV)
    assert load_settings().model_key == FAKE_DOTENV_MODEL_KEY


def test_key_another_project_left_in_the_terminal_is_not_read(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """2026-12-26에 PC에서 본 모양이다. 터미널에는 다른 과제의 ANTHROPIC_API_KEY가, .env에는 이 과제의 키가 있다."""
    write_env(root, **{MODEL_KEY_ENV: FAKE_DOTENV_MODEL_KEY})
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_OTHER_MODEL_KEY)
    monkeypatch.delenv(MODEL_KEY_ENV)
    assert load_settings().model_key == FAKE_DOTENV_MODEL_KEY


def test_key_written_under_the_old_name_is_not_read(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """옛 이름으로 넘어가 읽으면 터미널의 다른 과제 키가 다시 읽힌다. 없는 것으로 보고 명령이 새 이름을 알리며 멈춘다."""
    write_env(root, ANTHROPIC_API_KEY=FAKE_DOTENV_MODEL_KEY)
    monkeypatch.delenv(MODEL_KEY_ENV)
    assert load_settings().model_key is None


def test_missing_dotenv_leaves_the_environment_alone(root: Path) -> None:
    assert not (root / ".env").exists()
    assert load_settings().model_key == FAKE_MODEL_KEY


def test_relative_raw_dir_is_under_the_repository(root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """data/raw/의 원본은 다시 받지 않는 것이다. 다른 폴더에서 돌린 명령이 빈 폴더를 새로 만들어 다시 받지 않게 한다."""
    monkeypatch.chdir(tmp_path)
    assert load_settings().raw_dir == root / "data" / "raw"
    write_env(root, RAW_DIR="somewhere/raw")
    assert load_settings().raw_dir == root / "somewhere" / "raw"
    write_env(root, RAW_DIR=(tmp_path / "raw").as_posix())
    assert load_settings().raw_dir == tmp_path / "raw"


# ---- 받기와 넣기: 저장본 폴더

ONE_UNIT = ["--from", "2024-07", "--to", "2024-07", "--region", "11110"]


def save_one_unit(raw: Path, fake_time: FakeTime, items: int) -> None:
    """가짜 응답 하나를 받아 저장본 폴더에 둔다(종로구 2024-07, 거래 items건)."""

    def handle(request: httpx.Request) -> httpx.Response:
        fake_time.now += 0.1
        rows = [make_item(sggCd="11110", dealYear="2024", dealMonth="7", aptSeq=f"11110-{i:04d}") for i in range(items)]
        return httpx.Response(200, content=make_page(rows))

    transport = httpx.MockTransport(handle)
    with RtmsClient(
        RawCache(raw), FAKE_KEY, transport=transport, sleep=fake_time.sleep, clock=fake_time.clock
    ) as client:
        units = ingest.build_units(["202407"], ingest.select_regions(["11110"]))
        assert ingest.run_fetch(client, units).fetched == 1


def test_fetch_from_a_subfolder_does_not_ask_for_saved_units_again(
    root: Path, fake_time: FakeTime, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """검수가 짚은 것이다. v0.2까지는 RAW_DIR의 상대 경로를 명령을 돌린 폴더에서 읽어, 하위 폴더에서 돌린 fetch가 받아 둔
    단위를 모두 다시 요청했다. 요청이 나가면 conftest가 막아 이 시험이 실패한다."""
    save_one_unit(root / "data" / "raw", fake_time, items=3)
    monkeypatch.setenv("DATA_GO_KR_SERVICE_KEY", FAKE_KEY)
    (root / "docs").mkdir()
    monkeypatch.chdir(root / "docs")
    assert ingest.main(["fetch", *ONE_UNIT]) == 0
    shown = capsys.readouterr().err
    assert "이번 실행에 보낸 요청: 0건" in shown
    assert "새로 받은 단위 0개(0건), 저장본에 있던 단위 1개" in shown
    assert not (root / "docs" / "data").exists()


def test_load_from_a_subfolder_finds_the_saved_units(
    db_conn: psycopg.Connection, fake_time: FakeTime, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """검수가 다시 해 본 것이다. v0.2까지는 하위 폴더에서 돌린 load가 '저장본 없는 단위'만 알리고 종료 코드 0으로 끝났다."""
    # 임시 폴더를 저장소로 삼으면 .env가 보이지 않는다. 시험 DB에 닿는 값은 환경 변수로 넘긴다.
    loader = load_settings().db
    values = {
        "POSTGRES_HOST": loader.host,
        "POSTGRES_PORT": str(loader.port),
        "POSTGRES_DB": loader.dbname,
        "POSTGRES_USER": loader.user,
        "POSTGRES_PASSWORD": loader.password or "",
        "PGOPTIONS": f"-c search_path={db_conn.execute('SELECT current_schema()').fetchone()[0]}",
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("RAW_DIR", raising=False)
    repository = tmp_path / "repository"
    (repository / "docs").mkdir(parents=True)
    monkeypatch.setattr(paths, "repo_root", lambda: repository)
    save_one_unit(repository / "data" / "raw", fake_time, items=3)
    monkeypatch.chdir(repository / "docs")
    assert ingest.main(["load", *ONE_UNIT]) == 0
    assert db_conn.execute("SELECT count(*) FROM apt_trade").fetchone()[0] == 3


# ---- 명령의 기본 폴더


def test_questions_command_looks_for_its_folders_in_the_repository(
    agent_env: AgentDb, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """적어 주지 않은 폴더는 저장소 맨 위에서 구하고, 명령줄에 적어 준 경로는 그대로 둔다(돌린 폴더에서 읽는다)."""
    seen: dict[str, Path] = {}
    monkeypatch.setattr(questions_cli, "_check", lambda conn, args: seen.update(dir=args.dir))
    monkeypatch.setattr(questions_cli, "_review", lambda conn, args: seen.update(dir=args.dir, out=args.out))
    monkeypatch.setattr(scope, "scope_mismatches", lambda conn: [])  # 임시 스키마에는 거래가 없다
    monkeypatch.chdir(tmp_path)
    assert questions_cli.main(["check"]) == 0
    assert seen == {"dir": REPO / QUESTIONS_DIR}
    assert questions_cli.main(["review"]) == 0
    assert seen == {"dir": REPO / QUESTIONS_DIR, "out": REPO / "data" / "review" / SET_VERSION}
    assert questions_cli.main(["review", "--dir", "문항", "--out", "검수"]) == 0
    assert seen == {"dir": Path("문항"), "out": Path("검수")}
