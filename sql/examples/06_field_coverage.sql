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
