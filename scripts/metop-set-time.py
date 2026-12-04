"""Root-owned Linux helper. Accept only one bounded UNIX timestamp via stdin.

Install outside the application checkout and run with /usr/bin/python3 -I.
This module deliberately has no application or third-party imports.
"""

import math
import sys
import time


def parse_timestamp(raw):
    if len(raw) > 64:
        raise ValueError("Timestamp too long")
    value = float(raw.strip())
    if not math.isfinite(value) or not 1577836800 <= value < 4102444800:
        raise ValueError("Timestamp outside 2020–2099")
    return value


def main():
    if len(sys.argv) != 1:
        raise ValueError("No command-line arguments permitted")
    value = parse_timestamp(sys.stdin.read(65))
    time.clock_settime(time.CLOCK_REALTIME, value)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, AttributeError) as exc:
        print(f"Cannot set system clock: {exc}", file=sys.stderr)
        sys.exit(1)
