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
