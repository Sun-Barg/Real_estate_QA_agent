"""명령줄: 받기(fetch)와 넣기(load).

    uv run python -m real_estate_qa_agent.ingest fetch --from 2024-07 --to 2024-07 --region 11110
    uv run python -m real_estate_qa_agent.ingest load  --from 2024-07 --to 2024-07 --region 11110

받기와 넣기를 나눈 이유: 넣는 쪽(XML 읽기, 형식 확인)을 고칠 때 API 트래픽을 다시 쓰지 않으려고.
fetch만 인증키를 쓰고 네트워크에 나간다. load는 data/raw/만 읽는다.
기간과 지역을 주지 않으면 결정 1의 범위(서울 25개 구, 계약월 2020-01 ~ 2026-10. scope.py)를 쓴다.

종료 코드가 0이 아닌 때:

- fetch: 오류로 멈췄을 때. 오류가 나면 그 자리에서 멈추고, 그때까지 받은 단위는 저장되어 있다.
- load: 넣지 못한 단위가 하나라도 있을 때와, 저장본이 하나도 없어 넣은 것이 없을 때. 넣지 못한 단위는 모아서 끝에
  알리고 나머지는 넣는다. 저장본이 일부만 없으면 경고하고 0으로 끝난다(받다가 멈춘 데까지 넣어 볼 수 있게).
"""

from __future__ import annotations

import argparse
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import psycopg

from . import db, scope
from .api import DEFAULT_MAX_REQUESTS, RtmsClient
from .cache import CachedUnit, RawCache, UnitKey
from .config import load_settings
from .errors import ApiError, ApiLimitError, CacheError, DataFormatError, IngestError
from .logs import configure_logging
from .parse import Trade, item_to_trade, parse_envelope, unknown_tags
from .regions import SEOUL_GU, Region

log = logging.getLogger("real_estate_qa_agent")

_MONTH = re.compile(r"^([0-9]{4})-(0[1-9]|1[0-2])$")


def month_range(start: str, end: str) -> list[str]:
    """'2020-01', '2020-03' → ['202001', '202002', '202003']"""
    parsed = []
    for text in (start, end):
        match = _MONTH.match(text)
        if not match:
            raise IngestError(f"계약월은 YYYY-MM 모양으로 주세요: {text!r}")
        parsed.append((int(match.group(1)), int(match.group(2))))
    (year, month), last = parsed
    if (year, month) > last:
        raise IngestError(f"시작 월 {start}이 끝 월 {end}보다 뒤입니다")
    months = []
    while (year, month) <= last:
        months.append(f"{year:04d}{month:02d}")
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return months


def select_regions(codes: Sequence[str] | None) -> list[Region]:
    if not codes:
        return list(SEOUL_GU)
    by_code = {region.lawd_cd: region for region in SEOUL_GU}
    unknown = [code for code in codes if code not in by_code]
    if unknown:
        raise IngestError(f"목록(regions.py)에 없는 지역코드입니다: {', '.join(unknown)}")
    return [by_code[code] for code in dict.fromkeys(codes)]


def build_units(months: Sequence[str], regions: Sequence[Region]) -> list[UnitKey]:
    """월 순서로 먼저 돈다. 받다가 멈추면 앞쪽 달부터 서울 전체가 채워져 있다."""
    return [UnitKey(region.lawd_cd, month) for month in months for region in regions]


@dataclass
class FetchSummary:
    fetched: int = 0
    from_cache: int = 0
    items: int = 0


@dataclass
class LoadSummary:
    loaded: int = 0
    rows: int = 0
    failed: list[tuple[UnitKey, str]] = field(default_factory=list)
    missing: list[UnitKey] = field(default_factory=list)
    empty: list[UnitKey] = field(default_factory=list)
    unknown_tags: set[str] = field(default_factory=set)


def units_to_fetch(cache: RawCache, units: Sequence[UnitKey]) -> list[UnitKey]:
    """units 가운데 저장본이 없어 새로 받아야 하는 것. 온전하지 않은 저장본 폴더가 있으면 모두 알리고 CacheError를 낸다."""
    waiting: list[UnitKey] = []
    broken = 0
    for key in units:
        try:
            if not cache.has(key):
                waiting.append(key)
        except CacheError as exc:
            log.error("%s", exc)
            broken += 1
    if broken:
        raise CacheError(f"온전하지 않은 저장본 폴더가 {broken}개 있어 요청을 하나도 보내지 않고 멈췄습니다.")
    return waiting


def run_fetch(client: RtmsClient, units: Sequence[UnitKey]) -> FetchSummary:
    """단위들을 차례로 받는다. 오류가 나면 그 자리에서 멈춘다(이미 받은 단위는 저장되어 있다).

    첫 요청을 보내기 전에 새로 받을 단위의 수를 알린다. 저장본이 있는 줄 알았는데 폴더나 기간을 잘못 적어 모두 다시
    받는 일을 시작할 때 알아보게 하려는 것이다.
    """
    waiting = units_to_fetch(client.cache, units)
    log.info(
        "단위 %d개 가운데 저장본이 있는 것 %d개, 새로 받을 것 %d개. 저장본 폴더: %s",
        len(units),
        len(units) - len(waiting),
        len(waiting),
        client.cache.root.as_posix(),
    )
    summary = FetchSummary()
    for number, key in enumerate(units, start=1):
        unit, cached = client.fetch_unit(key)
        if cached:
            summary.from_cache += 1
            continue
        summary.fetched += 1
        summary.items += unit.meta.total_count
        log.info(
            "[%d/%d] %s 받음: %d건, %d쪽 (이번 실행 요청 누계 %d)",
            number,
            len(units),
            key,
            unit.meta.total_count,
            len(unit.pages),
            client.requests_sent,
        )
    return summary


def _read_trades(unit: CachedUnit, key: UnitKey, unknown: set[str]) -> list[Trade]:
    """저장본의 쪽들을 읽어 거래로 바꾼다. 기술문서에 없는 항목의 이름은 unknown에 더한다."""
    trades: list[Trade] = []
    for page_no, body in enumerate(unit.pages, start=1):
        try:
            envelope = parse_envelope(body)
        except (ApiError, DataFormatError) as exc:
            # fetch는 오류 응답을 저장본으로 두지 않는다. 여기서 ApiError가 나면 저장본이 바뀐 것이지 한도 오류가 아니다.
            raise DataFormatError(f"{key} {page_no}쪽: 저장본이 정상 응답이 아닙니다: {exc}") from None
        unknown.update(unknown_tags(envelope.items))
        for item in envelope.items:
            trades.append(item_to_trade(item, key, len(trades) + 1))
    if len(trades) != unit.meta.total_count:
        raise DataFormatError(f"{key}: 저장본의 항목 수 {len(trades)}가 전체 건수 {unit.meta.total_count}와 다릅니다")
    return trades


def run_load(conn: psycopg.Connection, cache: RawCache, units: Sequence[UnitKey]) -> LoadSummary:
    """저장본을 읽어 단위째 바꿔 넣는다. 그 단위만의 문제로 넣지 못한 것은 모아 두고 다음 단위로 넘어간다.

    그 단위만의 문제는 셋이다. 저장본이 온전하지 않을 때(CacheError), 형식이 가정과 다를 때(DataFormatError), DB의 열이나
    제약이 받지 않는 값이 있을 때(DataError, IntegrityError). 연결이 끊긴 것처럼 다음 단위에서도 날 오류에서는 멈춘다.
    넣지 못한 단위에 전에 넣은 행이 있으면 그대로 남는다(replace_unit은 통째로 바꾸거나 바꾸지 않는다).
    """
    summary = LoadSummary()
    db.ensure_schema(conn, SEOUL_GU)
    with db.loader_lock(conn):
        for key in units:
            try:
                if not cache.has(key):
                    summary.missing.append(key)
                    continue
                unit = cache.read(key)
                trades = _read_trades(unit, key, summary.unknown_tags)
                db.replace_unit(conn, unit, trades)
            except (CacheError, DataFormatError) as exc:
                summary.failed.append((key, str(exc)))
                continue
            except (psycopg.DataError, psycopg.IntegrityError) as exc:
                # str(exc)에는 걸린 행이나 값이 딸려 온다(DETAIL). 무엇에 걸렸는지만 적는다.
                reason = exc.diag.message_primary or str(exc)
                summary.failed.append((key, f"{key}: DB가 받지 않는 값이 있습니다: {reason}"))
                continue
            summary.loaded += 1
            summary.rows += len(trades)
            if not trades:
                summary.empty.append(key)
    return summary


def _report_load(summary: LoadSummary, raw_dir: Path) -> None:
    log.info(
        "넣기 끝: 단위 %d개, 행 %d개. 넣지 못한 단위 %d개, 저장본 없는 단위 %d개, 0건 단위 %d개.",
        summary.loaded,
        summary.rows,
        len(summary.failed),
        len(summary.missing),
        len(summary.empty),
    )
    for _key, reason in summary.failed:
        log.error("넣지 못함: %s", reason)
    if summary.missing and not summary.loaded and not summary.failed:
        log.error(
            "저장본이 하나도 없어 넣은 것이 없습니다. 먼저 fetch를 돌리거나 기간과 지역, .env의 RAW_DIR을 확인하세요. "
            "저장본을 찾은 폴더: %s",
            raw_dir.as_posix(),
        )
    elif summary.missing:
        log.warning("저장본이 없어 건너뜀(먼저 fetch): %s", ", ".join(map(str, summary.missing)))
    if summary.empty:
        log.warning("거래가 0건인 단위(지역코드나 기간을 확인): %s", ", ".join(map(str, summary.empty)))
    if summary.unknown_tags:
        log.warning("기술문서에 없는 항목이 와서 넣지 않음: %s", ", ".join(sorted(summary.unknown_tags)))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m real_estate_qa_agent.ingest",
        description="국토교통부 아파트 매매 실거래가 상세 자료를 받고(fetch) PostgreSQL에 넣는다(load).",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("fetch", "API에서 받아 data/raw/에 저장한다. 이미 받은 단위는 건너뛴다."),
        ("load", "data/raw/의 저장본을 DB에 단위째 바꿔 넣는다. 네트워크를 쓰지 않는다."),
    ):
        command = commands.add_parser(name, help=help_text, description=help_text)
        command.add_argument(
            "--from",
            dest="start",
            default=scope.FIRST_MONTH,
            help=f"시작 계약월 YYYY-MM (기본 {scope.FIRST_MONTH})",
        )
        command.add_argument(
            "--to", dest="end", default=scope.LAST_MONTH, help=f"끝 계약월 YYYY-MM (기본 {scope.LAST_MONTH})"
        )
        command.add_argument(
            "--region",
            action="append",
            metavar="LAWD_CD",
            help="지역코드 5자리. 여러 번 줄 수 있다. 주지 않으면 서울 25개 구 전부.",
        )
        if name == "fetch":
            command.add_argument(
                "--max-requests",
                type=int,
                default=DEFAULT_MAX_REQUESTS,
                help=f"이번 실행에 보낼 요청 수 상한 (기본 {DEFAULT_MAX_REQUESTS}, 하루 한도 10,000보다 아래)",
            )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = load_settings()
    configure_logging(settings.secrets())
    try:
        units = build_units(month_range(args.start, args.end), select_regions(args.region))
        cache = RawCache(settings.raw_dir)
        if args.command == "fetch":
            with RtmsClient(cache, settings.service_key, max_requests=args.max_requests) as client:
                try:
                    summary = run_fetch(client, units)
                finally:
                    log.info("이번 실행에 보낸 요청: %d건", client.requests_sent)
            log.info(
                "받기 끝: 새로 받은 단위 %d개(%d건), 저장본에 있던 단위 %d개.",
                summary.fetched,
                summary.items,
                summary.from_cache,
            )
            return 0
        with db.connect(settings.db) as conn:
            summary = run_load(conn, cache, units)
            mismatch = scope.fetched_on_mismatch(conn)
        _report_load(summary, cache.root)
        if mismatch:
            log.warning("%s", mismatch)
        return 0 if summary.loaded and not summary.failed else 1
    except ApiLimitError as exc:
        log.error("한도 오류로 멈췄습니다: %s", exc)
        log.error("받은 단위는 저장되어 있습니다. 한도가 풀린 뒤 같은 명령을 다시 실행하면 이어서 받습니다.")
        return 1
    except IngestError as exc:
        log.error("%s", exc)
        return 1
    except psycopg.OperationalError as exc:
        log.error("DB에 연결하지 못했습니다. docker compose up -d --wait로 DB를 띄웠는지 확인하세요: %s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
