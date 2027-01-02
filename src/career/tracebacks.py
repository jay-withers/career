"""Tracebacks without the exceptions' messages, which can quote the profile or a search."""

from __future__ import annotations

import copy
import logging


class WithoutMessages(logging.Filter):
    """Gives its handler a copy of the record, as Sentry's handler needs the real exception."""

    def filter(self, record: logging.LogRecord) -> bool | logging.LogRecord:
        exc = record.exc_info[1] if record.exc_info else None
        bare = _without_message(exc, {})
        if bare is None:
            return True
        record = copy.copy(record)
        record.exc_info = (type(bare), bare, bare.__traceback__)
        # Another handler may have left the real one's text here.
        record.exc_text = None
        return record


def _without_message(
    exc: BaseException | None, made: dict[int, BaseException | None]
) -> BaseException | None:
    """A stand-in with the type's name, lines, causes and members of `exc`, or None in a loop."""
    if exc is None or id(exc) in made:
        return made.get(id(exc))
    made[id(exc)] = None
    kind = type(exc)
    names = {
        "__module__": kind.__module__,
        "__qualname__": kind.__qualname__,
        "__str__": lambda _self: "",
    }
    bare: BaseException | None = None
    if isinstance(exc, BaseExceptionGroup):
        members = [m for m in (_without_message(e, made) for e in exc.exceptions) if m]
        if members:
            bare = type(kind.__name__, (BaseExceptionGroup,), names)("", members)
    if bare is None:
        bare = type(kind.__name__, (Exception,), names)()
    made[id(exc)] = bare
    bare.__traceback__ = exc.__traceback__
    bare.__cause__ = _without_message(exc.__cause__, made)
    bare.__context__ = _without_message(exc.__context__, made)
    bare.__suppress_context__ = exc.__suppress_context__
    return bare
