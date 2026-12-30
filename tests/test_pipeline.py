"""TCP、协议帧和已核对战报样本的纯内存回归。"""

import json
import zlib
from datetime import UTC, datetime

import pytest

from stzb.capture.tshark import FIELDS, TsharkAdapter
from stzb.parser import parse_battle_message, parse_battle_messages
from stzb.protocol import FrameDecoder
from stzb.protocol.pipeline import MessagePipeline
from stzb.transport import TcpReassembler, TcpSegment, TcpStream


def test_tcp_reassembles_out_of_order_overlap_and_wraparound() -> None:
    stream = TcpStream("conn", "server_to_client", start_sequence=100)
    assert stream.feed(TcpSegment("conn", "server_to_client", 100, b"abcd"))[0].data == b"abcd"
    assert stream.feed(TcpSegment("conn", "server_to_client", 106, b"gh")) == ()
    recovered = stream.feed(TcpSegment("conn", "server_to_client", 104, b"efgh"))
    assert recovered[0].data == b"efgh"
    assert recovered[0].recovered_gap
    assert stream.feed(TcpSegment("conn", "server_to_client", 106, b"gh")) == ()

    wrapped = TcpStream("wrapped", "client_to_server", start_sequence=2**32 - 2)
    assert (
        wrapped.feed(TcpSegment("wrapped", "client_to_server", 2**32 - 2, b"ab"))[0].data == b"ab"
    )
    assert wrapped.feed(TcpSegment("wrapped", "client_to_server", 0, b"cd"))[0].data == b"cd"


def test_tcp_gap_is_not_emitted_as_application_bytes() -> None:
    reassembler = TcpReassembler(max_streams=1)
    reassembler.feed(TcpSegment("c", "server_to_client", 9, syn=True))
    assert reassembler.feed(TcpSegment("c", "server_to_client", 10, b"ok"))[0].data == b"ok"
    assert reassembler.feed(TcpSegment("c", "server_to_client", 14, b"bad")) == ()
    pending = reassembler.close("c", "server_to_client")
    assert pending is not None
    assert not pending[0].complete
    assert pending[0].data == b""


def test_frame_decoder_handles_split_frames_multiple_frames_and_compression() -> None:
    direct_payload = json.dumps({"battle_id": 3104194}, separators=(",", ":")).encode()
    compressed_json = json.dumps({"message": "battle"}, separators=(",", ":")).encode()
    compressed_payload = b"H" * 13 + zlib.compress(compressed_json)
    wire = (
        len(direct_payload).to_bytes(4, "big")
        + direct_payload
        + len(compressed_payload).to_bytes(4, "big")
        + compressed_payload
    )
    decoder = FrameDecoder()
    assert decoder.feed(wire[:5]) == ()
    frames = decoder.feed(wire[5:])
    assert [frame.decode_status for frame in frames] == ["decoded", "decoded"]
    assert frames[0].json_value["battle_id"] == 3104194
    assert frames[1].compression_offset == 17


def test_frame_decoder_stops_after_bad_length_until_reliable_reset() -> None:
    decoder = FrameDecoder(max_frame_size=32)
    assert decoder.feed((999).to_bytes(4, "big")) == ()
    assert decoder.desynchronized
    assert decoder.issues[-1].code == "invalid_length"
    assert decoder.feed(b"\x00\x00\x00\x04{}") == ()
    decoder.reset()
    assert decoder.feed((2).to_bytes(4, "big") + b"{}")[0].json_value == {}


def test_message_pipeline_reassembles_before_decoding_frames() -> None:
    payload = json.dumps({"battle_id": "17"}, separators=(",", ":")).encode()
    wire = len(payload).to_bytes(4, "big") + payload
    pipeline = MessagePipeline()
    pipeline.feed(TcpSegment("c", "server_to_client", 9, syn=True))
    assert pipeline.feed(TcpSegment("c", "server_to_client", 10, wire[:3])) == ()
    messages = pipeline.feed(TcpSegment("c", "server_to_client", 13, wire[3:]))
    assert len(messages) == 1
    assert messages[0].frame.json_value == {"battle_id": "17"}


def test_battle_parser_preserves_unknown_values_and_confirmed_sample_statistics() -> None:
    result = parse_battle_message(
        {
            "battle_id": 3104194,
            "attack_all_hero_info": (
                "100794,36,8448,8448,0;100771,36,8420,8131,0;100474,36,8708,8242,18;"
            ),
            "defend_all_hero_info": (
                "102010,28,6600,0,2673;100148,28,6600,0,3757;102007,28,6600,0,2614;"
            ),
            "all_skill_info": (
                "1,200269,10,200816,3,200982,1;2,200246,10,200228,8,200241,1;"
                "3,200685,10,200767,3,200847,1;4,200710,7,200644,7,200728,7;"
                "5,200633,7,200819,7,200786,7;6,200713,7,200210,7,0,0;"
            ),
            "report": (
                "4b1,[[0,0],[200269,61,[1,9490],[1,3066]],[200816,5,[],[]],[200982,4,[1,4838],[]]]"
            ),
        }
    )
    assert result.status == "partial"
    assert result.battle_key == "3104194"
    assert result.sides["attack"][0].hero_ref == "100794"
    assert result.sides["attack"][0].hero_level == 36
    assert [hero.position_no for hero in result.sides["attack"]] == [1, 2, 3]
    # 双方列表都按大营→前锋排列，展示位置号保持原序（大营在前）。
    assert [hero.position_no for hero in result.sides["defend"]] == [1, 2, 3]
    assert result.sides["defend"][0].position_status == "confirmed"
    # 守方组4~6 镜像：组6→首位（大营），其第 3 槽「0,0」保持 unknown。
    assert result.sides["defend"][0].skills[2].slot_status == "unknown"
    first = result.stats[0]
    assert (first.skill_ref, first.activation_count, first.damage_amount, first.rescue_amount) == (
        "200269",
        61,
        9490,
        3066,
    )
    assert result.stats[1].damage_amount is None
    assert result.stats[1].stat_status == "partial"


def test_battle_parser_does_not_create_business_data_for_unknown_message() -> None:
    result = parse_battle_message({"battle_id": "42", "report": "not-a-verified-report"})
    assert result.status == "ignored"
    assert result.stats == ()
    ignored = parse_battle_message({"foo": "bar"})
    assert ignored.status == "ignored"


def test_battle_parser_extracts_round_stats_from_replay_report() -> None:
    # 详情回放消息实测形态（battle_id 6439236，2026-11-28 抓包核对）：
    # 只有 battle_id 与 # 分节的 report 文本，内嵌逐回合 4bN 统计，
    # 数组形状与独立 4b1 相同；每回合首项形如 [1,587]，含义未核对。
    result = parse_battle_message(
        {
            "battle_id": "6439236",
            "report": (
                "3r0,0#0e1,100034#5p1,31,9100,200034,10#"
                "4b1,[[1,587],[200034,1,[],[]],[200979,5,[1,8330],[]]]#"
                "4b2,[[6,2091],[200985,1,[],[]],[200201,1,[],[]]]#"
                "4b3,[[7,1972],[200990,28,[3,2470],[3,1269]],[200261,1,[],[3,2888]]]#"
                "hia67sj0uc4b2x0rd8kof0c"
            ),
        }
    )
    assert result.status == "partial"
    assert result.warnings == ("4b_summary_item_unverified",)
    assert result.message_kind == "detail"
    assert result.detail_present
    assert not result.configuration_present
    assert [
        (
            stat.stat_key,
            stat.skill_ref,
            stat.activation_count,
            stat.damage_amount,
            stat.rescue_amount,
        )
        for stat in result.stats
    ] == [
        ("200034#1", "200034", 1, None, None),
        ("200979#1", "200979", 5, 8330, None),
        ("200985#2", "200985", 1, None, None),
        ("200201#2", "200201", 1, None, None),
        ("200990#3", "200990", 28, 2470, 1269),
        ("200261#3", "200261", 1, None, 2888),
    ]
    assert result.stats[4].stat_status == "verified"


def test_observed_array_envelope_extracts_all_configurations_and_single_detail() -> None:
    # 实时观察到的封装结构；内容为合成字段，不包含真实账号或战报。
    configurations = [
        {"battle_id": str(index), "attack_all_hero_info": "100794,36;"} for index in range(1, 9)
    ]
    results = parse_battle_messages(["synthetic-envelope", configurations, None])
    assert [item.battle_key for item in results] == [str(index) for index in range(1, 9)]
    assert all(item.configuration_present for item in results)
    detail = {"battle_id": "1", "report": "4b1,[[200269,61,[1,9490],[1,3066]]]"}
    result = parse_battle_messages(["synthetic-envelope", detail, None])[0]
    assert result.detail_present
    assert result.stats[0].damage_amount == 9490
    assert parse_battle_messages(detail)[0] == result


def test_incremental_list_envelope_extracts_first_element_of_each_item() -> None:
    # 同盟战报列表增量帧实测形状（2026-11-28 抓包核对）：
    # 每项是 [战报配置, int, int, int, int]，只取首元素；其余整数含义未核对，不使用。
    configurations = [
        [
            {"battle_id": str(1000 + index), "attack_all_hero_info": "100794,36;"},
            0,
            1795844848,
            1,
            1,
        ]
        for index in range(3)
    ]  # noqa: E501
    results = parse_battle_messages(configurations)
    assert [item.battle_key for item in results] == ["1000", "1001", "1002"]
    assert all(item.configuration_present for item in results)


def test_battle_parser_accepts_empty_defend_side_without_spurious_warnings() -> None:
    # 同盟列表中的 NPC 守军条目 defend_all_hero_info/all_skill_info 是空串
    # （battle_id 6423033/6423039，2026-11-28 实测），不应触发 defend_hero_0_invalid。
    result = parse_battle_message(
        {
            "battle_id": "6423033",
            "attack_all_hero_info": (
                "100794,41,9100,9100,0;100771,41,9100,9100,0;100474,41,9285,9285,0;"
            ),
            "defend_all_hero_info": "",
            "all_skill_info": "",
        }
    )
    assert result.status == "parsed"
    assert result.warnings == ()
    assert result.configuration_present
    assert len(result.sides["attack"]) == 3
    assert result.sides["defend"] == ()


def test_frame_decoder_accepts_full_alliance_list_frame_above_legacy_node_budget() -> None:
    # 完整同盟战报列表实测压缩后约 97KB，解压后节点数超过旧默认 10 万导致整帧被丢
    # （error_code=json_node_limit，2026-11-28），上限放宽到 100 万。
    item = {f"k{index:02d}": 0 for index in range(30)}
    body = json.dumps([item] * 3000, separators=(",", ":")).encode()
    nodes = sum(body.count(byte) for byte in (44, 58, 91, 123))
    assert nodes > 100000
    payload = b"H" * 13 + zlib.compress(body)
    decoder = FrameDecoder()
    frames = decoder.feed(len(payload).to_bytes(4, "big") + payload)
    assert [frame.decode_status for frame in frames] == ["decoded"]
    assert len(frames[0].json_value) == 3000


def test_envelope_extraction_is_bounded_and_does_not_search_arbitrary_nested_data() -> None:
    value = {"battle_id": "001", "attack_all_hero_info": "100794,36;"}
    assert parse_battle_messages([value, None, None]) == ()
    assert parse_battle_messages(["synthetic", {"nested": value}, None])[0].status == "ignored"
    mixed = parse_battle_messages(["synthetic", [None, value], None])
    # None 等非条目项被静默跳过，不产生业务数据。
    assert [item.status for item in mixed] == ["parsed"]
    oversized = parse_battle_messages(["synthetic", [value] * 1001, None])
    assert len(oversized) == 1
    assert oversized[0].status == "error"
    assert oversized[0].warnings == ("battle_batch_limit",)


def _wire(payload: bytes) -> bytes:
    return len(payload).to_bytes(4, "big") + payload


def test_pending_intervals_are_not_lost_and_zero_bytes_are_compared() -> None:
    stream = TcpStream("c", "server_to_client", start_sequence=100)
    assert stream.feed(TcpSegment("c", "server_to_client", 104, b"\x00f")) == ()
    assert stream.feed(TcpSegment("c", "server_to_client", 108, b"ij")) == ()
    output = stream.feed(TcpSegment("c", "server_to_client", 100, b"abcd"))
    assert output[0].data == b"abcd\x00f"
    assert stream.feed(TcpSegment("c", "server_to_client", 106, b"gh"))[0].data == b"ghij"
    conflict = stream.feed(TcpSegment("c", "server_to_client", 104, b"Xf"))
    assert conflict[0].error_code == "tcp_overlap_conflict"
    assert stream.closed


def test_midstream_fin_gap_reconnect_and_stream_limit_are_explicit() -> None:
    pipeline = MessagePipeline(max_streams=1)
    wire = _wire(b'{"battle_id":1}')
    assert pipeline.feed(TcpSegment("c", "server_to_client", 100, wire)) == ()
    assert pipeline.take_issues()[0].code == "midstream_connection"
    pipeline.feed(TcpSegment("c", "server_to_client", 99, syn=True))
    assert pipeline.feed(TcpSegment("c", "server_to_client", 100, wire, fin=True))[
        0
    ].frame.json_value
    pipeline.feed(TcpSegment("other", "server_to_client", 1, syn=True))
    assert pipeline.take_issues()[0].code == "tcp_stream_limit"
    pipeline.expire(float("inf"))
    pipeline.feed(TcpSegment("other", "server_to_client", 1, syn=True))
    pipeline.feed(TcpSegment("other", "server_to_client", 6, b"later", fin=True))
    pipeline.finish()
    assert any(issue.code == "tcp_gap" for issue in pipeline.take_issues())


def test_rst_truncated_frame_and_new_syn_do_not_reuse_old_bytes() -> None:
    pipeline = MessagePipeline()
    pipeline.feed(TcpSegment("c", "server_to_client", 99, syn=True))
    pipeline.feed(TcpSegment("c", "server_to_client", 100, _wire(b'{"a":1}')[:5]))
    pipeline.feed(TcpSegment("c", "server_to_client", 105, rst=True))
    assert {i.code for i in pipeline.take_issues()} == {"connection_reset", "truncated_frame"}
    pipeline.feed(TcpSegment("c", "server_to_client", 199, syn=True))
    messages = pipeline.feed(TcpSegment("c", "server_to_client", 200, _wire(b'{"b":2}')))
    assert messages[0].frame.json_value == {"b": 2}


@pytest.mark.parametrize(
    "payload,code",
    [
        (b'{"a":', "invalid_json"),
        (b'{"a":NaN}', "nonfinite_number"),
        (b'{"a":1e999}', "nonfinite_number"),
        (b'{"a":1,"a":2}', "duplicate_key"),
        (b'{"a":[[[0]]]}', "json_depth_limit"),
        (b"H" * 13 + zlib.compress(b'{"a":1}')[:-2], "compressed_frame_invalid"),
        (b"H" * 13 + zlib.compress(b'{"a":"' + b"x" * 512 + b'"}'), "decompressed_size_limit"),
    ],
)
def test_decoder_rejects_invalid_and_excessive_data(payload: bytes, code: str) -> None:
    decoder = FrameDecoder(max_json_depth=3, max_decompressed_size=128)
    result = decoder.feed(_wire(payload))
    assert result[0].decode_status == "error"
    assert result[0].error_code == code


def test_decoder_unknown_and_large_coalesced_input_and_truncation() -> None:
    decoder = FrameDecoder(max_frame_size=32)
    assert len(decoder.feed(_wire(b'{"x":1}') * 20)) == 20
    assert decoder.feed(_wire(b"unknown"))[0].decode_status == "unknown"
    decoder.feed(b"\x00\x00")
    assert decoder.finish().code == "truncated_frame"


@pytest.mark.parametrize("battle_id", [True, -1, 1.5, {}, [], "1e4"])
def test_invalid_business_ids_cannot_generate_battles(battle_id: object) -> None:
    assert (
        parse_battle_message({"battle_id": battle_id, "attack_all_hero_info": "100794,36;"}).status
        == "ignored"
    )


def test_battle_parser_extracts_verified_side_identity() -> None:
    result = parse_battle_message(
        {
            "battle_id": "003104194",
            "attack_name": "玩家甲",
            "attack_union_name": "联盟壹",
            "attack_role_id": "478d743r10525",
            "attack_unionid": "u123456",
            # NPC 战报的防守方昵称为空字符串，属正常形态而非异常。
            "defend_name": "",
            "defend_union_name": "联盟贰",
            "npc": 1,
            "is_ai": 0,
            "attack_hero_type": "0,2,2,2,",
            "defend_hero_type": "32,23,22,0,",
            "attack_all_hero_info": (
                "100794,36,8448,8448,0;100771,36,8420,8131,0;100474,36,8708,8242,18;"
            ),
            "defend_all_hero_info": (
                "102010,28,6600,0,2673;100148,28,6600,0,3757;102007,28,6600,0,2614;"
            ),
        }
    )
    assert result.status == "parsed"
    attack = result.side_info["attack"]
    assert (attack.player_name, attack.alliance_name) == ("玩家甲", "联盟壹")
    assert (attack.player_ref, attack.alliance_ref) == ("478d743r10525", "u123456")
    defend = result.side_info["defend"]
    assert defend.player_name is None
    assert defend.alliance_name == "联盟贰"
    assert result.raw_fields["npc"] == 1
    assert result.raw_fields["is_ai"] == 0
    # *_hero_type 已解码为出战兵种编码（2026-11-29 抓包+用户核对）：原串仍留存备核对。
    assert result.raw_fields["attack_hero_type"] == "0,2,2,2,"
    assert result.raw_fields["defend_hero_type"] == "32,23,22,0,"
    # 攻方串 = [冗位, 大营, 中军, 前锋]；守方串镜像 = [前锋, 中军, 大营, 冗位]。
    assert [(h.hero_ref, h.troop_code) for h in result.sides["attack"]] == [
        ("100794", "2"),
        ("100771", "2"),
        ("100474", "2"),
    ]
    assert [(h.hero_ref, h.troop_code) for h in result.sides["defend"]] == [
        ("102010", "22"),
        ("100148", "23"),
        ("102007", "32"),
    ]
    # 字符串形式的 npc / 布尔 is_ai 不进入白名单。
    excluded = parse_battle_message(
        {
            "battle_id": "1",
            "attack_name": "甲",
            "npc": "1",
            "is_ai": True,
            "attack_all_hero_info": "100794,36;",
        }
    )
    assert "npc" not in excluded.raw_fields and "is_ai" not in excluded.raw_fields
    # 非字符串或超长 hero_type 原串不留存，也不给武将挂码并告警。
    invalid = parse_battle_message(
        {
            "battle_id": "1",
            "attack_hero_type": ["0", "2"],
            "defend_hero_type": "9" * 129,
            "attack_all_hero_info": "100794,36;",
        }
    )
    assert "attack_hero_type" not in invalid.raw_fields
    assert "defend_hero_type" not in invalid.raw_fields
    assert "attack_hero_type_invalid" in invalid.warnings
    assert "defend_hero_type_invalid" in invalid.warnings
    assert all(hero.troop_code is None for hero in invalid.sides["attack"])
    # 形状不符的字符串（值个数不对、带非数字）同样告警且不挂码。
    malformed = parse_battle_message(
        {
            "battle_id": "2",
            "attack_hero_type": "0,2,2,",
            "defend_hero_type": "1,x,3,0,",
            "attack_all_hero_info": "100794,36;",
            "defend_all_hero_info": "102010,28;",
        }
    )
    assert "attack_hero_type_invalid" in malformed.warnings
    assert "defend_hero_type_invalid" in malformed.warnings
    assert all(hero.troop_code is None for hero in malformed.sides["attack"])


def test_battle_parser_extracts_redness_from_advance_groups() -> None:
    # *_advance 与 *_hero_type 同布局（攻方 [冗位,大营,中军,前锋]、守方镜像），
    # 每组首值 = 进阶次数（2026-11-29 抓包 139 侧样本核对，已知样本张春华 5 红吻合）。
    result = parse_battle_message(
        {
            "battle_id": "1",
            "attack_all_hero_info": "130498,42,9200,0,0;100027,42,9200,0,0;100704,42,9200,0,0;",
            "defend_all_hero_info": "100683,41,8200,0,0;100029,41,9200,0,0;100030,41,8200,0,0;",
            "attack_advance": "0,0,0,0,0,0;1,1,1,0,0,0;2,1,1,0,0,0;3,1,1,0,0,0;",
            "defend_advance": "0,0,0,0,0,0;2,1,1,0,0,0;5,1,1,0,0,0;0,0,0,0,0,0;",
        }
    )
    assert result.status == "parsed"
    assert [(h.hero_ref, h.redness) for h in result.sides["attack"]] == [
        ("130498", 1),
        ("100027", 2),
        ("100704", 3),
    ]
    assert [(h.hero_ref, h.redness) for h in result.sides["defend"]] == [
        ("100683", 5),
        ("100029", 2),
        ("100030", 0),
    ]
    # 原串留存备核对与迁移回填。
    assert result.raw_fields["attack_advance"] == "0,0,0,0,0,0;1,1,1,0,0,0;2,1,1,0,0,0;3,1,1,0,0,0;"
    assert result.raw_fields["defend_advance"] == "0,0,0,0,0,0;2,1,1,0,0,0;5,1,1,0,0,0;0,0,0,0,0,0;"
    # 非 4 组、首值越界（>5）或非数字的形状告警且不挂值。
    invalid = parse_battle_message(
        {
            "battle_id": "2",
            "attack_all_hero_info": "130498,42;",
            "defend_all_hero_info": "100683,41;",
            "attack_advance": "0,0,0,0,0,0;1,1,1,0,0,0;",
            "defend_advance": "0,0,0,0,0,0;6,1,1,0,0,0;x,1,1,0,0,0;0,0,0,0,0,0;",
        }
    )
    assert "attack_advance_invalid" in invalid.warnings
    assert "defend_advance_invalid" in invalid.warnings
    assert all(hero.redness is None for hero in invalid.sides["attack"])
    assert all(hero.redness is None for hero in invalid.sides["defend"])
    # 字段缺省（旧战报）不告警、红度为空。
    absent = parse_battle_message({"battle_id": "3", "attack_all_hero_info": "130498,42;"})
    assert "attack_advance_invalid" not in absent.warnings
    assert absent.sides["attack"][0].redness is None


def test_battle_parser_extracts_treasure_from_gear_groups() -> None:
    # *_gear_info 与 *_hero_type 同布局（攻方 [冗位,大营,中军,前锋]、守方镜像），
    # 每组 3 值中首值 = 宝物 ID（2026-12-30 抓包 8 条消息核对，同玩家同武将跨消息零冲突）；
    # 字段前缀是 attacker_/defender_（与 *_force 同族），不是 attack_/defend_。
    result = parse_battle_message(
        {
            "battle_id": "12670652",
            "attack_all_hero_info": (
                "100494,41,9500,0,4282;100647,41,9300,0,3906;100023,41,9100,0,3813;"
            ),
            "defend_all_hero_info": (
                "100683,43,9300,5100,2759;100475,40,9000,0,3321;100449,40,9400,8600,0;"
            ),
            "attacker_gear_info": "0,0,0;1020,10,20301;1003,10,20405;1072,10,0;",
            "defender_gear_info": "1108,10,110603;1049,5,50103;1001,5,20402;0,0,0;",
        }
    )
    assert result.status == "parsed"
    assert [(h.hero_ref, h.treasure_ref) for h in result.sides["attack"]] == [
        ("100494", "1020"),
        ("100647", "1003"),
        ("100023", "1072"),
    ]
    assert [(h.hero_ref, h.treasure_ref) for h in result.sides["defend"]] == [
        ("100683", "1001"),
        ("100475", "1049"),
        ("100449", "1108"),
    ]
    # 后两值含义未核对，原样随武将 raw_fields 留存备核对。
    assert result.sides["attack"][0].raw_fields["gear_values"] == ["1020", "10", "20301"]
    # 原串留存备核对与迁移回填。
    assert result.raw_fields["attacker_gear_info"] == "0,0,0;1020,10,20301;1003,10,20405;1072,10,0;"
    assert (
        result.raw_fields["defender_gear_info"] == "1108,10,110603;1049,5,50103;1001,5,20402;0,0,0;"
    )
    # 非 4 组、值个数不对或非数字的形状告警且不挂 ID。
    invalid = parse_battle_message(
        {
            "battle_id": "1",
            "attack_all_hero_info": "100494,41;",
            "defend_all_hero_info": "100683,43;",
            "attacker_gear_info": "0,0,0;1020,10,20301;",
            "defender_gear_info": "1108,10;x,5,50103;1001,5,20402;0,0,0;",
        }
    )
    assert "attacker_gear_info_invalid" in invalid.warnings
    assert "defender_gear_info_invalid" in invalid.warnings
    assert all(hero.treasure_ref is None for hero in invalid.sides["attack"])
    assert all(hero.treasure_ref is None for hero in invalid.sides["defend"])
    # 全 0 组（NPC / 未佩戴宝物）不挂 ID。
    absent = parse_battle_message(
        {
            "battle_id": "2",
            "attack_all_hero_info": "100494,41;",
            "defend_all_hero_info": "100683,43;",
            "attacker_gear_info": "0,0,0;0,0,0;0,0,0;0,0,0;",
            "defender_gear_info": "0,0,0;0,0,0;0,0,0;0,0,0;",
        }
    )
    assert "gear_info_invalid" not in "".join(absent.warnings)
    assert all(hero.treasure_ref is None for hero in absent.sides["attack"])
    assert all(hero.treasure_ref is None for hero in absent.sides["defend"])


def test_battle_parser_accepts_numeric_unionid_and_empty_npc_identity() -> None:
    # 详情消息实测形态：同盟 ID 是纯数字整数，NPC 的 role_id 是空字符串。
    result = parse_battle_message(
        {
            "battle_id": "6423825",
            "attack_unionid": 1009,
            "defend_unionid": 1006,
            "attack_role_id": "3z4yhao306986",
            "defend_role_id": "",
            "attack_all_hero_info": "100794,36,100,100,0;",
        }
    )
    assert result.status == "parsed"
    assert result.warnings == ()
    assert result.side_info["attack"].alliance_ref == "1009"
    assert result.side_info["defend"].alliance_ref == "1006"
    assert result.side_info["defend"].player_ref is None


def test_battle_parser_flags_invalid_identity_values() -> None:
    result = parse_battle_message(
        {
            "battle_id": "42",
            "attack_name": ["不是字符串"],
            "defend_name": "长" * 129,
            "attack_role_id": "bad id!",
            "attack_unionid": "x" * 65,
            "attack_all_hero_info": "100794,36;",
        }
    )
    assert result.status == "partial"
    assert {
        "attack_name_invalid",
        "defend_name_invalid",
        "attack_role_id_invalid",
        "attack_unionid_invalid",
    } <= set(result.warnings)
    assert result.side_info == {}


def test_battle_parser_keeps_identity_in_detail_messages() -> None:
    result = parse_battle_message(
        {
            "battle_id": "1",
            "attack_name": "玩家乙",
            "report": "4b1,[[200269,61,[1,9490],[1,3066]]]",
        }
    )
    assert result.message_kind == "detail"
    assert result.detail_present
    assert result.side_info["attack"].player_name == "玩家乙"
    assert result.side_info["attack"].alliance_name is None
    assert "defend" not in result.side_info


def test_parser_does_not_infer_unknown_metrics_positions_or_invalid_slots() -> None:
    result = parse_battle_message(
        {
            "battle_id": "00042",
            "attack_all_hero_info": "100794,36;",
            "all_skill_info": "1,200269,10,0,0,0,0;",
            "report": "4b1,[[200269,0,[9,999],[]]]",
        }
    )
    assert result.battle_key == "00042"
    assert result.sides["attack"][0].position_status == "unknown"
    assert result.sides["attack"][0].skills[1].slot_status == "unknown"
    assert result.stats[0].activation_count == 0
    assert result.stats[0].damage_amount is None
    assert result.stats[0].rescue_amount is None


def test_defend_roster_keeps_camp_first_order_without_confirming() -> None:
    # 双方武将列表都按大营→前锋排列（2026-11-28 经用户在游戏内核对），
    # 非样本阵容展示位置号保持原序，position_status 仍为 unknown。
    result = parse_battle_message(
        {
            "battle_id": "00043",
            "attack_all_hero_info": "900001,41;900002,41;900003,41;",
            "defend_all_hero_info": "900004,41;900005,41;900006,41;",
            "all_skill_info": "1,200269,10,0,0,0,0;4,200710,7,0,0,200728,7;6,200633,7,0,0,0,0;",
        }
    )
    assert [hero.position_no for hero in result.sides["attack"]] == [1, 2, 3]
    assert [hero.position_no for hero in result.sides["defend"]] == [1, 2, 3]
    assert all(hero.position_status == "unknown" for hero in result.sides["defend"])
    assert result.sides["defend"][0].raw_fields["position_mapping_version"] == "roster-camp-first-1"
    # 守方战法组按全局槽位镜像：组4属于末位（前锋），组6属于首位（大营）。
    assert result.sides["defend"][2].skills[0].slot_status == "configured"
    assert result.sides["defend"][0].skills[0].slot_status == "configured"
    assert result.warnings == ()


def test_alliance_list_empty_slots_parse_without_spurious_warnings() -> None:
    # 同盟战报列表的实测形态：未上阵槽位是全 0 组，未上阵战法组全 0，消息不含 report。
    result = parse_battle_message(
        {
            "battle_id": "3105001",
            "attack_all_hero_info": "100807,35,100,100,0;100653,20,100,100,0;0,0,0,0,0;",
            "defend_all_hero_info": "0,0,0,0,0;102010,28,6600,0,2673;102007,28,6600,0,2614;",
            "all_skill_info": (
                "1,200269,10,200816,3,200982,1;2,0,0,0,0,0,0;3,0,0,0,0,0,0;"
                "4,0,0,0,0,0,0;5,200710,7,0,0,200728,7;6,0,0,0,0,0,0;"
            ),
        }
    )
    assert result.status == "parsed"
    assert result.warnings == ()
    assert [hero.hero_ref for hero in result.sides["attack"]] == ["100807", "100653"]
    assert [hero.hero_ref for hero in result.sides["defend"]] == ["102010", "102007"]
    assert result.sides["attack"][0].skills[0].slot_status == "configured"
    assert result.sides["attack"][1].skills[0].slot_status == "unknown"
    # 守方镜像：组5→102010（第2位），组4→102007（第3位），组6 全0 对应缺失首位静默跳过。
    assert result.sides["defend"][0].skills[0].slot_status == "configured"
    assert result.sides["defend"][1].skills[1].slot_status == "unknown"
    assert result.configuration_present
    assert not result.detail_present


def test_skill_group_with_real_refs_on_absent_hero_stays_flagged() -> None:
    result = parse_battle_message(
        {
            "battle_id": "3105002",
            "attack_all_hero_info": "100794,36,100,100,0;",
            "all_skill_info": "1,200269,10,200816,3,200982,1;2,200246,10,200228,8,200241,1;",
        }
    )
    assert result.status == "partial"
    assert "skill_group_without_hero" in result.warnings


def test_non_all_zero_invalid_hero_group_still_warns() -> None:
    result = parse_battle_message(
        {
            "battle_id": "3105003",
            "attack_all_hero_info": "100794,36,100,100,0;0,36,100,100,0;",
        }
    )
    assert result.status == "partial"
    assert "attack_hero_1_invalid" in result.warnings
    assert [hero.hero_ref for hero in result.sides["attack"]] == ["100794"]


def test_adapter_uses_handshake_direction_ipv6_and_raw_sequence() -> None:
    adapter = TsharkAdapter()
    moment = datetime.now(UTC)
    values = {
        "frame.number": "1",
        "frame.time_epoch": "1",
        "tcp.stream": "0",
        "tcp.srcport": "1234",
        "tcp.dstport": "10000",
        "tcp.seq_raw": str(2**32 - 2),
        "tcp.flags.syn": "1",
        "tcp.flags.ack": "0",
        "ipv6.src": "::1",
        "ipv6.dst": "::2",
        "tcp.len": "0",
    }
    first = adapter.parse([values.get(key, "") for key in FIELDS], moment)
    assert first.segment.direction == "client_to_server"
    assert first.segment.sequence == 2**32 - 2
    values.update(
        {
            "ipv6.src": "::2",
            "ipv6.dst": "::1",
            "tcp.srcport": "10000",
            "tcp.dstport": "1234",
            "tcp.flags.ack": "1",
            "tcp.seq_raw": "500",
        }
    )
    second = adapter.parse([values.get(key, "") for key in FIELDS], moment)
    assert second.segment.direction == "server_to_client"
    assert second.segment.connection_key == first.segment.connection_key
    assert "::" not in second.segment.connection_key
    values.update({"tcp.flags.syn": "0", "tcp.payload": "00:01", "tcp.len": "3"})
    assert (
        adapter.parse([values.get(key, "") for key in FIELDS], moment).error_code
        == "tcp_payload_truncated"
    )
