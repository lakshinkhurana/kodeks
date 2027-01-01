import asyncio
import logging
import time
from collections import OrderedDict
from functools import partial

from anyio import to_thread

logger = logging.getLogger(__name__)


class ReviewQueue:
    def __init__(self, durable=None, evaluation=None):
        self.durable = durable
        self.evaluation = evaluation
        self.queue = asyncio.Queue(maxsize=100)
        self.active = set()
        self.recent = OrderedDict()
        self.stopping = False
        self.workers = []
        self.running = 0
        self.last_failure = None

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
        if self.queue.qsize() == 80:
            logger.warning("In-memory review queue has 80 waiting jobs")
        return True

    async def _worker(self):
        prefer_durable = True
        while True:
            if self.durable and not self.stopping and (prefer_durable or self.queue.empty()):
                try:
                    job = await to_thread.run_sync(self.durable.claim, abandon_on_cancel=True)
                except Exception as exc:
                    logger.warning("Could not claim durable review (%s)", type(exc).__name__)
                    job = None
                if job:
                    await self._run_durable(job)
                    prefer_durable = False
                    continue
            try:
                function, args, key = await asyncio.wait_for(self.queue.get(), timeout=2 if self.durable else None)
            except asyncio.TimeoutError:
                continue
            prefer_durable = True
            self.running += 1
            try:
                result = await to_thread.run_sync(function, *args, abandon_on_cancel=True)
                if key is not None and not getattr(result, "success", False) and not getattr(result, "skipped", False):
                    self.last_failure = time.monotonic()
                if key is not None and getattr(result, "success", False):
                    self.recent[key] = time.monotonic() + 300
                    while len(self.recent) > 1000:
                        self.recent.popitem(last=False)
            except Exception:
                if key is not None:
                    self.last_failure = time.monotonic()
                logger.exception("Background job failed")
            finally:
                self.running -= 1
                if key is not None:
                    self.active.discard(key)
                self.queue.task_done()

    async def _run_durable(self, job):
        from reviewer import process_pull_request_review

        async def renew():
            while True:
                await asyncio.sleep(60)
                try:
                    if not await to_thread.run_sync(self.durable.renew, job):
                        logger.error("Durable review lease lost")
                        return
                except Exception as exc:
                    logger.warning("Could not renew durable review lease (%s)", type(exc).__name__)

        heartbeat = asyncio.create_task(renew())
        self.running += 1
        result = None
        try:
            args = job["args"]
            repo_id = job.get("repo_id")
            if len(args) == 7:
                *args, repo_id = args
            process = partial(
                process_pull_request_review, *args, repo_id=repo_id, retry_transient=True,
                can_publish=partial(self.durable.renew, job),
                checkpoint=self.durable.checkpoint, evaluation=self.evaluation,
            )
            try:
                result = await to_thread.run_sync(process, abandon_on_cancel=True)
            except Exception as exc:
                logger.warning("Durable review failed (%s)", type(exc).__name__)
            await to_thread.run_sync(self.durable.finish, job, result, abandon_on_cancel=True)
        except Exception as exc:
            logger.warning("Could not persist durable review completion (%s)", type(exc).__name__)
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
            self.running -= 1

    async def stop(self):
        self.stopping = True

        async def drain():
            await self.queue.join()
            while self.running:
                await asyncio.sleep(.05)

        try:
            await asyncio.wait_for(drain(), timeout=10)
        except asyncio.TimeoutError:
            logger.warning("Background queue did not drain before shutdown: %d jobs pending",
                           self.queue.qsize() + self.running)
        for worker in self.workers:
            worker.cancel()
        await asyncio.gather(*self.workers, return_exceptions=True)
        if self.durable:
            self.durable.close()
