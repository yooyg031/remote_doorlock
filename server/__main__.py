"""실행:  python -m server   (설정은 .env)"""
import logging

import uvicorn

from .app import create_app
from .config import load_settings

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    s = load_settings()
    if not s.login_required and s.host not in ("127.0.0.1", "::1", "localhost"):
        logging.getLogger("rdl").warning(
            "로그인 없이 %s에 열립니다 — 같은 망의 누구나 문을 열 수 있습니다. "
            "RDL_HOST=127.0.0.1 + tailscale serve로 두거나 RDL_LOGIN_REQUIRED=true로 바꾸세요.", s.host)
    uvicorn.run(create_app(s), host=s.host, port=s.port, log_level="info",
                ws_ping_interval=20, ws_ping_timeout=20, proxy_headers=False)
