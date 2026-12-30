"""Exercise ordinal namespaces using unrelated, invented workshop documents."""

from types import SimpleNamespace
from engine.routing.addresses import locate
from launch import application


def test_collections_are_independent():
    m = SimpleNamespace(
        positions={"black": (5, 3), "white": (4, 1)},
        latest=lambda p: {"project": p},
        get=lambda n: {"project": "black"} if n == 3 else None,
    )
    assert locate("第三轮里的第二条", m)[0] == "black"
    assert locate("最先点开的第一本文档中的第十条", m)[0] == "white"
    assert locate("请查看第2份", m)[0] == "black"
    assert locate("第二份文件", m)[0] == "black"
    assert locate("第九份文件的第八条", m)[0] == ""
    assert locate("第六轮的第十二条", m)[0] == ""
    assert locate("第六条第二项和第一个条件是什么", m) is None
    assert locate("帮我确认第一个申请人需要提交几份文件", m) is None


def test_reopening_does_not_move_a_document_and_reset_breaks_inheritance(tmp_path):
    names = ["蓝松区木工坊规程", "云帆区陶艺坊规程", "北潭区拓印坊规程"]
    for i, title in enumerate(names):
        (tmp_path / (title + ".txt")).write_text(
            f"第一条 本规程适用于{title[:3]}。\n第二条 参加培训须提前{i + 1}天报名。\n",
            encoding="utf8",
        )
    with application(source=tmp_path, temporary=True) as app:
        sid = None
        for title in [*names, names[0]]:
            run = app.agent.ask(title, session_id=sid)
            sid = run["session_id"]
        read = app.agent.ask("请切回第2份文件，第二条原文", session_id=sid)
        assert read["projects"] == [names[1]] and read["model_calls"] == 0
        assert "提前2天" in read["answer"]
        app.agent.ask("清空上下文", session_id=sid)
        closed = app.agent.ask("第一份文件第一条", session_id=sid)
        assert closed["status"] == "clarify" and not closed["citations"]
