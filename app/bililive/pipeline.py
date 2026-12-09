"""弹幕回复流水线：合并窗口 → 打分 → 生成 → 分句 → TTS → 播放。

一条连接一个 Responder。默认只在有模型时生成；没有模型只回礼物类模板。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import deque

from .decide import Decider, blocked, pick_best
from .gen import LiveGenerator, split_sentences

log = logging.getLogger(__name__)

MAX_QUEUE = 20
REPLY_KINDS = ("danmaku", "gift", "sc", "guard", "enter", "follow")


class Responder:
    def __init__(self, hub, session):
        self.hub = hub
        self.session = session
        self.account_id = session.account_id
        self.cfg = hub.config(session.account_id)
        self.decider = Decider(self.cfg)
        self.gen = LiveGenerator(hub, session.account_id)
        self.queue: list[dict] = []
        self.latencies: deque[int] = deque(maxlen=50)
        self.replied = 0
        self.drafts = 0
        self.skipped = 0
        self.barged = 0
        self.last_reason = ""
        self.last_reply = ""
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._stop = False

    # ---------- 生命周期 ----------

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop = False
            self._task = asyncio.create_task(self._run(), name="live-responder")

    async def stop(self) -> None:
        self._stop = True
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    # ---------- 收弹幕 ----------

    def on_event(self, event: dict) -> None:
        kind = str(event.get("kind") or "")
        if kind not in REPLY_KINDS:
            return
        # 大额礼物 / 上舰 / SC 可以打断：清掉正在说的和待说的
        if (kind in ("sc", "guard") or (kind == "gift" and self.cfg.allow_interrupt == "any")) and self.cfg.allow_interrupt != "never":
            self.hub.audio.bus.clear()
            self.queue.clear()
            self.barged += 1
        if len(self.queue) >= MAX_QUEUE:
            # 队列满了丢最低分的，别越积越多
            self.queue.sort(key=lambda e: self.decider.score(e), reverse=True)
            self.queue = self.queue[: MAX_QUEUE - 1]
        self.queue.append(event)
        self._wake.set()

    # ---------- 主循环 ----------

    async def _run(self) -> None:
        while not self._stop:
            try:
                await self._wake.wait()
                self._wake.clear()
                await self._round()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("直播回复出错：%s", e)
                await asyncio.sleep(0.5)

    async def _round(self) -> None:
        if not self.queue:
            return
        if self.hub.muted(self.account_id):
            self.last_reason = "静音中"
            return
        # 设置可能中途改了，每轮重新读一次
        self.cfg = self.hub.config(self.account_id)
        self.decider.cfg = self.cfg
        first = self.queue.pop(0)
        delay = max(0, int(self.cfg.reply_delay_ms)) / 1000
        if delay:
            await asyncio.sleep(delay)
        batch = [first] + self.queue
        self.queue = []
        picked = pick_best(batch, self.decider)
        if picked is None:
            return

        decision = self.decider.decide(picked)
        if not decision.ok:
            self.skipped += 1
            self.last_reason = decision.reason
            log.debug("直播跳过弹幕：%s（%s）", picked.get("text"), decision.reason)
            return

        text = await self.gen.answer(picked)
        if not text:
            self.skipped += 1
            self.last_reason = "生成失败"
            return
        hit = blocked(text, self.cfg.block_words)
        if hit:
            self.skipped += 1
            self.last_reason = f"生成内容命中禁语：{hit}"
            return

        sentences = split_sentences(text, self.cfg.reply_max_chars)
        if not sentences:
            self.skipped += 1
            self.last_reason = "分句为空"
            return

        self.decider.record(picked)
        self.last_reply = "".join(sentences)

        if self.cfg.dry_run:
            self.drafts += 1
            self.hub.store.add_reply(
                self.account_id, self.session.id, danmaku_id=0,
                text=self.last_reply, status="draft",
            )
            return

        at = float(picked.get("at") or time.time())
        first_ms = None
        for index, sentence in enumerate(sentences):
            await self.hub.speaker.say(
                self.account_id, sentence, source="live",
                latency_ms=first_ms, count_reply=(index == 0),
            )
            if index == 0:
                first_ms = int((time.time() - at) * 1000)
                self.latencies.append(first_ms)
                self.replied += 1
        await self._after_speech(picked)

    async def _after_speech(self, event: dict) -> None:
        # 给下一个回复留一点缝，避免连着说
        await asyncio.sleep(0.3)

    # ---------- 指标 ----------

    def snapshot(self) -> dict:
        lat = sorted(self.latencies)
        p50 = lat[len(lat) // 2] if lat else 0
        p95 = lat[min(len(lat) - 1, int(len(lat) * 0.95))] if lat else 0
        return {
            "queued": len(self.queue),
            "replied": self.replied,
            "drafts": self.drafts,
            "skipped": self.skipped,
            "barged": self.barged,
            "p50_ms": p50,
            "p95_ms": p95,
            "last_ms": lat[-1] if self.latencies else 0,
            "last_reason": self.last_reason,
            "last_reply": self.last_reply,
            "llm": self.gen.available(),
        }
