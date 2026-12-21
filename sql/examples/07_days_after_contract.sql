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
