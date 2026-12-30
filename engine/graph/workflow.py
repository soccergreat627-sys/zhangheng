"""Nodes and edges for the single production LangGraph."""

from time import perf_counter

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from engine.evidence import coverage as coverage_checks
from engine.evidence.decisions import publish as publish_answer
from engine.evidence.inference import attribute as extract_evidence
from engine.evidence.inference import reconcile, validate
from engine.graph.nodes import commit, gather, partition
from engine.graph.opening import _active, _answer, _overview, intake, remember
from engine.graph.publishing import verify as verify_answer
from engine.graph.state import Context, State
from engine.retrieval.expansion import expand
from engine.routing.intent import understand


def publish(s, rt):
    return coverage_checks.check(s, rt.context.task) or publish_answer(s, rt)


def verify(s, rt):
    if s.get("intent") != "overview":
        m = rt.context.store.journal.view
        trace = getattr(m, "scope_decision", {})
        if (
            s.get("status") == "clarify"
            and trace.get("mode") == "follow"
            and trace.get("anchored")
            and _active(m)
            and s.get("projects") == [_active(m)]
        ):
            trace["retained_project"] = _active(m)
        return verify_answer(s, rt)
    task = rt.context.task
    (key,) = s["projects"]
    c = s["context"]
    # Bind every heading and the excerpt to this exact mounted file. The
    # journal's single-document/citation invariant is unchanged.
    canonical = _overview(rt.context.store.library, key)
    source = task.index.lookup[canonical["excerpt"]["id"]]
    if (
        source["project"] != key
        or c["project"] != key
        or c["overview"] != canonical
        or task.citations != [dict(source, n=1)]
        or s["answer"] != _answer(canonical)
    ):
        raise ValueError("概览与当前文件不一致")
    task.log("核对引用", "概览和目录已回查当前版本，下一轮仅继承文件范围")
    return {}


def attribute(s, rt):
    result = extract_evidence(s, rt)
    # The proposal has already served its purpose in candidate ranking and
    # request assembly. Do not let it replace the returned source addresses.
    grid = getattr(rt.context.task, "grid", None)
    if grid:
        grid.pop("column_plan", None)
    return result


def compile_workflow():
    """Compile the production graph. Opening a document bypasses model inference."""
    g = StateGraph(State, context_schema=Context)

    def wrap(fn):
        def run(state: State, runtime: Runtime[Context]):
            start = perf_counter()
            result = fn(state, runtime)
            result["nodes"] = state.get("nodes", []) + [fn.__name__]
            runtime.context.task.node_times.append(round((perf_counter() - start) * 1000, 3))
            return result

        return run

    for fn in (
        intake,
        understand,
        remember,
        partition,
        gather,
        expand,
        attribute,
        validate,
        reconcile,
        publish,
        verify,
        commit,
    ):
        g.add_node(fn.__name__, wrap(fn))
    g.add_edge(START, "intake")
    g.add_conditional_edges(
        "intake", lambda s: "verify" if s.get("status") else "understand", ["verify", "understand"]
    )
    g.add_edge("understand", "remember")
    for a, b in [("remember", "partition"), ("partition", "gather")]:
        g.add_conditional_edges(a, lambda s, n=b: "verify" if s.get("status") else n, ["verify", b])
    g.add_conditional_edges(
        "gather",
        lambda s: "verify" if s.get("status") else "publish" if s["direct"] else "expand",
        ["verify", "publish", "expand"],
    )
    g.add_conditional_edges(
        "validate",
        lambda s: "reconcile" if s.get("pending") else "publish",
        ["reconcile", "publish"],
    )
    for a, b in [
        ("expand", "attribute"),
        ("attribute", "validate"),
        ("reconcile", "publish"),
        ("publish", "verify"),
        ("commit", END),
    ]:
        g.add_edge(a, b)
    g.add_edge("verify", "commit")
    return g.compile()
