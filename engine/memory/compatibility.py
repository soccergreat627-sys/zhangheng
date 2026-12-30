"""Read-only conversion from the first public session format."""

_ARCHIVE_KEYS = {
    "overview682": "overview",
    "choices682": "document_choices",
    "retained682": "retained_project",
    "offered682": "offered_projects",
    "ref67": "reference_turn",
    "axes64": "question_facets",
    "slots62": "question_facets",
    "recall64": "recall",
    "basis661": "scope_basis",
    "file65": "scope_decision",
    "pending65": "pending_scope",
    "grid67": "table_focus",
    "encoding67": "evidence_format",
    "attempt67": "extraction_mode",
    "grid61": "table_context",
    "edit62": "is_correction",
    "inherited62": "inherited_facets",
    "related682": "related_articles",
}


def upgrade(payload):
    """Do not replace arbitrary strings in user input, source text, labels or evidence."""
    if not isinstance(payload, dict):
        return payload
    ctx = payload.get("context", payload)
    if not isinstance(ctx, dict):
        return payload
    for target in (
        ctx,
        ctx.get("file65", ctx.get("scope_decision")),
        ctx.get("pending65", ctx.get("pending_scope")),
    ):
        if not isinstance(target, dict):
            continue
        for key, new in _ARCHIVE_KEYS.items():
            if key in target:
                target.setdefault(new, target.pop(key))
    decision = ctx.get("scope_decision") or {}
    if decision.get("channel") == "declaration68":
        decision["channel"] = "explicit_declaration"
    if "grid61" in payload:
        payload["table_context"] = payload.pop("grid61")
    return payload
