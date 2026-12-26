"""Start the API and the dashboard together. Ctrl+C stops both."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = ["uvicorn", "api.main:app", "--host", "127.0.0.1", "--port", "8000"]
DASHBOARD = [
    "streamlit", "run", "dashboard/app.py", "--server.address=127.0.0.1", "--server.port=8501",
]  # fmt: skip


def main() -> int:
    """Run both servers until one exits or the user stops them."""
    processes = [
        subprocess.Popen([sys.executable, "-m", *command], cwd=ROOT) for command in (API, DASHBOARD)
    ]
    print("Dashboard: http://localhost:8501   API docs: http://localhost:8000/docs", flush=True)
    try:
        while all(p.poll() is None for p in processes):
            time.sleep(0.5)
        return next(p.returncode for p in processes if p.returncode is not None)
    except KeyboardInterrupt:
        return 0
    finally:
        for process in processes:
            process.terminate()
        for process in processes:
            process.wait(timeout=15)


if __name__ == "__main__":
    raise SystemExit(main())
