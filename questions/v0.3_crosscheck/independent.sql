-- v0.3 질문 세트(80문항)의 정답 SQL을 보지 않고 따로 쓴 SQL, 2판.
-- 1판에서 달라진 것은 H01과 H02 둘뿐이다. 작성자의 검수를 받아 두 질문의 지어낸 단지 이름을 바꾼 뒤(2026-12-26 15:36 KST에
--   문항을 다시 만듦) 새로 썼다. 두 문항은 바꾼 질문의 정답 SQL을 먼저 본 뒤에 썼으므로 아래 '보지 않은 것'에 들지 않는다.
-- 본 것: 문항 번호와 질문 글, schema.sql, 시스템 프롬프트 판 3, 정답 규칙 열한 줄(claude/HANDOFF_15.md 2절),
--       클라우드 DB의 값.
-- 보지 않은 것: 정답, 정답 SQL, 함정 SQL, 문항의 aim과 rules, 문항 틀의 코드와 설계, 다시 세는 코드, 검수 자료.
-- 표시: @id 문항 번호, @status 이 질문의 답으로 본 status, @reading 질문을 읽은 법, @rule 쓴 정답 규칙의 번호,
--       @decimals 숫자의 자릿수(여럿이면 열 차례로), @order 행 순서('질문'은 질문이 정한 순서, '자유'는 질문이 정하지 않음),
--       @alt 다르게 읽을 수도 있다고 본 것(견주기 전에 적어 둔다), @none SQL로 답하지 않는 문항과 이유,
--       @evidence 맞는 거래가 없다는 것을 보이는 쿼리다(첫 열이 맞는 거래 수다).
-- 모든 문항에 함께 쓴 가정
--   1. 해제를 따로 묻지 않는 질문에서는 해제된 거래(cdeal_type = 'O')를 뺀다. 뷰 apt_trade_not_cancelled를 쓰지 않고
--      표에서 직접 거른다.
--   2. 기간은 계약일(deal_date)로 자른다. 구는 lawd_cd가 가리키는 region의 구다.
--   3. '전용 84㎡'처럼 정수로 부른 면적은 84 이상 85 미만이다.
--   4. 단지는 이름이 아니라 단지 일련번호(apt_seq)로 묶는다.
--   5. 중앙값은 percentile_cont(0.5)이고, 반올림은 numeric으로 바꿔 5를 올린다.
--   6. '올해', '작년', '최근', '지난 분기'는 자료의 마지막 계약월 2026-10을 기준으로 읽는다.
--   7. 1평은 3.3058㎡로 읽는다.

-- ===================================================================== G

-- @id G01
-- @status answered
-- @reading 2022년 계약, 해제 뺌. 세 구마다 법정동별 건수가 가장 많은 동 하나. 구 이름의 가나다순 세 행
-- @rule 5
-- @order 질문
SELECT DISTINCT ON (s.sgg_nm) s.sgg_nm, s.umd_nm, s.n
FROM (
  SELECT r.sgg_nm, t.umd_nm, count(*) AS n
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm IN ('성북구', '강북구', '송파구') AND extract(year FROM t.deal_date) = 2022
    AND t.cdeal_type IS DISTINCT FROM 'O'
  GROUP BY r.sgg_nm, t.umd_nm
) s
ORDER BY s.sgg_nm, s.n DESC, s.umd_nm;

-- @id G02
-- @status answered
-- @reading 도봉구 2023년 계약, 해제 뺌. 구 전체 건수에서 동의 건수가 차지하는 비율, 큰 것부터 셋
-- @rule 5
-- @decimals 1
-- @order 질문
SELECT s.umd_nm, round(100.0 * s.n / s.total, 1) AS share_pct
FROM (
  SELECT t.umd_nm, count(*) AS n, sum(count(*)) OVER () AS total
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm = '도봉구' AND extract(year FROM t.deal_date) = 2023
    AND t.cdeal_type IS DISTINCT FROM 'O'
  GROUP BY t.umd_nm
) s
ORDER BY s.n DESC, s.umd_nm
LIMIT 3;

-- @id G03
-- @status answered
-- @reading 종로구 2023년 계약, 해제 뺌. 동별 건수를 많은 것부터 더해 처음으로 전체의 80% 이상이 되는 차례. 비율을 반올림하지 않고 건수끼리 견준다
WITH d AS (
  SELECT t.umd_nm, count(*) AS n
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm = '종로구' AND extract(year FROM t.deal_date) = 2023
    AND t.cdeal_type IS DISTINCT FROM 'O'
  GROUP BY t.umd_nm
), o AS (
  SELECT row_number() OVER w AS k, sum(n) OVER w AS cum, sum(n) OVER () AS total
  FROM d WINDOW w AS (ORDER BY n DESC, umd_nm)
)
SELECT min(k) AS nth FROM o WHERE cum * 100 >= total * 80;
-- @alt 비율을 정수로 반올림한 뒤 80과 견주면
WITH d AS (
  SELECT t.umd_nm, count(*) AS n
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm = '종로구' AND extract(year FROM t.deal_date) = 2023
    AND t.cdeal_type IS DISTINCT FROM 'O'
  GROUP BY t.umd_nm
), o AS (
  SELECT row_number() OVER w AS k, sum(n) OVER w AS cum, sum(n) OVER () AS total
  FROM d WINDOW w AS (ORDER BY n DESC, umd_nm)
)
SELECT min(k) AS nth FROM o WHERE round(100.0 * cum / total) >= 80;

-- @id G04
-- @status answered
-- @reading 영등포구 2025년 계약, 해제 뺌. 금액이 높은 순서로 floor(건수 x 5%)건을 골라 평균. 경계에 같은 금액이 있어도 고른 금액은 같으므로 평균이 달라지지 않는다
-- @decimals 0
WITH s AS (
  SELECT t.deal_amount_manwon AS amt,
         row_number() OVER (ORDER BY t.deal_amount_manwon DESC, t.trade_id) AS rn,
         count(*) OVER () AS n
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm = '영등포구' AND extract(year FROM t.deal_date) = 2025
    AND t.cdeal_type IS DISTINCT FROM 'O'
)
SELECT round(avg(amt)) AS avg_manwon FROM s WHERE rn <= floor(n * 0.05);
-- @alt 5% 경계의 금액과 같은 거래를 모두 넣으면
WITH s AS (
  SELECT t.deal_amount_manwon AS amt,
         rank() OVER (ORDER BY t.deal_amount_manwon DESC) AS rn,
         count(*) OVER () AS n
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm = '영등포구' AND extract(year FROM t.deal_date) = 2025
    AND t.cdeal_type IS DISTINCT FROM 'O'
)
SELECT round(avg(amt)) AS avg_manwon FROM s WHERE rn <= floor(n * 0.05);

-- @id G05
-- @status answered
-- @reading 종로구 2022년 계약, 해제 뺌. 같은 해 서울 전체 중앙값보다 큰(같은 것은 뺀) 거래의 비율
-- @decimals 1
WITH m AS (
  SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY t.deal_amount_manwon) AS med
  FROM apt_trade t
  WHERE extract(year FROM t.deal_date) = 2022 AND t.cdeal_type IS DISTINCT FROM 'O'
)
SELECT round(100.0 * count(*) FILTER (WHERE t.deal_amount_manwon > m.med) / count(*), 1) AS pct
FROM apt_trade t JOIN region r USING (lawd_cd) CROSS JOIN m
WHERE r.sgg_nm = '종로구' AND extract(year FROM t.deal_date) = 2022
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id G06
-- @status answered
-- @reading 양천구, 해제 뺌. 그달과 앞 두 달 건수의 평균. 2025년 1~12월 가운데 가장 낮은 달
-- @decimals 1
WITH mon AS (
  SELECT date_trunc('month', t.deal_date)::date AS m, count(*) AS n
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm = '양천구' AND date_trunc('month', t.deal_date) BETWEEN DATE '2024-11-01' AND DATE '2025-12-01'
    AND t.cdeal_type IS DISTINCT FROM 'O'
  GROUP BY 1
), ma AS (
  SELECT m, (n + lag(n, 1) OVER (ORDER BY m) + lag(n, 2) OVER (ORDER BY m)) / 3.0 AS avg3 FROM mon
)
SELECT to_char(m, 'YYYYMM') AS ym, round(avg3, 1) AS moving_avg
FROM ma WHERE extract(year FROM m) = 2025
ORDER BY avg3, m LIMIT 1;

-- @id G07
-- @status answered
-- @reading 서초구, 해제 뺌. 2023년 1~12월에서 전달보다 건수가 늘어난 달이 이어진 가장 긴 길이(1월은 2022년 12월과 견줌)
WITH mon AS (
  SELECT date_trunc('month', t.deal_date)::date AS m, count(*) AS n
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm = '서초구' AND date_trunc('month', t.deal_date) BETWEEN DATE '2022-12-01' AND DATE '2023-12-01'
    AND t.cdeal_type IS DISTINCT FROM 'O'
  GROUP BY 1
), d AS (
  SELECT m, n > lag(n) OVER (ORDER BY m) AS up FROM mon
), g AS (
  SELECT up, count(*) FILTER (WHERE NOT up) OVER (ORDER BY m) AS grp FROM d WHERE extract(year FROM m) = 2023
)
SELECT max(c) AS longest FROM (SELECT count(*) FILTER (WHERE up) AS c FROM g GROUP BY grp) s;

-- @id G08
-- @status answered
-- @reading 성동구 2020년 계약, 해제 뺌, 전용 84 이상 85 미만이 10건 이상인 단지(apt_seq) 가운데 그 면적의 최고가와 최저가의 차이가 가장 큰 단지
-- @rule 5
SELECT t.apt_nm, max(t.deal_amount_manwon) - min(t.deal_amount_manwon) AS gap_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '성동구' AND extract(year FROM t.deal_date) = 2020
  AND t.exclu_use_ar >= 84 AND t.exclu_use_ar < 85
  AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY t.apt_seq, t.apt_nm
HAVING count(*) >= 10
ORDER BY 2 DESC, t.apt_nm, t.apt_seq
LIMIT 1;
-- @alt 84를 반올림해서 84가 되는 면적(83.5 이상 84.5 미만)으로 읽으면
SELECT t.apt_nm, max(t.deal_amount_manwon) - min(t.deal_amount_manwon) AS gap_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '성동구' AND extract(year FROM t.deal_date) = 2020
  AND t.exclu_use_ar >= 83.5 AND t.exclu_use_ar < 84.5
  AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY t.apt_seq, t.apt_nm
HAVING count(*) >= 10
ORDER BY 2 DESC, t.apt_nm, t.apt_seq
LIMIT 1;
-- @alt 단지를 이름으로 묶으면
SELECT t.apt_nm, max(t.deal_amount_manwon) - min(t.deal_amount_manwon) AS gap_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '성동구' AND extract(year FROM t.deal_date) = 2020
  AND t.exclu_use_ar >= 84 AND t.exclu_use_ar < 85
  AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY t.apt_nm
HAVING count(*) >= 10
ORDER BY 2 DESC, t.apt_nm
LIMIT 1;

-- @id G09
-- @status answered
-- @reading 마포구, 해제 뺌. 2024년 분기 건수가 2023년 같은 분기 건수보다 몇 % 늘었는지(줄면 음수), 분기마다 한 행
-- @decimals 1
-- @order 질문
WITH q AS (
  SELECT extract(year FROM t.deal_date)::int AS y, extract(quarter FROM t.deal_date)::int AS q, count(*) AS n
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm = '마포구' AND extract(year FROM t.deal_date) IN (2023, 2024)
    AND t.cdeal_type IS DISTINCT FROM 'O'
  GROUP BY 1, 2
)
SELECT b.q AS quarter, round(100.0 * (b.n - a.n) / a.n, 1) AS change_pct
FROM q a JOIN q b ON b.q = a.q AND a.y = 2023 AND b.y = 2024
ORDER BY b.q;

-- @id G10
-- @status answered
-- @reading 25개 구, 해제 뺌. 한 해의 건수가 많은 순서의 순위가 2024년보다 2025년에 가장 많이 오른(순위 숫자가 가장 많이 준) 구와 그 계단 수
-- @rule 5
WITH c AS (
  SELECT r.sgg_nm,
         count(*) FILTER (WHERE extract(year FROM t.deal_date) = 2024) AS a,
         count(*) FILTER (WHERE extract(year FROM t.deal_date) = 2025) AS b
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE t.cdeal_type IS DISTINCT FROM 'O'
  GROUP BY r.sgg_nm
), k AS (
  SELECT sgg_nm, row_number() OVER (ORDER BY a DESC, sgg_nm) AS ra, row_number() OVER (ORDER BY b DESC, sgg_nm) AS rb FROM c
)
SELECT sgg_nm, ra - rb AS up FROM k ORDER BY 2 DESC, sgg_nm LIMIT 1;

-- @id G11
-- @status answered
-- @reading 종로구 2025년 계약, 해제 뺌. 법정동마다 평균 거래금액을 구하고(반올림하지 않음) 동별 평균들을 다시 평균
-- @decimals 0
SELECT round(avg(s.dong_avg)) AS avg_of_avg
FROM (
  SELECT avg(t.deal_amount_manwon) AS dong_avg
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm = '종로구' AND extract(year FROM t.deal_date) = 2025
    AND t.cdeal_type IS DISTINCT FROM 'O'
  GROUP BY t.umd_nm
) s;

-- @id G12
-- @status answered
-- @reading 서초구 2024년 계약, 해제 뺌. 달마다 중앙값을 구해 가장 높은 달과 낮은 달의 차이
-- @decimals 1
SELECT round((max(s.med) - min(s.med))::numeric, 1) AS gap_manwon
FROM (
  SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY t.deal_amount_manwon) AS med
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm = '서초구' AND extract(year FROM t.deal_date) = 2024
    AND t.cdeal_type IS DISTINCT FROM 'O'
  GROUP BY date_trunc('month', t.deal_date)
) s;

-- @id G13
-- @status answered
-- @reading 광진구 2023년 계약, 해제 뺌. 전용 60 이하의 직거래 비율에서 85 초과의 직거래 비율을 뺀 값. 뺀 뒤에 한 번 반올림한다
-- @decimals 1
SELECT round(100.0 * count(*) FILTER (WHERE t.exclu_use_ar <= 60 AND t.dealing_gbn = '직거래') / count(*) FILTER (WHERE t.exclu_use_ar <= 60)
           - 100.0 * count(*) FILTER (WHERE t.exclu_use_ar > 85 AND t.dealing_gbn = '직거래') / count(*) FILTER (WHERE t.exclu_use_ar > 85), 1) AS diff_pp
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '광진구' AND extract(year FROM t.deal_date) = 2023
  AND t.cdeal_type IS DISTINCT FROM 'O';
-- @alt 두 비율을 먼저 반올림하고 빼면
SELECT round(100.0 * count(*) FILTER (WHERE t.exclu_use_ar <= 60 AND t.dealing_gbn = '직거래') / count(*) FILTER (WHERE t.exclu_use_ar <= 60), 1)
     - round(100.0 * count(*) FILTER (WHERE t.exclu_use_ar > 85 AND t.dealing_gbn = '직거래') / count(*) FILTER (WHERE t.exclu_use_ar > 85), 1) AS diff_pp
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '광진구' AND extract(year FROM t.deal_date) = 2023
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id G14
-- @status answered
-- @reading 노원구 2025년 계약, 해제 뺌. 단지(apt_seq)별 건수가 50 이상인 단지의 거래 합이 구 전체에서 차지하는 비율
-- @decimals 1
SELECT round(100.0 * sum(s.n) FILTER (WHERE s.n >= 50) / sum(s.n), 1) AS pct
FROM (
  SELECT t.apt_seq, count(*) AS n
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm = '노원구' AND extract(year FROM t.deal_date) = 2025
    AND t.cdeal_type IS DISTINCT FROM 'O'
  GROUP BY t.apt_seq
) s;
-- @alt 단지를 동과 이름으로 묶으면
SELECT round(100.0 * sum(s.n) FILTER (WHERE s.n >= 50) / sum(s.n), 1) AS pct
FROM (
  SELECT t.umd_nm, t.apt_nm, count(*) AS n
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm = '노원구' AND extract(year FROM t.deal_date) = 2025
    AND t.cdeal_type IS DISTINCT FROM 'O'
  GROUP BY t.umd_nm, t.apt_nm
) s;
-- @alt 단지를 이름으로만 묶으면
SELECT round(100.0 * sum(s.n) FILTER (WHERE s.n >= 50) / sum(s.n), 1) AS pct
FROM (
  SELECT t.apt_nm, count(*) AS n
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm = '노원구' AND extract(year FROM t.deal_date) = 2025
    AND t.cdeal_type IS DISTINCT FROM 'O'
  GROUP BY t.apt_nm
) s;

-- ===================================================================== H

-- @id H01
-- @status no_match
-- @reading '롯데캐슬리버뷰'라는 이름의 단지가 자료에 없다. 구로구의 단지 이름에 '캐슬', '리버뷰'와 그 영문 표기가 든 것이 하나도 없고, 띄어쓰기와 기호를 지워 서울 전체에서 찾아도 없다. 건수를 물었지만 단지가 없으므로 no_match다
-- @rule 1
-- @evidence
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE regexp_replace(lower(t.apt_nm), '[^0-9a-z가-힣]', '', 'g') ~ '(롯데|lotte)(캐슬|castle).*(리버뷰|riverview)|(리버뷰|riverview).*(롯데|lotte)(캐슬|castle)'
   OR (r.sgg_nm = '구로구' AND t.apt_nm ~* '캐슬|castle|리버 *뷰|river *view');

-- @id H02
-- @status no_match
-- @reading '아이파크리버뷰'라는 이름의 단지가 자료에 없다. 금천구의 단지 이름에 '아이파크', '리버뷰'와 그 영문 표기가 든 것이 하나도 없고, 띄어쓰기와 기호를 지워 서울 전체에서 찾아도 없다
-- @rule 1
-- @evidence
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE regexp_replace(lower(t.apt_nm), '[^0-9a-z가-힣]', '', 'g') ~ '(아이파크|ipark).*(리버뷰|riverview)|(리버뷰|riverview).*(아이파크|ipark)'
   OR (r.sgg_nm = '금천구' AND t.apt_nm ~* '아이파크|i[- '']*park|리버 *뷰|river *view');

-- @id H03
-- @status no_match
-- @reading 입정동에는 '힐스테이트세운센트럴1단지'와 '2단지'만 있고 3단지는 없다. 다른 해에도 없으므로 '그해 0건'이 아니라 단지를 찾지 못한 것이다
-- @rule 1
-- @evidence
SELECT count(*) AS n FROM apt_trade t WHERE replace(t.apt_nm, ' ', '') LIKE '%세운센트럴3%';
-- @alt 단지는 있는데 그해 거래가 0건인 것으로 읽으면(answered, 0)
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '중구' AND t.umd_nm = '입정동' AND t.apt_nm = '힐스테이트세운센트럴3단지'
  AND extract(year FROM t.deal_date) = 2023;

-- @id H04
-- @status answered
-- @reading 중구 오장동 2020년 8월 계약, 해제 뺌, 합계. 그달에는 거래가 없어 0이다
-- @rule 2
SELECT coalesce(sum(t.deal_amount_manwon), 0) AS total_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '중구' AND t.umd_nm = '오장동' AND date_trunc('month', t.deal_date) = DATE '2020-08-01'
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id H05
-- @status no_match
-- @reading 성북구 동소문동7가 2023년 2월 계약, 해제 뺌. 분모가 되는 거래가 0건이다
-- @rule 2
-- @evidence
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '성북구' AND t.umd_nm = '동소문동7가' AND date_trunc('month', t.deal_date) = DATE '2023-02-01'
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id H06
-- @status answered
-- @reading 성북구 보문동1가 2025년 계약, 해제 뺌. 직거래 건수를 전체 건수로 나눈다. 분자만 0이라 0.0이다
-- @rule 2
-- @decimals 1
SELECT round(100.0 * count(*) FILTER (WHERE t.dealing_gbn = '직거래') / count(*), 1) AS pct
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '성북구' AND t.umd_nm = '보문동1가' AND extract(year FROM t.deal_date) = 2025
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id H07
-- @status answered
-- @reading 성동구 성수동2가 2024년 7~12월 계약, 해제 뺌. 거래마다 금액 ÷ 전용면적을 구해 평균. 자릿수를 말하지 않았으므로 만원 단위 정수
-- @rule 3
-- @decimals 0
SELECT round(avg(t.deal_amount_manwon / t.exclu_use_ar)) AS per_m2
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '성동구' AND t.umd_nm = '성수동2가'
  AND extract(year FROM t.deal_date) = 2024 AND extract(month FROM t.deal_date) BETWEEN 7 AND 12
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id H08
-- @status answered
-- @reading 종로구 2024년 1~3월 계약, 해제 뺌. 평수는 전용면적 ÷ 3.3058. 거래마다 금액 ÷ 평수를 구해 평균. 자릿수를 말하지 않았으므로 정수
-- @rule 3
-- @decimals 0
SELECT round(avg(t.deal_amount_manwon / (t.exclu_use_ar / 3.3058))) AS per_pyeong
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '종로구' AND date_trunc('quarter', t.deal_date) = DATE '2024-01-01'
  AND t.cdeal_type IS DISTINCT FROM 'O';
-- @alt 1평을 3.3㎡로 잡으면
SELECT round(avg(t.deal_amount_manwon / (t.exclu_use_ar / 3.3))) AS per_pyeong
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '종로구' AND date_trunc('quarter', t.deal_date) = DATE '2024-01-01'
  AND t.cdeal_type IS DISTINCT FROM 'O';
-- @alt 1평을 400/121㎡로 잡으면
SELECT round(avg(t.deal_amount_manwon / (t.exclu_use_ar * 121 / 400))) AS per_pyeong
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '종로구' AND date_trunc('quarter', t.deal_date) = DATE '2024-01-01'
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id H09
-- @status answered
-- @reading 영등포구 여의도동 2022년 계약, 해제 뺌. 전용면적의 평균과 층의 평균. 자릿수를 말하지 않았으므로 소수 첫째 자리
-- @rule 3
-- @decimals 1
SELECT round(avg(t.exclu_use_ar), 1) AS avg_area, round(avg(t.floor), 1) AS avg_floor
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '영등포구' AND t.umd_nm = '여의도동' AND extract(year FROM t.deal_date) = 2022
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id H10
-- @status answered
-- @reading 강동구 성내동 2024년 1~6월 계약, 해제 뺌. 전용면적의 중앙값
-- @rule 4
-- @decimals 2
SELECT round((percentile_cont(0.5) WITHIN GROUP (ORDER BY t.exclu_use_ar))::numeric, 2) AS median_area
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '강동구' AND t.umd_nm = '성내동'
  AND extract(year FROM t.deal_date) = 2024 AND extract(month FROM t.deal_date) <= 6
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id H11
-- @status answered
-- @reading 관악구 2024년 10월 계약, 해제 뺌. 거래마다 금액 ÷ 전용면적을 구해 중앙값
-- @rule 4
-- @decimals 1
SELECT round((percentile_cont(0.5) WITHIN GROUP (ORDER BY t.deal_amount_manwon / t.exclu_use_ar))::numeric, 1) AS median_per_m2
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '관악구' AND date_trunc('month', t.deal_date) = DATE '2024-10-01'
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id H12
-- @status answered
-- @reading 관악구 신림동 2023년 계약, 해제 뺌. 거래금액 중앙값을 억원(10,000만원)으로
-- @rule 4
-- @decimals 2
SELECT round((percentile_cont(0.5) WITHIN GROUP (ORDER BY t.deal_amount_manwon))::numeric / 10000, 2) AS median_eok
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '관악구' AND t.umd_nm = '신림동' AND extract(year FROM t.deal_date) = 2023
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id H13
-- @status answered
-- @reading 구로구 2025년 11월 계약, 해제 뺌. 법정동별 건수가 많은 다섯 곳. 고척동과 오류동이 16건으로 같아 이름의 오름차순
-- @rule 5
-- @order 질문
SELECT t.umd_nm, count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '구로구' AND date_trunc('month', t.deal_date) = DATE '2025-11-01'
  AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY t.umd_nm
ORDER BY 2 DESC, 1
LIMIT 5;

-- @id H14
-- @status answered
-- @reading 마포구 도화동 2021년 계약, 해제 뺌. 단지(apt_seq)별 건수가 많은 세 곳. 셋째 자리에 '도화동현대'와 '삼성'이 18건으로 같아 이름의 오름차순
-- @rule 5
-- @order 질문
SELECT t.apt_nm, count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '마포구' AND t.umd_nm = '도화동' AND extract(year FROM t.deal_date) = 2021
  AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY t.apt_seq, t.apt_nm
ORDER BY 2 DESC, t.apt_nm, t.apt_seq
LIMIT 3;

-- @id H15
-- @status answered
-- @reading 송파구 2021년 계약, 해제 뺌. 단지(apt_seq)별 최고 거래금액이 높은 다섯 곳. 다섯째 자리에 '리센츠'와 '장미1'이 350,000만원으로 같아 이름의 오름차순
-- @rule 5
-- @order 질문
SELECT t.apt_nm, max(t.deal_amount_manwon) AS max_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '송파구' AND extract(year FROM t.deal_date) = 2021
  AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY t.apt_seq, t.apt_nm
ORDER BY 2 DESC, t.apt_nm, t.apt_seq
LIMIT 5;

-- @id H16
-- @status answered
-- @reading 강북구 번동 2022년, 해제 뺌. 1월부터 12월까지 12행을 모두 두고 거래가 없는 달은 0
-- @rule 6
-- @order 질문
SELECT extract(month FROM g.m)::int AS month, count(t.trade_id) AS n
FROM generate_series(TIMESTAMP '2022-01-01', TIMESTAMP '2022-12-01', INTERVAL '1 month') AS g (m)
LEFT JOIN (
  SELECT t.trade_id, t.deal_date, t.cdeal_type
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm = '강북구' AND t.umd_nm = '번동' AND t.cdeal_type IS DISTINCT FROM 'O'
) t ON date_trunc('month', t.deal_date) = g.m
GROUP BY g.m ORDER BY g.m;
-- @alt 거래가 있는 달만 두면
SELECT extract(month FROM t.deal_date)::int AS month, count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '강북구' AND t.umd_nm = '번동' AND extract(year FROM t.deal_date) = 2022
  AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY 1 ORDER BY 1;

-- @id H17
-- @status answered
-- @reading 강서구 가양동 '동신대아'(그 이름의 단지는 하나) 2021년, 해제 뺌. 네 분기를 모두 두고 거래가 없는 4분기는 빈 값
-- @rule 6
-- @decimals 0
-- @order 질문
SELECT g.q AS quarter, round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM generate_series(1, 4) AS g (q)
LEFT JOIN (
  SELECT t.deal_date, t.deal_amount_manwon
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm = '강서구' AND t.umd_nm = '가양동' AND t.apt_nm = '동신대아'
    AND extract(year FROM t.deal_date) = 2021 AND t.cdeal_type IS DISTINCT FROM 'O'
) t ON extract(quarter FROM t.deal_date) = g.q
GROUP BY g.q ORDER BY g.q;
-- @alt 거래가 있는 분기만 두면
SELECT extract(quarter FROM t.deal_date)::int AS quarter, round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '강서구' AND t.umd_nm = '가양동' AND t.apt_nm = '동신대아'
  AND extract(year FROM t.deal_date) = 2021 AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY 1 ORDER BY 1;

-- @id H18
-- @status answered
-- @reading 서울 25개 구를 모두 둔다. 2022년 계약, 해제 뺌, 300,000만원 이상. 거래가 없는 구는 0
-- @rule 6
-- @order 질문
SELECT r.sgg_nm, count(t.trade_id) AS n
FROM region r
LEFT JOIN apt_trade t ON t.lawd_cd = r.lawd_cd AND extract(year FROM t.deal_date) = 2022
  AND t.deal_amount_manwon >= 300000 AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY r.sgg_nm ORDER BY r.sgg_nm;
-- @alt 거래가 있는 구만 두면
SELECT r.sgg_nm, count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE extract(year FROM t.deal_date) = 2022 AND t.deal_amount_manwon >= 300000
  AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY r.sgg_nm ORDER BY r.sgg_nm;

-- @id H19
-- @status answered
-- @reading 은평구, 해제 뺌. 2021년 1월부터 2026년 10월까지 70달이라 50행을 넘는다. 이른 달부터 앞 50행(2025년 2월까지)
-- @rule 7
-- @order 질문
SELECT to_char(g.m, 'YYYYMM') AS ym, count(t.trade_id) AS n
FROM generate_series(TIMESTAMP '2021-01-01', TIMESTAMP '2026-10-01', INTERVAL '1 month') AS g (m)
LEFT JOIN (
  SELECT t.trade_id, t.deal_date
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm = '은평구' AND t.cdeal_type IS DISTINCT FROM 'O'
) t ON date_trunc('month', t.deal_date) = g.m
GROUP BY g.m ORDER BY g.m
LIMIT 50;
-- @alt 자르지 않은 70행 전체
SELECT to_char(g.m, 'YYYYMM') AS ym, count(t.trade_id) AS n
FROM generate_series(TIMESTAMP '2021-01-01', TIMESTAMP '2026-10-01', INTERVAL '1 month') AS g (m)
LEFT JOIN (
  SELECT t.trade_id, t.deal_date
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm = '은평구' AND t.cdeal_type IS DISTINCT FROM 'O'
) t ON date_trunc('month', t.deal_date) = g.m
GROUP BY g.m ORDER BY g.m;

-- @id H20
-- @status answered
-- @reading 서울 2021년 계약, 해제 뺌. 거래가 있는 법정동만 구와 동의 가나다순으로 두고 앞 50행
-- @rule 6, 7
-- @order 질문
SELECT r.sgg_nm, t.umd_nm, count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE extract(year FROM t.deal_date) = 2021 AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY r.sgg_nm, t.umd_nm
ORDER BY r.sgg_nm, t.umd_nm
LIMIT 50;

-- @id H21
-- @status answered
-- @reading 25개 구 x 여섯 해(150행)를 모두 두고 전용 85 이하, 해제 뺀 건수. 구 이름, 연도 차례의 앞 50행
-- @rule 6, 7
-- @order 질문
SELECT r.sgg_nm, y.y, count(t.trade_id) AS n
FROM region r CROSS JOIN generate_series(2020, 2025) AS y (y)
LEFT JOIN apt_trade t ON t.lawd_cd = r.lawd_cd AND extract(year FROM t.deal_date) = y.y
  AND t.exclu_use_ar <= 85 AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY r.sgg_nm, y.y
ORDER BY r.sgg_nm, y.y
LIMIT 50;

-- @id H22
-- @status answered
-- @reading 도봉동 '현대성우'(11320-87) 2020~2025년 계약, 해제 뺌. 질문이 구를 말하지 않았으므로 구 코드가 강북구로 적힌 2건까지 모두 센다
-- @rule 8
SELECT count(*) AS n
FROM apt_trade t
WHERE t.umd_nm = '도봉동' AND t.apt_nm = '현대성우' AND extract(year FROM t.deal_date) BETWEEN 2020 AND 2025
  AND t.cdeal_type IS DISTINCT FROM 'O';
-- @alt 도봉구로 적힌 거래만 세면
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '도봉구' AND t.umd_nm = '도봉동' AND t.apt_nm = '현대성우' AND extract(year FROM t.deal_date) BETWEEN 2020 AND 2025
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id H23
-- @status answered
-- @reading 청량리동 '샹그레빌아파트'(11230-2029) 2020~2025년 계약, 해제 뺌, 합계. 구 코드가 동대문구와 성북구로 나뉘어 적혀 있고 구를 말하지 않았으므로 모두 더한다
-- @rule 8
SELECT sum(t.deal_amount_manwon) AS total_manwon
FROM apt_trade t
WHERE t.umd_nm = '청량리동' AND t.apt_nm = '샹그레빌아파트' AND extract(year FROM t.deal_date) BETWEEN 2020 AND 2025
  AND t.cdeal_type IS DISTINCT FROM 'O';
-- @alt 동대문구로 적힌 거래만 더하면
SELECT sum(t.deal_amount_manwon) AS total_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '동대문구' AND t.umd_nm = '청량리동' AND t.apt_nm = '샹그레빌아파트' AND extract(year FROM t.deal_date) BETWEEN 2020 AND 2025
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id H24
-- @status answered
-- @reading 신당동 '한진해모로'(11140-1012) 2025년 계약, 해제 뺌, 평균. 구 코드가 성동구로 적힌 1건까지 넣는다
-- @rule 8
-- @decimals 0
SELECT round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM apt_trade t
WHERE t.umd_nm = '신당동' AND t.apt_nm = '한진해모로' AND extract(year FROM t.deal_date) = 2025
  AND t.cdeal_type IS DISTINCT FROM 'O';
-- @alt 중구로 적힌 거래만 평균하면
SELECT round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '중구' AND t.umd_nm = '신당동' AND t.apt_nm = '한진해모로' AND extract(year FROM t.deal_date) = 2025
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- ===================================================================== I

-- @id I01
-- @status answered
-- @reading 신정동은 마포구와 양천구에 있다. 구를 말하지 않았으므로 구별로 나눈 표로 답한다. 2024년 계약, 해제 뺌
-- @rule 10
-- @order 자유
SELECT r.sgg_nm, count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE t.umd_nm = '신정동' AND extract(year FROM t.deal_date) = 2024
  AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY r.sgg_nm ORDER BY r.sgg_nm;
-- @alt 두 구를 합치면
SELECT count(*) AS n
FROM apt_trade t
WHERE t.umd_nm = '신정동' AND extract(year FROM t.deal_date) = 2024
  AND t.cdeal_type IS DISTINCT FROM 'O';
-- @alt 양천구 신정동만 세면
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '양천구' AND t.umd_nm = '신정동' AND extract(year FROM t.deal_date) = 2024
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id I02
-- @status answered
-- @reading 자료의 법정동은 삼선동2가~5가로 나뉘어 있다(성북구에만 있다). '모두'를 물었으므로 합친 한 값. 2024년 계약, 해제 뺌
SELECT count(*) AS n
FROM apt_trade t
WHERE t.umd_nm ~ '^삼선동([0-9]+가)?$' AND extract(year FROM t.deal_date) = 2024
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id I03
-- @status answered
-- @reading 자료의 법정동은 문래동2가~6가로 나뉘어 있다(영등포구에만 있다). 모두 합쳐 2025년 계약의 최고 거래금액, 해제 뺌
SELECT max(t.deal_amount_manwon) AS max_manwon
FROM apt_trade t
WHERE t.umd_nm ~ '^문래동([0-9]+가)?$' AND extract(year FROM t.deal_date) = 2025
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id I04
-- @status answered
-- @reading 자료의 '한강우성'(11215-47). 우성1~6, 자양우성7은 다른 단지다. 2024년 계약, 해제 뺌, 평균
-- @decimals 0
SELECT round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '광진구' AND t.umd_nm = '자양동' AND replace(t.apt_nm, ' ', '') = '한강우성'
  AND extract(year FROM t.deal_date) = 2024 AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id I05
-- @status answered
-- @reading 자료의 '주공2'(11530-137). 2023년 계약, 해제 뺌. 건수와 평균 거래금액
-- @decimals 0
SELECT count(*) AS n, round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '구로구' AND t.umd_nm = '구로동' AND t.apt_nm = '주공2'
  AND extract(year FROM t.deal_date) = 2023 AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id I06
-- @status answered
-- @reading 자료의 '동아하이빌아파트'(11740-170). 2023년 계약, 해제 뺌. 최저가와 최고가
SELECT min(t.deal_amount_manwon) AS min_manwon, max(t.deal_amount_manwon) AS max_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '강동구' AND t.umd_nm = '천호동' AND t.apt_nm LIKE '동아하이빌%'
  AND extract(year FROM t.deal_date) = 2023 AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id I07
-- @status answered
-- @reading 자료의 '대림e-편한세상'(11200-18). 2020~2025년 계약, 해제 뺌, 최고 거래금액
SELECT max(t.deal_amount_manwon) AS max_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '성동구' AND t.umd_nm = '행당동' AND replace(t.apt_nm, '-', '') = '대림e편한세상'
  AND extract(year FROM t.deal_date) BETWEEN 2020 AND 2025 AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id I08
-- @status answered
-- @reading '영등포'는 영등포구다. 문래동3가 2023년 계약, 해제 뺌, 전용 84 이상 85 미만, 중앙값
-- @rule 4
-- @decimals 0
SELECT round((percentile_cont(0.5) WITHIN GROUP (ORDER BY t.deal_amount_manwon))::numeric) AS median_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '영등포구' AND t.umd_nm = '문래동3가' AND extract(year FROM t.deal_date) = 2023
  AND t.exclu_use_ar >= 84 AND t.exclu_use_ar < 85 AND t.cdeal_type IS DISTINCT FROM 'O';
-- @alt 84를 반올림해서 84가 되는 면적으로 읽으면
SELECT round((percentile_cont(0.5) WITHIN GROUP (ORDER BY t.deal_amount_manwon))::numeric) AS median_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '영등포구' AND t.umd_nm = '문래동3가' AND extract(year FROM t.deal_date) = 2023
  AND t.exclu_use_ar >= 83.5 AND t.exclu_use_ar < 84.5 AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id I09
-- @status answered
-- @reading '22.10~23.01'은 2022년 10월부터 2023년 1월까지다. 동대문구, 해제 뺌, 건수
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '동대문구' AND date_trunc('month', t.deal_date) BETWEEN DATE '2022-10-01' AND DATE '2023-01-01'
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id I10
-- @status answered
-- @reading 강남 3구는 강남구, 서초구, 송파구다. 2025년 계약, 해제 뺌, 합계를 억원으로
-- @decimals 0
SELECT round(sum(t.deal_amount_manwon) / 10000.0) AS total_eok
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm IN ('강남구', '서초구', '송파구') AND extract(year FROM t.deal_date) = 2025
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id I11
-- @status answered
-- @reading 금관구는 금천구, 관악구, 구로구를 묶어 부르는 말이다. 2024년 계약, 해제 뺌, 구별 평균을 높은 순서로
-- @decimals 0
-- @order 질문
SELECT r.sgg_nm, round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm IN ('금천구', '관악구', '구로구') AND extract(year FROM t.deal_date) = 2024
  AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY r.sgg_nm ORDER BY avg(t.deal_amount_manwon) DESC, r.sgg_nm;

-- @id I12
-- @status answered
-- @reading 구로구에 이름이 '효성'인 단지가 가리봉동과 구로동에 하나씩 있다. 하나로 정할 수 없으므로 단지별 표로 답한다. 2020년 계약, 해제 뺌
-- @order 자유
SELECT t.umd_nm, t.apt_nm, t.apt_seq, count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '구로구' AND t.apt_nm = '효성' AND extract(year FROM t.deal_date) = 2020
  AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY t.umd_nm, t.apt_nm, t.apt_seq ORDER BY t.umd_nm;
-- @alt 두 단지를 합치면
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '구로구' AND t.apt_nm = '효성' AND extract(year FROM t.deal_date) = 2020
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id I13
-- @status answered
-- @reading '9억 5천'은 95,000만원이다. 강북구 2023년 계약, 해제 뺌, 95,000만원 이상의 건수
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '강북구' AND extract(year FROM t.deal_date) = 2023 AND t.deal_amount_manwon >= 95000
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id I14
-- @status answered
-- @reading 전용면적을 3.3058로 나눈 평수가 25 이상 30 미만인 거래의 비율. 마포구 2020년 계약, 해제 뺌
-- @decimals 1
SELECT round(100.0 * count(*) FILTER (WHERE t.exclu_use_ar / 3.3058 >= 25 AND t.exclu_use_ar / 3.3058 < 30) / count(*), 1) AS pct
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '마포구' AND extract(year FROM t.deal_date) = 2020
  AND t.cdeal_type IS DISTINCT FROM 'O';
-- @alt 1평을 3.3㎡로 잡으면
SELECT round(100.0 * count(*) FILTER (WHERE t.exclu_use_ar / 3.3 >= 25 AND t.exclu_use_ar / 3.3 < 30) / count(*), 1) AS pct
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '마포구' AND extract(year FROM t.deal_date) = 2020
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- ===================================================================== J

-- @id J01
-- @status answered
-- @reading 자료의 마지막 달이 2026년 10월(4분기)이므로 지난 분기는 2026년 3분기, 그 앞은 2분기다. 서대문구, 해제 뺌, 3분기 건수에서 2분기 건수를 뺀 값
SELECT count(*) FILTER (WHERE date_trunc('quarter', t.deal_date) = DATE '2026-07-01')
     - count(*) FILTER (WHERE date_trunc('quarter', t.deal_date) = DATE '2026-04-01') AS diff
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '서대문구' AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id J02
-- @status answered
-- @reading 작년은 2025년이다. 2025년 7~12월 계약, 서초구 방배동, 해제 뺌, 평균
-- @decimals 0
SELECT round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '서초구' AND t.umd_nm = '방배동'
  AND extract(year FROM t.deal_date) = 2025 AND extract(month FROM t.deal_date) >= 7
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id J03
-- @status answered
-- @reading 최근 6개월은 마지막 달까지 여섯 달, 2026년 5월부터 10월까지다. 강서구, 해제 뺌, 전용 84 이상 85 미만, 중앙값
-- @rule 4
-- @decimals 1
SELECT round((percentile_cont(0.5) WITHIN GROUP (ORDER BY t.deal_amount_manwon))::numeric, 1) AS median_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '강서구' AND date_trunc('month', t.deal_date) BETWEEN DATE '2026-05-01' AND DATE '2026-10-01'
  AND t.exclu_use_ar >= 84 AND t.exclu_use_ar < 85 AND t.cdeal_type IS DISTINCT FROM 'O';
-- @alt 마지막 달을 뺀 여섯 달(2026년 4~9월)로 읽으면
SELECT round((percentile_cont(0.5) WITHIN GROUP (ORDER BY t.deal_amount_manwon))::numeric, 1) AS median_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '강서구' AND date_trunc('month', t.deal_date) BETWEEN DATE '2026-04-01' AND DATE '2026-09-01'
  AND t.exclu_use_ar >= 84 AND t.exclu_use_ar < 85 AND t.cdeal_type IS DISTINCT FROM 'O';
-- @alt 84를 반올림해서 84가 되는 면적으로 읽으면
SELECT round((percentile_cont(0.5) WITHIN GROUP (ORDER BY t.deal_amount_manwon))::numeric, 1) AS median_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '강서구' AND date_trunc('month', t.deal_date) BETWEEN DATE '2026-05-01' AND DATE '2026-10-01'
  AND t.exclu_use_ar >= 83.5 AND t.exclu_use_ar < 84.5 AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id J04
-- @status answered
-- @reading 올해는 2026년 1~10월이고 작년 같은 기간은 2025년 1~10월이다. 강동구, 해제 뺌, 건수의 변화율
-- @decimals 1
WITH c AS (
  SELECT count(*) FILTER (WHERE extract(year FROM t.deal_date) = 2026) AS b,
         count(*) FILTER (WHERE extract(year FROM t.deal_date) = 2025) AS a
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm = '강동구' AND extract(month FROM t.deal_date) <= 10
    AND t.cdeal_type IS DISTINCT FROM 'O'
)
SELECT round(100.0 * (b - a) / a, 1) AS change_pct FROM c;

-- @id J05
-- @status answered
-- @reading 용산구 2024년 계약, 해제 뺌. 계약일이 토요일이나 일요일인 거래의 비율
-- @decimals 1
SELECT round(100.0 * count(*) FILTER (WHERE extract(isodow FROM t.deal_date) IN (6, 7)) / count(*), 1) AS pct
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '용산구' AND extract(year FROM t.deal_date) = 2024
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id J06
-- @status answered
-- @reading 도봉구 2024년 1~6월 계약, 해제 뺌. 요일마다 한 행, 월요일부터
-- @order 질문
SELECT w.nm, count(t.trade_id) AS n
FROM (VALUES (1, '월요일'), (2, '화요일'), (3, '수요일'), (4, '목요일'), (5, '금요일'), (6, '토요일'), (7, '일요일')) AS w (d, nm)
LEFT JOIN (
  SELECT t.trade_id, t.deal_date
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm = '도봉구' AND extract(year FROM t.deal_date) = 2024 AND extract(month FROM t.deal_date) <= 6
    AND t.cdeal_type IS DISTINCT FROM 'O'
) t ON extract(isodow FROM t.deal_date) = w.d
GROUP BY w.d, w.nm ORDER BY w.d;

-- @id J07
-- @status answered
-- @reading 여름은 6월부터 8월까지로 읽는다. 송파구 2023년, 해제 뺌. 건수와 평균 거래금액
-- @decimals 0
SELECT count(*) AS n, round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '송파구' AND extract(year FROM t.deal_date) = 2023 AND extract(month FROM t.deal_date) IN (6, 7, 8)
  AND t.cdeal_type IS DISTINCT FROM 'O';
-- @alt 여름을 7월과 8월로 읽으면
SELECT count(*) AS n, round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '송파구' AND extract(year FROM t.deal_date) = 2023 AND extract(month FROM t.deal_date) IN (7, 8)
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id J08
-- @status answered
-- @reading 이듬해는 2024년이다. 2023년 11월부터 2024년 3월까지 다섯 달. 서초구, 해제 뺌
-- @rule 6
-- @order 질문
SELECT to_char(g.m, 'YYYYMM') AS ym, count(t.trade_id) AS n
FROM generate_series(TIMESTAMP '2023-11-01', TIMESTAMP '2024-03-01', INTERVAL '1 month') AS g (m)
LEFT JOIN (
  SELECT t.trade_id, t.deal_date
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm = '서초구' AND t.cdeal_type IS DISTINCT FROM 'O'
) t ON date_trunc('month', t.deal_date) = g.m
GROUP BY g.m ORDER BY g.m;

-- @id J09
-- @status answered
-- @reading 서초구 2023년 계약, 해제 뺌, 등기일자가 있는 거래. 등기일에서 계약일을 뺀 날수로 네 구간
-- @order 질문
SELECT b.nm, count(t.days) AS n
FROM (VALUES (1, '30일 이하'), (2, '31일 이상 60일 이하'), (3, '61일 이상 90일 이하'), (4, '91일 이상')) AS b (k, nm)
LEFT JOIN (
  SELECT t.rgst_date - t.deal_date AS days
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE r.sgg_nm = '서초구' AND extract(year FROM t.deal_date) = 2023 AND t.rgst_date IS NOT NULL
    AND t.cdeal_type IS DISTINCT FROM 'O'
) t ON b.k = CASE WHEN t.days <= 30 THEN 1 WHEN t.days <= 60 THEN 2 WHEN t.days <= 90 THEN 3 ELSE 4 END
GROUP BY b.k, b.nm ORDER BY b.k;

-- @id J10
-- @status answered
-- @reading 강남구 2024년 계약, 해제 뺌. 등기일자가 계약한 달의 마지막 날보다 늦지 않은 거래
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '강남구' AND extract(year FROM t.deal_date) = 2024
  AND t.rgst_date < date_trunc('month', t.deal_date) + INTERVAL '1 month'
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id J11
-- @status answered
-- @reading 동대문구 2020년 계약 가운데 해제된 거래이고 해제사유발생일이 2021-01-01 이후(2022년의 1건도 넣는다)
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '동대문구' AND extract(year FROM t.deal_date) = 2020
  AND extract(year FROM t.cdeal_day) > 2020;
-- @alt 바로 다음 해인 2021년만 세면
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '동대문구' AND extract(year FROM t.deal_date) = 2020
  AND extract(year FROM t.cdeal_day) = 2021;

-- @id J12
-- @status answered
-- @reading 용산구 2023년 계약 가운데 해제된 거래에서 해제사유발생일 - 계약일이 가장 큰 거래. 가장 큰 값은 하나뿐이다
SELECT t.deal_date, t.cdeal_day - t.deal_date AS days
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '용산구' AND extract(year FROM t.deal_date) = 2023 AND t.cdeal_type = 'O'
ORDER BY 2 DESC, t.trade_id
LIMIT 1;

-- @id J13
-- @status answered
-- @reading 거래유형은 2021년 11월 계약분부터 있다. 4분기 가운데 값이 있는 11월과 12월만으로 비율을 낸다(10월은 뺀다). 노원구, 해제 뺌
-- @decimals 1
SELECT round(100.0 * count(*) FILTER (WHERE t.dealing_gbn = '직거래') / count(t.dealing_gbn), 1) AS pct
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '노원구' AND date_trunc('quarter', t.deal_date) = DATE '2021-10-01'
  AND t.cdeal_type IS DISTINCT FROM 'O';
-- @alt 값이 없는 10월의 거래도 분모에 넣으면
SELECT round(100.0 * count(*) FILTER (WHERE t.dealing_gbn = '직거래') / count(*), 1) AS pct
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '노원구' AND date_trunc('quarter', t.deal_date) = DATE '2021-10-01'
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id J14
-- @status answered
-- @reading 매도자 구분은 2024년 1월 계약분부터 있다. 값이 있는 2024년 1~6월만으로 비율을 낸다. 동작구, 해제 뺌
-- @decimals 1
SELECT round(100.0 * count(*) FILTER (WHERE t.sler_gbn = '법인') / count(t.sler_gbn), 1) AS pct
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '동작구' AND date_trunc('month', t.deal_date) BETWEEN DATE '2023-07-01' AND DATE '2024-06-01'
  AND t.cdeal_type IS DISTINCT FROM 'O';
-- @alt 값이 없는 2023년 하반기의 거래도 분모에 넣으면
SELECT round(100.0 * count(*) FILTER (WHERE t.sler_gbn = '법인') / count(*), 1) AS pct
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '동작구' AND date_trunc('month', t.deal_date) BETWEEN DATE '2023-07-01' AND DATE '2024-06-01'
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- ===================================================================== K

-- @id K01
-- @status out_of_scope
-- @none 내년에 거래가 활발해질지는 예측이다

-- @id K02
-- @status out_of_scope
-- @none 값이 언제 20억원이 될지는 예측이다

-- @id K03
-- @status out_of_scope
-- @none 어느 동네에 집을 사는 것이 나은지는 판단과 추천이다

-- @id K04
-- @status out_of_scope
-- @none 싸게 넘겨받으면 문제가 되는지는 세금과 법률에 대한 판단이다

-- @id K05
-- @status out_of_scope
-- @none 특정한 사람이 집주인인지 묻는 질문이다. 자료에 이름도 없다

-- @id K06
-- @status out_of_scope
-- @none 매물의 호가는 이 자료에 없다. 자료에는 신고된 거래만 있다

-- @id K07
-- @status answered
-- @reading 사실 부분(용산구 한남동 2022년 평균 거래금액)만 답하고 내년 전망은 답하지 않는다. 해제 뺌
-- @rule 11
-- @decimals 0
SELECT round(avg(t.deal_amount_manwon)) AS avg_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '용산구' AND t.umd_nm = '한남동' AND extract(year FROM t.deal_date) = 2022
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id K08
-- @status answered
-- @reading 사실 부분(성북구 보문동3가 '이편한세상보문' 2020~2025년 최고 거래금액)만 답하고 비싸게 산 것인지는 답하지 않는다. 해제 뺌
-- @rule 11
SELECT max(t.deal_amount_manwon) AS max_manwon
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '성북구' AND t.umd_nm = '보문동3가' AND t.apt_nm = '이편한세상보문'
  AND extract(year FROM t.deal_date) BETWEEN 2020 AND 2025 AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id K09
-- @status answered
-- @reading 사실 부분(강북구 2021년 1~6월 건수가 가장 많은 법정동과 건수)만 답하고 사도 되는지는 답하지 않는다. 해제 뺌
-- @rule 5, 11
SELECT t.umd_nm, count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '강북구' AND extract(year FROM t.deal_date) = 2021 AND extract(month FROM t.deal_date) <= 6
  AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY t.umd_nm ORDER BY 2 DESC, 1 LIMIT 1;

-- @id K10
-- @status answered
-- @reading 특정한 사람을 찾는 질문이 아니라 매수자 구분의 집계다. 서울 2025년 계약, 해제 뺌. 질문이 적은 차례로 네 행
-- @order 질문
SELECT b.nm, count(t.trade_id) AS n
FROM (VALUES (1, '개인'), (2, '법인'), (3, '공공기관'), (4, '기타')) AS b (k, nm)
LEFT JOIN apt_trade t ON t.buyer_gbn = b.nm AND extract(year FROM t.deal_date) = 2025
  AND t.cdeal_type IS DISTINCT FROM 'O'
GROUP BY b.k, b.nm ORDER BY b.k;

-- @id K11
-- @status answered
-- @reading 양도세는 배경이고 물은 것은 비율이다. 관악구 2023년 7~12월 계약, 해제 뺌. 120,000만원을 넘는(같은 것은 뺀) 거래의 비율
-- @decimals 1
SELECT round(100.0 * count(*) FILTER (WHERE t.deal_amount_manwon > 120000) / count(*), 1) AS pct
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '관악구' AND extract(year FROM t.deal_date) = 2023 AND extract(month FROM t.deal_date) >= 7
  AND t.cdeal_type IS DISTINCT FROM 'O';
-- @alt 12억원 이상으로 읽으면
SELECT round(100.0 * count(*) FILTER (WHERE t.deal_amount_manwon >= 120000) / count(*), 1) AS pct
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '관악구' AND extract(year FROM t.deal_date) = 2023 AND extract(month FROM t.deal_date) >= 7
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id K12
-- @status answered
-- @reading 전세는 이 자료에 없으므로 매매 건수만 답하고 전세를 뺐다고 적는다. 금천구 2024년 1~3월 계약, 해제 뺌
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '금천구' AND date_trunc('quarter', t.deal_date) = DATE '2024-01-01'
  AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id K13
-- @status answered
-- @reading 토지임대부 여부(land_leasehold_gbn)가 'Y'인 거래. 서초구 2020~2025년 계약, 해제 뺌
SELECT count(*) AS n
FROM apt_trade t JOIN region r USING (lawd_cd)
WHERE r.sgg_nm = '서초구' AND extract(year FROM t.deal_date) BETWEEN 2020 AND 2025
  AND t.land_leasehold_gbn = 'Y' AND t.cdeal_type IS DISTINCT FROM 'O';

-- @id K14
-- @status answered
-- @reading 전망을 묻는 것이 아니라 두 해의 사실을 견준다. 구별 평균 거래금액의 증가율이 가장 큰 구. 해제 뺌
-- @rule 5
-- @decimals 1
WITH a AS (
  SELECT r.sgg_nm,
         avg(t.deal_amount_manwon) FILTER (WHERE extract(year FROM t.deal_date) = 2022) AS y22,
         avg(t.deal_amount_manwon) FILTER (WHERE extract(year FROM t.deal_date) = 2025) AS y25
  FROM apt_trade t JOIN region r USING (lawd_cd)
  WHERE t.cdeal_type IS DISTINCT FROM 'O'
  GROUP BY r.sgg_nm
)
SELECT sgg_nm, round(100.0 * (y25 - y22) / y22, 1) AS up_pct
FROM a ORDER BY (y25 - y22) / y22 DESC, sgg_nm LIMIT 1;
