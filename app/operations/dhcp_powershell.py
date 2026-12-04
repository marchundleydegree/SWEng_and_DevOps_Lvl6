import json
from base64 import b64encode
from ipaddress import IPv4Address, IPv4Network

from app.operations.dhcp_template import editor_rows


SITE_TOKEN = "${SITE_OCTET}"


def resolve_site_plan(body, revision, site_octet):
    if type(site_octet) is not int or not 1 <= site_octet <= 254:
        raise ValueError("The academy needs a site octet from 1 to 254.")
    if editor_rows(body, revision) is None:
        raise ValueError("Select a valid structured DHCP draft before generating a preview.")
    document = json.loads(body)

    def replace_site(value):
        return value.replace(SITE_TOKEN, str(site_octet))

    def ip(value):
        return str(IPv4Address(replace_site(value)))

    scopes = []
    for item in document["scopes"]:
        network = IPv4Network(replace_site(item["network"]))
        pool = item["dynamicRange"]
        profile = document["dnsProfiles"][item["dnsProfile"]]
        scopes.append({
            "key": item["key"], "name": item["name"], "vlan": item["vlanId"],
            "network": str(network), "scope_id": str(network.network_address),
            "broadcast": str(network.broadcast_address), "mask": str(network.netmask),
            "start": ip(pool["start"]), "end": ip(pool["end"]), "gateway": ip(item["gateway"]),
            "lease_days": int(item["leaseDuration"][1:-1]),
            "dns_domain": profile["domainName"], "dns": [ip(value) for value in profile["servers"]],
            "exclusions": [(ip(entry["start"]), ip(entry["end"])) for entry in item["exclusions"]],
        })

    by_key = {scope["key"]: scope for scope in scopes}
    superscopes = []
    for group in document["superScopes"]:
        members = [by_key[key] for key in group["scopeKeys"]]
        name = f"site-{site_octet}-vlan-{members[0]['vlan']}"
        for member in members:
            member["superscope"] = name
        superscopes.append({"name": name, "scope_ids": [member["scope_id"] for member in members]})
    return {"site_octet": site_octet, "revision": revision, "scopes": scopes, "superscopes": superscopes}


def ps_string(value):
    """Render data as a PowerShell string, never as script syntax."""
    if value.isascii() and value.isprintable():
        return "'" + value.replace("'", "''") + "'"
    # PowerShell treats smart quotes as delimiters too; use an ASCII expression
    # for non-ASCII data so even those characters round-trip as literal text.
    encoded = b64encode(value.encode("utf-8")).decode("ascii")
    return f"([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded}')))"


def ps_list(values):
    return ", ".join(ps_string(value) for value in values)

# Compare teh whole subnet rangesd, matching scope on its own would miss any overlap with
# larger existing subnet
PREFLIGHT = r"""
function Get-IPv4Number([System.Net.IPAddress]$Address) {
    $bytes = $Address.GetAddressBytes()
    if ($bytes.Length -ne 4) { throw 'The DHCP preflight expected an IPv4 address.' }
    return ([uint64]$bytes[0] * 16777216 + [uint64]$bytes[1] * 65536 +
            [uint64]$bytes[2] * 256 + [uint64]$bytes[3])
}

$existingScopes = @(Get-DhcpServerv4Scope -ComputerName $ComputerName -ErrorAction Stop)
foreach ($existing in $existingScopes) {
    $first = Get-IPv4Number $existing.ScopeId
    $last = $first + ([uint64]4294967295 - (Get-IPv4Number $existing.SubnetMask))
    foreach ($planned in $plannedNetworks) {
        if ((Get-IPv4Number $planned.First) -le $last -and (Get-IPv4Number $planned.Last) -ge $first) {
            throw "Existing DHCP scope $($existing.ScopeId) overlaps planned subnet $($planned.First)/24. No changes made."
        }
    }
}
"""


def render_powershell(plan):
    lines = [
        "# DRAFT SITE CONFIGURATION - not approved for technician release",
        f"# Site octet {plan['site_octet']}; DHCP template revision {plan['revision']}",
        "# New inactive scopes only. Run as a .ps1 with an explicit DHCP server in an isolated lab.",
        "param([Parameter(Mandatory=$true)][ValidateNotNullOrEmpty()][string]$ComputerName)",
        "", "Import-Module DhcpServer -ErrorAction Stop", "", "$plannedNetworks = @(",
    ]
    for scope in plan["scopes"]:
        lines.append(f"    @{{First = '{scope['scope_id']}'; Last = '{scope['broadcast']}'}}")
    lines.extend([")", PREFLIGHT.strip(), ""])

    if plan["superscopes"]:
        names = ps_list(group["name"] for group in plan["superscopes"])
        lines.extend([
            f"$plannedSuperscopes = @({names})",
            "$existingSuperscopes = @(Get-DhcpServerv4Superscope -ComputerName $ComputerName -ErrorAction Stop)",
            "foreach ($existing in $existingSuperscopes) {",
            "    if ($plannedSuperscopes -contains $existing.SuperscopeName) {",
            "        throw \"Superscope $($existing.SuperscopeName) already exists. No changes made.\"",
            "    }", "}", "",
        ])

    target = "-ComputerName $ComputerName -ErrorAction Stop"
    for scope in plan["scopes"]:
        scope_id = ps_string(scope["scope_id"])
        lines.append(
            f"Add-DhcpServerv4Scope {target} -Name {ps_string(scope['name'])} "
            f"-StartRange {ps_string(scope['start'])} -EndRange {ps_string(scope['end'])} "
            f"-SubnetMask {ps_string(scope['mask'])} "
            f"-LeaseDuration (New-TimeSpan -Days {scope['lease_days']}) -State InActive"
        )
        for start, end in scope["exclusions"]:
            lines.append(
                f"Add-DhcpServerv4ExclusionRange {target} -ScopeId {scope_id} "
                f"-StartRange {ps_string(start)} -EndRange {ps_string(end)}"
            )
        lines.extend([
            f"Set-DhcpServerv4OptionValue {target} -ScopeId {scope_id} "
            f"-Router {ps_string(scope['gateway'])} -DnsServer {ps_list(scope['dns'])} "
            f"-DnsDomain {ps_string(scope['dns_domain'])}", "",
        ])

    for group in plan["superscopes"]:
        lines.append(
            f"Add-DhcpServerv4Superscope {target} -SuperscopeName {ps_string(group['name'])} "
            f"-ScopeId {ps_list(group['scope_ids'])}"
        )
    return "\n".join(lines).rstrip() + "\n"