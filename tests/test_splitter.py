"""回复拆分：尊重模型自然换行，超长再拆，合并时保留 \\n 断句。"""

from __future__ import annotations

from app.core.splitter import split_natural


def test_short_reply_stays_one_message():
    assert split_natural("收到。", max_chars=42, max_parts=4) == ["收到。"]
    assert split_natural("嗯。好。", max_chars=42, max_parts=4) == ["嗯。好。"]


def test_sentences_are_kept_whole_and_packed():
    two = split_natural("今天天气不错。我们出去散步吧。", max_chars=42, max_parts=4)
    assert two == ["今天天气不错。我们出去散步吧。"]

    sentence = "我今天去了趟超市，买了点水果，还顺便把快递拿了，回来的时候天已经黑了。"
    assert split_natural(sentence, max_chars=42, max_parts=4) == [sentence]

    very_long = "这是一句很长的话，" * 12 + "结束。"
    parts = split_natural(very_long, max_chars=42, max_parts=4)
    assert len(parts) >= 2
    assert "".join(parts) == very_long


def test_newlines_split_into_separate_messages():
    assert split_natural("第一段。\n\n第二段。", max_chars=42, max_parts=4) == ["第一段。", "第二段。"]
    assert split_natural("在呢在呢，喊我干嘛呀\n刚准备挑午饭吃呢", max_chars=38, max_parts=4) == [
        "在呢在呢，喊我干嘛呀",
        "刚准备挑午饭吃呢",
    ]
    assert split_natural("诶嘿，这波夸得也太顺口了吧\n那我也顺便蹭个可爱捏，快夸我", max_chars=38, max_parts=4) == [
        "诶嘿，这波夸得也太顺口了吧",
        "那我也顺便蹭个可爱捏，快夸我",
    ]
    assert split_natural("Hello\nworld", max_chars=42, max_parts=4) == ["Hello", "world"]


def test_merge_preserves_newline_break():
    # 超过 max_parts 合并时，用 \n 保留断句不粘连
    parts = split_natural("第一行呀\n第二行呀\n第三行呀\n第四行呀\n第五行呀", max_chars=38, max_parts=3)
    assert len(parts) == 3
    assert any("\n" in p for p in parts)
    assert "第一行呀第二行呀" not in "".join(parts)

    # max_parts=1 时英文/中文换行合并仍保留 \n，不拼成 Helloworld
    assert split_natural("Hello\nworld", max_chars=42, max_parts=1) == ["Hello\nworld"]
    # 极短碎片合并也保留 \n
    assert split_natural("嗯，我在\n好呀", max_chars=42, max_parts=4) == ["嗯，我在\n好呀"]


def test_explicit_separator_and_link_protection():
    assert split_natural("嗯|||知道了|||你先去", max_chars=42, max_parts=4) == ["嗯", "知道了", "你先去"]
    url = "看这个 https://example.com/a/b 很好。"
    assert split_natural(url, max_chars=42, max_parts=4) == [url]
    assert split_natural("第一行 有空格", max_chars=42, max_parts=4) == ["第一行 有空格"]
