from ipaddress import IPv4Address, IPv4Network


def _require_integer(value, name, minimum, maximum):
    # bool is a subclass of int; it is not a valid numeric field here.
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer from {minimum} to {maximum}")
    return value


def build_scope_plan(site_octet, requests):
    """Calculate DHCP scope plans; does not contact or alter a server.

    Each request has name, start_octet, client_count and lease_days.
    This increment accounts only for gateway and standard DNS exclusions.
    """
    _require_integer(site_octet, "site_octet", 1, 254)
    if not isinstance(requests, list) or not requests:
        raise ValueError("At least one scope request is required")

    dns_servers = (
        IPv4Address(f"10.{site_octet}.1.10"),
        IPv4Address(f"10.{site_octet}.1.11"),
    )

    # Add exclusions for required hosts per site (caching/static devices etc.)
    standard_hosts = (
        IPv4Address(f"10.{site_octet}.1.40"),
        IPv4Address(f"10.{site_octet}.1.45"),
    )
    occupied = set()
    result = []

    for request in requests:
        if not isinstance(request, dict):
            raise ValueError("Each scope request must be a mapping")
        name = request.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Scope name is required")
        name = name.strip()
        third_octet = _require_integer(request.get("start_octet"), "start_octet", 0, 255)
        requested = _require_integer(request.get("client_count"), "client_count", 1, 65536)
        lease_days = _require_integer(request.get("lease_days"), "lease_days", 1, 36500)

        remaining = requested
        scopes = []
        while remaining > 0:
            if third_octet > 255:
                raise ValueError("Scope allocation exceeds the third-octet range")
            network = IPv4Network(f"10.{site_octet}.{third_octet}.0/24")
            if network in occupied:
                raise ValueError(f"Scope overlaps an earlier request: {network}")
            occupied.add(network)

            pool_start = network.network_address + 1
            pool_end = network.network_address + 253
            gateway = network.network_address + 254
            excluded_dns = [address for address in dns_servers if pool_start <= address <= pool_end]
            excluded_standard_hosts = [
                address for address in standard_hosts if pool_start <= address <= pool_end
            ]
            # Count a duplicate only once if future policies use the same address.
            all_excluded = set(excluded_dns) | set(excluded_standard_hosts)
            capacity = 253 - len(all_excluded)            
            scopes.append({
                "network": str(network),
                "scope_id": str(network.network_address),
                "subnet_mask": str(network.netmask),
                "start_range": str(pool_start),
                "end_range": str(pool_end),
                "gateway": str(gateway),
                "excluded_dns": [str(address) for address in excluded_dns],
                "excluded_standard_hosts": [str(address) for address in excluded_standard_hosts],
                "leaseable_capacity": capacity,
            })
            remaining -= capacity
            third_octet += 1

        result.append({
            "name": name,
            "requested_clients": requested,
            "lease_days": lease_days,
            "dns_servers": [str(address) for address in dns_servers],
            "dns_domain": "MHTest.local",
            "scopes": scopes,
            "total_leaseable_capacity": sum(scope["leaseable_capacity"] for scope in scopes),
            "superscope_required": len(scopes) > 1,
        })

    return result