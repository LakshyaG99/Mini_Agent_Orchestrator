from __future__ import annotations

import traceback
from dataclasses import dataclass

from exception.exception_codes import ExceptionCode


@dataclass
class OrchException(Exception):
    code: ExceptionCode
    message: str
    traceback_text: str | None = None

    def __post_init__(self) -> None:
        super().__init__(self.message)

    @classmethod
    def from_exception(cls, code: ExceptionCode, message: str, exc: BaseException) -> "OrchException":
        return cls(code=code, message=message, traceback_text="".join(traceback.format_exception(exc)))
