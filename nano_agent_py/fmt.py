from __future__ import annotations

import sys

ENABLED = sys.stdout.isatty()
E = "\x1b["


def _wrap(code: str, close: str = "39"):
    def inner(s: str | int) -> str:
        return f"{E}{code}m{s}{E}{close}m" if ENABLED else str(s)

    return inner


class c:
    bold = staticmethod(_wrap("1", "22"))
    dim = staticmethod(_wrap("2", "22"))
    red = staticmethod(_wrap("31"))
    green = staticmethod(_wrap("32"))
    yellow = staticmethod(_wrap("33"))
    blue = staticmethod(_wrap("34"))
    magenta = staticmethod(_wrap("35"))
    cyan = staticmethod(_wrap("36"))
    white = staticmethod(_wrap("37"))
    gray = staticmethod(_wrap("90"))


def table(headers: list[str], rows: list[list[str | int]]) -> str:
    widths = [max(len(h), *(len(str(r[i])) for r in rows)) for i, h in enumerate(headers)]

    def pad(value: str | int, width: int, right: bool = False) -> str:
        s = str(value)
        return s.rjust(width) if right else s.ljust(width)

    sep = "─" * (sum(widths) + (len(headers) - 1) * 3)
    head = "   ".join(c.cyan(pad(h, widths[i])) for i, h in enumerate(headers))
    body = "\n".join(
        "   ".join(pad(cell, widths[i], i > 0) for i, cell in enumerate(row)) for row in rows
    )
    return f"{head}\n{c.dim(sep)}\n{body}"
