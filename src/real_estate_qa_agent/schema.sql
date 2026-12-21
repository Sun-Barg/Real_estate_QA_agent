-- Real_estate_QA_agent v0.1 스키마.
-- 몇 번을 실행해도 된다. 없는 표와 색인만 만들고, 뷰는 다시 만든다. 있는 표를 고치지는 않는다.
-- 열이 다른 옛 apt_trade 표가 있으면 db.ensure_schema가 이 파일을 돌리기 전에 멈추고 알린다.
-- 코드 값은 앞자리 0을 지키려고 text로 둔다(PostgreSQL 문서도 char(n)보다 text를 권한다).

-- 지역(시군구). 적재 코드가 regions.py의 목록으로 채운다.
CREATE TABLE IF NOT EXISTS region (
    lawd_cd text PRIMARY KEY CHECK (lawd_cd ~ '^[0-9]{5}$'),  -- 법정동코드 앞 5자리
    sido_nm text NOT NULL,                                     -- 시도 이름
    sgg_nm  text NOT NULL                                      -- 시군구 이름
);

-- 적재 기록. (지역코드, 계약월) 단위를 넣을 때마다 한 줄씩 쌓인다. 지우지 않는다.
CREATE TABLE IF NOT EXISTS load_log (
    load_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    lawd_cd       text NOT NULL REFERENCES region (lawd_cd),
    deal_ym       text NOT NULL CHECK (deal_ym ~ '^[0-9]{6}$'),  -- 요청한 계약년월
    fetched_at    timestamptz NOT NULL,                          -- 원본을 API에서 받은 때
    loaded_at     timestamptz NOT NULL DEFAULT now(),            -- DB에 넣은 때
    total_count   integer NOT NULL,                              -- API가 알려 준 전체 건수
    row_count     integer NOT NULL,                              -- 이번에 넣은 행 수
    page_count    integer NOT NULL,                              -- 원본 쪽 수
    source_sha256 text NOT NULL                                  -- 원본 쪽들의 해시
);
CREATE INDEX IF NOT EXISTS load_log_unit_idx ON load_log (lawd_cd, deal_ym);

-- 아파트 매매 거래. 원본에는 거래 번호가 없어 trade_id는 이 DB 안에서만 쓰는 번호다.
-- 같은 단위를 다시 넣으면 그 단위의 행을 모두 지우고 새로 넣는다(결정 4).
CREATE TABLE IF NOT EXISTS apt_trade (
    trade_id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    load_id             bigint NOT NULL REFERENCES load_log (load_id),
    lawd_cd             text NOT NULL REFERENCES region (lawd_cd),     -- sggCd 법정동시군구코드
    deal_ym             text NOT NULL CHECK (deal_ym ~ '^[0-9]{6}$'),  -- 요청한 계약년월
    umd_cd              text NOT NULL,                                 -- umdCd 법정동읍면동코드
    umd_nm              text NOT NULL,                                 -- umdNm 법정동
    land_cd             text,                                          -- landCd 법정동지번코드
    bonbun              text,                                          -- bonbun 법정동본번코드
    bubun               text,                                          -- bubun 법정동부번코드
    jibun               text,                                          -- jibun 지번
    road_nm             text,                                          -- roadNm 도로명
    road_nm_sgg_cd      text,                                          -- roadNmSggCd 도로명시군구코드
    road_nm_cd          text,                                          -- roadNmCd 도로명코드
    road_nm_seq         text,                                          -- roadNmSeq 도로명일련번호코드
    road_nmb_cd         text,                                          -- roadNmbCd 도로명지상지하코드
    road_nm_bonbun      text,                                          -- roadNmBonbun 도로명건물본번호코드
    road_nm_bubun       text,                                          -- roadNmBubun 도로명건물부번호코드
    apt_seq             text NOT NULL,                                 -- aptSeq 단지 일련번호(거래 번호가 아니다)
    apt_nm              text NOT NULL,                                 -- aptNm 단지명
    deal_date           date NOT NULL,                                 -- dealYear·dealMonth·dealDay 계약일
    deal_amount_manwon  integer NOT NULL CHECK (deal_amount_manwon > 0),  -- dealAmount 거래금액(만원)
    exclu_use_ar        numeric,                                       -- excluUseAr 전용면적(㎡)
    floor               smallint,                                      -- floor 층
    build_year          smallint,                                      -- buildYear 건축년도
    dealing_gbn         text,                                          -- dealingGbn 거래유형
    estate_agent_sgg_nm text,                                          -- estateAgentSggNm 중개사소재지
    rgst_date           date,                                          -- rgstDate 등기일자('YY.MM.DD'를 20YY로 읽음)
    cdeal_type          text CHECK (cdeal_type IS NULL OR cdeal_type = 'O'),  -- cdealType 해제여부
    cdeal_day           date,                                          -- cdealDay 해제사유발생일('YY.MM.DD'를 20YY로 읽음)
    sler_gbn            text,                                          -- slerGbn 매도자
    buyer_gbn           text,                                          -- buyerGbn 매수자
    land_leasehold_gbn  text                                           -- landLeaseholdGbn 토지임대부 아파트 여부
    -- aptDong(아파트 동)은 넣지 않는다(결정 2).
);
CREATE INDEX IF NOT EXISTS apt_trade_unit_idx ON apt_trade (lawd_cd, deal_ym);
CREATE INDEX IF NOT EXISTS apt_trade_deal_date_idx ON apt_trade (deal_date);

-- 집계에 쓰는 뷰. 해제된 거래(cdeal_type = 'O')를 뺀다(결정 3).
CREATE OR REPLACE VIEW apt_trade_not_cancelled AS
    SELECT * FROM apt_trade WHERE cdeal_type IS NULL;
