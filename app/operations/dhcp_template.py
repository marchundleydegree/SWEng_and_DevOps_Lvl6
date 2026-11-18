import json
import re

from app.operations.dhcp_plan import build_relative_scope_plan


LEASE_CHOICES = (1, 8, 30, 90, 180)
MAX_ROWS = 20
FIELDS = ("name", "vlan_id", "client_count", "lease_days", "start_octet")


def number(value, label, low, high):
    value = value.strip()
    if not re.fullmatch(r"[0-9]{1,5}", value) or not low <= int(value) <= high:
        raise ValueError(f"{label} must be a whole number from {low} to {high}.")
    return int(value)


def build_layout(rows):
    """Validate form-like rows and return a canonical layout, or indexed errors."""
    errors = {}
    authoring, previews = [], []
    occupied, seen_vlans = set(), set()
    scopes, superscopes = [], []

    for index, row in enumerate(rows):
        try:
            name = row["name"].strip()
            if not name or len(name) > 60 or not re.search(r"[a-z0-9]", name.lower()):
                raise ValueError("Enter a name of 1–60 characters containing a letter A–Z or digit.")
            if any(not char.isprintable() for char in name):
                raise ValueError("Enter a name without control characters.")
            vlan = number(row["vlan_id"], "VLAN ID", 1, 4094)
            count = number(row["client_count"], "Required DHCP leases", 1, 64768)
            lease = number(row["lease_days"], "Lease duration", 1, 180)
            if lease not in LEASE_CHOICES:
                raise ValueError("Choose a lease duration of 1, 8, 30, 90 or 180 days.")
            override = row["start_octet"].strip()
            if vlan > 255 and not override:
                raise ValueError("Enter a starting third octet for VLAN IDs above 255.")
            start = number(override, "Starting third octet", 0, 255) if override else vlan
            if vlan in seen_vlans:
                raise ValueError("Use one row per VLAN; increase its lease count for more scopes.")

            request = {"name": name, "start_octet": start, "client_count": count, "lease_days": lease}
            plan = build_relative_scope_plan([request])[0]
            used = {scope["network"] for scope in plan["scopes"]}
            overlap = sorted(used & occupied)
            if overlap:
                display = overlap[0].replace("${SITE_OCTET}", "x")
                raise ValueError(f"{display} overlaps an earlier VLAN row. Choose another starting octet.")
        except ValueError as exc:
            errors[index] = str(exc)
            continue

        seen_vlans.add(vlan)
        occupied.update(used)
        authoring.append({
            "name": name, "vlan_id": vlan, "client_count": count, "lease_days": lease,
            "start_octet": start if override else None,
        })
        previews.append({**plan, "vlan_id": vlan})
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        group_key = f"{slug}-vlan-{vlan}"
        keys = []
        for sequence, scope in enumerate(plan["scopes"], 1):
            key = f"{group_key}-{sequence}"
            keys.append(key)
            excluded = dict.fromkeys(scope["excluded_dns"] + scope["excluded_standard_hosts"])
            scopes.append({
                "key": key,
                "name": f"{name} {sequence}" if plan["superscope_required"] else name,
                "vlanId": vlan,
                "network": scope["network"],
                "dynamicRange": {"start": scope["start_range"], "end": scope["end_range"]},
                "gateway": scope["gateway"],
                "leaseDuration": f"P{lease}D",
                "dnsProfile": "default",
                "exclusions": [{"start": address, "end": address} for address in excluded],
            })
        if plan["superscope_required"]:
            superscopes.append({"key": group_key, "name": name, "scopeKeys": keys})

    if errors:
        return None, [], errors

    first = previews[0]
    return {
        "schemaVersion": 1,
        "variables": {"SITE_OCTET": "${SITE_OCTET}"},
        "authoring": {"vlans": authoring},
        "dnsProfiles": {"default": {"domainName": first["dns_domain"], "servers": first["dns_servers"]}},
        "superScopes": superscopes,
        "scopes": scopes,
    }, previews, {}


def encode_template(layout, revision):
    document = {**layout, "templateMetadata": {"version": f"{revision}.0.0"}}
    return json.dumps(document, indent=2, ensure_ascii=False, sort_keys=True)


def editor_rows(body, revision):
    """Recognise only a supported, internally consistent editor document."""
    try:
        document = json.loads(body)
        vlans = document["authoring"]["vlans"]
        if not isinstance(vlans, list) or not 1 <= len(vlans) <= MAX_ROWS:
            return None
        rows = [{field: "" if row[field] is None else str(row[field]) for field in FIELDS} for row in vlans]
        layout, _, errors = build_layout(rows)
        if errors or json.loads(encode_template(layout, revision)) != document:
            return None
        return rows
    except (KeyError, ValueError, TypeError, RecursionError):
        return None