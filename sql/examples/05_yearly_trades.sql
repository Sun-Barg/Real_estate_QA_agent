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
