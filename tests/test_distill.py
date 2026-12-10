"""蒸馏：原话 → 事实。

这是"记忆系统"从能存到能用的那一步：没有它，facts 永远是空表，
模型只能看到最近几句原话，问"我住哪"只能靠上下文碰运气。
"""

from __future__ import annotations

import json
import time

import pytest

from app.memory.distill import Distiller, _extract_json
from tests.helpers import ScriptedLLM, group_msg

FACT_JSON = json.dumps(
    {
        "facts": [
            {
                "subject": "111",
                "subject_type": "person",
                "predicate": "住在",
                "object": "杭州",
                "text": "住在杭州",
                "tier": 3,
                "source_idx": 0,
                "confidence": 0.9,
            }
        ],
        "relations": [],
        "gist": "说了自己住哪、做什么",
    },
    ensure_ascii=False,
)


def add_message(mem, text: str, *, sender: str = "111", age: int = 600, chat_id: str = "group:1"):
    msg = group_msg(text, sender=sender, chat_id=chat_id)
    msg.event_at = time.time() - age
    return mem.remember(msg)


@pytest.fixture()
def distiller(mem, settings):
    llm = ScriptedLLM(FACT_JSON)
    return Distiller(mem, llm, settings), llm


@pytest.mark.asyncio
async def test_batch_creates_facts_and_gist(mem, db, distiller):
    d, llm = distiller
    ids = [
        add_message(mem, "我叫小林，在杭州上班"),
        add_message(mem, "最近在学吉他，练了两周"),
        add_message(mem, "周末一般在家待着"),
    ]

    stats = await d.run_once()

    assert stats.batches == 1
    assert stats.facts == 1
    assert stats.gists == 1
    assert len(llm.calls) == 1

    fact = db.query_one("SELECT * FROM facts WHERE subject_id = ?", ["111"])
    assert fact is not None
    assert fact["object"] == "杭州"
    assert fact["account_id"] == "default"

    assert db.scalar("SELECT COUNT(*) FROM gists", default=0) == 1
    assert db.scalar("SELECT COUNT(*) FROM episodes WHERE distilled = 0", default=0) == 0

    # 再跑一轮：没有新的了，不该再调模型
    stats2 = await d.run_once()
    assert stats2.batches == 0
    assert len(llm.calls) == 1

    # 检索时能看到这条事实
    context = mem.build_context(
        chat_id="group:1", sender_qq="111", account_id="default", text="我住哪"
    )
    assert "住在杭州" in context


@pytest.mark.asyncio
async def test_short_messages_skipped_without_model(mem, db, distiller):
    d, llm = distiller
    add_message(mem, "嗯")
    add_message(mem, "好")

    stats = await d.run_once()

    assert stats.skipped == 2
    assert llm.calls == [], "太短的消息不该送模型"
    assert db.scalar("SELECT COUNT(*) FROM episodes WHERE distilled = 0", default=0) == 0


@pytest.mark.asyncio
async def test_bot_messages_are_not_distilled(mem, distiller):
    d, llm = distiller
    add_message(mem, "我叫小林，在杭州上班")
    add_message(mem, "我是机器人说的话，不该被抽成事实", sender="self")

    await d.run_once()

    prompt = llm.calls[0]["messages"][0]["content"]
    assert "QQ:111" in prompt
    assert "QQ:self" not in prompt


@pytest.mark.asyncio
async def test_bad_json_retries_then_gives_up(mem, db, settings):
    llm = ScriptedLLM("抱歉，我不太确定")
    d = Distiller(mem, llm, settings)
    add_message(mem, "我叫小林，在杭州上班")

    stats = await d.run_once()
    assert stats.failed == 1
    row = db.query_one("SELECT distilled, distill_attempts FROM episodes")
    assert row["distilled"] == 0
    assert row["distill_attempts"] == 1

    for _ in range(2):
        await d.run_once()

    row = db.query_one("SELECT distilled, distill_attempts FROM episodes")
    assert row["distill_attempts"] == 3

    # 三次都失败后不再捞它
    before = len(llm.calls)
    stats = await d.run_once()
    assert stats.batches == 0
    assert len(llm.calls) == before


@pytest.mark.asyncio
async def test_model_error_counts_as_failure(mem, db, settings):
    llm = ScriptedLLM(error=RuntimeError("网络炸了"))
    d = Distiller(mem, llm, settings)
    add_message(mem, "我叫小林，在杭州上班")

    stats = await d.run_once()

    assert stats.failed == 1
    assert db.scalar("SELECT distill_attempts FROM episodes", default=0) == 1


@pytest.mark.asyncio
async def test_code_fence_is_parsed(mem, db, settings):
    llm = ScriptedLLM("```json\n" + FACT_JSON + "\n```")
    d = Distiller(mem, llm, settings)
    add_message(mem, "我叫小林，在杭州上班")

    stats = await d.run_once()

    assert stats.facts == 1
    assert db.scalar("SELECT COUNT(*) FROM facts", default=0) == 1


def test_extract_json_tolerates_noise():
    assert _extract_json('好的：{"a": 1} 以上') == {"a": 1}
    assert _extract_json("没有 JSON") is None
    assert _extract_json("") is None


@pytest.mark.asyncio
async def test_distill_prioritizes_newest_chat_and_avoids_multi_account_fragmentation(mem, db, settings):
    """存在历史积压且多账号同群时，优先整批蒸最新会话，不被老积压卡死，也不切碎成 6 份。"""
    from app.models import ChatType, InboundMessage

    now = time.time()
    # 老积压（7 天前）
    for i in range(15):
        mem.remember(
            InboundMessage(
                account_id="acc1", chat_id="group:old", chat_type=ChatType.GROUP,
                group_id="old", sender_qq="111", sender_nick="旧人",
                text=f"七天前的历史消息编号{i}，很长一段聊天记录",
                event_at=now - 7 * 86400 + i,
            )
        )
    # 今天的新消息（2 个账号同群，各 12 条）
    for acc in ("acc1", "acc2"):
        for i in range(12):
            mem.remember(
                InboundMessage(
                    account_id=acc, chat_id="group:today", chat_type=ChatType.GROUP,
                    group_id="today", sender_qq="222", sender_nick="新人",
                    text=f"今天的新聊天记录第{i}条，应该优先生成摘要",
                    event_at=now - 300 + i,
                )
            )

    settings.set("memory.distill_batch", 12)
    llm = ScriptedLLM(FACT_JSON)
    d = Distiller(mem, llm, settings)

    stats = await d.run_once()
    # 一次只专注蒸一个账号的完整一批（12 条），不拆成 2 次小碎片调用
    assert stats.batches == 1
    assert stats.episodes == 12
    assert len(llm.calls) == 1
    prompt = llm.calls[0]["messages"][0]["content"]
    assert "今天的新聊天记录第0条" in prompt
    assert "今天的新聊天记录第11条" in prompt
    assert prompt.index("第0条") < prompt.index("第11条")
    # 最新的摘要 period_to 应该是今天的，不是 7 天前的
    latest_to = db.scalar("SELECT MAX(period_to) FROM gists", default=0)
    assert latest_to > now - 600


@pytest.mark.asyncio
async def test_sensitive_gist_dropped_and_refusal_filtered_from_recall(mem, db, settings):
    """方案 A+C：敏感/拒答/空洞摘要不入库，历史脏摘要和机器人拒答模板在召回时自动跳过。"""
    from app.memory.cortex import is_refusal_reply, is_sensitive_gist

    assert is_sensitive_gist("一段露骨的色情角色扮演对话，没有可长期记住的个人信息。") is True
    assert is_sensitive_gist("没有可长期记住的个人信息。") is True
    assert is_sensitive_gist("聊了周末去爬山和吃火锅的计划") is False
    assert is_refusal_reply("我无法继续生成露骨的性爱或色情角色扮演内容。") is True
    assert is_refusal_reply("嗯，我在。") is False

    bad_json = json.dumps(
        {
            "facts": [],
            "relations": [],
            "interests": [],
            "gist": "一段露骨的色情角色扮演对话，没有可长期记住的个人信息。",
        },
        ensure_ascii=False,
    )
    d = Distiller(mem, ScriptedLLM(bad_json), settings)
    add_message(mem, "这是一段用于测试摘要过滤的普通聊天记录")

    stats = await d.run_once()
    assert stats.batches == 1
    assert stats.gists == 0
    assert db.scalar("SELECT COUNT(*) FROM gists WHERE gone = 0", default=0) == 0
    assert db.scalar("SELECT COUNT(*) FROM episodes WHERE distilled = 0", default=0) == 0

    # 历史库中若已有脏摘要与机器人拒答模板原话，召回拼上下文时必须跳过
    mem.cortex.write_gist(
        "default", 1, time.time() - 60, time.time(),
        "群里在开黄腔和聊色情话题", chat_id="group:1",
    )
    mem.cortex.write_gist(
        "default", 1, time.time() - 30, time.time(),
        "聊了周末去爬山和吃火锅的计划", chat_id="group:1",
    )
    add_message(mem, "我无法继续生成露骨的性爱或色情角色扮演内容。", sender="self", age=10)
    add_message(mem, "周末一起去吃火锅吧", sender="111", age=5)

    ctx = mem.build_context(chat_id="group:1", sender_qq="111", account_id="default", text="周末干嘛")
    assert "色情" not in ctx
    assert "黄腔" not in ctx
    assert "我无法继续生成" not in ctx
    assert "爬山" in ctx

