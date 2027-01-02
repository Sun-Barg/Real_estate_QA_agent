"""이 패키지가 일부러 내는 오류의 종류.

적재(v0.1)는 어떤 오류도 자동으로 재시도하지 않는다. 받기(fetch)는 오류가 나면 그 자리에서 멈추고,
넣기(load)는 온전하지 않은 저장본, 형식 오류, DB가 받지 않는 값이 나온 단위만 넣지 않고 끝에 모아서 알린다.
에이전트(v0.2)가 실행을 시작하기 전에 멈추는 사정은 AgentSetupError로 낸다. 모델이 쓴 SQL이 낸 DB 오류는
예외로 올리지 않고 도구가 글로 바꿔 모델에게 돌려준다(sqltool.py).
"""


class IngestError(Exception):
    """이 패키지가 내는 오류의 바탕."""


class RepoRootError(IngestError):
    """저장소 맨 위 폴더를 찾지 못했다. 편집 가능한 설치가 아닌 곳에서 돌린 경우다(paths.py)."""


class ApiError(IngestError):
    """API가 오류를 돌려주었거나 응답을 받지 못했다."""

    def __init__(self, code: str | None, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"[{code}] {message}" if code else message)


class ApiLimitError(ApiError):
    """하루 한도(22)나 초당 한도(23)에 걸렸다. 그날 받기는 여기서 끝낸다."""


class RequestBudgetError(IngestError):
    """한 번 실행에 쓰기로 한 요청 수(--max-requests)를 다 썼다."""


class MissingKeyError(IngestError):
    """API에서 받아야 하는데 인증키가 없다."""


class DataFormatError(IngestError):
    """응답이 기술문서나 이 코드가 세운 가정과 다르다."""


class CacheError(IngestError):
    """data/raw/ 안의 저장본이 온전하지 않다."""


class LoaderBusyError(IngestError):
    """다른 적재(load)가 같은 DB에서 돌고 있다."""


class SchemaMismatchError(IngestError):
    """DB에 있는 표의 열이 지금 코드(schema.sql)와 다르다. 스키마가 바뀐 뒤 옛 DB를 쓰는 경우다."""


class DbLocaleError(IngestError):
    """DB의 글자 정렬 규칙이 정한 것(내장 C.UTF-8)과 다르다. 정렬 규칙을 정하기 전에 만든 DB를 쓰는 경우다."""


class AgentSetupError(IngestError):
    """에이전트를 돌릴 준비가 안 됐다. 읽기 전용 계정이 없거나 그 계정의 권한이 정한 것과 다르다."""


class QuestionSetError(IngestError):
    """평가용 문항을 만들거나 읽지 못했거나, 파일의 정답이 DB에서 다시 구한 값과 다르다."""


class EvaluateError(IngestError):
    """평가 실행을 시작하거나 채점할 수 없다. 기록 파일이 깨졌거나, 이어 하려는 실행의 조건이 처음과 다르거나,
    비용 상한에 닿았거나, 가짜 답 시험을 지나지 못했다."""
