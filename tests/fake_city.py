"""틀 84개가 모두 문항을 낼 수 있을 만큼 거래가 많은 가짜 도시.

구 이름과 지역코드만 실제 것이다. 동, 단지, 금액, 날짜는 모두 난수로 만든 가짜 값이고 실제 응답에서 옮긴 것이
없다. 답이 갈리는 자리를 일부러 넣었다.

- 면적이 딱 84㎡인 것과 83.7㎡, 84.97㎡인 것. 딱 60, 85, 135㎡인 것과 그보다 조금 큰 것. 딱 25, 30, 35, 40평인
  것(1평은 3.3058㎡)과 그보다 조금 작은 것. 금액이 딱 10억, 15억원인 것
- 지하층과, 층이나 건축년도가 질문의 경계에 딱 걸리는 것
- 해제까지 딱 7, 14, 30일, 등기까지 딱 60, 90, 120일 걸린 것
- 한 구의 두 동에 있는 같은 이름의 단지, 여러 구에 있는 같은 이름의 동, 괄호와 띄어쓰기가 든 단지명
- 거래가 드문 동. 거래가 없는 달과 해제된 거래만 있는 달이 생긴다
- 쉼표로, 또는 빈칸으로만 이어진 중개사 소재지
- 문항에 쓰면 안 되는 단지 둘: 시스템 프롬프트의 예인 '은마'와, 두 구에 걸친 단지 번호
"""

from __future__ import annotations

import random
from calendar import monthrange
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import psycopg
from recount import Deal

from real_estate_qa_agent.parse import TRADE_COLUMNS, Trade
from real_estate_qa_agent.regions import SEOUL_GU, Region

MONTHS = [(year, month) for year in range(2020, 2027) for month in range(1, 13) if (year, month) <= (2026, 10)]
LAST_NEWS = date(2026, 12, 19)  # 받은 날. 이 뒤의 해제와 등기는 자료에 없다

# 한 달에 나오는 거래 수의 기준. 거래가 많은 구와 적은 구를 섞는다. 적지 않은 구는 모두 SMALL이다.
VOLUME = {"노원구": 140, "송파구": 140, "강남구": 50, "서초구": 50, "강동구": 50, "성북구": 50}
SMALL = 11
YEAR_VOLUME = {2020: 1.2, 2021: 0.7, 2022: 0.35, 2023: 0.7, 2024: 1.0, 2025: 1.25, 2026: 1.0}
YEAR_PRICE = {2020: 0.8, 2021: 0.95, 2022: 0.95, 2023: 0.9, 2024: 1.0, 2025: 1.1, 2026: 1.2}

DONG_WEIGHTS = (0.42, 0.28, 0.17, 0.10, 0.03)
DONG_NAMES = [
    f"{a}{b}" for a in ("가람", "나들", "다솜", "라온", "마루", "바람", "사랑", "아름") for b in ("동", "동1가", "골동")
]
NAME_HEADS = ("가온", "나래", "도담", "라임", "모아", "보람", "소담", "아라", "은하", "자람", "초롱", "한결")
NAME_TAILS = ("타운", "마을", "하임", "파크", "힐스", "그린빌")
TWINS = ("현대", "한신", "가상맨션")  # 여러 동과 구에 되풀이되는 이름

# (전용면적, 나올 비중). 큰 면적은 드물다.
FAMILIES = (
    (("49.0", "49.5", "48.7"), 2),
    (("59.0", "59.4", "59.7", "59.96", "58.6"), 6),
    (("84.0", "84.43", "84.97", "83.7"), 6),
    (("114.0", "114.2", "114.96", "113.6"), 2),
    (("60.0", "60.4", "85.0", "85.3"), 2),
    (("82.6", "82.645", "99.1", "99.174", "115.6", "115.703", "132.1", "132.232"), 2),
    (("39.6", "74.3", "101.5"), 3),
)
LARGE = ("134.9", "135.0", "135.4", "142.3", "168.2")
BUILT = (1978, 1985, 1992, 1999, 2000, 2003, 2005, 2008, 2010, 2013, 2015, 2019)
ROUND_PRICES = (50_000, 100_000, 150_000, 200_000, 300_000)


@dataclass
class Complex:
    dong: str
    seq: str
    name: str
    weight: float
    built: int
    top_floor: int
    areas: list[str]
    price: float  # ㎡당 만원


def _complexes(rng: random.Random, region: Region) -> list[Complex]:
    """구 하나의 단지들. 동 다섯에 넷씩 두고, 앞 동일수록 거래가 많다."""
    level = rng.uniform(700, 2_600)
    names = [f"{head}{tail}" for head in NAME_HEADS for tail in NAME_TAILS]
    found: list[Complex] = []

    def add(dong: str, name: str, weight: float, factor: float) -> Complex:
        families = rng.sample([sizes for sizes, share in FAMILIES for _ in range(share)], k=2)
        areas = sorted({size for sizes in families for size in rng.sample(sizes, k=2)})
        found.append(
            Complex(
                dong=dong,
                seq=f"{region.lawd_cd}-{len(found) + 1}",
                name=name,
                weight=weight,
                built=rng.choice(BUILT),
                top_floor=rng.choice((5, 12, 16, 22, 30)),
                areas=areas,
                price=level * factor * rng.uniform(0.8, 1.25),
            )
        )
        return found[-1]

    dongs = rng.sample(DONG_NAMES, k=len(DONG_WEIGHTS))
    twin = rng.choice(TWINS)
    for number, (dong, share) in enumerate(zip(dongs, DONG_WEIGHTS, strict=True)):
        # 거래가 가장 적은 동을 비싸게 둔다. '30건 이상인 동만'이라는 조건을 빠뜨리면 이 동이 답이 된다.
        factor = 1.7 if number == len(dongs) - 1 else 1.0
        plain, spaced = (names.pop(int(rng.random() * len(names))) for _ in range(2))
        add(dong, plain, share * 0.4, factor)
        add(dong, f"{spaced[:2]} {spaced[2:]}(주상복합)", share * 0.3, factor)
        add(dong, twin if number < 2 else names.pop(int(rng.random() * len(names))), share * 0.2, factor)
        add(dong, names.pop(int(rng.random() * len(names))) + rng.choice(("1차", "")), share * 0.1, factor)
    if region.sgg_nm == "강남구":
        add(dongs[0], "은마", 0.3, 1.0)
    return found


def _amount(rng: random.Random, apt: Complex, area: Decimal, floor: int, year: int) -> int:
    noise = rng.lognormvariate(0, 0.12) * (1 + 0.004 * floor)
    amount = float(area) * apt.price * YEAR_PRICE[year] * noise
    nearest = min(ROUND_PRICES, key=lambda price: abs(price - amount))
    if abs(nearest - amount) < 0.12 * amount and rng.random() < 0.3:
        return nearest
    return max(1_000, round(amount / 100) * 100)


def _agent(rng: random.Random, gu: str, when: date) -> str:
    """중개사 소재지. 셋 중 하나쯤은 다른 구이거나 두 곳 이상이다."""
    others = [region.sgg_nm for region in SEOUL_GU if region.sgg_nm != gu]
    dice = rng.random()
    if dice < 0.65:
        return f"서울 {gu}"
    if dice < 0.75:
        return f"서울 {rng.choice(others)}"
    places = sorted({gu, *rng.sample(others, k=2 if dice > 0.97 else 1)})
    joint = " " if when < date(2024, 2, 1) and rng.random() < 0.8 else ", "
    return joint.join(f"서울 {place}" for place in places)


PARTIES = ("개인", "법인", "공공기관", "기타")


def _party(rng: random.Random) -> str:
    return rng.choices(PARTIES, weights=(93, 4, 2, 1))[0]


def make_city(seed: int = 7) -> list[Trade]:
    """가짜 거래 목록. 같은 seed면 언제나 같다."""
    rng = random.Random(seed)
    trades: list[Trade] = []
    # 두 구에 걸친 단지 번호 하나. 실제 자료에도 여섯 개가 있다.
    straddling = Complex("걸친동", "11680-9000", "걸친마을", 0.3, 2005, 16, ["59.96", "84.97"], 1_500)
    for region in SEOUL_GU:
        complexes = _complexes(rng, region)
        if region.sgg_nm in ("강남구", "서초구"):
            complexes.append(straddling)
        weights = [apt.weight for apt in complexes]
        direct_share = rng.uniform(0.03, 0.16)
        cancelled_share = rng.uniform(0.03, 0.10)
        yearly = {year: volume * rng.lognormvariate(0, 0.15) for year, volume in YEAR_VOLUME.items()}
        for year, month in MONTHS:
            wanted = VOLUME.get(region.sgg_nm, SMALL) * yearly[year] * rng.lognormvariate(0, 0.22)
            for apt in rng.choices(complexes, weights=weights, k=max(2, round(wanted))):
                day = date(year, month, rng.choice((1, rng.randint(1, 28), rng.randint(1, 28), 28)))
                size = rng.choice(LARGE) if rng.random() < 0.02 else rng.choice(apt.areas)
                floor = -1 if rng.random() < 0.01 else rng.randint(1, apt.top_floor)
                trades.append(_trade(rng, region, apt, day, Decimal(size), floor, direct_share, cancelled_share))
    return trades


def _trade(
    rng: random.Random,
    region: Region,
    apt: Complex,
    day: date,
    area: Decimal,
    floor: int,
    direct_share: float,
    cancelled_share: float,
) -> Trade:
    cancelled_on = registered = None
    if rng.random() < cancelled_share:
        days = rng.choice((7, 14, 30, rng.randint(0, 60), rng.randint(0, 60), rng.randint(60, 400)))
        cancelled_on = day + timedelta(days=days)
        if cancelled_on > LAST_NEWS:
            cancelled_on = None
    if cancelled_on is None and day >= date(2023, 1, 1) and rng.random() < 0.98:
        registered = day + timedelta(days=rng.choice((60, 90, 120, rng.randint(20, 200), rng.randint(20, 200))))
        if registered > LAST_NEWS:
            registered = None
    how = agent = None
    if day >= date(2021, 11, 1):
        how = "직거래" if rng.random() < direct_share else "중개거래"
        agent = _agent(rng, region.sgg_nm, day) if how == "중개거래" else None
    known_parties = day >= date(2024, 1, 1)
    return _record(
        region,
        apt,
        day,
        deal_amount_manwon=_amount(rng, apt, area, floor, day.year),
        exclu_use_ar=area,
        floor=floor,
        dealing_gbn=how,
        estate_agent_sgg_nm=agent,
        rgst_date=registered,
        cdeal_day=cancelled_on,
        sler_gbn=_party(rng) if known_parties else None,
        buyer_gbn=_party(rng) if known_parties else None,
    )


def _record(region: Region, apt: Complex, day: date, **values: Any) -> Trade:
    """문항이 묻지 않는 칸은 모두 같은 값으로 채운다."""
    return Trade(
        lawd_cd=region.lawd_cd,
        deal_ym=f"{day.year}{day.month:02d}",
        umd_cd="10100",
        umd_nm=apt.dong,
        land_cd="1",
        bonbun="0001",
        bubun="0000",
        jibun="1",
        road_nm="가상로",
        road_nm_sgg_cd=region.lawd_cd,
        road_nm_cd="1234567",
        road_nm_seq="01",
        road_nmb_cd="0",
        road_nm_bonbun="00001",
        road_nm_bubun="00000",
        apt_seq=apt.seq,
        apt_nm=apt.name,
        deal_date=day,
        build_year=apt.built,
        cdeal_type="O" if values["cdeal_day"] else None,
        land_leasehold_gbn="N",
        **values,
    )


# 조건에 딱 걸리는 값과 그 바로 옆의 값. 질문이 묻는 경계는 틀(questions/templates/)에 있다.
EDGE_AREAS = (
    *("49.0", "49.5", "50.0", "58.99", "59.0", "59.5", "59.97", "60.0", "60.01"),
    *("83.99", "84.0", "84.5", "84.97", "85.0", "85.01", "114.0", "114.5", "115.0", "134.99", "135.0", "135.01"),
    *("82.64", "82.645", "99.17", "99.174", "115.7", "115.703", "132.23", "132.232"),  # 25, 30, 35, 40평
)
EDGE_FLOORS = (-1, 1, 2, 3, 4, 9, 10, 14, 15, 19, 20, 24, 25)
EDGE_BUILT = (1999, 2000, 2004, 2005, 2009, 2010, 2014, 2015)
EDGE_PRICES = [price for limit in (5, 10, 15, 20, 30) for price in (limit * 10_000 - 1, limit * 10_000)]
CANCELLED_AFTER = (0, 6, 7, 8, 13, 14, 15, 29, 30, 31, 100)
REGISTERED_AFTER = (59, 60, 61, 89, 90, 91, 119, 120, 121)
# 2020년 1월부터 여덟 달의 거래 수(해제를 뺀 것). 구마다 하나씩 돌려 쓴다. 뒤의 달은 열 건 안팎이다.
EDGE_MONTHS = [(*first, 100, 70, 50, 30, 10) for first in ((100, 150, 200), (300, 100, 150), (200, 300, 100))]


def make_edges(seed: int = 11) -> list[Trade]:
    """조건의 경계에 걸리는 값으로만 만든 거래 목록.

    make_city는 84문항이 모두 나오게 실제 분포를 닮게 한 것이라 경계에 걸린 거래가 드물다. 거기서는 '60㎡ 이하'를
    '60㎡ 미만'으로 잘못 적은 SQL도 같은 답을 낼 때가 많다.
    """
    rng = random.Random(seed)
    trades: list[Trade] = []
    for number, region in enumerate(SEOUL_GU):
        complexes = _complexes(rng, region)
        for apt in complexes:
            apt.areas, apt.built = rng.sample(EDGE_AREAS, k=16), rng.choice(EDGE_BUILT)
        weights = [apt.weight for apt in complexes]
        level = rng.uniform(0.6, 1.4)
        first = EDGE_MONTHS[number % len(EDGE_MONTHS)]
        for index, (year, month) in enumerate(MONTHS):
            live = first[index] if index < len(first) else rng.randint(6, 14)
            wanted = live + rng.randint(1, 4)
            for k, apt in enumerate(rng.choices(complexes, weights=weights, k=wanted)):
                last = monthrange(year, month)[1]
                day = date(year, month, rng.choice((1, 2, 15, last - 1, last)))
                amount = rng.choice(EDGE_PRICES) if rng.random() < 0.5 else round(rng.uniform(30_000, 250_000) * level)
                trades.append(_edge_trade(rng, region, apt, day, amount, cancelled=k >= live))
    return trades


def _edge_trade(rng: random.Random, region: Region, apt: Complex, day: date, amount: int, *, cancelled: bool) -> Trade:
    how = rng.choice(("직거래", "중개거래")) if day >= date(2021, 11, 1) else None
    # 실제 자료의 등기일자는 2023년 계약분부터 있다. 그 앞의 거래를 빼는 조건을 보려고 석 달 앞부터 둔다.
    registered = not cancelled and day >= date(2022, 10, 1) and rng.random() < 0.8
    known_parties = day >= date(2024, 1, 1)
    return _record(
        region,
        apt,
        day,
        deal_amount_manwon=amount,
        exclu_use_ar=Decimal(rng.choice(apt.areas)),
        floor=rng.choice(EDGE_FLOORS),
        dealing_gbn=how,
        estate_agent_sgg_nm=_agent(rng, region.sgg_nm, day) if how == "중개거래" else None,
        rgst_date=day + timedelta(days=rng.choice(REGISTERED_AFTER)) if registered else None,
        cdeal_day=day + timedelta(days=rng.choice(CANCELLED_AFTER)) if cancelled else None,
        sler_gbn=rng.choice(PARTIES) if known_parties else None,
        buyer_gbn=rng.choice(PARTIES) if known_parties else None,
    )


def load_city(conn: psycopg.Connection, trades: Iterable[Trade]) -> None:
    """임시 스키마의 apt_trade에 한 번에 넣는다. 적재 코드(replace_unit)는 단위마다 넣어 5만 행에는 느리다."""
    load_id = conn.execute(
        "INSERT INTO load_log (lawd_cd, deal_ym, fetched_at, total_count, row_count, page_count, source_sha256) "
        "VALUES ('11110', '202001', now(), 0, 0, 0, 'fake') RETURNING load_id"
    ).fetchone()[0]
    # COPY의 글 모양: 칸은 탭으로, 행은 줄바꿈으로 나누고 빈 값은 \N이다. 가짜 값에는 탭, 줄바꿈, 역슬래시가 없다.
    text = "".join(
        "\t".join("\\N" if value is None else str(value) for value in (load_id, *vars(trade).values())) + "\n"
        for trade in trades
    )
    with (
        conn.cursor() as cursor,
        cursor.copy(f"COPY apt_trade (load_id, {', '.join(TRADE_COLUMNS)}) FROM STDIN") as copy,
    ):
        copy.write(text)
    conn.execute("ANALYZE apt_trade")


def deals_of(trades: Iterable[Trade]) -> list[Deal]:
    """recount.py가 읽는 모양으로 바꾼 같은 거래들."""
    gu_names = {region.lawd_cd: region.sgg_nm for region in SEOUL_GU}
    return [
        Deal(
            gu=gu_names[trade.lawd_cd],
            dong=trade.umd_nm,
            seq=trade.apt_seq,
            name=trade.apt_nm,
            day=trade.deal_date,
            amount=trade.deal_amount_manwon,
            area=trade.exclu_use_ar,
            floor=trade.floor,
            built=trade.build_year,
            how=trade.dealing_gbn,
            agent=trade.estate_agent_sgg_nm,
            seller=trade.sler_gbn,
            buyer=trade.buyer_gbn,
            registered=trade.rgst_date,
            cancelled=trade.cdeal_day,
        )
        for trade in trades
    ]
