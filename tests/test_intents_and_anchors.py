"""Independent synthetic contracts. No benchmark documents, models or network required."""

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from engine.evidence.anchors import addresses, hints
from engine.models.reader import _answers
from engine.routing.intent import IntentModel
from launch import application
from zhangheng.profile import resolve_models


def test_no_profile_bypasses_config_and_does_not_mutate_options(tmp_path):
    file = tmp_path / "models.json"
    file.write_text("invalid", encoding="utf8")
    options = {"no_profile": True, "dense_path": "a"}
    assert resolve_models(options, tmp_path) == {"dense_path": "a"}
    assert "no_profile" in options
    with pytest.raises(ValueError):
        resolve_models({}, tmp_path)


@pytest.mark.parametrize(
    "data",
    [
        {"online": True},
        {"model_dir": "relative"},
        {"dense_path": "https://example.org"},
        {"dense_path": 123},
        [],
    ],
)
def test_model_profile_is_data_only(tmp_path, data):
    (tmp_path / "models.json").write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(ValueError):
        resolve_models({}, tmp_path)


def test_profile_rejects_incomplete_bundle_and_respects_overrides(tmp_path):
    root = tmp_path / "models"
    (root / "structure").mkdir(parents=True)
    with pytest.raises(ValueError):
        resolve_models({}, tmp_path)
    for x in ("condition", "rank", "other"):
        (root / x).mkdir()
    args = resolve_models({"reranker": root / "other"}, tmp_path)
    assert args == dict(
        structure_model=root / "structure", entity_model=root / "condition", reranker=root / "other"
    )
    (tmp_path / "models.json").write_text(
        json.dumps(dict(model_dir=str(root), dense_path=str(root / "dense"))), encoding="utf8"
    )
    assert resolve_models({"dense_path": "override"}, tmp_path)["dense_path"] == "override"
    assert resolve_models({"model_dir": root}, tmp_path)["reranker"] == root / "rank"


@pytest.mark.parametrize(
    "bad",
    [[True, "甲"], [0, "甲"], [3, "乙"], [2, "甲"], [1, "标题"], [1, ""], ["1", "甲"], [1, 12]],
)
def test_no_coordinate_escape(bad):
    records = [({"id": 3}, "甲", "【标题】甲"), ({"id": 8}, "乙", "乙")]
    assert not addresses([bad], records)
    assert not addresses([[1, "甲"], bad], records)


def test_anchor_schema_checks_types_and_preserves_shared_source():
    rows = [({"id": 5}, "中心应在受理后15日内发证", "中心应在受理后15日内发证")]
    obj = {"a": [[1, "中心"], [1, "15日内"]]}
    parsed = _answers("anchor", obj, "", [])
    assert addresses(parsed, rows) == [("中心", rows), ("15日内", rows)]
    for malformed in (
        {"a": [[1, 55]]},
        {"a": [[False, "中心"]]},
        {"a": ["中心"]},
        {"a": [], "other": []},
        [],
    ):
        assert _answers("anchor", malformed, "", []) is None


def test_ner_hints_cannot_inject_removed_text_or_unrelated_subjects():
    text = "船东应当在返港后申报，码头不必申报"
    row = dict(ner=[("SUBJECT", 0, 2), ("SUBJECT", 11, 13), ("TIME", 5, 8)], text=text)
    idx = SimpleNamespace(meta={42: row})
    records = [(dict(id=42, text=text), text[:10], text[:10])]
    assert hints("船东和码头是否均要申报", records, idx) == [[1, "船东"]]
    row["text"] = "已修改"
    assert not hints("船东呢", records, idx)


def test_semantic_intents_do_not_resolve_ambiguous_files():
    model = IntentModel(
        None, [dict(title="青原档案细则", project="a"), dict(title="青原档案细则", project="b")]
    )
    assert not model.predict("翻一下《青原档案细则》").project
    unique = IntentModel(None, [dict(title="青原档案细则", project="a")])
    for q in ["想瞧瞧《青原档案细则修订版》", "先别打开青原档案细则", "先打开青原档案细则2024年版"]:
        assert not unique.predict(q).project
    assert unique.predict("把第二百一十二条贴过来").article == "第二百一十二条"
    assert unique.predict("第六条谁负责办理").label == "ask"
    assert unique.predict("我想瞧瞧第四十三条是怎么写的").label == "article"


def test_local_intent_does_not_call_network_or_change_submitted_text(tmp_path):
    title = "春和校区物资归档办法"
    (tmp_path / (title + ".txt")).write_text(
        "第一章 一般要求\n第一条 材料由档案馆统一保管。\n第二条 年末应当核对库存。\n",
        encoding="utf8",
    )
    with (
        patch("engine.models.transport.HTTPSConnection", side_effect=AssertionError),
        application(source=tmp_path, temporary=True) as app,
    ):
        opened = app.agent.ask("我想看看《" + title + "》的大致内容")
        assert opened["intent"] == "overview"
        q = "把第二条贴过来"
        item = app.agent.ask(q, session_id=opened["session_id"])
        assert item["question"] == q and "核对库存" in item["answer"]
        assert "understand" in item["nodes"] and not item["model_calls"]
        assert item["citations"][0]["project"] == title
