"""Scheduled SPMS invoice and closing queue poll."""

import asyncio
import os
import sys

from queue_client import Queue
from closing_scan import closing_pending


async def main():

    mode = os.getenv("TRM_MODE", "process")

    if mode not in ("health", "process"):
        raise ValueError("Unsupported worker mode.")

    q = Queue()

    enabled = (await q.settings())["posting_enabled"]

    await q.heartbeat("polling", enabled)

    needs_browser = (

        mode == "health"

        or await q.pending(enabled)

        or await closing_pending(q)

    )

    if not needs_browser:

        await q.heartbeat("idle", enabled)

        print(
            "SPMS Auth verified. No eligible invoice "
            "or closing jobs; skipping Chromium."
        )

    else:

        print(
            "SPMS Auth verified. Browser test "
            "or queued processing required."
        )

    with open(
        os.environ["GITHUB_OUTPUT"],
        "a",
        encoding="utf-8"
    ) as out:

        out.write(

            "needs_browser=" +

            ("true" if needs_browser else "false") +

            "\n"

        )


if __name__ == "__main__":

    try:

        asyncio.run(main())

    except Exception as exc:

        print(str(exc), file=sys.stderr)

        sys.exit(1)
