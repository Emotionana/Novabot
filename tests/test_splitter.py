"""回复拆分：不固定回几句，按语义/长度自然拆。"""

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


def test_paragraphs_are_boundaries():
    parts = split_natural("第一段。\n\n第二段。", max_chars=42, max_parts=4)
    assert parts == ["第一段。", "第二段。"]


def test_explicit_separator_and_link_protection():
    assert split_natural("嗯|||知道了|||你先去", max_chars=42, max_parts=4) == ["嗯", "知道了", "你先去"]
    url = "看这个 https://example.com/a/b 很好。"
    assert split_natural(url, max_chars=42, max_parts=4) == [url]

def test_spaces_survive_line_boundaries():
    assert split_natural("hello world", max_chars=42, max_parts=4) == ["hello world"]
    assert split_natural("Hello\nworld", max_chars=42, max_parts=4) == ["Hello world"]
    assert split_natural("Hello\n世界", max_chars=42, max_parts=4) == ["Hello 世界"]
    assert split_natural("第一行 有空格", max_chars=42, max_parts=4) == ["第一行 有空格"]

