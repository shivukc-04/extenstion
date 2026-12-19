"""
Convenience server starter for ICM Segments API.
Can be executed from any directory without ModuleNotFoundError.
"""

import sys
import os
from pathlib import Path

# Add project root to sys.path so 'backend' package is always resolvable
ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import uvicorn

if __name__ == "__main__":
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8000"))
    print(f"Starting ICM Segments Server from root: {ROOT_DIR}")
    print(f"Starting ICM Segments API at http://{host}:{port}")
    uvicorn.run(
        "backend.api.main:app",
        host=host,
        port=port,
        app_dir=str(ROOT_DIR),
        reload=False,
    )
