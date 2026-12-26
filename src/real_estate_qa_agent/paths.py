"""경로의 기준: 저장소 맨 위 폴더 하나(v0.3 결정 10).

이 패키지는 저장소 폴더에 편집 가능한 설치(uv sync가 두는 방식)로 놓고 돌린다. 그래서 이 파일은 저장소의
src/real_estate_qa_agent/ 아래에 있고, 두 단계 위가 저장소 맨 위다. 코드가 정하는 자리는 모두 여기서 구한다.

    .env                      설정 파일(config.py)
    data/raw/                 받은 응답의 저장본(RAW_DIR이 상대 경로일 때)
    data/runs/v0.3/           실행 기록. 쓴 돈도 여기서 센다(records.py)
    results/v0.3/             저장소에 올리는 결과와 손으로 붙이는 원인 파일(evaluate/causes.py)
    questions/, data/review/  문항 파일과 검수용 글의 기본 자리
    sql/examples/             report가 돌리는 SQL의 기본 자리

명령을 돌린 폴더는 기준이 아니다. 명령줄에 적어 준 경로(--out, --dir, --sql-dir)만 셸의 관례대로 돌린 폴더에서
읽는다. v0.2까지는 기준이 셋(코드 파일의 자리, 명령을 돌린 폴더, 거기서 위로 올라가며 찾은 .env)이어서 돌린
폴더에 따라 저장본과 결과 파일의 자리가 달라졌다(docs/design_v0.3.md).
"""

from __future__ import annotations

from pathlib import Path

from .errors import RepoRootError

# 실행 기록(data/runs/)과 결과(results/)를 두는 판. 쓴 돈은 판마다 따로 센다. v0.2의 기록과 결과는 data/runs/v0.2/와
# results/v0.2/에 그대로 있고, 그 숫자를 다시 내려면 태그 v0.2의 코드를 쓴다.
RUN_VERSION = "v0.3"


def repo_root() -> Path:
    """저장소 맨 위 폴더. pyproject.toml이 없으면 멈춘다.

    편집 가능한 설치가 아니면(예: uv sync --no-editable) 이 파일이 .venv 안에 놓여, 기록이 .venv 아래에 쌓이고 환경을
    다시 만들 때 함께 지워진다. 그때는 쓴 돈의 합도 0에서 다시 시작한다. 그래서 자리를 짐작하지 않고 멈춘다.
    확인하는 것은 pyproject.toml이 있는지까지다(그 파일이 이 과제의 것인지는 보지 않는다).
    """
    root = Path(__file__).resolve().parents[2]
    if not (root / "pyproject.toml").is_file():
        raise RepoRootError(
            f"저장소 맨 위 폴더를 찾지 못했습니다({root.as_posix()}에 pyproject.toml이 없습니다). "
            "이 패키지는 저장소 폴더에서 uv sync로 둔 편집 가능한 설치로만 돌립니다. "
            "설정 파일, 실행 기록, 결과 파일의 자리를 저장소 맨 위에서 구하기 때문입니다."
        )
    return root


def from_root(path: str | Path) -> Path:
    """상대 경로를 저장소 맨 위에서 읽는다. 절대 경로는 그대로 둔다."""
    path = Path(path)
    return path if path.is_absolute() else repo_root() / path


def runs_dir() -> Path:
    """이 판의 실행 기록 폴더. 실행 하나가 그 아래 폴더 하나다."""
    return repo_root() / "data" / "runs" / RUN_VERSION


def results_dir() -> Path:
    """이 판의 결과 폴더. 저장소에 올린다."""
    return repo_root() / "results" / RUN_VERSION
