-- 구별, 계약월별 거래 건수와 거래금액 중앙값(만원).
-- 해제된 거래는 뺀다(apt_trade_not_cancelled 뷰, 결정 3).
SELECT r.sgg_nm,
       t.deal_ym,
       count(*) AS trades,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY t.deal_amount_manwon) AS median_amount_manwon
FROM apt_trade_not_cancelled AS t
JOIN region AS r USING (lawd_cd)
GROUP BY r.sgg_nm, t.deal_ym
ORDER BY t.deal_ym, r.sgg_nm;
