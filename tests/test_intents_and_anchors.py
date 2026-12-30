"""Independent synthetic contracts. No benchmark documents, models or network required."""

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from engine.evidence.anchors import bind_proposals, hints, compact_span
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


@pytest.mark.parametrize("bad", ["标题", "乙", "", None, 44, ["甲"]])
def test_no_coordinate_escape(bad):
    rows = [({"text": "第一款 甲"}, "甲", "【标题】甲")]
    assert not bind_proposals([bad], rows)
    assert not bind_proposals(["甲", bad], rows)


def test_local_addresses_preserve_shared_competitors():
    rows = [({"text": x}, x, x) for x in ["中心限15日", "单位限15日"]]
    assert bind_proposals(["中心", "15日"], rows) == [("中心", rows[:1]), ("15日", rows)]
    text = "首次申请5日，续期10日"
    assert compact_span(text, 4, 6, 0, len(text)) == (4, 6)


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


def test_revision_vs_comparison_and_hard_reset_boundaries():
    model = IntentModel(None, [])
    assert model.predict("不是第三条，而是第四条").article == "第四条"
    assert not model.predict("第三条和第四条有哪些区别").article
    assert model.predict("先清理之前的聊天记忆").label == "reset"
    assert model.predict("不要清空上下文").label != "reset"
    assert model.predict("怎么清空上下文？").label != "reset"


def test_recover_prior_question_but_not_across_switch_or_reset():
    from engine.routing.history import prior_predicate
    from engine.memory.journal import DEFAULT

    snap = SimpleNamespace(turn=5, floor=1)
    cards = {2: {"project": "a"}, 3: {"project": "a"}, 4: {"project": "a"}}
    snap.get = cards.get

    def item(m, n):
        return {"turn": n, "project": "a", "substantive": n == 2}

    with patch("engine.routing.history.recall", item):
        assert prior_predicate(snap, "a", DEFAULT)["turn"] == 2
        snap.floor = 2
        assert prior_predicate(snap, "a", DEFAULT) is None
        snap.floor = 1
        cards[3]["project"] = "b"
        assert prior_predicate(snap, "a", DEFAULT) is None


def test_order_hints_never_reorder_the_user_or_accept_extra_demand():
    from engine.evidence.anchors import order_hints

    q = "在哪儿申请，谁负责复核，要多少天？"
    axes = ["谁负责复核", "要多少天"]
    assert order_hints(q, {}, axes) == axes
    assert order_hints(q, {}, axes[::-1]) == []
    assert order_hints(q, {}, axes + ["多少钱"]) == []
