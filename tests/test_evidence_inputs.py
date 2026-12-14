import io
import os
from types import SimpleNamespace

import pytest


pytestmark = pytest.mark.skipif(
    os.environ.get("HWISHAI_APP_ROLE") == "client",
    reason="TOF and 16S matching run in vendor mode",
)

_TOY_SEQUENCE = "ACGT" * 16


@pytest.mark.parametrize(
    "request_kwargs",
    [
        {"data": {"sequence": f"\ufeff>demo example\r\n{_TOY_SEQUENCE[:32].lower()}\r\n{_TOY_SEQUENCE[32:]}\r\n"}},
        {"json": {"sequence": f"{_TOY_SEQUENCE[:32]}\n{_TOY_SEQUENCE[32:].lower()}"}},
    ],
)
def test_16s_matches_and_returns_sequence_without_fasta_title(super_client, monkeypatch, request_kwargs):
    from app.routes import maldi_matching

    monkeypatch.setattr(maldi_matching, "_get_16s_references", lambda: [{
        "reference_id": 1,
        "strain_id": 1,
        "strain_name": "QA fixture",
        "scientific_name": "QA fixture",
        "sequence": _TOY_SEQUENCE,
    }])
    received_queries = []

    def fake_matcher(_junk, query, _reference):
        received_queries.append(query)
        return SimpleNamespace(ratio=lambda: 1.0, find_longest_match=lambda *_args: SimpleNamespace(size=len(query)))

    monkeypatch.setattr(maldi_matching, "SequenceMatcher", fake_matcher)

    payload = super_client.post("/api/16s/match", **request_kwargs).get_json()

    assert payload["success"] is True
    assert received_queries == [_TOY_SEQUENCE]
    assert payload["query_info"]["length"] == len(_TOY_SEQUENCE)
    assert payload["query_info"]["sequence"] == _TOY_SEQUENCE
    assert payload["candidates"][0]["query_length"] == len(_TOY_SEQUENCE)


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (">demo\n", "请输入"),
        (f">first\n{_TOY_SEQUENCE}\n>second\n{_TOY_SEQUENCE}", "一条 FASTA"),
        (f">\n{_TOY_SEQUENCE}", "标题不能为空"),
        (f"{_TOY_SEQUENCE}!", "无效字符"),
        (["invalid input type"], "必须是文本"),
    ],
)
def test_16s_rejects_invalid_input_before_using_references(super_client, monkeypatch, raw, message):
    from app.routes import maldi_matching

    monkeypatch.setattr(
        maldi_matching, "_get_16s_references",
        lambda: pytest.fail("Invalid query reached the reference lookup"),
    )
    payload = super_client.post("/api/16s/match", json={"sequence": raw}).get_json()

    assert payload["success"] is False
    assert message in payload["message"]


def test_tof_accepts_exact_limit_and_rejects_one_extra_byte(super_client, monkeypatch):
    from app.routes import maldi_matching

    parsed_sizes = []

    def fake_parser(content):
        parsed_sizes.append(len(content))
        return {"peaks": []}

    monkeypatch.setattr(maldi_matching, "parse_maldi_txt_from_bytes", fake_parser)
    limit = 2 * 1024 * 1024

    def upload(size):
        return super_client.post("/api/maldi/match", data={"file": (io.BytesIO(b"x" * size), "toy.txt")}).get_json()

    assert "没有有效的峰数据" in upload(limit)["message"]
    assert "上限 2 MB" in upload(limit + 1)["message"]
    assert parsed_sizes == [limit]
