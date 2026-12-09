"""A JSON lines file's rows, read one way by every script here.

Kept apart so the scans, the frozen results and the tool and effort runner share
one reader. Imported as a sibling, by name, as ``_common`` is.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """The rows of a JSON lines file, a row a line; a blank line is skipped.

    A line ends at a newline only, never by ``str.splitlines``: that also ends
    one at U+0085, U+2028 and U+2029, which the scripts write as they are inside
    a JSON string (``ensure_ascii=False``), so a row holding one was cut in two.
    """
    return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line.strip()]
