"""실행:  python -m server   (설정은 .env)"""
import logging

import uvicorn

from .app import create_app
from .config import load_settings

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    s = load_settings()
    uvicorn.run(create_app(s), host=s.host, port=s.port, log_level="info",
                ws_ping_interval=20, ws_ping_timeout=20, proxy_headers=False)
