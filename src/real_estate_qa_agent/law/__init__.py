"""부동산 법령을 법제처에서 받는 코드(v0.4 결정 1, 2).

    laws.txt     받을 법령의 목록. 법령을 더하거나 뺄 때는 이 파일만 고친다
    catalog.py   목록 파일을 읽고, 법제처의 목록에서 받을 줄을 고른다
    client.py    법제처 OPEN API에 요청하고 저장한다
    store.py     저장본(RAW_DIR 아래 law/)
    parse.py     응답(XML)을 읽는다
    __main__.py  명령줄(fetch)

거래를 받는 코드(api.py, ingest.py)와 요청 규칙(requester.py)과 저장 규칙(cache.py)을 함께 쓴다.
"""
