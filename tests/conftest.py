import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# The arrival animation is covered by its own tests; every other test runs the app without it.
os.environ.setdefault("ARGOS_INTRO", "0")
