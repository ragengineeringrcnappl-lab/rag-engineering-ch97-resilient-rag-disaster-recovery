import os
import sys
from pathlib import Path

# Make `app` importable when pytest runs from the backend directory or inside the container.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("ENVIRONMENT", "test")
