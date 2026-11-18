def _require_integer(value, name, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer from {minimum} to {maximum}")
    return value


def build_scope_plan(site_octet, requests):
    """Existing concrete-site preview interface."""
    _require_integer(site_octet, "site_octet", 1, 254)
    return _build_scope_plan(str(site_octet), requests)


def build_relative_scope_plan(requests):
    """Allocate the same layout without binding the second octet to a site."""
    return _build_scope_plan("${SITE_OCTET}", requests)


def _build_scope_plan(site_component, requests):
    if not isinstance(requests, list) or not requests:
        raise ValueError("At least one scope request is required")

    def address(third, fourth):
        return f"10.{site_component}.{third}.{fourth}"

    dns_hosts = ((1, 10), (1, 11))
    standard_hosts = ((1, 40), (1, 45))
    occupied = set()
    result = []

    for request in requests:
        if not isinstance(request, dict):
            raise ValueError("Each scope request must be a mapping")
        name = request.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Scope name is required")
        name = name.strip()
        third = _require_integer(request.get("start_octet"), "start_octet", 0, 255)
        requested = _require_integer(request.get("client_count"), "client_count", 1, 65536)
        lease_days = _require_integer(request.get("lease_days"), "lease_days", 1, 36500)

        remaining = requested
        scopes = []
        while remaining > 0:
            if third > 255:
                raise ValueError("Scope allocation exceeds the third-octet range")
            network = f"{address(third, 0)}/24"
            if third in occupied:
                raise ValueError(f"Scope overlaps an earlier request: {network}")
            occupied.add(third)

            dns = [address(t, h) for t, h in dns_hosts if t == third and 1 <= h <= 253]
            standard = [address(t, h) for t, h in standard_hosts if t == third and 1 <= h <= 253]
            capacity = 253 - len(set(dns) | set(standard))
            scopes.append({
                "network": network,
                "scope_id": address(third, 0),
                "subnet_mask": "255.255.255.0",
                "start_range": address(third, 1),
                "end_range": address(third, 253),
                "gateway": address(third, 254),
                "excluded_dns": dns,
                "excluded_standard_hosts": standard,
                "leaseable_capacity": capacity,
            })
            remaining -= capacity
            third += 1

        result.append({
            "name": name,
            "requested_clients": requested,
            "lease_days": lease_days,
            "dns_servers": [address(*host) for host in dns_hosts],
            "dns_domain": "MHTest.local",
            "scopes": scopes,
            "total_leaseable_capacity": sum(scope["leaseable_capacity"] for scope in scopes),
            "superscope_required": len(scopes) > 1,
        })
    return result