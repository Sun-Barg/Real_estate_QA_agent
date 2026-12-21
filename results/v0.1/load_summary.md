# 적재 결과

- 만든 때: 2026-12-21 15:24 (한국 시간)
- 만든 명령: `python -m real_estate_qa_agent.report` (real_estate_qa_agent 0.1.0)
- DB: PostgreSQL 18.7 (Debian 18.7-1.pgdg13+5)
- 아래 표는 각 SQL의 결과를 손대지 않고 옮긴 것이다. 시각은 한국 시간(+09:00)으로 적었다.

## 04_load_summary.sql

```sql
-- 적재 요약: 단위 수, 지역 수, 계약월 범위, 행 수(해제 건 포함), 해제 건수, 적재 기록 수, 받은 때.
-- 적재 기록(load_log)은 넣을 때마다 쌓인다. 받은 때는 단위마다 마지막 기록에서 본다.
-- 단위마다 적재 기록이 여럿이어도 행 수가 그대로면, 다시 넣어도 행이 겹치지 않은 것이다.
WITH latest AS (
    SELECT DISTINCT ON (lawd_cd, deal_ym) lawd_cd, deal_ym, fetched_at
    FROM load_log
    ORDER BY lawd_cd, deal_ym, load_id DESC
),
loads_per_unit AS (
    SELECT count(*) AS n FROM load_log GROUP BY lawd_cd, deal_ym
)
SELECT (SELECT count(*) FROM latest)                           AS units,
       (SELECT count(DISTINCT lawd_cd) FROM latest)            AS regions,
       (SELECT min(deal_ym) FROM latest)                       AS first_deal_ym,
       (SELECT max(deal_ym) FROM latest)                       AS last_deal_ym,
       (SELECT count(*) FROM apt_trade)                        AS trades,
       (SELECT count(*) FROM apt_trade WHERE cdeal_type = 'O') AS cancelled,
       (SELECT count(*) FROM apt_trade_not_cancelled)          AS not_cancelled,
       (SELECT count(*) FROM load_log)                         AS load_records,
       (SELECT min(n) FROM loads_per_unit)                     AS min_loads_per_unit,
       (SELECT max(n) FROM loads_per_unit)                     AS max_loads_per_unit,
       (SELECT min(fetched_at) FROM latest)                    AS first_fetched_at,
       (SELECT max(fetched_at) FROM latest)                    AS last_fetched_at;
```

결과: 1행

| units | regions | first_deal_ym | last_deal_ym | trades | cancelled | not_cancelled | load_records | min_loads_per_unit | max_loads_per_unit | first_fetched_at | last_fetched_at |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2050 | 25 | 202001 | 202610 | 376512 | 17856 | 358656 | 4100 | 2 | 2 | 2026-12-19 22:24:13+09:00 | 2026-12-19 23:02:55+09:00 |

## 02_load_check.sql

```sql
-- 적재 점검. 단위마다 마지막 적재 기록과 지금 DB에 있는 행 수를 나란히 놓고,
-- 세 수(API의 전체 건수, 넣은 행 수, DB에 있는 행 수)가 다른 단위만 보여 준다.
-- 결과가 0행이면 맞다.
WITH latest AS (
    SELECT DISTINCT ON (lawd_cd, deal_ym)
           lawd_cd, deal_ym, load_id, total_count, row_count, fetched_at, loaded_at
    FROM load_log
    ORDER BY lawd_cd, deal_ym, load_id DESC
),
actual AS (
    SELECT lawd_cd, deal_ym, count(*) AS rows_in_db
    FROM apt_trade
    GROUP BY lawd_cd, deal_ym
)
SELECT l.lawd_cd, l.deal_ym, l.total_count, l.row_count,
       coalesce(a.rows_in_db, 0) AS rows_in_db, l.fetched_at, l.loaded_at
FROM latest AS l
LEFT JOIN actual AS a USING (lawd_cd, deal_ym)
WHERE l.total_count <> l.row_count
   OR l.row_count <> coalesce(a.rows_in_db, 0)
ORDER BY l.lawd_cd, l.deal_ym;
```

결과: 0행

| lawd_cd | deal_ym | total_count | row_count | rows_in_db | fetched_at | loaded_at |
| --- | --- | --- | --- | --- | --- | --- |

## 05_yearly_trades.sql

```sql
-- 계약 연도별 거래 건수, 해제 건수, 거래금액 중앙값(만원).
-- 중앙값은 해제 건을 뺀 뷰(apt_trade_not_cancelled, 결정 3)에서 구한다.
-- 신고된 거래를 그대로 센 것이고, 면적이나 위치 구성의 차이는 보정하지 않았다.
WITH all_rows AS (
    SELECT extract(year FROM deal_date)::int AS deal_year,
           count(*) AS trades,
           count(*) FILTER (WHERE cdeal_type = 'O') AS cancelled
    FROM apt_trade
    GROUP BY 1
),
kept AS (
    SELECT extract(year FROM deal_date)::int AS deal_year,
           count(*) AS not_cancelled,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY deal_amount_manwon) AS median_amount_manwon
    FROM apt_trade_not_cancelled
    GROUP BY 1
)
SELECT a.deal_year, a.trades, a.cancelled, k.not_cancelled, k.median_amount_manwon
FROM all_rows AS a
LEFT JOIN kept AS k USING (deal_year)
ORDER BY a.deal_year;
```

결과: 7행

| deal_year | trades | cancelled | not_cancelled | median_amount_manwon |
| --- | --- | --- | --- | --- |
| 2020 | 84017 | 3159 | 80858 | 71000 |
| 2021 | 43429 | 1478 | 41951 | 84500 |
| 2022 | 12801 | 754 | 12047 | 73000 |
| 2023 | 35582 | 1548 | 34034 | 87000 |
| 2024 | 57781 | 2592 | 55189 | 96000 |
| 2025 | 83795 | 6426 | 77369 | 104500 |
| 2026 | 59107 | 1899 | 57208 | 92000 |

## 06_field_coverage.sql

```sql
-- 항목마다 값이 처음 나오는 계약월과, 그 달 앞뒤로 값이 있는 행의 수.
-- 원본에서 어느 기간부터 채워지는 항목인지 본다. 등기일자는 해제되지 않은 거래만 센다.
WITH per_column AS (
    SELECT 'dealing_gbn' AS column_name, deal_ym, dealing_gbn IS NOT NULL AS filled FROM apt_trade
    UNION ALL
    SELECT 'estate_agent_sgg_nm', deal_ym, estate_agent_sgg_nm IS NOT NULL FROM apt_trade
    UNION ALL
    SELECT 'sler_gbn', deal_ym, sler_gbn IS NOT NULL FROM apt_trade
    UNION ALL
    SELECT 'buyer_gbn', deal_ym, buyer_gbn IS NOT NULL FROM apt_trade
    UNION ALL
    SELECT 'rgst_date', deal_ym, rgst_date IS NOT NULL FROM apt_trade_not_cancelled
),
first_month AS (
    SELECT column_name, min(deal_ym) FILTER (WHERE filled) AS first_deal_ym
    FROM per_column
    GROUP BY column_name
)
SELECT f.column_name,
       f.first_deal_ym,
       count(*) FILTER (WHERE p.deal_ym < f.first_deal_ym) AS rows_before,
       count(*) FILTER (WHERE p.deal_ym >= f.first_deal_ym) AS rows_since,
       count(*) FILTER (WHERE p.deal_ym >= f.first_deal_ym AND p.filled) AS filled_since,
       round(100.0 * count(*) FILTER (WHERE p.deal_ym >= f.first_deal_ym AND p.filled)
             / nullif(count(*) FILTER (WHERE p.deal_ym >= f.first_deal_ym), 0), 1) AS filled_pct_since
FROM first_month AS f
JOIN per_column AS p USING (column_name)
GROUP BY f.column_name, f.first_deal_ym
ORDER BY f.first_deal_ym, f.column_name;
```

결과: 5행

| column_name | first_deal_ym | rows_before | rows_since | filled_since | filled_pct_since |
| --- | --- | --- | --- | --- | --- |
| dealing_gbn | 202111 | 124823 | 251689 | 251689 | 100.0 |
| estate_agent_sgg_nm | 202111 | 124823 | 251689 | 237253 | 94.3 |
| rgst_date | 202301 | 134856 | 223800 | 218430 | 97.6 |
| buyer_gbn | 202401 | 175829 | 200683 | 200683 | 100.0 |
| sler_gbn | 202401 | 175829 | 200683 | 200683 | 100.0 |

## 07_days_after_contract.sql

```sql
-- 계약 연도별로, 계약일부터 등기일자까지와 계약일부터 해제사유발생일까지 걸린 날의 중앙값.
-- 등기일자는 해제되지 않은 거래에서, 해제사유발생일은 해제된 거래에서 본다.
-- 날짜가 계약일보다 앞서는 행은 원본 그대로 두고 수만 센다.
WITH kept AS (
    SELECT extract(year FROM deal_date)::int AS deal_year,
           count(*) AS not_cancelled,
           count(rgst_date) AS with_rgst_date,
           round(100.0 * count(rgst_date) / count(*), 1) AS rgst_date_pct,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY rgst_date - deal_date) AS median_days_to_rgst,
           count(*) FILTER (WHERE rgst_date < deal_date) AS rgst_before_deal
    FROM apt_trade_not_cancelled
    GROUP BY 1
),
cancelled AS (
    SELECT extract(year FROM deal_date)::int AS deal_year,
           count(*) AS cancelled,
           count(cdeal_day) AS with_cdeal_day,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY cdeal_day - deal_date) AS median_days_to_cdeal,
           count(*) FILTER (WHERE cdeal_day < deal_date) AS cdeal_before_deal
    FROM apt_trade
    WHERE cdeal_type = 'O'
    GROUP BY 1
)
SELECT deal_year,
       k.not_cancelled, k.with_rgst_date, k.rgst_date_pct, k.median_days_to_rgst, k.rgst_before_deal,
       c.cancelled, c.with_cdeal_day, c.median_days_to_cdeal, c.cdeal_before_deal
FROM kept AS k
FULL JOIN cancelled AS c USING (deal_year)
ORDER BY deal_year;
```

결과: 7행

| deal_year | not_cancelled | with_rgst_date | rgst_date_pct | median_days_to_rgst | rgst_before_deal | cancelled | with_cdeal_day | median_days_to_cdeal | cdeal_before_deal |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2020 | 80858 | 0 | 0.0 |  | 0 | 3159 | 3159 | 42 | 0 |
| 2021 | 41951 | 0 | 0.0 |  | 0 | 1478 | 1478 | 57.5 | 0 |
| 2022 | 12047 | 0 | 0.0 |  | 0 | 754 | 754 | 67 | 0 |
| 2023 | 34034 | 34003 | 99.9 | 76 | 0 | 1548 | 1548 | 43 | 0 |
| 2024 | 55189 | 55058 | 99.8 | 83 | 0 | 2592 | 2592 | 41 | 0 |
| 2025 | 77369 | 77093 | 99.6 | 84 | 0 | 6426 | 6426 | 25 | 0 |
| 2026 | 57208 | 52276 | 91.4 | 78 | 0 | 1899 | 1899 | 36 | 0 |

## 03_value_shapes.sql

```sql
-- 값의 모양을 확인한다. 기술문서에 예가 없는 항목들이다.
-- 코드 값은 값별로 세고, 날짜 열(해제사유발생일, 등기일자)은 그 날짜의 연도별로 센다.
SELECT 'cdeal_type' AS column_name, coalesce(cdeal_type, '(빈 값)') AS shape, count(*) AS n
FROM apt_trade GROUP BY 2
UNION ALL
SELECT 'cdeal_day', coalesce(to_char(cdeal_day, 'YYYY'), '(빈 값)'), count(*)
FROM apt_trade GROUP BY 2
UNION ALL
SELECT 'rgst_date', coalesce(to_char(rgst_date, 'YYYY'), '(빈 값)'), count(*)
FROM apt_trade GROUP BY 2
UNION ALL
SELECT 'dealing_gbn', coalesce(dealing_gbn, '(빈 값)'), count(*) FROM apt_trade GROUP BY 2
UNION ALL
SELECT 'sler_gbn', coalesce(sler_gbn, '(빈 값)'), count(*) FROM apt_trade GROUP BY 2
UNION ALL
SELECT 'buyer_gbn', coalesce(buyer_gbn, '(빈 값)'), count(*) FROM apt_trade GROUP BY 2
UNION ALL
SELECT 'land_leasehold_gbn', coalesce(land_leasehold_gbn, '(빈 값)'), count(*) FROM apt_trade GROUP BY 2
ORDER BY 1, 3 DESC, 2;
```

결과: 30행

| column_name | shape | n |
| --- | --- | --- |
| buyer_gbn | 개인 | 196873 |
| buyer_gbn | (빈 값) | 175829 |
| buyer_gbn | 공공기관 | 2566 |
| buyer_gbn | 법인 | 1098 |
| buyer_gbn | 기타 | 146 |
| cdeal_day | (빈 값) | 358656 |
| cdeal_day | 2025 | 6537 |
| cdeal_day | 2020 | 2648 |
| cdeal_day | 2024 | 2328 |
| cdeal_day | 2026 | 2285 |
| cdeal_day | 2021 | 1614 |
| cdeal_day | 2023 | 1507 |
| cdeal_day | 2022 | 937 |
| cdeal_type | (빈 값) | 358656 |
| cdeal_type | O | 17856 |
| dealing_gbn | 중개거래 | 237313 |
| dealing_gbn | (빈 값) | 124823 |
| dealing_gbn | 직거래 | 14376 |
| land_leasehold_gbn | N | 376326 |
| land_leasehold_gbn | Y | 186 |
| rgst_date | (빈 값) | 158082 |
| rgst_date | 2025 | 70151 |
| rgst_date | 2026 | 68730 |
| rgst_date | 2024 | 50634 |
| rgst_date | 2023 | 28915 |
| sler_gbn | 개인 | 195211 |
| sler_gbn | (빈 값) | 175829 |
| sler_gbn | 법인 | 5228 |
| sler_gbn | 기타 | 199 |
| sler_gbn | 공공기관 | 45 |
