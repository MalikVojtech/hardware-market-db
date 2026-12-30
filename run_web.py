"""Start the web GUI: python run_web.py  ->  http://127.0.0.1:8000"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

import uvicorn  # noqa: E402

if __name__ == "__main__":
    uvicorn.run(
        "market_agent.web.app:app",
        host="127.0.0.1",
        port=8000,
        reload=False,
    )
