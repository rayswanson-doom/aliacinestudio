"""One error type for the studio API so routes can map it to an HTTP response."""
from __future__ import annotations


class StudioError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message

    def as_dict(self) -> dict:
        return {"error": {"code": self.code, "message": self.message}}
