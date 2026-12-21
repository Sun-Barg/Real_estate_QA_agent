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
