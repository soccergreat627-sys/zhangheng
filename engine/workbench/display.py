"Read-only rendering metadata. Never passed to a model or written to conversation state."


def decorate(run, idx):
    if (
        not isinstance(run, dict)
        or run.get("status") != "answered"
        or not hasattr(idx, "context_index")
    ):
        return run
    if run.get("revision") != idx.revision:
        return run
    extra = {}
    for ref in run.get("citations", []):
        i = ref["id"]
        d = idx.lookup.get(i)
        if not d or any(d.get(k) != ref.get(k) for k in ("source", "version", "text", "locator")):
            continue
        pos = idx.context_index.info.get(i)
        if not pos:
            continue
        key, r, heads, left = pos
        if key[0] != d["source"]:
            continue
        ids = idx.context_index.cells[key][r]

        def cell(j):
            obj = idx.lookup[j]
            m = idx.meta[j]["cell"]
            if obj["source"] != d["source"] or m[0] != key[1]:
                raise ValueError("表格关联超出文件")
            return dict(
                row=m[1], col=m[2], text=obj["text"], line=idx.meta[j]["line"], selected=j == i
            )

        around = sorted(
            sorted(ids, key=lambda j: abs(idx.meta[j]["cell"][2] - idx.meta[i]["cell"][2]))[:16],
            key=lambda j: (idx.meta[j]["cell"][2], j),
        )
        extra[str(ref["n"])] = dict(
            table=key[1],
            row=r,
            col=idx.meta[i]["cell"][2],
            heads=[cell(j) for j in heads[:5]],
            inherited=[cell(j) for j in left[:6] if j not in ids],
            cells=[cell(j) for j in around],
            omitted=len(ids) - len(around),
        )
    return dict(run, table_context=extra) if extra else run
