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
