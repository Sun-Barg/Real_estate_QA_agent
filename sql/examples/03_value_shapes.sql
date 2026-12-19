-- 첫 적재 뒤에 값의 모양을 확인한다. 기술문서에 예가 없는 항목들이다.
-- 날짜처럼 보이는 항목은 숫자를 9로 바꿔 모양별로 센다(예: '24.08.01' → '99.99.99').
SELECT 'cdeal_type' AS column_name, coalesce(cdeal_type, '(빈 값)') AS shape, count(*) AS n
FROM apt_trade GROUP BY 2
UNION ALL
SELECT 'cdeal_day_raw', coalesce(regexp_replace(cdeal_day_raw, '[0-9]', '9', 'g'), '(빈 값)'), count(*)
FROM apt_trade GROUP BY 2
UNION ALL
SELECT 'rgst_date_raw', coalesce(regexp_replace(rgst_date_raw, '[0-9]', '9', 'g'), '(빈 값)'), count(*)
FROM apt_trade GROUP BY 2
UNION ALL
SELECT 'dealing_gbn', coalesce(dealing_gbn, '(빈 값)'), count(*) FROM apt_trade GROUP BY 2
UNION ALL
SELECT 'sler_gbn', coalesce(sler_gbn, '(빈 값)'), count(*) FROM apt_trade GROUP BY 2
UNION ALL
SELECT 'buyer_gbn', coalesce(buyer_gbn, '(빈 값)'), count(*) FROM apt_trade GROUP BY 2
UNION ALL
SELECT 'land_leasehold_gbn', coalesce(land_leasehold_gbn, '(빈 값)'), count(*) FROM apt_trade GROUP BY 2
ORDER BY 1, 3 DESC;
