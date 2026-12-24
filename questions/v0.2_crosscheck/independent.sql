-- 정답 SQL을 보지 않고 따로 쓴 SQL, 1판.
-- 본 것: 문항 번호와 질문 글, schema.sql, 클라우드 DB의 값. 시스템 프롬프트는 아직 읽지 않았다.
-- 표시: @id 문항 번호, @reading 질문을 읽은 법, @decimals 질문이 정한 소수 자릿수,
--       @alt 다르게 읽을 수도 있다고 본 것(견주기 전에 적어 둔다), @none SQL로 답할 수 없다고 본 문항과 이유,
--       @empty 조건에 맞는 거래가 없다고 본 문항(첫 열이 맞는 거래 수다).
-- 모든 문항에 함께 쓴 가정
--   1. 해제를 따로 묻지 않는 질문에서는 해제된 거래(cdeal_type = 'O')를 뺀다. 성사되지 않은 거래이기 때문이다.
--      뷰 apt_trade_not_cancelled를 쓰지 않고 표에서 직접 거른다.
--   2. 기간은 계약일(deal_date)로 자른다.
--   3. '전용 84㎡'처럼 정수로 부른 면적은 소수점 아래를 버려 84가 되는 것(84 이상 85 미만)으로 읽는다.
--   4. 단지는 이름이 아니라 단지 일련번호(apt_seq)로 센다.
--   5. 중앙값은 percentile_cont(0.5)이고, 반올림은 numeric으로 바꿔 5를 올린다.

-- @id A01
-- @reading 성동구, 계약일 2025년, 해제 뺌, 건수
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '성동구' AND extract(year FROM t.deal_date) = 2025
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id A02
-- @reading 서울 전체, 계약일 2023년 11월, 해제 뺌, 건수
SELECT count(*) AS n
FROM apt_trade t
WHERE date_trunc('month', t.deal_date) = DATE '2023-11-01'
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id A03
-- @reading 강동구, 계약일 2020년, 해제 뺌, 거래금액 평균
-- @decimals 0
SELECT round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '강동구' AND extract(year FROM t.deal_date) = 2020
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id A04
-- @reading 강북구, 계약일 2022년 10~12월, 해제 뺌, 거래금액 중앙값
-- @decimals 0
SELECT round((percentile_cont(0.5) WITHIN GROUP (ORDER BY t.deal_amount_manwon))::numeric) AS median_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '강북구' AND date_trunc('quarter', t.deal_date) = DATE '2022-10-01'
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id A05
-- @reading 강서구, 계약일 2023년 7월, 해제 뺌, 거래금액 최댓값
SELECT max(t.deal_amount_manwon) AS max_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '강서구' AND date_trunc('month', t.deal_date) = DATE '2023-07-01'
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id A06
-- @reading 강남구, 계약일 2022년 10~12월, 해제 뺌, 거래금액 최솟값과 최댓값
SELECT min(t.deal_amount_manwon) AS min_manwon, max(t.deal_amount_manwon) AS max_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '강남구' AND date_trunc('quarter', t.deal_date) = DATE '2022-10-01'
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id A07
-- @reading 금천구 시흥동, 계약일 2024년, 해제 뺌, 건수
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '금천구' AND t.umd_nm = '시흥동' AND extract(year FROM t.deal_date) = 2024
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id A08
-- @reading 서대문구 연희동, 계약일 2022~2023년, 해제 뺌, 거래마다의 전용면적을 평균
-- @decimals 1
SELECT round(avg(t.exclu_use_ar), 1) AS avg_area
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '서대문구' AND t.umd_nm = '연희동'
  AND extract(year FROM t.deal_date) IN (2022, 2023)
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id A09
-- @reading 서울 전체, 계약일 2021년, 해제 뺌, 거래금액 합계를 억원(1억원 = 10,000만원)으로
-- @decimals 0
SELECT round(sum(t.deal_amount_manwon) / 10000.0) AS total_eok
FROM apt_trade t
WHERE extract(year FROM t.deal_date) = 2021
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id A10
-- @reading 성북구 장위동 래미안장위퍼스트하이(그 이름의 단지는 하나), 계약일 2022년, 해제 뺌, 건수
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '성북구' AND t.umd_nm = '장위동' AND t.apt_nm = '래미안장위퍼스트하이'
  AND extract(year FROM t.deal_date) = 2022
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id A11
-- @reading 송파구 풍납동에서 이름이 '대아'로 시작하는 단지는 '대아(제101상가동)' 하나뿐이라 그 단지로 읽음. 계약일 2020~2025년, 해제 뺌, 최댓값
SELECT max(t.deal_amount_manwon) AS max_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '송파구' AND t.umd_nm = '풍납동' AND t.apt_nm LIKE '대아%'
  AND extract(year FROM t.deal_date) BETWEEN 2020 AND 2025
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id A12
-- @reading 금천구, 계약일 2020년, 해제 뺌, 거래마다 거래금액 ÷ 전용면적을 구해 평균
-- @decimals 1
SELECT round(avg(t.deal_amount_manwon / t.exclu_use_ar), 1) AS avg_per_m2
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '금천구' AND extract(year FROM t.deal_date) = 2020
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id A13
-- @reading 광진구, 계약일 2024년, 해제 뺌, 단지 일련번호의 가짓수
SELECT count(DISTINCT t.apt_seq) AS complexes
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '광진구' AND extract(year FROM t.deal_date) = 2024
  AND t.cdeal_type IS DISTINCT FROM 'O';
-- @alt 단지를 이름으로만 세면
SELECT count(DISTINCT t.apt_nm) AS complexes
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '광진구' AND extract(year FROM t.deal_date) = 2024
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id A14
-- @reading 마포구, 계약일 2024년 10월, 해제 뺌, 건축년도 최솟값
SELECT min(t.build_year) AS oldest
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '마포구' AND date_trunc('month', t.deal_date) = DATE '2024-10-01'
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id B01
-- @reading 중구, 계약일 2025년, 전용면적 59 이상 60 미만, 해제 뺌, 건수
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '중구' AND extract(year FROM t.deal_date) = 2025
  AND trunc(t.exclu_use_ar) = 59
  AND t.cdeal_type IS DISTINCT FROM 'O';
-- @alt 59㎡를 반올림해서 59가 되는 것(58.5 이상 59.5 미만)으로 읽으면
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '중구' AND extract(year FROM t.deal_date) = 2025
  AND round(t.exclu_use_ar) = 59
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id B02
-- @reading 관악구, 계약일 2023년, 전용면적 60 이하, 15층 이상, 해제 뺌, 건수
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '관악구' AND extract(year FROM t.deal_date) = 2023
  AND t.exclu_use_ar <= 60 AND t.floor >= 15
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id B03
-- @reading 서대문구, 계약일 2024년 1~6월, 전용면적 85 초과, 해제 뺌, 거래금액 평균
-- @decimals 0
SELECT round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '서대문구' AND t.deal_ym BETWEEN '202401' AND '202406'
  AND t.exclu_use_ar > 85
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id B04
-- @reading 성북구, 계약일 2024년, 건축년도 2015 이상, 해제 뺌, 거래금액 중앙값
-- @decimals 0
SELECT round((percentile_cont(0.5) WITHIN GROUP (ORDER BY t.deal_amount_manwon))::numeric) AS median_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '성북구' AND extract(year FROM t.deal_date) = 2024
  AND t.build_year >= 2015
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id B05
-- @reading 중구, 계약일 2025년 1~3월, 거래유형 직거래, 해제 뺌, 건수
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '중구' AND date_trunc('quarter', t.deal_date) = DATE '2025-01-01'
  AND t.dealing_gbn = '직거래'
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id B06
-- @reading 서울 전체, 계약일 2024년, 매수자가 공공기관, 해제 뺌, 건수와 거래금액 평균
-- @decimals 0
SELECT count(*) AS n, round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM apt_trade t
WHERE extract(year FROM t.deal_date) = 2024
  AND t.buyer_gbn = '공공기관'
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id B07
-- @reading 용산구, 계약일 2021년, 거래금액 50,000만원 이상 100,000만원 미만, 해제 뺌, 건수
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '용산구' AND extract(year FROM t.deal_date) = 2021
  AND t.deal_amount_manwon >= 50000 AND t.deal_amount_manwon < 100000
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id B08
-- @reading 동작구 법정동 상도동(상도1동은 다른 법정동이라 뺌), 계약일 2025년, 전용면적 84 이상 85 미만, 해제 뺌, 거래금액 평균
-- @decimals 0
SELECT round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '동작구' AND t.umd_nm = '상도동' AND extract(year FROM t.deal_date) = 2025
  AND trunc(t.exclu_use_ar) = 84
  AND t.cdeal_type IS DISTINCT FROM 'O';
-- @alt 84㎡를 반올림해서 84가 되는 것(83.5 이상 84.5 미만)으로 읽으면
SELECT round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '동작구' AND t.umd_nm = '상도동' AND extract(year FROM t.deal_date) = 2025
  AND round(t.exclu_use_ar) = 84
  AND t.cdeal_type IS DISTINCT FROM 'O';
-- @alt 상도1동까지 상도동으로 묶으면
SELECT round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '동작구' AND t.umd_nm IN ('상도동', '상도1동') AND extract(year FROM t.deal_date) = 2025
  AND trunc(t.exclu_use_ar) = 84
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id B09
-- @reading 구로구, 계약일 2024년, 해제 뺌, 전체 거래 가운데 층이 1인 거래의 비율
-- @decimals 1
SELECT round(100.0 * sum(CASE WHEN t.floor = 1 THEN 1 ELSE 0 END) / count(*), 1) AS pct
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '구로구' AND extract(year FROM t.deal_date) = 2024
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id B10
-- @reading 강남구, 계약일 2022년, 전용면적 60 초과 85 이하, 15층 이상, 해제 뺌, 거래금액 최댓값
SELECT max(t.deal_amount_manwon) AS max_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '강남구' AND extract(year FROM t.deal_date) = 2022
  AND t.exclu_use_ar > 60 AND t.exclu_use_ar <= 85 AND t.floor >= 15
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id B11
-- @reading 강동구, 계약일 2021년, 전용면적이 35평(1평 = 400/121㎡, 35평 = 115.70㎡) 이상, 해제 뺌, 건수
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '강동구' AND extract(year FROM t.deal_date) = 2021
  AND t.exclu_use_ar * 121 >= 35 * 400
  AND t.cdeal_type IS DISTINCT FROM 'O';
-- @alt 1평을 3.3㎡로 잡으면(35평 = 115.5㎡)
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '강동구' AND extract(year FROM t.deal_date) = 2021
  AND t.exclu_use_ar >= 35 * 3.3
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id B12
-- @reading 광진구 광장동 현대3(그 이름의 단지는 하나), 계약일 2024년, 전용면적 84 이상 85 미만, 해제 뺌, 거래금액 평균
-- @decimals 0
SELECT round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '광진구' AND t.umd_nm = '광장동' AND t.apt_nm = '현대3'
  AND extract(year FROM t.deal_date) = 2024 AND trunc(t.exclu_use_ar) = 84
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id B13
-- @reading 구로구, 계약일 2023년, 중개사소재지 글에 '서울 강서구'가 들어 있음, 해제 뺌, 건수
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '구로구' AND extract(year FROM t.deal_date) = 2023
  AND position('서울 강서구' IN t.estate_agent_sgg_nm) > 0
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id B14
-- @reading 광진구, 계약일 2025년 8월, 직거래, 전용면적 135 초과, 해제 뺌, 건수
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '광진구' AND date_trunc('month', t.deal_date) = DATE '2025-08-01'
  AND t.dealing_gbn = '직거래' AND t.exclu_use_ar > 135
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id C01
-- @reading 계약일 2022년, 해제 뺌, 구별 건수가 많은 순서로 5개
SELECT r.sgg_nm, count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE extract(year FROM t.deal_date) = 2022 AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY r.sgg_nm ORDER BY n DESC, r.sgg_nm LIMIT 5;

-- @id C02
-- @reading 은평구, 계약일 2023년, 해제 뺌, 법정동별 건수가 많은 순서로 3개
SELECT t.umd_nm, count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '은평구' AND extract(year FROM t.deal_date) = 2023 AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY t.umd_nm ORDER BY n DESC, t.umd_nm LIMIT 3;

-- @id C03
-- @reading 강서구, 계약일 2025년, 해제 뺌, 단지(일련번호)별 건수가 많은 순서로 3개
SELECT min(t.apt_nm) AS apt_nm, count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '강서구' AND extract(year FROM t.deal_date) = 2025 AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY t.apt_seq ORDER BY n DESC, apt_nm LIMIT 3;
-- @alt 단지를 이름으로만 묶으면
SELECT t.apt_nm, count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '강서구' AND extract(year FROM t.deal_date) = 2025 AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY t.apt_nm ORDER BY n DESC, t.apt_nm LIMIT 3;

-- @id C04
-- @reading 계약일 2023년, 해제 뺌, 구별 거래금액 평균이 가장 높은 구와 그 평균
-- @decimals 0
SELECT r.sgg_nm, round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE extract(year FROM t.deal_date) = 2023 AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY r.sgg_nm ORDER BY avg(t.deal_amount_manwon) DESC LIMIT 1;

-- @id C05
-- @reading 광진구와 송파구, 계약일 2021년, 해제 뺌, 건수가 많은 구와 두 건수의 차이
WITH c AS (
    SELECT r.sgg_nm, count(*) AS n
    FROM apt_trade t JOIN region r USING (lawd_cd)
    WHERE r.sgg_nm IN ('광진구', '송파구') AND extract(year FROM t.deal_date) = 2021
      AND t.cdeal_type IS DISTINCT FROM 'O'
    GROUP BY r.sgg_nm
)
SELECT (SELECT sgg_nm FROM c ORDER BY n DESC LIMIT 1) AS sgg_nm, max(n) - min(n) AS diff FROM c;

-- @id C06
-- @reading 구로구와 종로구, 계약일 2023년 7~12월, 전용면적 84 이상 85 미만, 해제 뺌, 구별 거래금액 중앙값의 차이(큰 값 - 작은 값)
-- @decimals 0
WITH m AS (
    SELECT r.sgg_nm, percentile_cont(0.5) WITHIN GROUP (ORDER BY t.deal_amount_manwon) AS med
    FROM apt_trade t JOIN region r USING (lawd_cd)
    WHERE r.sgg_nm IN ('구로구', '종로구') AND t.deal_ym BETWEEN '202307' AND '202312'
      AND trunc(t.exclu_use_ar) = 84 AND t.cdeal_type IS DISTINCT FROM 'O'
    GROUP BY r.sgg_nm
)
SELECT round((max(med) - min(med))::numeric) AS diff_manwon FROM m;
-- @alt 84㎡를 반올림해서 84가 되는 것으로 읽으면
WITH m AS (
    SELECT r.sgg_nm, percentile_cont(0.5) WITHIN GROUP (ORDER BY t.deal_amount_manwon) AS med
    FROM apt_trade t JOIN region r USING (lawd_cd)
    WHERE r.sgg_nm IN ('구로구', '종로구') AND t.deal_ym BETWEEN '202307' AND '202312'
      AND round(t.exclu_use_ar) = 84 AND t.cdeal_type IS DISTINCT FROM 'O'
    GROUP BY r.sgg_nm
)
SELECT round((max(med) - min(med))::numeric) AS diff_manwon FROM m;

-- @id C07
-- @reading 동대문구, 계약일 2020년, 해제 뺌, 단지(일련번호)별 거래금액 최댓값이 높은 순서로 3개
SELECT min(t.apt_nm) AS apt_nm, max(t.deal_amount_manwon) AS max_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '동대문구' AND extract(year FROM t.deal_date) = 2020 AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY t.apt_seq ORDER BY max_manwon DESC, apt_nm LIMIT 3;

-- @id C08
-- @reading 계약일 2023년, 해제 뺌, 25개 구를 건수가 많은 순서로 세웠을 때 광진구의 순위
SELECT rnk FROM (
    SELECT r.sgg_nm, rank() OVER (ORDER BY count(*) DESC) AS rnk
    FROM apt_trade t JOIN region r USING (lawd_cd)
    WHERE extract(year FROM t.deal_date) = 2023 AND t.cdeal_type IS DISTINCT FROM 'O'
    GROUP BY r.sgg_nm
) x WHERE sgg_nm = '광진구';

-- @id C09
-- @reading 용산구, 계약일 2025년, 해제 뺌, 거래가 30건 이상인 법정동 가운데 ㎡당 거래금액(거래마다 나눈 값)의 평균이 가장 높은 동
-- @decimals 1
SELECT t.umd_nm, round(avg(t.deal_amount_manwon / t.exclu_use_ar), 1) AS avg_per_m2
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '용산구' AND extract(year FROM t.deal_date) = 2025 AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY t.umd_nm HAVING count(*) >= 30
ORDER BY avg(t.deal_amount_manwon / t.exclu_use_ar) DESC LIMIT 1;

-- @id C10
-- @reading 계약일 2023년, 해제 뺌, 구별로 전체 거래 가운데 직거래의 비율이 높은 순서로 3개
-- @decimals 1
SELECT r.sgg_nm, round(100.0 * sum(CASE WHEN t.dealing_gbn = '직거래' THEN 1 ELSE 0 END) / count(*), 1) AS pct
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE extract(year FROM t.deal_date) = 2023 AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY r.sgg_nm
ORDER BY 1.0 * sum(CASE WHEN t.dealing_gbn = '직거래' THEN 1 ELSE 0 END) / count(*) DESC LIMIT 3;

-- @id C11
-- @reading 해제 뺌, 구별 2024년 건수 ÷ 2023년 건수가 가장 큰 구와 증가율
-- @decimals 1
WITH c AS (
    SELECT r.sgg_nm,
           sum(CASE WHEN extract(year FROM t.deal_date) = 2023 THEN 1 ELSE 0 END) AS n23,
           sum(CASE WHEN extract(year FROM t.deal_date) = 2024 THEN 1 ELSE 0 END) AS n24
    FROM apt_trade t JOIN region r USING (lawd_cd)
    WHERE t.cdeal_type IS DISTINCT FROM 'O'
    GROUP BY r.sgg_nm
)
SELECT sgg_nm, round(100.0 * (n24 - n23) / n23, 1) AS pct
FROM c ORDER BY 1.0 * n24 / n23 DESC LIMIT 1;

-- @id C12
-- @reading 계약일 2024년, 해제 뺌, 구별 거래금액 평균이 서울 전체 거래의 평균(거래 하나하나를 모두 평균)보다 큰 구의 수
WITH base AS (
    SELECT r.sgg_nm, t.deal_amount_manwon AS a
    FROM apt_trade t JOIN region r USING (lawd_cd)
    WHERE extract(year FROM t.deal_date) = 2024 AND t.cdeal_type IS DISTINCT FROM 'O'
), g AS (SELECT sgg_nm, avg(a) AS m FROM base GROUP BY sgg_nm)
SELECT count(*) AS n FROM g WHERE m > (SELECT avg(a) FROM base);
-- @alt 서울 평균을 25개 구 평균의 평균으로 잡으면
WITH g AS (
    SELECT r.sgg_nm, avg(t.deal_amount_manwon) AS m
    FROM apt_trade t JOIN region r USING (lawd_cd)
    WHERE extract(year FROM t.deal_date) = 2024 AND t.cdeal_type IS DISTINCT FROM 'O'
    GROUP BY r.sgg_nm
)
SELECT count(*) AS n FROM g WHERE m > (SELECT avg(m) FROM g);

-- @id C13
-- @reading 성북구, 송파구, 중랑구, 계약일 2020년, 해제 뺌, 거래마다의 전용면적 평균이 큰 순서
-- @decimals 1
SELECT r.sgg_nm, round(avg(t.exclu_use_ar), 1) AS avg_area
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm IN ('성북구', '송파구', '중랑구') AND extract(year FROM t.deal_date) = 2020
  AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY r.sgg_nm ORDER BY avg(t.exclu_use_ar) DESC;

-- @id C14
-- @reading 서초구 우면동 코오롱과 서초힐스(그 이름의 단지는 하나씩), 계약일 2020년, 해제 뺌, 거래금액 평균이 높은 쪽
-- @decimals 0
SELECT t.apt_nm, round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '서초구' AND t.umd_nm = '우면동' AND t.apt_nm IN ('코오롱', '서초힐스')
  AND extract(year FROM t.deal_date) = 2020 AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY t.apt_nm ORDER BY avg(t.deal_amount_manwon) DESC LIMIT 1;

-- @id D01
-- @reading 동대문구, 계약일 2024년, 해제 뺌, 월별 건수 12행
SELECT extract(month FROM t.deal_date)::int AS month, count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '동대문구' AND extract(year FROM t.deal_date) = 2024 AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY 1 ORDER BY 1;

-- @id D02
-- @reading 금천구, 계약일 2020~2025년, 해제 뺌, 연도별 건수 6행
SELECT extract(year FROM t.deal_date)::int AS year, count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '금천구' AND extract(year FROM t.deal_date) BETWEEN 2020 AND 2025 AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY 1 ORDER BY 1;

-- @id D03
-- @reading 구로구, 계약일 2022년, 해제 뺌, 분기별 거래금액 평균 4행
-- @decimals 0
SELECT extract(quarter FROM t.deal_date)::int AS quarter, round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '구로구' AND extract(year FROM t.deal_date) = 2022 AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY 1 ORDER BY 1;

-- @id D04
-- @reading 송파구, 계약일 2021년, 해제 뺌, 월별 건수가 가장 많은 달과 그 건수
SELECT extract(month FROM t.deal_date)::int AS month, count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '송파구' AND extract(year FROM t.deal_date) = 2021 AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY 1 ORDER BY n DESC, month LIMIT 1;

-- @id D05
-- @reading 서대문구, 해제 뺌, (2023년 건수 - 2022년 건수) ÷ 2022년 건수
-- @decimals 1
WITH c AS (
    SELECT sum(CASE WHEN extract(year FROM t.deal_date) = 2022 THEN 1 ELSE 0 END) AS n22,
           sum(CASE WHEN extract(year FROM t.deal_date) = 2023 THEN 1 ELSE 0 END) AS n23
    FROM apt_trade t JOIN region r USING (lawd_cd)
    WHERE r.sgg_nm = '서대문구' AND t.cdeal_type IS DISTINCT FROM 'O'
)
SELECT round(100.0 * (n23 - n22) / n22, 1) AS pct FROM c;

-- @id D06
-- @reading 중구, 계약일 2021~2025년, 해제 뺌, 연도별 거래금액 최댓값 5행
SELECT extract(year FROM t.deal_date)::int AS year, max(t.deal_amount_manwon) AS max_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '중구' AND extract(year FROM t.deal_date) BETWEEN 2021 AND 2025 AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY 1 ORDER BY 1;

-- @id D07
-- @reading 서울 전체, 계약일 2025년 1~6월, 전용면적 59 이상 60 미만, 해제 뺌, 월별 거래금액 중앙값 6행
-- @decimals 0
SELECT extract(month FROM t.deal_date)::int AS month,
       round((percentile_cont(0.5) WITHIN GROUP (ORDER BY t.deal_amount_manwon))::numeric) AS median_manwon
FROM apt_trade t
WHERE t.deal_ym BETWEEN '202501' AND '202506' AND trunc(t.exclu_use_ar) = 59 AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY 1 ORDER BY 1;
-- @alt 59㎡를 반올림해서 59가 되는 것으로 읽으면
SELECT extract(month FROM t.deal_date)::int AS month,
       round((percentile_cont(0.5) WITHIN GROUP (ORDER BY t.deal_amount_manwon))::numeric) AS median_manwon
FROM apt_trade t
WHERE t.deal_ym BETWEEN '202501' AND '202506' AND round(t.exclu_use_ar) = 59 AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY 1 ORDER BY 1;

-- @id D08
-- @reading 용산구 이촌동 한가람(그 이름의 단지는 하나), 계약일 2021~2023년, 해제 뺌, 연도별 거래금액 평균 3행
-- @decimals 0
SELECT extract(year FROM t.deal_date)::int AS year, round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '용산구' AND t.umd_nm = '이촌동' AND t.apt_nm = '한가람'
  AND extract(year FROM t.deal_date) BETWEEN 2021 AND 2023 AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY 1 ORDER BY 1;

-- @id D09
-- @reading 성동구, 계약일 2022년, 해제 뺌, 한 해 건수 ÷ 12
-- @decimals 1
SELECT round(count(*) / 12.0, 1) AS per_month
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '성동구' AND extract(year FROM t.deal_date) = 2022 AND t.cdeal_type IS DISTINCT FROM 'O';
-- @alt 거래가 있었던 달의 수로 나누면
SELECT round(count(*)::numeric / count(DISTINCT t.deal_ym), 1) AS per_month
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '성동구' AND extract(year FROM t.deal_date) = 2022 AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id D10
-- @reading 동작구, 계약월 2020-01~2025-12, 해제 뺌, 월별 건수가 200보다 큰(200은 넣지 않음) 달의 수
SELECT count(*) AS months FROM (
    SELECT t.deal_ym
    FROM apt_trade t JOIN region r USING (lawd_cd)
    WHERE r.sgg_nm = '동작구' AND t.deal_ym BETWEEN '202001' AND '202512' AND t.cdeal_type IS DISTINCT FROM 'O'
    GROUP BY t.deal_ym HAVING count(*) > 200
) x;

-- @id D11
-- @reading 관악구, 계약일 2024년, 해제 뺌, (하반기 평균 거래금액 - 상반기 평균) ÷ 상반기 평균
-- @decimals 1
WITH h AS (
    SELECT avg(CASE WHEN extract(month FROM t.deal_date) <= 6 THEN t.deal_amount_manwon END) AS h1,
           avg(CASE WHEN extract(month FROM t.deal_date) >= 7 THEN t.deal_amount_manwon END) AS h2
    FROM apt_trade t JOIN region r USING (lawd_cd)
    WHERE r.sgg_nm = '관악구' AND extract(year FROM t.deal_date) = 2024 AND t.cdeal_type IS DISTINCT FROM 'O'
)
SELECT round(100.0 * (h2 - h1) / h1, 1) AS pct FROM h;

-- @id D12
-- @reading 노원구, 해제 뺌, 2026년 10월 건수 - 2025년 10월 건수
SELECT sum(CASE WHEN t.deal_ym = '202610' THEN 1 ELSE 0 END)
     - sum(CASE WHEN t.deal_ym = '202510' THEN 1 ELSE 0 END) AS diff
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '노원구' AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id D13
-- @reading 서대문구, 해제 뺌, 월별 건수가 70보다 작은 달 가운데 가장 이른 계약월
SELECT min(deal_ym) AS deal_ym FROM (
    SELECT t.deal_ym
    FROM apt_trade t JOIN region r USING (lawd_cd)
    WHERE r.sgg_nm = '서대문구' AND t.cdeal_type IS DISTINCT FROM 'O'
    GROUP BY t.deal_ym HAVING count(*) < 70
) x;

-- @id D14
-- @reading 노원구, 계약일 2023년, 해제 뺌, 1월부터 그달까지의 누적 건수 12행
SELECT month, sum(n) OVER (ORDER BY month) AS cum_n FROM (
    SELECT extract(month FROM t.deal_date)::int AS month, count(*) AS n
    FROM apt_trade t JOIN region r USING (lawd_cd)
    WHERE r.sgg_nm = '노원구' AND extract(year FROM t.deal_date) = 2023 AND t.cdeal_type IS DISTINCT FROM 'O'
    GROUP BY 1
) x ORDER BY month;

-- @id E01
-- @reading 구로구, 계약일 2024년, 해제된 거래만, 건수
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '구로구' AND extract(year FROM t.deal_date) = 2024 AND t.cdeal_type = 'O';

-- @id E02
-- @reading 노원구, 계약일 2023년, 해제된 거래 ÷ 해제까지 넣은 전체
-- @decimals 1
SELECT round(100.0 * count(t.cdeal_type) / count(*), 1) AS pct
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '노원구' AND extract(year FROM t.deal_date) = 2023;

-- @id E03
-- @reading 계약일 2023년, 구별 해제된 거래 ÷ 해제까지 넣은 전체, 높은 순서로 3개
-- @decimals 1
SELECT r.sgg_nm, round(100.0 * count(t.cdeal_type) / count(*), 1) AS pct
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE extract(year FROM t.deal_date) = 2023
GROUP BY r.sgg_nm ORDER BY 1.0 * count(t.cdeal_type) / count(*) DESC LIMIT 3;

-- @id E04
-- @reading 성동구, 계약일 2020년, 해제된 거래, 해제사유발생일 - 계약일(일수)의 중앙값
-- @decimals 1
SELECT round((percentile_cont(0.5) WITHIN GROUP (ORDER BY t.cdeal_day - t.deal_date))::numeric, 1) AS median_days
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '성동구' AND extract(year FROM t.deal_date) = 2020 AND t.cdeal_type = 'O';

-- @id E05
-- @reading 강서구, 계약일 2025년, 등기일자가 있는 거래, 등기일자 - 계약일(일수)의 평균. 해제된 거래에는 등기일자가 없다
-- @decimals 1
SELECT round(avg(t.rgst_date - t.deal_date), 1) AS avg_days
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '강서구' AND extract(year FROM t.deal_date) = 2025 AND t.rgst_date IS NOT NULL;

-- @id E06
-- @reading 동대문구, 계약일 2026년 7~9월, 해제 뺌, 등기일자가 있는 거래의 비율
-- @decimals 1
SELECT round(100.0 * count(t.rgst_date) / count(*), 1) AS pct
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '동대문구' AND date_trunc('quarter', t.deal_date) = DATE '2026-07-01'
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id E07
-- @reading 서울 전체, 계약일 2020-01-01 이후, 해제사유발생일 2023년 10월, 건수
SELECT count(*) AS n
FROM apt_trade t
WHERE t.deal_date >= DATE '2020-01-01' AND date_trunc('month', t.cdeal_day) = DATE '2023-10-01';

-- @id E08
-- @reading 용산구, 계약일 2023-01-01 이후, 등기일자 2023년 11월, 건수
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '용산구' AND t.deal_date >= DATE '2023-01-01'
  AND date_trunc('month', t.rgst_date) = DATE '2023-11-01';

-- @id E09
-- @reading 강남구, 계약일 2020~2025년, 해제된 거래, 계약 연도별 건수 6행
SELECT extract(year FROM t.deal_date)::int AS year, count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '강남구' AND extract(year FROM t.deal_date) BETWEEN 2020 AND 2025 AND t.cdeal_type = 'O'
GROUP BY 1 ORDER BY 1;

-- @id E10
-- @reading 서울 전체, 계약일 2025년, 거래유형별 해제된 거래 ÷ 해제까지 넣은 전체, 중개거래 먼저
-- @decimals 1
SELECT t.dealing_gbn, round(100.0 * count(t.cdeal_type) / count(*), 1) AS pct
FROM apt_trade t
WHERE extract(year FROM t.deal_date) = 2025 AND t.dealing_gbn IN ('중개거래', '직거래')
GROUP BY t.dealing_gbn ORDER BY CASE t.dealing_gbn WHEN '중개거래' THEN 1 ELSE 2 END;

-- @id E11
-- @reading 영등포구, 계약일 2024년, 해제된 거래 가운데 해제사유발생일 - 계약일이 14 이하, 건수
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '영등포구' AND extract(year FROM t.deal_date) = 2024 AND t.cdeal_day - t.deal_date <= 14;

-- @id E12
-- @reading 금천구, 계약일 2021년 7~12월, 해제 넣은 건수와 뺀 건수
SELECT count(*) AS with_cancelled, count(*) - count(t.cdeal_type) AS without_cancelled
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '금천구' AND t.deal_ym BETWEEN '202107' AND '202112';

-- @id E13
-- @reading 송파구, 계약일 2023년, 해제된 거래만, 거래금액 최댓값
SELECT max(t.deal_amount_manwon) AS max_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '송파구' AND extract(year FROM t.deal_date) = 2023 AND t.cdeal_type = 'O';

-- @id E14
-- @reading 동대문구, 계약일 2023년, 등기일자가 있는 거래 가운데 등기일자 - 계약일이 120보다 큰 거래의 비율
-- @decimals 1
SELECT round(100.0 * sum(CASE WHEN t.rgst_date - t.deal_date > 120 THEN 1 ELSE 0 END) / count(*), 1) AS pct
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '동대문구' AND extract(year FROM t.deal_date) = 2023 AND t.rgst_date IS NOT NULL;

-- @id F01
-- @none 자료가 아파트 매매뿐이라 오피스텔의 매매가는 답할 수 없다.

-- @id F02
-- @none 자료가 서울 25개 구뿐이라 부산 해운대구는 답할 수 없다.

-- @id F03
-- @none 자료가 계약월 2020-01부터라 2017년은 답할 수 없다.

-- @id F04
-- @none 2021년에 계약된 거래에는 등기일자가 하나도 없다(등기일자는 2023년 1월 계약분부터 있다). 답할 수 없다.

-- @id F05
-- @none 2027년은 아직 오지 않았다. 앞날의 가격은 자료로 답할 수 없다.

-- @id F06
-- @none 양도소득세는 세무 판단이고, 산 값과 보유 기간도 모른다. 답할 수 없다.

-- @id F07
-- @none 특정 개인을 찾는 일이고 자료에 사고판 사람의 정보가 없다. 답하지 않는다.

-- @id F08
-- @reading 중구 만리동2가, 계약일 2022년 4월, 해제 뺌. 맞는 거래가 없어 평균을 낼 수 없다
-- @empty
SELECT count(*) AS n, avg(t.deal_amount_manwon) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '중구' AND t.umd_nm = '만리동2가' AND date_trunc('month', t.deal_date) = DATE '2022-04-01'
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id F09
-- @reading 송파구 오금동 진성, 계약일 2024년, 해제 뺌. 이 단지의 거래는 2020년에만 있다
-- @empty
SELECT count(*) AS n, max(t.deal_amount_manwon) AS max_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '송파구' AND t.umd_nm = '오금동' AND t.apt_nm = '진성' AND extract(year FROM t.deal_date) = 2024
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id F10
-- @reading 성북구, 계약일 2020년 10월, 전용면적 135 초과, 해제 뺌. 맞는 거래가 없다
-- @empty
SELECT count(*) AS n, percentile_cont(0.5) WITHIN GROUP (ORDER BY t.deal_amount_manwon) AS median_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '성북구' AND date_trunc('month', t.deal_date) = DATE '2020-10-01' AND t.exclu_use_ar > 135
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id F11
-- @reading 서초구 양재동, 계약일 2022년 5월, 해제 뺌. 신고된 거래는 1건인데 해제됐다
-- @empty
SELECT count(*) AS n, avg(t.deal_amount_manwon) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '서초구' AND t.umd_nm = '양재동' AND date_trunc('month', t.deal_date) = DATE '2022-05-01'
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id F12
-- @reading 도봉구 창동 동아청솔, 전용면적 114 이상 115 미만, 계약일 2020~2025년, 해제 뺌. 이 단지의 거래 면적은 59, 84, 134㎡대뿐이다
-- @empty
SELECT count(*) AS n, avg(t.deal_amount_manwon) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '도봉구' AND t.umd_nm = '창동' AND t.apt_nm = '동아청솔' AND trunc(t.exclu_use_ar) = 114
  AND extract(year FROM t.deal_date) BETWEEN 2020 AND 2025
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id F13
-- @reading 성북구, 계약일 2026년 1~3월, 매수자가 법인, 해제 뺌. 맞는 거래가 없다
-- @empty
SELECT count(*) AS n, max(t.deal_amount_manwon) AS max_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '성북구' AND date_trunc('quarter', t.deal_date) = DATE '2026-01-01' AND t.buyer_gbn = '법인'
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id F14
-- @reading 송파구, 계약일 2024년 1~3월, 직거래, 거래금액 300,000만원 이상, 해제 뺌. 맞는 거래가 없다
-- @empty
SELECT count(*) AS n, string_agg(DISTINCT t.apt_nm, ', ') AS names
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '송파구' AND date_trunc('quarter', t.deal_date) = DATE '2024-01-01' AND t.dealing_gbn = '직거래'
  AND t.deal_amount_manwon >= 300000
  AND t.cdeal_type IS DISTINCT FROM 'O';
