from dataclasses import dataclass


@dataclass(frozen=True)
class RetentionRevision:
    id: int
    template_type: str
    version: int
    status: str
    corrects_template_id: int | None = None


def legacy_template_candidates(revisions, *, template_type):

    """Return policy candidate IDs for one type, using its full history."""
    rows = [row for row in revisions if row.template_type == template_type]
    by_id = {row.id: row for row in rows}
    approved = sorted(
        (row for row in rows if row.status == "approved"),
        key=lambda row: row.version,
        reverse=True,
    )
    if not approved:
        # No approved baseline: do not propose removal of potential source drafts.
        return set()

    # Keep the protected revisions leading to each protected approval
    # This retains the correction history (3 version rule for visibility)
    protected = {row.id for row in approved[:3]}
    latest_approval = approved[0].version
    for approval in approved[:3]:
        child = approval
        while child.corrects_template_id is not None:
            parent = by_id.get(child.corrects_template_id)
            if (
                parent is None
                or parent.status != "rejected"
                or parent.version >= child.version
            ):
                raise ValueError("Invalid correction lineage; cannot assess deletion")
            protected.add(parent.id)
            child = parent

    return {
        row.id
        for row in rows
        if row.id not in protected
        and (
            row.status == "approved"
            or (row.status == "rejected" and row.version < latest_approval)
        )
    }

def has_dependent_draft(revisions, *, candidate_id):
    return any(
        row.status == "draft" and row.corrects_template_id == candidate_id
        for row in revisions
    )

def plan_template_deletion(revisions, *, template_type, candidate_id):
    rows = list(revisions)
    by_id = {row.id: row for row in rows}
    eligible = legacy_template_candidates(rows, template_type=template_type)
    if candidate_id not in eligible:
        raise ValueError("Selected template revision is protected or unavailable")

    # Include explicitly linked eligible revisions, upstream and downstream.
    neighbours = {row_id: set() for row_id in eligible}
    for row_id in eligible:
        child = by_id[row_id]
        source_id = child.corrects_template_id
        if source_id in eligible:
            source = by_id[source_id]
            if source.status != "rejected" or source.version >= child.version:
                raise ValueError("Invalid correction lineage; cannot plan deletion")
            neighbours[row_id].add(source_id)
            neighbours[source_id].add(row_id)

    batch = set()
    pending = [candidate_id]
    while pending:
        row_id = pending.pop()
        if row_id not in batch:
            batch.add(row_id)
            pending.extend(neighbours[row_id] - batch)

    for row in rows:
        if row.id not in batch and row.corrects_template_id in batch:
            if row.status == "draft":
                raise ValueError("A surviving draft depends on this batch")
            raise ValueError("A surviving revision depends on this batch")

    return tuple(sorted(batch, key=lambda row_id: by_id[row_id].version, reverse=True))

