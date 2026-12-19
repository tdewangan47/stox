"""
Compatibility launcher shim for the NSE Multi-Agent Stock Predictor backend.

The legacy stdlib http.server implementation has been retired in favor of the
Starlette ASGI application (`api.main:app`) served by Uvicorn.
"""

import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from tools.logging_utils import redirect_null_streams_to_rotating_log

redirect_null_streams_to_rotating_log(os.path.join(PROJECT_ROOT, "storage", "server.log"))

from config import DASHBOARD_HOST

PORT = int(os.getenv("DASHBOARD_PORT", "8765"))


def main() -> None:
    import uvicorn

    print(
        f"Note: dashboard_server.py is a compatibility shim for Starlette (api.main:app). "
        f"Starting Uvicorn on http://{DASHBOARD_HOST}:{PORT} ...",
        flush=True,
    )
    uvicorn.run("api.main:app", host=DASHBOARD_HOST, port=PORT, log_level="info")


if __name__ == "__main__":
    main()
