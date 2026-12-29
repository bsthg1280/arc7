"""Điểm khởi chạy CLI cho Arc7."""

from __future__ import annotations

import sys

from arc7.app import Arc7Application


def main(argv: list[str] | None = None) -> int:
    app = Arc7Application()
    return app.run(sys.argv if argv is None else argv)


if __name__ == "__main__":
    raise SystemExit(main())
