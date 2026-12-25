"""İşçi süreci kısayolu: python worker.py == python -m app.worker"""

import sys

from app.worker import main

if __name__ == "__main__":
    sys.exit(main())
