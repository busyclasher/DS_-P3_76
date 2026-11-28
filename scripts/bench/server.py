"""Start the real application against the benchmark databases, on its own port."""
import json
import subprocess
import sys
import time
from contextlib import contextmanager
from urllib.request import urlopen

from .data import ROOT, bench_env

PORT = 8899


@contextmanager
def api(port=PORT):
    """Run uvicorn app.main:app in live mode on the benchmark databases; yields the base URL."""
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port),
                             "--log-level", "warning"], cwd=ROOT, env=bench_env(),
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(60):
            try:
                with urlopen(base + "/api/health", timeout=5) as response:
                    health = json.load(response)
                if health["databases"]["summaries"] != "ready":
                    raise SystemExit(f"benchmark API is up but summaries are not ready: {health}")
                break
            except OSError:
                if proc.poll() is not None:
                    raise SystemExit("benchmark API exited:\n" + proc.stderr.read()) from None
                time.sleep(1)
        else:
            raise SystemExit("benchmark API did not start")
        yield base
    finally:
        proc.terminate()
        proc.wait(timeout=30)
