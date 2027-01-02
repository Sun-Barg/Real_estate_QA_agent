-- 법령과 조문의 표(v0.4). law load가 돌 때마다 두 표를 지우고 통째로 다시 만든다.
-- 행은 모두 data/raw/law/의 저장본에서 나오므로 지워도 잃는 것이 없다. 다른 표에서 이 표로 외래키를 걸지 않는다(걸면 지우지 못한다).
-- 열의 이름과 차례는 law/parse.py의 Law, Article과 같다. 없는 글은 NULL이 아니라 빈 글이다.
DROP TABLE IF EXISTS law_article, law;

-- 법령. 법령마다 받은 날 시행 중이던 판 하나만 있다.
CREATE TABLE law (
    law_id          text PRIMARY KEY CHECK (law_id ~ '^[0-9]{6}$'),  -- 법령ID. 개정되어도 바뀌지 않는다
    mst             text NOT NULL,                                   -- 법령일련번호. 개정될 때마다 바뀐다
    name            text NOT NULL UNIQUE,                            -- 법령명
    short_name      text NOT NULL,                                   -- 법령약칭
    kind            text NOT NULL,                                   -- 법률, 대통령령, 국토교통부령 등
    promulgated_on  date NOT NULL,                                   -- 공포일자
    promulgation_no text NOT NULL,                                   -- 공포번호
    effective_on    date NOT NULL,                                   -- 시행일자
    fetched_at      timestamptz NOT NULL,                            -- 본문을 받은 때
    source_sha256   text NOT NULL                                    -- 받은 본문의 해시
);

-- 조문. 조 하나가 한 행이고 글이 없는 조도 있다. 부칙, 별표, 서식은 없다.
CREATE TABLE law_article (
    law_id       text NOT NULL REFERENCES law (law_id),
    jo           text NOT NULL CHECK (jo ~ '^[0-9]{6}$'),  -- 조문번호 네 자리와 가지번호 두 자리. 제3조의2는 000302
    headings     text[] NOT NULL,                          -- 이 조가 든 편, 장, 절, 관, 항의 제목. 넓은 것부터
    title        text NOT NULL,                            -- 조 제목. 글이 없는 조는 빈 글
    body         text NOT NULL,                            -- 조문내용, 항, 호, 목을 원문의 차례대로 줄바꿈으로 이은 글
    paragraphs   text[] NOT NULL,                          -- 항마다의 글. 항으로 나뉘지 않은 조는 빈 배열
    note         text NOT NULL,                            -- 조 끝의 표시. [전문개정 …], [본조신설 …], 헌법재판소의 결정, 유효기간
    effective_on date NOT NULL,                            -- 조문시행일자
    deleted      boolean NOT NULL,                         -- 글이 없는 조인지(삭제되었거나 다른 번호로 옮겨 감)
    PRIMARY KEY (law_id, jo)
);
