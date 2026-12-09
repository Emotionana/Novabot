"""后台向量索引 worker：外部 embedding 服务恢复后自动补队列。"""

from __future__ import annotations

import asyncio
import logging

log = logging.getLogger(__name__)


class EmbeddingWorker:
    def __init__(self, memory, settings):
        self.memory = memory
        self.settings = settings
        self.vectors = memory.vectors

    async def run_forever(self, interval: float = 5.0) -> None:
        # 首次启动且外部模型还没有任何向量时，自动回填已有 facts/gists。
        try:
            if self.vectors.external():
                stats = self.vectors.stats()
                expected = int(self.memory.db.scalar(
                    "SELECT (SELECT COUNT(*) FROM facts WHERE gone=0) + "
                    "(SELECT COUNT(*) FROM gists WHERE gone=0)", default=0,
                ) or 0)
                if stats.get("jobs", 0) == 0 and stats.get("vectors", 0) < expected:
                    out = self.vectors.backfill()
                    log.info("向量回填已入队：%s", out)
        except Exception as e:  # noqa: BLE001
            log.warning("向量回填入队失败：%s", e)

        while True:
            try:
                if self.vectors.external():
                    out = await self.vectors.process_jobs(max_batches=16)
                    if out.get("done"):
                        log.info("向量索引补完 %s 条，失败 %s 条", out["done"], out["failed"])
                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("向量索引 worker 出错：%s", e)
                await asyncio.sleep(15)
