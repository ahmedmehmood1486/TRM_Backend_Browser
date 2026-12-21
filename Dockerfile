# syntax=docker/dockerfile:1

FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app

COPY requirements.txt ./

RUN pip install --no-cache-dir -r requirements.txt \
    && python -m playwright install --with-deps chromium \
    && useradd --create-home spms

COPY worker.py queue_client.py trm_browser.py invoice_matcher.py ./

COPY browser_scripts/ ./browser_scripts/

COPY tests/ ./tests/

COPY <<'PY' /app/fast_worker.py
"""Continuous SPMS worker. Default mode never claims jobs or changes SPMS."""

import asyncio
import os
import signal
import tempfile
import time

from queue_client import Queue
from trm_browser import BrowserManager, PURCHASE_URL
from worker import process


async def connect(browser, cfg):

    page = await browser.active_page()

    if page:

        await page.goto(
            PURCHASE_URL,
            wait_until="domcontentloaded",
            timeout=45000
        )

    state = await browser.login(
        cfg["trm_username"],
        cfg["trm_password"]
    )

    if not state.get("connected"):

        raise RuntimeError("TRM unavailable")


async def session(stop, live):

    queue = Queue()

    with tempfile.TemporaryDirectory() as work:

        browser = BrowserManager(
            work,
            headless=True
        )

        try:

            cfg = await queue.settings(
                credentials=True
            )

            await connect(browser, cfg)

            if not live:

                print(
                    "CHECK OK: SPMS, Vault and TRM connected. "
                    "No jobs claimed."
                )

                await stop.wait()

                return

            identity = (
                cfg["trm_username"],
                cfg["trm_password"]
            )

            await queue.heartbeat(
                "authenticated",
                cfg["posting_enabled"]
            )

            print(
                "Live worker started. "
                "Database posting controls apply."
            )

            pulse = renewal = 0

            while not stop.is_set():

                now = time.monotonic()

                # Renew the SPMS authentication session.

                if now >= renewal:

                    queue = Queue()

                    renewal = now + 1800

                # Update worker heartbeat.

                if now >= pulse:

                    enabled = (
                        await queue.settings()
                    )["posting_enabled"]

                    await queue.heartbeat(
                        "idle",
                        enabled
                    )

                    pulse = now + 30

                # Check for pending invoice requests.

                if enabled and await queue.pending(True):

                    cfg = await queue.settings(
                        credentials=True
                    )

                    if identity != (
                        cfg["trm_username"],
                        cfg["trm_password"]
                    ):

                        return

                    if not cfg["posting_enabled"]:

                        pulse = 0

                        continue

                    # Verify the TRM session.

                    await connect(browser, cfg)

                    await queue.heartbeat(
                        "authenticated",
                        True
                    )

                    while not stop.is_set():

                        settings = await queue.settings()

                        if not settings["posting_enabled"]:

                            break

                        if stop.is_set():

                            break

                        # Claim an eligible invoice job.

                        job = await queue.claim(True)

                        if not job:

                            break

                        await queue.heartbeat(
                            "processing",
                            True
                        )

                        # Run existing matching, verification
                        # and invoice creation logic.

                        result = await process(

                            queue,

                            job,

                            browser,

                            True,

                            {
                                **os.environ,

                                "TRM_USERNAME":
                                    identity[0],

                                "TRM_PASSWORD":
                                    identity[1]
                            }

                        )

                        print(
                            "Worker phase:",
                            job["phase"],
                            "result:",
                            result
                        )

                        # Only the database can authorize
                        # the next invoice phase.

                        if result != "awaiting_approval":

                            if result == "unknown":

                                print(
                                    "Uncertain outcome. "
                                    "Check TRM. Worker paused."
                                )

                                await stop.wait()

                            return

                    pulse = 0

                # Check the queue every two seconds.

                try:

                    await asyncio.wait_for(
                        stop.wait(),
                        timeout=2
                    )

                except asyncio.TimeoutError:

                    pass

        finally:

            await browser.close()


async def main():

    stop = asyncio.Event()

    for sig in (
        signal.SIGTERM,
        signal.SIGINT
    ):

        asyncio.get_running_loop().add_signal_handler(
            sig,
            stop.set
        )

    live = os.getenv("SPMS_MODE") == "live"

    while not stop.is_set():

        try:

            await session(stop, live)

        except Exception as exc:

            print(
                "Worker unavailable:",
                type(exc).__name__,
                "Reconnecting in 60s."
            )

            try:

                await asyncio.wait_for(
                    stop.wait(),
                    timeout=60
                )

            except asyncio.TimeoutError:

                pass


if __name__ == "__main__":

    asyncio.run(main())

PY

USER spms

RUN python -m unittest discover -s tests \
    && python -c "import fast_worker"

CMD ["python", "fast_worker.py"]
