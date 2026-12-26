"""틀의 빈칸에 넣을 값을 뽑는다.

- 난수는 (seed, 틀 번호, 시도 번호)로 틀마다 따로 만든다. 틀 하나를 고쳐도 다른 틀의 문항은 그대로다.
- 구를 먼저 같은 확률로 뽑고 그 안에서 동과 단지를 뽑는다. 거래를 바로 뽑으면 거래가 많은 구와 큰 단지로 쏠린다.
- 고를 목록은 언제나 정렬해서 읽는다. 그래서 같은 데이터와 같은 seed면 적재한 순서가 달라도 같은 문항이 나온다.
- 난수는 Random.random()만 쓴다. Python 문서가 판이 바뀌어도 같은 수열을 낸다고 적은 것이 이 함수뿐이다.
"""

from __future__ import annotations

import random
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

import psycopg

from ..regions import SEOUL_GU
from ..scope import FIRST_MONTH, LAST_MONTH
from .sql import ALL, LIVE, literal

# 동은 묻는 기간에 이만큼, 단지는 이만큼 거래된 것만 쓴다. 한두 건에 평균이 흔들리는 문항을 빼려는 선택이다.
MIN_DONG_TRADES = 30
MIN_APT_TRADES = 10

# 한 해를 통째로 묻는 문항에 쓰는 해. 2026년은 11월과 12월 자료가 없다.
FIRST_YEAR, LAST_FULL_YEAR = 2020, 2025

# 시스템 프롬프트에 예로 적힌 단지. 답을 보여 준 것과 같아 문항에 쓰지 않는다.
PROMPT_EXAMPLE_APT = "은마"

Month = tuple[int, int]


def _month(text: str) -> Month:
    year, month = text.split("-")
    return int(year), int(month)


DATA_FIRST, DATA_LAST = _month(FIRST_MONTH), _month(LAST_MONTH)


class Rejected(Exception):
    """뽑은 값이 버리는 규칙에 걸렸다. 버리고 다시 뽑는다. 글은 사유이고 build.json에 사유마다 센다."""


@dataclass(frozen=True)
class Period:
    """질문에 적는 기간. end는 들어가지 않는다."""

    label: str
    start: date
    end: date

    def __str__(self) -> str:
        return self.label

    def has(self, column: str = "t.deal_date") -> str:
        """column이 이 기간에 드는지 묻는 SQL 조건."""
        return f"{column} >= DATE '{self.start}' AND {column} < DATE '{self.end}'"


def _first_day(year: int, month: int) -> date:
    """month가 13 이상이면 다음 해로 넘긴다."""
    return date(year + (month - 1) // 12, (month - 1) % 12 + 1, 1)


def year(y: int) -> Period:
    return Period(f"{y}년", _first_day(y, 1), _first_day(y + 1, 1))


def years(first: int, last: int) -> Period:
    return Period(f"{first}년부터 {last}년까지", _first_day(first, 1), _first_day(last + 1, 1))


def half(y: int, h: int) -> Period:
    return Period(f"{y}년 {'상반기' if h == 1 else '하반기'}", _first_day(y, 6 * h - 5), _first_day(y, 6 * h + 1))


def quarter(y: int, q: int) -> Period:
    return Period(f"{y}년 {q}분기", _first_day(y, 3 * q - 2), _first_day(y, 3 * q + 1))


def month(y: int, m: int) -> Period:
    return Period(f"{y}년 {m}월", _first_day(y, m), _first_day(y, m + 1))


# '거래 없음' 문항은 묻는 기간에 거래가 없으므로 동과 단지의 거래 수를 이 기간에서 센다.
FULL_YEARS = years(FIRST_YEAR, LAST_FULL_YEAR)


@dataclass(frozen=True)
class Apt:
    """단지 하나. called는 질문에 적는 이름이다."""

    gu: str
    dong: str
    seq: str
    name: str
    called: str


def squeeze(name: str) -> str:
    """단지명에서 괄호와 그 안의 글, 띄어쓰기를 뺀다."""
    return re.sub(r"\([^()]*\)", "", name).replace(" ", "")


class Pool:
    """값을 고를 목록을 DB에서 읽는다. 같은 쿼리는 한 번만 돌린다."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn
        self._seen: dict[str, list[tuple[Any, ...]]] = {}

    def rows(self, query: str) -> list[tuple[Any, ...]]:
        if query not in self._seen:
            # 인자를 넘기지 않으므로 쿼리 안의 %는 그대로 간다(LIKE).
            self._seen[query] = self._conn.execute(query).fetchall()
        return self._seen[query]

    def number(self, query: str) -> int:
        """수 하나를 돌려주는 쿼리의 값. 빈 값이면 0."""
        return int(self.rows(query)[0][0] or 0)


class Draw:
    """시도 하나에서 쓰는 난수와 목록."""

    def __init__(self, pool: Pool, seed: str, template_id: str, attempt: int) -> None:
        self.pool = pool
        self._random = random.Random(f"{seed}/{template_id}/{attempt}")

    def pick[T](self, options: Sequence[T], *, what: str = "값") -> T:
        if not options:
            raise Rejected(f"조건에 맞는 {what}이(가) 없음")
        return options[int(self._random.random() * len(options))]

    # 구와 기간

    def gu(self) -> str:
        return self.pick([region.sgg_nm for region in SEOUL_GU])

    def gus(self, n: int) -> list[str]:
        """서로 다른 구 n개."""
        left = [region.sgg_nm for region in SEOUL_GU]
        chosen = []
        for _ in range(n):
            chosen.append(self.pick(left))
            left.remove(chosen[-1])
        return chosen

    def year_number(self, first: int = FIRST_YEAR, last: int = LAST_FULL_YEAR) -> int:
        return self.pick(range(first, last + 1))

    def year(self, first: int = FIRST_YEAR, last: int = LAST_FULL_YEAR) -> Period:
        return year(self.year_number(first, last))

    def half(self) -> Period:
        return half(self.year_number(), self.pick((1, 2)))

    def quarter(self, first: Month = DATA_FIRST) -> Period:
        """first가 든 분기부터 자료가 끝까지 있는 마지막 분기까지에서 하나."""
        y, q = self.pick(
            [
                (y, q)
                for y in range(DATA_FIRST[0], DATA_LAST[0] + 1)
                for q in (1, 2, 3, 4)
                if first <= (y, 3 * q - 2) and (y, 3 * q) <= DATA_LAST
            ]
        )
        return quarter(y, q)

    def month_number(self, first: Month = DATA_FIRST) -> Month:
        return self.pick(
            [
                (y, m)
                for y in range(DATA_FIRST[0], DATA_LAST[0] + 1)
                for m in range(1, 13)
                if first <= (y, m) <= DATA_LAST
            ]
        )

    def month(self, first: Month = DATA_FIRST) -> Period:
        return month(*self.month_number(first))

    # 동과 단지

    def dong(self, gu: str, period: Period) -> str:
        """그 기간에 거래가 충분한 법정동 하나."""
        return self.pick(
            [
                row[0]
                for row in self.pool.rows(
                    f"SELECT t.umd_nm FROM {LIVE} AS t JOIN region AS r USING (lawd_cd) "
                    f"WHERE r.sgg_nm = {literal(gu)} AND {period.has()} "
                    f"GROUP BY t.umd_nm HAVING count(*) >= {MIN_DONG_TRADES} ORDER BY t.umd_nm"
                )
            ],
            what="동",
        )

    def apt(
        self, gu: str, period: Period, *, dong: str | None = None, having: str = "true", respell: bool = False
    ) -> Apt:
        """그 기간에 거래가 충분하고, 구와 동 안에서 이름으로 하나만 찾아지는 단지 하나.

        respell이면 괄호와 띄어쓰기를 뺀 이름으로 부른다. 빼도 이름이 그대로인 단지는 쓰지 않는다. respell이
        아니면 괄호가 든 이름은 쓰지 않는다('(1084-1)'처럼 사람이 그대로 부르지 않는 이름이 있다).
        having은 단지별로 묶은 거래에 더 거는 조건이다.
        """
        named = self.pool.rows(
            f"SELECT DISTINCT t.umd_nm, t.apt_seq, t.apt_nm FROM {ALL} AS t JOIN region AS r USING (lawd_cd) "
            f"WHERE r.sgg_nm = {literal(gu)} ORDER BY 1, 2, 3"
        )
        busy = self.pool.rows(
            f"SELECT t.umd_nm, t.apt_seq, min(t.apt_nm) FROM {LIVE} AS t JOIN region AS r USING (lawd_cd) "
            f"WHERE r.sgg_nm = {literal(gu)} AND {period.has()} "
            f"GROUP BY 1, 2 HAVING count(*) >= {MIN_APT_TRADES} AND {having} ORDER BY 1, 2"
        )
        # 단지 번호 여섯 개는 거래가 두 구에 나뉘어 적혀 있다. 구를 말해도 거래가 갈리므로 쓰지 않는다.
        split = {
            row[0]
            for row in self.pool.rows(
                f"SELECT apt_seq FROM {ALL} GROUP BY apt_seq HAVING count(DISTINCT lawd_cd) > 1 ORDER BY 1"
            )
        }
        found = []
        for apt_dong, seq, name in busy:
            if seq in split or PROMPT_EXAMPLE_APT in name or (dong is not None and apt_dong != dong):
                continue
            called = squeeze(name) if respell else name
            if not called or re.search(r"[()\[\]]", called) or (respell and called == name):
                continue
            hits = {s for d, s, n in named if d == apt_dong and called in (squeeze(n) if respell else n)}
            if hits == {seq}:
                found.append(Apt(gu, apt_dong, seq, name, called))
        return self.pick(found, what="단지")
