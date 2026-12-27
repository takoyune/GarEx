"""Main executable entrypoint for python -m garex."""

import sys

from garex.cli import main

if __name__ == "__main__":
    sys.exit(main())
