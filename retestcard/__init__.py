"""Shared retest card.

Both old stations read the RT01 source volume correctly but never did
the retest.  This package drives both stations through the trial sends
and produces one shared RT02 frame per item, and reads that frame back
on either station.
"""

import sys

from .card import issue, preview, read
from . import protocol

__all__ = ["issue", "preview", "read", "protocol", "main", "preview_lane"]

preview_lane = preview


def main(argv=None):
    """Entry point: ``python3 -B -m retestcard {verify|demo}``."""
    from .cli import main as cli_main

    return cli_main(argv)


if __name__ == "__main__":
    sys.exit(main())
