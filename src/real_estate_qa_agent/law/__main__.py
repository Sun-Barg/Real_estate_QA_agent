"""명령줄: 법령 받기(fetch).

    uv run python -m real_estate_qa_agent.law fetch

laws.txt에 적힌 법률과 그 시행령, 시행규칙을 법제처에서 받아 RAW_DIR 아래 law/에 저장한다. 이미 받은 것은 건너뛴다.
목록을 모두 읽고 받을 법령을 다 정한 뒤에 본문을 받는다. 오류가 나면 그 자리에서 멈추고 1로 끝난다. 그때까지 받은 것은
저장되어 있다.
"""

from __future__ import annotations

import argparse
import logging
from collections import Counter
from collections.abc import Mapping, Sequence

from ..config import load_settings
from ..errors import ApiLimitError, DataFormatError, IngestError
from ..logs import configure_logging
from ..report import KST
from .catalog import LAWS_FILE, pick, read_names
from .client import DEFAULT_MAX_REQUESTS, LawClient
from .parse import ListedLaw, parse_list
from .store import Saved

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


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m real_estate_qa_agent.law", description="부동산 법령을 법제처에서 받는다(fetch)."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    help_text = f"{LAWS_FILE}에 적힌 법령을 받아 저장한다. 이미 받은 것은 건너뛴다."
    fetch = commands.add_parser("fetch", help=help_text, description=help_text)
    fetch.add_argument(
        "--max-requests",
        type=int,
        default=DEFAULT_MAX_REQUESTS,
        help=f"이번 실행에 보낼 요청 수 상한 (기본 {DEFAULT_MAX_REQUESTS})",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = load_settings()
    configure_logging(settings.secrets())
    try:
        names = read_names()
        with LawClient(settings.raw_dir / "law", settings.law_key, max_requests=args.max_requests) as client:
            try:
                laws = run_fetch(client, names)
            finally:
                log.info("이번 실행에 보낸 요청: %d건", client.requests_sent)
        log.info("받기 끝: 법령 %d개의 본문이 저장되어 있습니다.", len(laws))
        return 0
    except ApiLimitError as exc:
        log.error("한도 오류로 멈췄습니다: %s", exc)
        log.error("받은 것은 저장되어 있습니다. 한도가 풀린 뒤 같은 명령을 다시 실행하면 이어서 받습니다.")
        return 1
    except IngestError as exc:
        log.error("%s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
