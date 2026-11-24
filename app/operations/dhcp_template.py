import json
import re

from app.operations.dhcp_plan import build_relative_scope_plan


LEASE_CHOICES = (1, 8, 30, 90, 180)
MAX_ROWS = 20
BASE_FIELDS = ("name", "vlan_id", "client_count", "lease_days", "start_octet")
FIELDS = (*BASE_FIELDS, "custom_exclusions")
EXCLUSION_LIMIT = 1200
RELATIVE_ADDRESS = re.compile(r"10\.x\.(0|[1-9][0-9]{0,2})\.(0|[1-9][0-9]{0,2})")


def number(value, label, low, high):
    value = value.strip()
    if not re.fullmatch(r"[0-9]{1,5}", value) or not low <= int(value) <= high:
        raise ValueError(f"{label} must be a whole number from {low} to {high}.")
    return int(value)


def parse_custom_exclusions(raw):
    """Return canonical editor text and the excluded host numbers per /24."""
    if not isinstance(raw, str) or len(raw) > EXCLUSION_LIMIT:
        raise ValueError(f"Use at most {EXCLUSION_LIMIT} characters for custom exclusions.")
    if not raw.strip():
        return "", {}

    def endpoint(value):
        match = RELATIVE_ADDRESS.fullmatch(value.strip())
        if not match:
            raise ValueError("Use 10.x.y.z for each exclusion address or range endpoint.")
        third, host = map(int, match.groups())
        if third > 255 or not 1 <= host <= 253:
            raise ValueError("Exclusion addresses need a third octet of 0-255 and a host of 1-253.")
        return third, host

    hosts_by_third = {}
    entries = []
    for entry in raw.split(","):
        parts = entry.split("-")
        if len(parts) > 2:
            raise ValueError("Separate exclusion entries with commas and use one hyphen per range.")
        third, first = endpoint(parts[0])
        other_third, last = endpoint(parts[-1])
        if third != other_third or first > last:
            raise ValueError("Use ascending exclusion ranges within one /24 subnet.")
        hosts_by_third.setdefault(third, set()).update(range(first, last + 1))
        start = f"10.x.{third}.{first}"
        entries.append(start if first == last else f"{start}-10.x.{third}.{last}")
    # Canonical spacing may increase length; bound the saved text as well.
    text = ", ".join(entries)
    if len(text) > EXCLUSION_LIMIT:
        raise ValueError(f"Use at most {EXCLUSION_LIMIT} characters after formatting exclusions.")
    return text, hosts_by_third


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
            exclusions, custom_hosts = parse_custom_exclusions(row.get("custom_exclusions", ""))
            request = {"name": name, "start_octet": start, "client_count": count,
                       "lease_days": lease, "custom_hosts": custom_hosts}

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
            **({"custom_exclusions": exclusions} if exclusions else {}),            
        })
        previews.append({**plan, "vlan_id": vlan})
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        group_key = f"{slug}-vlan-{vlan}"
        keys = []
        for sequence, scope in enumerate(plan["scopes"], 1):
            key = f"{group_key}-{sequence}"
            keys.append(key)
            scopes.append({
                "key": key,
                "name": f"{name} {sequence}" if plan["superscope_required"] else name,
                "vlanId": vlan,
                "network": scope["network"],
                "dynamicRange": {"start": scope["start_range"], "end": scope["end_range"]},
                "gateway": scope["gateway"],
                "leaseDuration": f"P{lease}D",
                "dnsProfile": "default",
                "exclusions": scope["exclusions"],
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
        rows = [
            {**{field: "" if row[field] is None else str(row[field]) for field in BASE_FIELDS},
             "custom_exclusions": row.get("custom_exclusions", "")}
            for row in vlans
        ]
        layout, _, errors = build_layout(rows)
        if errors or json.loads(encode_template(layout, revision)) != document:
            return None
        return rows
    except (KeyError, ValueError, TypeError, RecursionError):
        return None