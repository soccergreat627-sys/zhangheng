"Verify addressable table cells and exact paragraph spans. No generated fact can be cited."

import re
from time import perf_counter

from engine.evidence import grounding
from engine.evidence.anchors import bind_proposals, hints, order_hints
from engine.evidence.assignment import candidates, joint
from engine.evidence.conditions import contradicts
from engine.evidence.filtering import guard
from engine.evidence.limits import restrict
from engine.evidence.numbers import located, propose
from engine.evidence.spans import operative
from engine.memory.records import terms
from engine.models.reader import Protocol
from engine.retrieval.addresses import project_line
from engine.retrieval.expansion import bundle
from engine.routing.intent import label
from engine.routing.history import EDIT, STICK
from engine.tables.columns import CELL, TEXT, constrain, question_parts
from engine.tables.rows import DATE, KEEP, normal_num, order_columns, positive, roles, uniq
from zhangheng.search import risky

ASK = re.compile(
    "多少|多[大久长高]|几[个项年月日人公里天家时种名处次户条万张亩]|什么|谁|哪个|何时|多久|哪些|能否|是否|怎么|如何"
)

SERIES = re.compile(
    "分别|各[要是有占能需为自多达约投按给建提]|依次|顺序|几[种类项]|[两二三四五]个|和|及|、|与|从.{0,9}到|其中|按.{1,10}再"
)


def minimum(q):
    # Lower bound from independently interrogative clauses, not the number of retrieval probes.
    clauses = [z for z in re.split("[。；;，,！？?]", positive(q)) if ASK.search(z)]
    return max(1, min(6, len(clauses)))


def parallel(q):
    return minimum(q) > 1 or bool(SERIES.search(q) and (ASK.search(q) or len(q) > 16))


def audit(task, records, grid=False):
    loc = getattr(task.model, "local", None)
    if getattr(loc, "audit", None) is None:
        return
    visible = [project_line(d) for d, t, h in records]
    if grid:
        loc.audit.append(dict(shown=visible, grid=True))
    else:
        loc.audit[-1]["shown"] = visible


def previous(task, q):
    item = getattr(task, "historic", None)
    if not item or not (
        label(task) in ("follow", "edit")
        or STICK.search(q)
        or KEEP.search(q)
        or EDIT.search(q)
        or len(q) <= 18
    ):
        return ""
    prev = item["question"]
    if risky(prev):
        return ""
    prev = re.sub(r"《[^》]+》", "", prev)
    if len(prev) > 100:
        return ""
    return prev


def invoke(task, stage, q, groups, records):
    task.extraction_mode = stage
    tick = perf_counter()
    task.calls += 1
    result, used = task.model.transact(stage, q, groups)
    used = task.record_usage(used)
    task.log(
        "按坐标取证" if stage == "matrix" else "按段取证",
        f"{len(records)} 个位置 · {used} token",
        tick,
    )
    return result


def encode_grid(s, rt, grid):
    task = rt.context.task
    q = s["effective"]
    records = grid["records"]
    audit(task, records, True)
    groups = {"文件": s["projects"][0], "资料": {"表格": grid["lines"]}}
    earlier = previous(task, q)
    if earlier and not (grid.get("exact") and EDIT.search(q)):
        groups["上轮提问"] = earlier
    last = (getattr(task, "historic", None) or {}).get("grid") or {}
    if grid["oldcols"] and last:
        if KEEP.search(q) and grid.get("exact"):
            groups["沿用列名"] = last["headers"][:6]
        elif not grid.get("exact"):
            groups["上轮行列"] = {"行": last["labels"][:4], "列": last["headers"][:6]}
    plan = grid.get("column_plan") or []
    if plan:
        names = [next((h for d, r, col, h in grid["codes"].values() if col == c), "") for c in plan]
        if all(names):
            groups["核对列序"] = names
    values = invoke(task, "matrix", q, groups, records)
    return dict(payload=(values, [], records), pending=[], flags={}, bound={})


def encode_prose(s, rt):
    task = rt.context.task
    q = s["effective"]
    c = s["context"]
    groups, records, needs = bundle(s, rt, False)
    if not records:
        task.extraction_mode = "extract"
        loc = getattr(task.model, "local", None)
        if getattr(loc, "audit", None) and not loc.audit[-1]["shown"]:
            loc.audit.pop()
        return dict(flags={0: "missing"}, pending=[], bound={})
    if len(records) >= 7:
        records = restrict(records, q, c.get("question_facets", []), task, False)
    # Preserve early ranked evidence, then prefer rows adding new question terms.
    used = 0
    covered = set()
    kept = []
    keys = terms(q)
    for r in records:
        hit = terms(r[2]) & keys
        if len(kept) >= 3 and used > 332 and (not hit - covered or used > 610):
            continue
        kept.append(r)
        used += len(r[2])
        covered.update(hit)
    records = kept
    audit(task, records)
    request = {"文件": s["projects"][0], "资料": {"原文": [row[2] for row in records]}}
    hint = previous(task, q)
    if hint and (
        "前问" in groups or STICK.search(q) or EDIT.search(q) or label(task) in ("follow", "edit")
    ):
        request["前一问题"] = hint
    n = minimum(q)
    if n > 1:
        request["至少逐项回答"] = n
    parts = question_parts(q)
    if parts:
        request["问序"] = parts
    if any(TEXT.search(x) for x in (s["question"], q)) and not CELL.search(q):
        if parts and not EDIT.search(q):
            request.pop("前一问题", None)
    # Keep the wire contract simple. Resolve all candidate addresses locally.
    if task.index.dense is not None or task.model.ranker is not None:
        terms_by_row = hints(q, records, task.index)
        if terms_by_row:
            request["定位词"] = [name for _, *matches in terms_by_row for name in matches]
            task.log("条件实体", f"{len(terms_by_row)} 段含匹配实体，仅供定位")
        if c.get("is_correction"):
            request["改口"] = "只取本轮的对象和口径"
        ordered = order_hints(q, c, needs)
        if ordered:
            request["问序"] = ordered
            request["至少逐项回答"] = max(n, len(ordered))
            task.obligations = ordered
        if (
            not c.get("is_correction")
            and label(task) not in ("follow", "edit")
            and (ordered or len(q) > 36)
        ):
            request.pop("前一问题", None)
    values = invoke(task, "extract", q, request, records)
    return dict(payload=(values, needs, records), pending=[], flags={}, bound={})


def attribute(s, rt):
    task = rt.context.task
    if s["context"].get("flexible") and isinstance(task.model, Protocol):
        grid = getattr(task, "grid", None)
        if grid:
            return encode_grid(s, rt, grid)
        if (
            task.index.dense is not None
            or task.model.ranker is not None
            or label(task) in ("multi", "edit", "follow")
            or parallel(s["effective"])
            or EDIT.search(s["question"])
            or s["context"].get("is_correction")
        ):
            return encode_prose(s, rt)
    task.extraction_mode = "legacy"
    return grounding.attribute(s, rt)


def delivery(s, rt, entries, table=False):
    if not entries:
        return
    task = rt.context.task
    p = s["projects"][0]
    arts = s["context"].get("articles", [])
    pools = {}
    plan = []
    bound = {}
    trace = []
    for k, (d, a, b, tag) in enumerate(entries):
        if not (
            0 <= a < b <= len(d["text"])
            and d["project"] == p
            and task.index.lookup.get(d["id"]) == d
        ):
            return
        if risky(d["text"]) or any(ch in tag for ch in ("\n", "→", "[")) or risky(tag):
            return
        if arts and task.index.outline.by_id[d["id"]][1] not in arts:
            return
        if not table and contradicts(s["effective"], d, a, b):
            return
        left, right = (a, b) if table else operative(d["text"], a, b)
        if not left <= a < b <= right:
            return
        # Preserve the governing clause for a single answer. For several
        # related values the exact core avoids importing a neighbouring outcome.
        if not table and len(entries) > 1:
            from engine.evidence.anchors import compact_span

            left, right = compact_span(d["text"], a, b, left, right)
        if right - left > 106 or any(
            i != k and other[0]["id"] == d["id"] and left <= other[1] < right
            for i, other in enumerate(entries)
        ):
            left, right = a, b
        bound[k] = (d, left, right)
        pools[k] = [d]
        plan.append((p, tag, arts))
        trace.append(f"第{k + 1}项 · {d['locator']} · 核心 {a}–{b} · 交付 {left}–{right}")
    if len({(d["id"], a, b) for d, a, b in bound.values()}) != len(bound):
        return
    patch = dict(flags={i: "ok" for i in bound}, plan=plan, pools=pools, bound=bound, pending=[])
    if not table:
        patch = guard(s, rt, patch)
    if not patch.get("bound"):
        return
    for info in trace:
        task.log("原文边界", info)
    return patch


def grid_choice(grid, values, q):
    if not values:
        return []
    codes = grid["codes"]
    keys = []
    for v in values:
        key = normal_num(v).upper().strip("【】[]() ")
        if key not in codes:
            choices = [
                k for k, (d, r, c, h) in codes.items() if normal_num(d["text"]) == normal_num(v)
            ]
            if len(choices) != 1:
                return []
            key = choices[0]
        keys.append(key)
    selected = [codes[k] for k in keys]
    if len({x[1].key for x in selected}) != 1:
        return []
    exact = grid.get("exact", [])
    if (
        len(exact) == 1
        and (KEEP.search(q) or EDIT.search(q))
        and len({x[1] for x in selected}) == 1
    ):
        r = exact[0]
        same = {c: entry for entry in codes.values() for d, rr, c, h in [entry] if rr == r}
        if all(c in same and rr.key == r.key for d, rr, c, h in selected):
            selected = [same[c] for d, rr, c, h in selected]
    # If the row is unique, resolve ordered year keys against actual headers.
    rows = uniq(x[1] for x in selected)
    explicit = uniq(DATE.findall(positive(q)))
    if len(rows) == 1:
        r = rows[0]
        cols = order_columns(r, q, grid["oldcols"])
        bycol = {c: (d, rr, c, h) for d, rr, c, h in codes.values() if rr == r}
        keep = KEEP.search(q) and not explicit and not roles(positive(q)) and grid["oldcols"]
        if keep:
            cols = [c for c in grid["oldcols"] if c in bycol]
        # No extrapolation from a rank. A year must identify exactly one cell.
        if explicit and len(explicit) >= 2:
            matching = [[c for c, e in bycol.items() if y in DATE.findall(e[3])] for y in explicit]
            if all(len(v) == 1 for v in matching):
                wanted = [x[0] for x in matching]
                if "property" in roles(q):
                    wanted.extend(c for c in bycol if "property" in roles(bycol[c][3]))
                if len(wanted) >= len(selected) and len(wanted) == len(set(wanted)):
                    selected = [bycol[c] for c in wanted]
        elif keep and len(cols) >= len(selected):
            selected = [bycol[c] for c in cols]
    if not re.search(
        "属性|性质|预期|约束|类型|类别|每一|每个|所有|几栏|几列|全部|整行", q
    ) and not KEEP.search(q):
        nonprop = [x for x in selected if "property" not in roles(x[3])]
        if nonprop and len(nonprop) != len(selected) and (DATE.search(q) or roles(q)):
            selected = nonprop
    if len({d["id"] for d, r, c, h in selected}) != len(selected) or len(selected) < minimum(q):
        return []
    return selected


def verify_grid(s, rt):
    task = rt.context.task
    g = task.grid
    values = s["payload"][0]
    picked = constrain(g, grid_choice(g, values, s["effective"]), s["effective"])
    if not picked:
        return
    for d, r, c, h in picked:
        xy = task.index.meta[d["id"]]["cell"]
        if (d["source"], xy[0]) != r.key or (xy[1], xy[2]) != (r.row, c):
            return
        if re.fullmatch(r"[-—－/… ]+", d["text"]):
            return
    items = [(d, 0, len(d["text"]), r.label + " · " + h) for d, r, c, h in picked]
    if values != [
        key for d, r, c, h in picked for key, item in g["codes"].items() if item[0]["id"] == d["id"]
    ]:
        task.log("核对行列", "按已确认的行列地址对齐原始单元格")
    patch = delivery(s, rt, items, True)
    if patch:
        task.gridstate = dict(
            table=list(picked[0][1].key),
            rows=uniq(r.row for d, r, c, h in picked),
            cols=uniq(c for d, r, c, h in picked),
            labels=uniq(r.label for d, r, c, h in picked),
            headers=uniq(h for d, r, c, h in picked),
        )
    return patch


def verify_prose(s, rt):
    task = rt.context.task
    idx = task.index
    q = s["effective"]
    values, needs, records = s["payload"]
    if not values:
        return
    axes = s["context"].get("question_facets") or []
    required = getattr(task, "obligations", [])
    rebuilt = propose(values, records, q)
    parts = bind_proposals(rebuilt, records)
    if len(parts) < len(required):
        return
    if len(required) == len(parts):
        axes = required
    choices = []
    if rebuilt and rebuilt != values:
        task.log("原文量词复核", "按原文复核数字、单位和并列摘录")
    if not minimum(q) <= len(parts) <= 10:
        return
    aligned = axes if len(axes) == len(parts) and all(a in q for a in axes) else []
    for n, (v, subset) in enumerate(parts):
        topic = aligned[n] if aligned else q
        opts = candidates(topic, v, subset, q, idx)
        opts = [item for item in opts if located(v, item[1][0]["text"])]
        if not opts:
            return
        choices.append(opts)
    hits = joint(choices, idx)
    if not hits:
        return
    return delivery(
        s, rt, [(d, a, b, "第" + str(n + 1) + "项") for n, (d, a, b) in enumerate(hits)]
    )


def validate(s, rt):
    task = rt.context.task
    stage = getattr(task, "extraction_mode", "legacy")
    if stage == "legacy":
        return grounding.validate(s, rt)
    if not s.get("payload"):
        return dict(flags={0: "missing"}, pending=[], bound={})
    patch = verify_grid(s, rt) if stage == "matrix" else verify_prose(s, rt)
    if patch:
        return patch
    if not s.get("payload") or s["payload"][0] == [] and stage == "extract":
        return dict(flags={0: "missing"}, pending=[], bound={})
    return dict(flags={0: "incomplete"}, pending=[0], bound={})


def reconcile(s, rt):
    if getattr(rt.context.task, "extraction_mode", "legacy") == "legacy":
        return grounding.reconcile(s, rt)
    # Retry on a wider raw view using the original reader, without trusting a failed prediction.
    wide = dict(
        s, pools={0: [rt.context.task.index.lookup[i] for i in rt.context.task.ranking[-1]]}
    )
    patch = grounding.read_spans(wide, rt, True)
    if patch.get("payload"):
        patch.update(grounding.checked(dict(wide, **patch), rt, False))
    # A repair must not silently drop a previously identified question.
    if rt.context.task.extraction_mode == "extract":
        expected = max(minimum(s["effective"]), len(getattr(rt.context.task, "obligations", ())))
        if len(patch.get("bound", {})) < expected:
            return dict(flags={0: "incomplete"}, pending=[], bound={})
    patch["pending"] = []
    return patch
