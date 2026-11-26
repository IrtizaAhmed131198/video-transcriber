from pathlib import PureWindowsPath
from unicodedata import category

from app.errors import AppError


def display_filename(value: str | None) -> str:
    if (
        not value
        or len(value) > 255
        or value != value.strip()
        or value.endswith(".")
        or any(char in '<>:"/\\|?*' or category(char) == "Cc" for char in value)
        or PureWindowsPath(value).is_reserved()
    ):
        raise AppError(422, "invalid_filename", "Use a plain filename without path components")
    return value
