#!/usr/bin/env python3
"""Start everything: recorder + history backfill + web dashboard.   PAPER TRADING ONLY.

  python3 run.py                 # all three
  python3 run.py --no-web        # recorder + backfill only (headless logger)
  python3 run.py --no-record     # dashboard only (reads the same database)
"""
import argparse
import logging
import os
import signal
import sys
import threading
import time

from btcwin import config, db


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-web", action="store_true")
    ap.add_argument("--no-record", action="store_true")
    ap.add_argument("--no-backfill", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    db.init()
    threads = []
    if not a.no_record:
        from btcwin.recorder import Recorder
        threads.append(Recorder())
    if not a.no_backfill and not a.no_record:
        from btcwin.backfill import Backfiller
        threads.append(Backfiller())
    for t in threads:
        t.start()
    srv = None
    if not a.no_web:
        from btcwin.server import make_server
        srv = make_server()
        logging.info("dashboard: http://%s:%d  (paper trading only - no real orders, no keys)",
                     "localhost" if config.HOST in ("0.0.0.0", "127.0.0.1") else config.HOST, config.PORT)
        threading.Thread(target=srv.serve_forever, daemon=True, name="web").start()

    stop = threading.Event()
    for s in (signal.SIGINT, signal.SIGTERM):
        signal.signal(s, lambda *_: stop.set())
    while not stop.is_set():
        time.sleep(0.5)
    logging.info("shutting down")
    for t in threads:
        t.stop.set()
    if srv:
        srv.shutdown()
    for t in threads:
        t.join(timeout=5)
    logging.shutdown()
    os._exit(0)   # don't wait on in-flight HTTP worker threads


if __name__ == "__main__":
    sys.exit(main())
