from __future__ import annotations

import re
from datetime import date
from pathlib import Path


def date_in_name(path) -> date | None:
    """The first date in a file name: 2025-03-04, 20250304."""
    m = re.search(r"(20\d\d)-?(\d\d)-?(\d\d)", Path(path).name)
    if not m:
        return None
    try:
        return date(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None
