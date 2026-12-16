from typing import Any

from sqlalchemy import ColumnElement

_ESCAPE = "\\"


def contains(column: Any, text: str) -> ColumnElement[bool]:
    """Case-insensitive substring match; LIKE wildcards in `text` are taken literally."""
    escaped = text
    for char in (_ESCAPE, "%", "_"):
        escaped = escaped.replace(char, _ESCAPE + char)
    result: ColumnElement[bool] = column.ilike(f"%{escaped}%", escape=_ESCAPE)
    return result
