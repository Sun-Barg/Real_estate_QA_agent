"""명령줄: 법령 받기(fetch), 넣기(load), 넣은 법령의 목록 쓰기(report).

    uv run python -m real_estate_qa_agent.law fetch
    uv run python -m real_estate_qa_agent.law load
    uv run python -m real_estate_qa_agent.law report --out results/v0.4/laws.md

- fetch: laws.txt에 적힌 법률과 그 시행령, 시행규칙을 법제처에서 받아 RAW_DIR 아래 law/에 저장한다. 이미 받은 것은 건너뛴다.
  목록을 모두 읽고 받을 법령을 다 정한 뒤에 본문을 받는다. 오류가 나면 그 자리에서 멈춘다. 그때까지 받은 것은 저장되어 있다.
- load: 저장본을 조문으로 나눠 DB의 법령 표를 통째로 다시 만든다. 네트워크를 쓰지 않는다. 읽지 못하는 법령이 하나라도 있으면
  모두 모아 알리고 DB를 바꾸지 않는다. 거래와 달리 법령은 수가 적고, 하나가 빠진 표로 검색을 재면 안 되기 때문이다.
- report: DB에 넣은 법령마다 번호, 시행일, 조문 수, 받은 때, 해시를 Markdown 파일 하나로 쓴다.

오류가 나면 1로 끝난다.
"""

from __future__ import annotations

import argparse
import logging
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path

import psycopg

from .. import __version__, db
from ..config import Settings, load_settings
from ..errors import ApiLimitError, CacheError, DataFormatError, IngestError
from ..logs import configure_logging
from ..report import KST, markdown_table, refuse_existing, write_new
from .catalog import LAWS_FILE, pick, read_names
from .client import DEFAULT_MAX_REQUESTS, LawClient
from .db import read_laws, replace_laws
from .parse import Law, ListedLaw, parse_list, read_law
from .store import LawStore, Saved

log = logging.getLogger("real_estate_qa_agent")


def choose(lists: Mapping[str, Saved]) -> list[ListedLaw]:
    """이름마다 받은 목록에서 법령을 고른다. 찾지 못한 이름이 있으면 모두 모아 알린다."""
    laws: list[ListedLaw] = []
    problems: list[str] = []
    for name, saved in lists.items():
        try:
            laws += pick(parse_list(saved.body), name, saved.fetched_at.astimezone(KST).date())
        except DataFormatError as exc:
            problems.append(f"「{name}」: {exc}")
    if problems:
        raise DataFormatError(
            f"{LAWS_FILE}에 적힌 이름 가운데 법령을 정하지 못한 것이 있습니다.\n" + "\n".join(problems)
        )
    return laws


def run_fetch(client: LawClient, names: Sequence[str]) -> list[ListedLaw]:
    """목록을 모두 읽어 받을 법령을 정한 뒤에 본문을 받는다. 오류가 나면 그 자리에서 멈춘다(받은 것은 저장되어 있다)."""
    store = client.store
    log.info(
        "%s에 적힌 이름 %d개 가운데 목록을 새로 받을 것 %d개. 저장본 폴더: %s",
        LAWS_FILE,
        len(names),
        sum(store.read(store.list_dir(name)) is None for name in names),
        store.root.as_posix(),
    )
    laws = choose({name: client.fetch_list(name) for name in names})
    waiting = [law for law in laws if store.read(store.body_dir(law)) is None]
    log.info(
        "찾은 법령 %d개(%s) 가운데 본문을 새로 받을 것 %d개.",
        len(laws),
        ", ".join(f"{kind} {count}개" for kind, count in Counter(law.kind for law in laws).items()),
        len(waiting),
    )
    for number, law in enumerate(waiting, start=1):
        saved = client.fetch_body(law)
        log.info(
            "[%d/%d] 「%s」 받음: 시행 %s, %s KB",
            number,
            len(waiting),
            law.name,
            law.effective_on,
            f"{len(saved.body) / 1000:,.0f}",
        )
    return laws


def read_saved(store: LawStore, names: Sequence[str]) -> list[Law]:
    """저장본을 모두 읽어 조문으로 나눈다. 읽지 못한 법령이 있으면 모두 모아 알린다."""
    lists = {name: saved for name in names if (saved := store.read(store.list_dir(name)))}
    if len(lists) < len(names):
        missing = ", ".join(name for name in names if name not in lists)
        raise CacheError(f"목록을 받지 않은 이름이 있습니다. 먼저 law fetch를 돌리세요: {missing}")
    laws: list[Law] = []
    problems: list[str] = []
    for listed in choose(lists):
        try:
            saved = store.read(store.body_dir(listed))
            if saved is None:
                raise CacheError("본문을 받지 않았습니다. 먼저 law fetch를 돌리세요")
            laws.append(read_law(saved.body, listed, saved.fetched_at))
        except IngestError as exc:
            problems.append(f"「{listed.name}」: {exc}")
    if problems:
        raise DataFormatError("읽지 못한 법령이 있어 DB를 바꾸지 않았습니다.\n" + "\n".join(problems))
    return laws


def build_report(laws: Sequence[Law], now: datetime) -> str:
    rows = [
        (
            law.name,
            law.kind,
            law.law_id,
            law.mst,
            f"{law.promulgated_on} 제{law.promulgation_no}호",
            law.effective_on,
            sum(not article.deleted for article in law.articles),
            sum(article.deleted for article in law.articles),
            law.fetched_at,
            f"`{law.source_sha256}`",
        )
        for law in laws
    ]
    lines = [
        "# 넣은 법령",
        "",
        f"- 만든 때: {now.astimezone(KST):%Y-%m-%d %H:%M} (한국 시간)",
        f"- 만든 명령: `python -m real_estate_qa_agent.law report` (real_estate_qa_agent {__version__})",
        "- 출처: 법제처 국가법령정보센터. 법적 효력은 관보에 있다.",
        "- 법령마다 받은 때 시행 중이던 판이다. 해시는 받은 본문의 SHA-256이다.",
        f"- 법령 {len(rows)}개, 조문 {sum(row[6] for row in rows):,}개.",
        f"- 삭제되었거나 다른 번호로 옮겨 가 글이 없는 조 {sum(row[7] for row in rows):,}개는 따로 셌다.",
        "",
        *markdown_table(
            ["법령", "종류", "법령ID", "법령일련번호", "공포", "시행", "조문", "글이 없는 조", "받은 때", "해시"], rows
        ),
    ]
    return "\n".join(lines) + "\n"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m real_estate_qa_agent.law",
        description="부동산 법령을 법제처에서 받고(fetch), 조문으로 나눠 DB에 넣고(load), 넣은 법령의 목록을 쓴다(report).",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("fetch", f"{LAWS_FILE}에 적힌 법령을 받아 저장한다. 이미 받은 것은 건너뛴다."),
        ("load", "저장본을 조문으로 나눠 DB의 법령 표를 통째로 다시 만든다. 네트워크를 쓰지 않는다."),
        ("report", "DB에 넣은 법령의 목록을 Markdown 파일 하나로 쓴다."),
    ):
        command = commands.add_parser(name, help=help_text, description=help_text)
        if name == "fetch":
            command.add_argument(
                "--max-requests",
                type=int,
                default=DEFAULT_MAX_REQUESTS,
                help=f"이번 실행에 보낼 요청 수 상한 (기본 {DEFAULT_MAX_REQUESTS})",
            )
        if name == "report":
            command.add_argument("--out", type=Path, required=True, help="쓸 파일. 이미 있는 파일이면 쓰지 않고 멈춘다")
    return parser


def _fetch(settings: Settings, max_requests: int) -> None:
    names = read_names()
    with LawClient(settings.raw_dir / "law", settings.law_key, max_requests=max_requests) as client:
        try:
            laws = run_fetch(client, names)
        finally:
            log.info("이번 실행에 보낸 요청: %d건", client.requests_sent)
    log.info("받기 끝: 법령 %d개의 본문이 저장되어 있습니다.", len(laws))


def _load(settings: Settings) -> None:
    laws = read_saved(LawStore(settings.raw_dir / "law"), read_names())
    with db.connect(settings.db) as conn, db.loader_lock(conn):
        replace_laws(conn, laws)
    log.info(
        "넣기 끝: 법령 %d개, 조문 %s개(글이 없는 조 %d개는 따로 셌습니다).",
        len(laws),
        f"{sum(not article.deleted for law in laws for article in law.articles):,}",
        sum(article.deleted for law in laws for article in law.articles),
    )


def _report(settings: Settings, out: Path) -> None:
    refuse_existing(out)
    with db.connect(settings.db) as conn:
        text = build_report(read_laws(conn), datetime.now(KST))
    write_new(out, text)
    log.info("결과 파일을 썼습니다: %s", out.as_posix())


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = load_settings()
    configure_logging(settings.secrets())
    try:
        if args.command == "fetch":
            _fetch(settings, args.max_requests)
        elif args.command == "load":
            _load(settings)
        else:
            _report(settings, args.out)
        return 0
    except ApiLimitError as exc:
        log.error("한도 오류로 멈췄습니다: %s", exc)
        log.error("받은 것은 저장되어 있습니다. 한도가 풀린 뒤 같은 명령을 다시 실행하면 이어서 받습니다.")
        return 1
    except IngestError as exc:
        log.error("%s", exc)
        return 1
    except psycopg.errors.UndefinedTable:
        log.error("DB에 법령 표가 없습니다. 먼저 law load를 돌리세요.")
        return 1
    except psycopg.OperationalError as exc:
        log.error("DB에 연결하지 못했습니다. docker compose up -d --wait로 DB를 띄웠는지 확인하세요: %s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
