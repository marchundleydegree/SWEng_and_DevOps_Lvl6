import pytest


def request(name="Student", start_octet=12, client_count=1024, lease_days=8):
    return {
        "name": name,
        "start_octet": start_octet,
        "client_count": client_count,
        "lease_days": lease_days,
    }


def test_student_request_allocates_five_full_scopes(app):
    from app.operations.dhcp_plan import build_scope_plan

    plan = build_scope_plan(1, [request()])[0]
    assert [scope["network"] for scope in plan["scopes"]] == [
        f"10.1.{octet}.0/24" for octet in range(12, 17)
    ]
    assert [scope["gateway"] for scope in plan["scopes"]] == [
        f"10.1.{octet}.254" for octet in range(12, 17)
    ]
    assert all(scope["start_range"].endswith(".1") for scope in plan["scopes"])
    assert all(scope["end_range"].endswith(".253") for scope in plan["scopes"])
    assert plan["total_leaseable_capacity"] == 1265
    assert plan["superscope_required"] is True
    assert plan["dns_servers"] == ["10.1.1.10", "10.1.1.11"]
    assert plan["dns_domain"] == "MHTest.local"
    assert plan["lease_days"] == 8


def test_dns_addresses_reduce_server_scope_capacity(app):
    from app.operations.dhcp_plan import build_scope_plan

    plan = build_scope_plan(7, [request("Server", 1, 253)])[0]
    assert [scope["network"] for scope in plan["scopes"]] == [
        "10.7.1.0/24", "10.7.2.0/24"
    ]
    assert plan["scopes"][0]["excluded_dns"] == ["10.7.1.10", "10.7.1.11"]
    assert plan["scopes"][0]["excluded_standard_hosts"] == ["10.7.1.40", "10.7.1.45"]
    assert plan["scopes"][0]["leaseable_capacity"] == 249
    assert plan["scopes"][1]["excluded_dns"] == []
    assert plan["scopes"][1]["excluded_standard_hosts"] == []
    assert plan["total_leaseable_capacity"] == 502

def test_standard_host_exclusions_reduce_one_scope_to_249(app):
    from app.operations.dhcp_plan import build_scope_plan

    plan = build_scope_plan(7, [request("Server", 1, 249)])[0]
    assert len(plan["scopes"]) == 1
    scope = plan["scopes"][0]
    assert scope["excluded_dns"] == ["10.7.1.10", "10.7.1.11"]
    assert scope["excluded_standard_hosts"] == ["10.7.1.40", "10.7.1.45"]
    assert scope["leaseable_capacity"] == 249
    assert scope["gateway"] == "10.7.1.254"


def test_one_scope_is_enough_at_capacity_boundary(app):
    from app.operations.dhcp_plan import build_scope_plan

    plan = build_scope_plan(1, [request("Client", 12, 253)])[0]
    assert len(plan["scopes"]) == 1
    assert plan["total_leaseable_capacity"] == 253
    assert plan["superscope_required"] is False


def test_repeated_requests_cannot_overlap(app):
    from app.operations.dhcp_plan import build_scope_plan

    with pytest.raises(ValueError, match="overlaps"):
        build_scope_plan(1, [request("First", 12, 254), request("Second", 13, 1)])


def test_allocation_does_not_wrap_past_third_octet_255(app):
    from app.operations.dhcp_plan import build_scope_plan

    with pytest.raises(ValueError, match="third-octet"):
        build_scope_plan(1, [request("Too large", 255, 254)])


@pytest.mark.parametrize("site_octet", [0, 255, True, "1"])
def test_invalid_site_identifiers_are_rejected(app, site_octet):
    from app.operations.dhcp_plan import build_scope_plan

    with pytest.raises(ValueError, match="site_octet"):
        build_scope_plan(site_octet, [request()])


@pytest.mark.parametrize(
    "bad_request",
    [request(" "), request(start_octet=-1), request(start_octet=256),
     request(client_count=0), request(client_count=True), request(lease_days=0)],
)
def test_invalid_scope_inputs_are_rejected(app, bad_request):
    from app.operations.dhcp_plan import build_scope_plan

    with pytest.raises(ValueError):
        build_scope_plan(1, [bad_request])