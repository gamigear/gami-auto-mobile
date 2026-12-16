import argparse
import logging
import os
from pathlib import Path

import uvicorn


def main() -> None:
    ap = argparse.ArgumentParser(prog="gami.app")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8700)
    a = ap.parse_args()
    os.environ["GAMI_PORT"] = str(a.port)     # sing-box trên máy tải cấu hình proxy qua cổng này

    Path("logs").mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s",
                        datefmt="%Y-%m-%d %H:%M:%S",
                        handlers=[logging.StreamHandler(), logging.FileHandler("logs/gami.log")])
    for noisy in ("uiautomator2", "urllib3", "adbutils"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    uvicorn.run("gami.app.server:app", host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
