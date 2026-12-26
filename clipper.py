"""YouTube Shorts clipper - entry point. The pipeline lives in the ytclipper/ package.

Usage:
    .venv/bin/python clipper.py "<youtube url or local video file>" [--clips 3] [--layout fit]
"""

from ytclipper.cli import main

if __name__ == "__main__":
    main()
