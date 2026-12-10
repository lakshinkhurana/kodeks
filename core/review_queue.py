import asyncio
import logging
import time
from collections import OrderedDict

from anyio import to_thread

logger = logging.getLogger(__name__)


class ReviewQueue:
    def __init__(self):
        self.queue = asyncio.Queue(maxsize=100)
        self.active = set()
        self.recent = OrderedDict()
        self.stopping = False
        self.workers = []
        self.running = 0

    def start(self):
        self.workers = [asyncio.create_task(self._worker()) for _ in range(2)]

    def submit(self, function, args, key=None):
        now = time.monotonic()
        while self.recent and next(iter(self.recent.values())) <= now:
            self.recent.popitem(last=False)
        if self.stopping:
            return False
        if key is not None and (key in self.active or key in self.recent):
            return True
        try:
            self.queue.put_nowait((function, args, key))
        except asyncio.QueueFull:
            return False
        if key is not None:
            self.active.add(key)
        return True

    async def _worker(self):
        while True:
            function, args, key = await self.queue.get()
            self.running += 1
            try:
                result = await to_thread.run_sync(function, *args, abandon_on_cancel=True)
                if key is not None and getattr(result, "success", False):
                    self.recent[key] = time.monotonic() + 300
                    while len(self.recent) > 1000:
                        self.recent.popitem(last=False)
            except Exception:
                logger.exception("Background job failed")
            finally:
                self.running -= 1
                if key is not None:
                    self.active.discard(key)
                self.queue.task_done()

    async def stop(self):
        self.stopping = True
        try:
            await asyncio.wait_for(self.queue.join(), timeout=10)
        except asyncio.TimeoutError:
            logger.warning("Background queue did not drain before shutdown: %d jobs pending",
                           self.queue.qsize() + self.running)
        for worker in self.workers:
            worker.cancel()
        await asyncio.gather(*self.workers, return_exceptions=True)
