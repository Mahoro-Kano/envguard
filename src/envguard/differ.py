"""Diff two `.env` files with values masked by default."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional

from .parser import parse_file

ADDED = "added"
REMOVED = "removed"
CHANGED = "changed"
UNCHANGED = "unchanged"


def mask_value(value: str) -> str:
    """Mask a value so it can be shared safely.

    Empty values stay empty, short values become `***`, and longer values keep
    a short prefix and suffix (e.g. `sk-a****9f2a`).
    """

    if value == "":
        return ""
    n = len(value)
    if n <= 8:
        return "***"
    if n <= 12:
        return value[:2] + "****" + value[-2:]
    return value[:4] + "****" + value[-4:]


@dataclass
class DiffItem:
    key: str
    status: str
    left: Optional[str] = None
    right: Optional[str] = None


@dataclass
class DiffResult:
    left_path: str
    right_path: str
    items: List[DiffItem] = field(default_factory=list)
    show_values: bool = False

    def by_status(self, status: str) -> List[DiffItem]:
        return [i for i in self.items if i.status == status]

    @property
    def has_differences(self) -> bool:
        return any(i.status != UNCHANGED for i in self.items)

    def _display(self, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return value if self.show_values else mask_value(value)

    def to_dict(self) -> Dict[str, object]:
        return {
            "left": self.left_path,
            "right": self.right_path,
            "masked": not self.show_values,
            "identical": not self.has_differences,
            "summary": {
                ADDED: len(self.by_status(ADDED)),
                REMOVED: len(self.by_status(REMOVED)),
                CHANGED: len(self.by_status(CHANGED)),
                UNCHANGED: len(self.by_status(UNCHANGED)),
            },
            "items": [
                {
                    "key": i.key,
                    "status": i.status,
                    "left": self._display(i.left),
                    "right": self._display(i.right),
                }
                for i in self.items
            ],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, ensure_ascii=False)


def diff(left_path: str, right_path: str, show_values: bool = False) -> DiffResult:
    """Compare two env files.

    Keys only in `right_path` are *added*, keys only in `left_path` are
    *removed*, and keys present in both with different values are *changed*.
    """

    left = parse_file(left_path).values
    right = parse_file(right_path).values
    result = DiffResult(left_path=left_path, right_path=right_path, show_values=show_values)
    keys = list(left.keys()) + [k for k in right if k not in left]
    for key in keys:
        if key in left and key in right:
            status = UNCHANGED if left[key] == right[key] else CHANGED
            result.items.append(DiffItem(key, status, left[key], right[key]))
        elif key in left:
            result.items.append(DiffItem(key, REMOVED, left[key], None))
        else:
            result.items.append(DiffItem(key, ADDED, None, right[key]))
    return result


__all__ = ["diff", "mask_value", "DiffResult", "DiffItem", "asdict"]
