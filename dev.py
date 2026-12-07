"""Start the API (port 8000) and the dashboard (port 5173) together. Ctrl+C stops both.

Run with the project's venv: .venv\Scripts\python dev.py"""

import shutil
import subprocess
import sys

npm = shutil.which("npm")
if npm is None:
    sys.exit("npm not found: install Node.js first")

procs = [
    subprocess.Popen([sys.executable, "-m", "uvicorn", "desk.api.main:app", "--port", "8000"]),
    subprocess.Popen([npm, "--prefix", "frontend", "run", "dev"]),
]
try:
    for p in procs:
        p.wait()
except KeyboardInterrupt:
    pass
finally:
    for p in procs:
        p.terminate()
