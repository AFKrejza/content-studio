import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Tests never send traces, even when .env turns tracing on (.env does not override this).
os.environ["LANGSMITH_TRACING"] = "false"
