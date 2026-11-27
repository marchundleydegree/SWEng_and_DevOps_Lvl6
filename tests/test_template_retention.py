import pytest

pytestmark = pytest.mark.usefixtures("app")


def dhcp(version, status="approved", source=None):
    from app.operations.template_retention import RetentionRevision
    return RetentionRevision(100 + version, "dhcp", version, status, source)


def candidates(*rows):
    from app.operations.template_retention import legacy_template_candidates
    return legacy_template_candidates(rows, template_type="dhcp")


def test_linked_rejection_ages_out_with_approval():
    history = [dhcp(4), dhcp(5), dhcp(6, "rejected"), dhcp(7, source=106)]
    assert candidates(*history) == set()
    history.extend([dhcp(9), dhcp(10)])
    assert candidates(*history) == {104, 105}
    assert candidates(*history, dhcp(12)) == {104, 105, 106, 107}


def test_recent_unlinked_rejection_is_kept_until_next_approval():
    history = [dhcp(7), dhcp(8, "rejected")]
    assert candidates(*history) == set()
    assert candidates(*history, dhcp(9)) == {108}
    assert candidates(*history, dhcp(9, source=108)) == set()


def test_keeps_full_explicit_chain_but_not_unrelated_rejection():
    history = [
        dhcp(5), dhcp(6, "rejected"), dhcp(8, "rejected"),
        dhcp(9, "rejected", 108), dhcp(10, source=109),
    ]
    assert candidates(*history) == {106}


def test_gaps_and_other_types_do_not_affect_protection():
    from app.operations.template_retention import RetentionRevision, legacy_template_candidates
    history = [dhcp(v) for v in (2, 4, 7, 12)]
    history.extend(RetentionRevision(v, "dns", v, "approved") for v in (1, 3, 6))
    assert candidates(*history) == {102}
    assert legacy_template_candidates(history + [dhcp(13)], template_type="dns") == set()


def test_shared_source_remains_protected_if_one_approval_ages_out():
    assert candidates(
        dhcp(6, "rejected"), dhcp(7, source=106), dhcp(8, source=106),
        dhcp(9), dhcp(10),
    ) == {107}


def test_missing_protected_source_blocks_assessment():
    with pytest.raises(ValueError, match="Invalid correction lineage"):
        candidates(dhcp(7, source=106))

def test_draft_blocks_deletion_of_otherwise_eligible_source():
    from app.operations.template_retention import has_dependent_draft
    history = [dhcp(7), dhcp(8, "rejected"), dhcp(9)]
    linked_draft = dhcp(10, "draft", 108)
    assert candidates(*history, linked_draft) == {108}
    assert has_dependent_draft([*history, linked_draft], candidate_id=108)
    assert not has_dependent_draft([*history, dhcp(10, "draft")], candidate_id=108)
    assert candidates(*history, dhcp(10, source=108)) == set()

@pytest.mark.parametrize("selected_id", [106, 107])
def test_eligible_linked_pair_forms_one_batch_from_either_end(selected_id):
    from app.operations.template_retention import plan_template_deletion
    history = [
        dhcp(5), dhcp(6, "rejected"), dhcp(7, source=106),
        dhcp(9), dhcp(10), dhcp(12),
    ]
    assert plan_template_deletion(
        history, template_type="dhcp", candidate_id=selected_id,
    ) == (107, 106)


def test_draft_link_to_one_member_blocks_whole_batch():
    from app.operations.template_retention import plan_template_deletion
    history = [
        dhcp(6, "rejected"), dhcp(7, source=106), dhcp(9),
        dhcp(10), dhcp(12), dhcp(13, "draft", 106),
    ]
    with pytest.raises(ValueError, match="surviving draft"):
        plan_template_deletion(history, template_type="dhcp", candidate_id=107)