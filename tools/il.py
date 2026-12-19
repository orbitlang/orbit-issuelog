#!/usr/bin/env python3
"""Entry point of the issuelog tools: python tools/il.py --help"""

import sys

if sys.version_info < (3, 8):
    sys.exit("issuelog needs Python 3.8 or later")

# Running this file puts its directory (tools/) on sys.path, so the package
# next to it imports without installing anything.
from issuelog.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
