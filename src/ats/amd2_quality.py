"""Shadow evaluation on the same calls, with explicit abstentions."""

from sqlalchemy import func, select


def comparison(db, period):
    c = period.c
    fields = (
        c.amd_status,
        c.amd2_label,
        c.amd2_capture,
        c.amd2_reason,
        c.amd_operator,
        c.amd_verified,
    )
    groups = db.execute(
        select(*fields, func.count())
        .where(
            c.source == "attempt",
            c.network_answered.is_(True),
            c.status.in_(("completed", "failed")),
            (c.amd2_capture != "") | (c.amd_operator != "") | (c.amd_verified != ""),
        )
        .group_by(*fields)
    )
    stats = dict(
        requested=0,
        analyzed=0,
        offline=0,
        marked=0,
        verified=0,
        paired=0,
        disagreements=0,
        diagnostics={},
    )
    models = [
        dict(model=name, correct=0, abstained=0, missed_human=0, false_human=0)
        for name in ("Asterisk AMD", "AMD 2.0")
    ]
    for classic, shadow, capture, reason, marked, verified, count in groups:
        if marked:
            stats["marked"] += count
        if verified:
            stats["verified"] += count
        if capture == "offline":
            stats["offline"] += count
        if capture == "requested":
            stats["requested"] += count
        if not shadow:
            continue
        stats["analyzed"] += count
        stats["diagnostics"][reason] = stats["diagnostics"].get(reason, 0) + count
        original = {"HUMAN": "human", "MACHINE": "robot"}.get(classic, "unknown")
        if original != shadow:
            stats["disagreements"] += count
        if verified not in ("human", "robot"):
            continue
        stats["paired"] += count
        for model, guess in zip(models, (original, shadow), strict=True):
            if guess == verified:
                model["correct"] += count
            elif guess == "unknown":
                model["abstained"] += count
            elif guess == "robot":
                model["missed_human"] += count
            else:
                model["false_human"] += count
    for model in models:
        paired = stats["paired"]
        decided = paired - model["abstained"]
        model.update(
            paired=paired,
            coverage=round(100 * decided / paired, 1) if paired else None,
            accuracy=round(100 * model["correct"] / decided, 1) if decided else None,
        )
    return {**stats, "models": models}
