"""Defer formatting diagnostic paths until an adapter detects an error."""

from typing import Literal

_Segment = tuple[Literal["member", "key"], object]
Path = tuple[_Segment, ...]


def format_path(path: Path, root: str = "") -> str:
    """Use dotted dataclass members and bracketed mapping keys or indices."""
    for kind, segment in path:
        if kind == "member":
            root = f"{root}.{segment}" if root else str(segment)
        else:
            root = f"{root}[{segment!r}]"
    return root
