"Opt-in latency budget. Same verified graph and evidence. One inference at most."

from engine.retrieval.planning import partition as original_plan


def partition(s, rt):
    patch = original_plan(s, rt)
    if len(s["projects"]) == 1 and not patch.get("direct") and not patch.get("status"):
        patch["context"] = dict(s["context"], flexible=True)
    return patch
