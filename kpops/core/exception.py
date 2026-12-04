from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar, override

if TYPE_CHECKING:
    import structlog


class KpopsException(Exception):
    """Base class for all expected, user-facing KPOps errors."""

    logged: bool = False
    context: dict[str, str] | None = None

    def log_extra(self, logger: structlog.stdlib.BoundLogger) -> None:
        """Log extra debug context."""


class ServiceException(KpopsException):
    service: ClassVar[str]


class ValidationError(KpopsException):
    pass


class ParsingException(KpopsException):
    @override
    def __str__(self) -> str:
        message = super().__str__()
        if self.__cause__ is None:
            return message
        return f"{message}\n{self.__cause__}"


class ClassNotFoundError(KpopsException):
    """Similar to builtin `ModuleNotFoundError`; class doesn't exist inside module."""
