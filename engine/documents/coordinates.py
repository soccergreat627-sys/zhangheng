"Attach local source offsets, BIO, NER and parent relations without synthetic citations."

import re
from pathlib import Path


def line_of(row):
    m = re.fullmatch("第([0-9]+)行(?:（PDF 第[1-9][0-9]*页）)?", row["locator"])
    return int(m[1]) if m else 0


def evidence(idx, row):
    r = idx.meta.get(row["id"])
    if not r:
        return {}
    return dict(
        source=Path(row["source"]).stem,
        paragraph=r["p"],
        line=r["line"],
        span=[r["start"], r["end"]],
        cell=r["cell"],
        path=r["path_labels"],
        style=r["style"],
        toc_page=r["toc_page"],
        article=r["article"],
        page_breaks_before=r["breaks_before"],
        via=r["reason"],
        **({"pdf_page": r["pdf_page"], "pdf_line": r["pdf_line"]} if "pdf_page" in r else {}),
        terms=[(k, r["text"][a:b]) for k, a, b in r.get("ner", [])][:18],
        links={
            key: [line_of(idx.lookup[i]) for i in vals[:10]] for key, vals in r["links"].items()
        },
    )
