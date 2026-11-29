"""GMT Procurement AI: one-file launcher.  Run:  python app.py
Starts the API + dashboard at http://localhost:8000 (API docs at /docs). Uses backend/.venv automatically if it exists."""
import os
import socket
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
VENV_PY = BACKEND / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
HOST, PORT = os.environ.get("HOST", "127.0.0.1"), int(os.environ.get("PORT", "8000"))


def main() -> int:
    # Re-run inside the project's virtual environment so all dependencies are found.
    if VENV_PY.exists() and Path(sys.executable).resolve() != VENV_PY.resolve() and not os.environ.get("_PROCURE_RELAUNCHED"):
        return subprocess.call([str(VENV_PY), str(Path(__file__).resolve()), *sys.argv[1:]], env={**os.environ, "_PROCURE_RELAUNCHED": "1"})
    try:
        import uvicorn
    except ImportError:
        print("Missing dependencies. Run:\n  cd backend && python -m venv .venv && .venv\\Scripts\\pip install -r requirements.txt")
        return 1
    global PORT
    for candidate in range(PORT, PORT + 20):  # port taken (usually an earlier copy still running): use the next free one
        with socket.socket() as s:
            if s.connect_ex((HOST, candidate)) != 0:
                break
    if candidate != PORT:
        print(f"Port {PORT} is already in use (another copy of the app is probably running). Using port {candidate} instead.")
        PORT = candidate
    os.chdir(BACKEND)  # settings read .env and ./data relative to backend/ (and ../.env)
    sys.path.insert(0, str(BACKEND))
    if not os.environ.get("NO_BROWSER"):
        threading.Timer(2.5, lambda: webbrowser.open(f"http://localhost:{PORT}")).start()
    print(f"GMT Procurement AI on http://localhost:{PORT}  (docs: /docs). Ctrl+C to stop.")
    uvicorn.run("app.main:app", host=HOST, port=PORT, reload=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
