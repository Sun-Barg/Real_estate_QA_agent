"""문항 틀. 세트마다 범주(v0.3에서는 종류)별로 파일 하나다. v0.2는 a ~ f의 84개, v0.3은 g ~ k의 80개다.

틀 하나는 함수 하나다. Draw로 빈칸의 값을 뽑아 질문 글과 정답 SQL을 적은 Draft를 돌려준다. 질문 글은 답의 모양
(자릿수, 단위, 순서, 적을 열)을 정해 주고, 자료를 읽는 규칙은 시스템 프롬프트에 맡긴 채 rules에만 적는다.
"""

from __future__ import annotations

from ..draft import TEMPLATES, templates_of
from . import (
    a_simple,
    b_conditions,
    c_ranking,
    d_series,
    e_cancelled,
    f_unanswerable,
    g_steps,
    h_unsettled,
    i_wording,
    j_dates,
    k_boundary,
)

__all__ = [
    "TEMPLATES",
    "a_simple",
    "b_conditions",
    "c_ranking",
    "d_series",
    "e_cancelled",
    "f_unanswerable",
    "g_steps",
    "h_unsettled",
    "i_wording",
    "j_dates",
    "k_boundary",
    "templates_of",
]
