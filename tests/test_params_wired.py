"""参数接线门禁。

规则：注册一个参数，就必须有代码读它——否则界面上调了不生效，
用户（包括半年后的自己）会以为改了有用。

现在还有 70 个没接上（记忆/情绪/工具/语音这些模块还没通电）。
这份白名单**只许减不许增**：新加的参数没接线，测试直接失败。
"""

from __future__ import annotations

import pathlib
import re

from app.settings import all_params

APP_DIR = pathlib.Path(__file__).resolve().parent.parent / "app"

# 读参数的常见写法都要认：
#   settings.get("a.b") / st.get("a.b") / _setting(..., "a.b", ...) / _val("a.b", ...)
PATTERNS = (
    re.compile(r'(?:settings|st|auth_settings|acc_st)\.get\(\s*["\']([\w]+\.[\w.]+)["\']'),
    re.compile(r'(?:_setting|_val|_on)\(\s*(?:[^,]+,\s*)?["\']([\w]+\.[\w.]+)["\']'),
)

# 还没接线的参数。每接上一个就删一行；不接也行，但别再加新的。
KNOWN_UNWIRED = {
    "gateway.msg_buffer",
    "gateway.onebot_token",
    "gateway.onebot_url",
    "gateway.platform",
    "reply.min_gap_sec",
    "reply.max_per_min",
    "reply.owner_max_per_min",
    "security.danger_confirm",
    "tools.danger_confirm",
}


def _read_keys() -> set[str]:
    used: set[str] = set()
    for path in APP_DIR.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for pattern in PATTERNS:
            used |= set(pattern.findall(text))
    return used


def test_no_new_unwired_param():
    missing = sorted(set(all_params()) - _read_keys() - KNOWN_UNWIRED)
    assert not missing, f"这些参数没有任何代码读取，接上或从注册表删掉：{missing}"


def test_allowlist_has_no_ghosts():
    """白名单里不该留已经删掉的参数名。"""
    ghosts = sorted(KNOWN_UNWIRED - set(all_params()))
    assert not ghosts, f"白名单里有已经不存在的参数：{ghosts}"


def test_read_keys_are_registered():
    """代码里读的 key 必须已注册，否则 Settings.get 会抛 KeyError。"""
    unknown = sorted(_read_keys() - set(all_params()))
    assert not unknown, f"代码读了没注册的参数，运行时会 KeyError：{unknown}"


def test_newly_wired_params_take_effect(db, mem, settings):
    """抽验本轮新接线的关键参数确实在运行时生效。"""
    import asyncio

    from app.adapters.llm.base import Capabilities, Reply
    from app.core.pipeline import Pipeline
    from app.models import Fact
    from app.tools import ToolContext, tool_specs
    from tests.helpers import private_msg

    # 1. memory.vector_sim_threshold
    settings.set("memory.vector_sim_threshold", 0.95)
    mem.graph.vector_link("a1", "fact", "f1", "f2", 0.90)
    assert db.scalar("SELECT COUNT(*) FROM edges", default=0) == 0
    mem.graph.vector_link("a1", "fact", "f1", "f2", 0.96)
    assert db.scalar("SELECT COUNT(*) FROM edges", default=0) == 1

    # 2. memory.facts_limit
    for i in range(6):
        mem.cortex.write_fact(
            Fact(account_id="a1", subject_id="20001", predicate=f"p{i}", object=f"v{i}", text=f"事实{i}", confidence=0.9)
        )
    settings.set("memory.facts_limit", 2)
    ctx_small = mem.recaller.build_context(account_id="a1", chat_id="private:20001", sender_qq="20001", text="你好")
    assert len(ctx_small.facts) <= 2

    # 3. tools.lazy_select
    settings.set("tools.enabled", True)
    settings.set("tools.lazy_select", True)
    tctx = ToolContext(db=db, account_id="a1", chat_id="private:20001", person_qq="20001", is_owner=True)
    specs_note = tool_specs(tctx, settings, query="帮我记一下笔记")
    names_note = {s["function"]["name"] for s in specs_note}
    assert "add_note" in names_note and "send_file" not in names_note

    # 4. llm.top_p & debug.token_log
    class CapLLM:
        name = "cap"

        def __init__(self):
            self.seen_top_p = None

        def capabilities(self):
            return Capabilities(tools=False)

        async def chat(self, **kw):
            self.seen_top_p = kw.get("top_p")
            return Reply(text="ok")

    settings.set("llm.top_p", 0.75)
    settings.set("debug.token_log", False)
    settings.set("reply.cooldown_sec", 0)
    llm = CapLLM()
    pipe = Pipeline(settings=settings, memory=mem, llm=llm, owner_qq="10001")
    before_calls = len(pipe.meter._records)
    asyncio.run(pipe.handle(private_msg("测试")))
    assert llm.seen_top_p == 0.75
    assert len(pipe.meter._records) == before_calls
