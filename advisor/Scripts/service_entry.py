"""Finder-launchable entry point for the self-contained macOS advisor app."""
from __future__ import annotations

import os
import sys

from growthdesk_advisor.run import main


if __name__ == "__main__":
    # Finder can add launch arguments that the service does not understand.
    sys.argv = [sys.argv[0]] + ([] if os.environ.get("GROWTHDESK_ADVISOR_NO_OPEN") == "1"
                               else ["--open"])
    main()
