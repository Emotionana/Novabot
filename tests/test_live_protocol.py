"""弹幕长连协议：打包、半包、zlib 多包、事件归一。"""

from __future__ import annotations

import json
import struct
import zlib

from app.bililive import danmaku as D  # noqa: N812


def test_pack_unpack_roundtrip():
    raw = D.pack(D.OP_AUTH, '{"roomid":1}', ver=1)
    packets, rest = D.unpack(raw)
    assert rest == b""
    assert len(packets) == 1
    ver, op, body = packets[0]
    assert ver == 1 and op == D.OP_AUTH
    assert json.loads(body)["roomid"] == 1


def test_unpack_keeps_half_packet():
    raw = D.pack(D.OP_MESSAGE, b"hello")
    first, rest = D.unpack(raw[:10])
    assert first == []
    assert rest == raw[:10]
    packets, rest2 = D.unpack(rest + raw[10:])
    assert len(packets) == 1 and packets[0][2] == b"hello"
    assert rest2 == b""


def test_unpack_multiple_packets():
    raw = D.pack(D.OP_MESSAGE, b"a") + D.pack(D.OP_HEARTBEAT_REPLY, b"\x00\x00\x01\x00")
    packets, rest = D.unpack(raw)
    assert len(packets) == 2
    assert packets[1][1] == D.OP_HEARTBEAT_REPLY


def test_unpack_rejects_bad_header():
    bad = struct.pack(">IHHII", 20, 4, 1, 5, 1) + b"xxxx"  # header_len < 16
    packets, rest = D.unpack(bad)
    assert packets == [] and rest


def _danmu(text="你好", uid=42, uname="观众"):
    return {"cmd": "DANMU_MSG", "info": [[], text, [uid, uname]]}


def _wrap(ver, payload: bytes) -> bytes:
    return D.pack(D.OP_MESSAGE, payload, ver=ver)


def test_parse_danmaku():
    events = D.parse_raw(_wrap(1, json.dumps(_danmu()).encode()))
    assert events == [{"kind": "danmaku", "uid": "42", "uname": "观众", "text": "你好", "price": 0}]


def test_parse_zlib_multipack():
    inner = _wrap(1, json.dumps(_danmu("a")).encode()) + _wrap(1, json.dumps(_danmu("b")).encode())
    raw = D.pack(D.OP_MESSAGE, zlib.compress(inner), ver=2)
    events = D.parse_raw(raw)
    assert [e["text"] for e in events] == ["a", "b"]


def test_parse_gift_and_sc():
    gift = {"cmd": "SEND_GIFT", "data": {"uid": 7, "uname": "老板", "giftName": "辣条", "num": 3, "price": 100}}
    events = D.parse_raw(_wrap(1, json.dumps(gift).encode()))
    assert events[0]["kind"] == "gift"
    assert events[0]["price"] == 300
    assert "辣条×3" in events[0]["text"]

    sc = {"cmd": "SUPER_CHAT_MESSAGE", "data": {"uid": 8, "message": "加油", "price": 30,
                                                "user_info": {"uname": "舰长"}}}
    events = D.parse_raw(_wrap(1, json.dumps(sc).encode()))
    assert events[0]["kind"] == "sc" and events[0]["price"] == 30


def test_parse_interact_word():
    item = {"cmd": "INTERACT_WORD", "data": {"uid": 9, "uname": "路人", "msg_type": 1}}
    events = D.parse_raw(_wrap(1, json.dumps(item).encode()))
    assert events[0]["kind"] == "enter"
    item["data"]["msg_type"] = 2
    assert D.parse_raw(_wrap(1, json.dumps(item).encode()))[0]["kind"] == "follow"


def test_parse_unknown_cmd_ignored():
    events = D.parse_raw(_wrap(1, json.dumps({"cmd": "ONLINE_RANK_COUNT"}).encode()))
    assert events == []


def test_parse_auth_reply():
    raw = D.pack(D.OP_AUTH_REPLY, json.dumps({"code": 0}).encode())
    assert D.parse_raw(raw) == [{"kind": "auth", "code": 0}]


def test_parse_heartbeat_reply():
    raw = D.pack(D.OP_HEARTBEAT_REPLY, (1234).to_bytes(4, "big"))
    assert D.parse_raw(raw) == [{"kind": "online", "online": 1234}]


def test_parse_garbage_body():
    assert D.parse_raw(_wrap(1, b"not json")) == []
