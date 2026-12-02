"""Render a private, per-customer Asterisk/application bundle from one JSON profile.

Uses only Python's standard library so a clean Ubuntu host can validate and
render the configuration before installing the application or touching services.
"""

import argparse
import base64
import getpass
import hashlib
import importlib.util
import ipaddress
import json
import os
import re
import secrets
import stat
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
MARKER = "; Managed by ATOS customer-setup.\n"
BUNDLE_FILES = {
    "pjsip.conf",
    "pjsip-ats-customer.conf",
    "extensions.conf",
    "extensions-ats-customer.conf",
    "manager.conf",
    "manager-ats-beta.conf",
    "http.conf",
    "rtp.conf",
    "modules.conf",
    "nginx-http.conf",
    "nginx-https.conf",
    "credentials.json",
    "seed.json",
    "ats.env",
}


class ProfileError(ValueError):
    pass


def required_text(value, name, maximum=128):
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= maximum
        or any(ord(char) < 32 for char in value)
    ):
        raise ProfileError(f"Invalid field: {name}")
    return value


def hostname(value, name):
    required_text(value, name, 253)
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?", value):
        raise ProfileError(f"Invalid host: {name}")
    return value.lower()


def credential(value, name):
    required_text(value, name)
    if not re.fullmatch(r"[A-Za-z0-9_~!@$%^&*()+,./:=?{}|<>-]+", value):
        raise ProfileError(
            f"Unsupported characters in {name}; do not include whitespace, quotes or config delimiters"
        )
    return value


def normalize_number(value):
    if not isinstance(value, str):
        raise ProfileError("Every number must be a string")
    value = value.strip()
    if re.fullmatch(r"[0-9]{10}", value):
        return value
    if re.fullmatch(r"(?:\+7|7|8)[0-9]{10}", value):
        return value[-10:]
    raise ProfileError("Use a Russian number in +7, 7, 8 or 10-digit format")


def validate(raw):
    if not isinstance(raw, dict) or set(raw) - {
        "customer_name",
        "domain",
        "email",
        "public_ip",
        "channels",
        "calls_enabled",
        "sip",
        "operators",
    }:
        raise ProfileError("Invalid customer profile fields")
    name = required_text(raw.get("customer_name"), "customer_name", 120)
    domain = hostname(raw.get("domain"), "domain")
    if "." not in domain or domain[0].isdigit() and re.fullmatch(r"[0-9.]+", domain):
        raise ProfileError("domain must be a DNS hostname for HTTPS")
    email = required_text(raw.get("email"), "email", 254)
    if not re.fullmatch(r"[A-Za-z0-9_.+%-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", email):
        raise ProfileError("Invalid email")
    try:
        address = str(ipaddress.IPv4Address(raw.get("public_ip")))
    except (ValueError, TypeError):
        raise ProfileError("public_ip must be an IPv4 address") from None
    channels = raw.get("channels", 3)
    if type(channels) is not int or not 1 <= channels <= 100:
        raise ProfileError("channels must be an integer from 1 to 100")
    enabled = raw.get("calls_enabled", False)
    if type(enabled) is not bool:
        raise ProfileError("calls_enabled must be true or false")
    sip = raw.get("sip")
    if not isinstance(sip, dict) or set(sip) - {
        "server",
        "port",
        "auth_mode",
        "username",
        "password",
        "networks",
        "numbers",
    }:
        raise ProfileError("Invalid sip fields")
    host = hostname(sip.get("server"), "sip.server")
    port = sip.get("port", 5060)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ProfileError("Invalid sip.port")
    mode = sip.get("auth_mode", "registration")
    if mode not in {"registration", "ip"}:
        raise ProfileError("sip.auth_mode must be registration or ip")
    username = credential(sip.get("username"), "sip.username") if mode == "registration" else ""
    password = credential(sip.get("password"), "sip.password") if mode == "registration" else ""
    networks = sip.get("networks")
    if not isinstance(networks, list) or not 1 <= len(networks) <= 32:
        raise ProfileError("Provide the SIP signaling networks issued by the provider")
    checked_networks = []
    for network in networks:
        try:
            parsed = ipaddress.IPv4Network(network, strict=False)
        except (ValueError, TypeError):
            raise ProfileError("Invalid sip.networks CIDR") from None
        if parsed.prefixlen == 0:
            raise ProfileError("Do not identify the entire Internet as the provider")
        checked_networks.append(str(parsed))
    numbers = sip.get("numbers")
    if not isinstance(numbers, list) or not 1 <= len(numbers) <= 100:
        raise ProfileError("Provide between 1 and 100 issued numbers")
    numbers = [normalize_number(value) for value in numbers]
    if len(set(numbers)) != len(numbers):
        raise ProfileError("Duplicate numbers after normalization")
    operators = raw.get("operators", [])
    if not isinstance(operators, list) or len(operators) > 100:
        raise ProfileError("operators must be a list of up to 100 operators")
    checked_operators = []
    for operator in operators:
        if not isinstance(operator, dict) or set(operator) != {"name", "extension"}:
            raise ProfileError("Each operator needs name and extension")
        extension = operator["extension"]
        if not isinstance(extension, str) or not re.fullmatch(r"[0-9]{3,8}", extension):
            raise ProfileError("Operator extension must contain 3 to 8 digits")
        checked_operators.append(
            {"name": required_text(operator["name"], "operator.name", 120), "extension": extension}
        )
    if len({item["extension"] for item in checked_operators}) != len(checked_operators):
        raise ProfileError("Duplicate operator extensions")
    return {
        "customer_name": name,
        "domain": domain,
        "email": email,
        "public_ip": address,
        "channels": channels,
        "calls_enabled": enabled,
        "sip": {
            "server": host,
            "port": port,
            "auth_mode": mode,
            "username": username,
            "password": password,
            "networks": checked_networks,
            "numbers": numbers,
        },
        "operators": checked_operators,
    }


def read_private(path):
    if path.is_symlink() or not path.is_file() or stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ProfileError(
            "Profile/bundle files must be regular files readable only by their owner (chmod 600)"
        )
    if path.stat().st_size > 1024 * 1024:
        raise ProfileError("Profile is too large")
    return json.loads(path.read_text(encoding="utf-8"))


def private_write(path, contents):
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as output:
        output.write(contents)


def json_text(value):
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def render_pjsip(profile, operators):
    sip = profile["sip"]
    host, port = sip["server"], sip["port"]
    auth = "outbound_auth=mcm-auth\n" if sip["auth_mode"] == "registration" else ""
    result = (
        MARKER
        + f"""[global]
type=global
endpoint_identifier_order=ip,username

[transport-udp]
type=transport
protocol=udp
bind=0.0.0.0:5060
local_net=127.0.0.0/8
local_net=10.0.0.0/8
local_net=172.16.0.0/12
local_net=192.168.0.0/16
external_signaling_address={profile["public_ip"]}
external_media_address={profile["public_ip"]}

[mcm-aor]
type=aor
contact=sip:{host}:{port}
qualify_frequency=60

[mcm]
type=endpoint
identify_by=ip
transport=transport-udp
context=from-mcm
disallow=all
allow=alaw,ulaw
aors=mcm-aor
{auth}from_domain={host}
from_user={sip["numbers"][0]}
direct_media=no
rtp_symmetric=yes
force_rport=yes
rewrite_contact=yes

[mcm-identify]
type=identify
endpoint=mcm
"""
    )
    result += "".join(f"match={network}\n" for network in sip["networks"])
    if sip["auth_mode"] == "registration":
        result += f"""
[mcm-auth]
type=auth
auth_type=userpass
username={sip["username"]}
password={sip["password"]}

[mcm-registration]
type=registration
transport=transport-udp
outbound_auth=mcm-auth
server_uri=sip:{host}:{port}
client_uri=sip:{sip["username"]}@{host}:{port}
contact_user={sip["numbers"][0]}
retry_interval=60
forbidden_retry_interval=300
expiration=300
line=yes
endpoint=mcm
"""
    spec = importlib.util.spec_from_file_location(
        "cli_endpoints", ROOT / "deploy/asterisk/build_mcm_cli_endpoints.py"
    )
    aliases = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(aliases)
    result += "\n" + (
        aliases.render(sip["numbers"], host)
        .replace("outbound_auth=mcm-auth\n", auth)
        .replace("context=from-mcm\n", "context=ats-phone-deny\n")
        .replace("type=endpoint\n", "type=endpoint\nidentify_by=ip\n")
    )
    for operator in operators:
        extension = operator["extension"]
        result += f"""
[{extension}]
type=endpoint
transport=transport-udp
context=ats-phone-deny
disallow=all
allow=alaw,ulaw
auth=phone-auth-{extension}
aors={extension}
direct_media=no
rtp_symmetric=yes
force_rport=yes
rewrite_contact=yes

[phone-auth-{extension}]
type=auth
auth_type=userpass
username={extension}
password={operator["sip_password"]}

[{extension}]
type=aor
max_contacts=1
remove_existing=yes
qualify_frequency=30
"""
    return result


def render_inbound(profile):
    allowed = "|".join(profile["sip"]["numbers"])
    targets = "&".join(f"PJSIP/{item['extension']}" for item in profile["operators"])
    fallback = f" same => n,Dial({targets},25)\n" if targets else ""
    return (
        MARKER
        + f"""[from-mcm]
exten => _X.,1,Gosub(ats-client-inbound,s,1(${{EXTEN}}))
 same => n,Hangup()
exten => _+X.,1,Gosub(ats-client-inbound,s,1(${{EXTEN}}))
 same => n,Hangup()
exten => s,1,Gosub(ats-client-inbound,s,1())
 same => n,Hangup()

[ats-client-inbound]
exten => s,1,Set(CHANNEL(language)=ru)
 same => n,Set(ATS_TO=${{PJSIP_HEADER(read,To)}})
 same => n,Set(ATS_TO_USER=${{CUT(ATS_TO,@,1)}})
 same => n,Set(ATS_TO_NUMBER=${{FILTER(0-9,${{CUT(ATS_TO_USER,:,2)}})}})
 same => n,Set(ATS_DID=${{ATS_TO_NUMBER:-10}})
 same => n,GotoIf($[${{REGEX("^({allowed})$" ${{ATS_DID}})}} = 1]?route)
 same => n,Set(ATS_REQUEST=${{FILTER(0-9,${{ARG1}})}})
 same => n,Set(ATS_DID=${{ATS_REQUEST:-10}})
 same => n,GotoIf($[${{REGEX("^({allowed})$" ${{ATS_DID}})}} = 0]?reject)
 same => n(route),Ringing()
 same => n,Gosub(ats-beta-return-call,s,1(${{ATS_DID}}))
{fallback} same => n,Hangup()
 same => n(reject),Hangup(21)

[ats-phone-deny]
exten => _.,1,Hangup(21)
"""
    )


def nginx(domain, https=False):
    content = f"""# Managed by ATOS customer-setup.
server {{
    listen 80;
    server_name {domain};
    location ^~ /.well-known/acme-challenge/ {{ root /var/www/ats-acme; }}
    location / {{ return 301 https://{domain}$request_uri; }}
}}
"""
    if https:
        content += f"""server {{
    listen 443 ssl;
    server_name {domain};
    ssl_certificate /etc/letsencrypt/live/{domain}/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/{domain}/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    client_max_body_size 12m;
    location = /asterisk/ws {{
        proxy_pass http://127.0.0.1:8088/ws;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_read_timeout 3700s;
        proxy_buffering off;
    }}
    location / {{
        proxy_pass http://127.0.0.1:9130;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_read_timeout 3700s;
        proxy_buffering off;
    }}
}}
"""
    return content


def render(profile, output):
    profile = validate(profile)
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    os.chmod(output, 0o700)
    tenant_id = str(uuid4())
    ami_secret = secrets.token_urlsafe(36)
    operators = [
        {
            **item,
            "login": "operator" + item["extension"],
            "password": secrets.token_urlsafe(24),
            "sip_password": secrets.token_urlsafe(32),
        }
        for item in profile["operators"]
    ]
    credentials = {
        "tenant_id": tenant_id,
        "url": "https://" + profile["domain"],
        "admin_login": "admin",
        "admin_password": secrets.token_urlsafe(24),
        "operators": operators,
    }
    files = {
        "pjsip.conf": MARKER + '#include "pjsip-ats-customer.conf"\n',
        "pjsip-ats-customer.conf": render_pjsip(profile, operators),
        "extensions.conf": MARKER + "[general]\nstatic=yes\nwriteprotect=yes\n"
        '#include "extensions-ats-beta.conf"\n#include "extensions-ats-beta-callback.conf"\n'
        '#include "extensions-ats-beta-return-call.conf"\n#include "extensions-ats-customer.conf"\n',
        "extensions-ats-customer.conf": render_inbound(profile),
        "manager.conf": MARKER
        + "[general]\nenabled=yes\nwebenabled=no\nbindaddr=127.0.0.1\nport=5038\n"
        '#include "manager-ats-beta.conf"\n',
        "manager-ats-beta.conf": MARKER + f"[ats-beta]\nsecret={ami_secret}\ndeny=0.0.0.0/0.0.0.0\n"
        "permit=127.0.0.1/255.255.255.255\nread=call,user\nwrite=originate,call,system\n",
        "http.conf": MARKER + "[general]\nenabled=yes\nbindaddr=127.0.0.1\nbindport=8088\n",
        "rtp.conf": MARKER + "[general]\nrtpstart=10000\nrtpend=20000\nstrictrtp=yes\n",
        "modules.conf": MARKER
        + "[modules]\nautoload=yes\nnoload=chan_sip.so\nnoload=chan_console.so\nnoload=chan_alsa.so\n",
        "nginx-http.conf": nginx(profile["domain"]),
        "nginx-https.conf": nginx(profile["domain"], True),
        "credentials.json": json_text(credentials),
        "seed.json": json_text(
            {
                **credentials,
                "customer_name": profile["customer_name"],
                "channels": profile["channels"],
                "numbers": ["+7" + value for value in profile["sip"]["numbers"]],
            }
        ),
    }
    environment = {
        "ATS_DEPLOYMENT": "production",
        "ATS_INSTANCE_NAME": "ats-" + tenant_id[:8],
        "ATS_DATABASE_URL": "postgresql+psycopg://ats-beta@/ats_beta?host=/var/run/postgresql",
        "ATS_PUBLIC_ORIGIN": "https://" + profile["domain"],
        "ATS_SECURE_COOKIES": "true",
        "ATS_LIVE_CALLS_ENABLED": str(profile["calls_enabled"]).lower(),
        "ATS_TELEPHONY_TENANT_ID": tenant_id,
        "ATS_AMO_TENANT_ID": tenant_id,
        "ATS_CRM_ENABLED": "false",
        "ATS_INBOUND_ENABLED": "true",
        "ATS_AMI_HOST": "127.0.0.1",
        "ATS_AMI_PORT": "5038",
        "ATS_AMI_TLS": "false",
        "ATS_AMI_USER": "ats-beta",
        "ATS_AMI_SECRET": ami_secret,
        "ATS_AMI_TRUNK": "mcm",
        "ATS_AMI_CLI_ENDPOINT_PREFIX": "mcm-cli-",
        "ATS_AMI_CALLER_ID": profile["sip"]["numbers"][0],
        "ATS_AMI_CONTEXT": "ats-beta",
        "ATS_AMI_ANSWER_CONTEXT": "ats-beta-answer",
        "ATS_CALLBACK_ENABLED": "true",
        "ATS_MEDIA_ENABLED": "true",
        "ATS_WEBRTC_ENABLED": "false",
        "ATS_RECORDINGS_DIR": "/var/lib/ats-beta/recordings",
        "ATS_EVENTS_ENABLED": "true",
        "ATS_CONNECTION_ENCRYPTION_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
    }
    files["ats.env"] = "".join(f"{key}={value}\n" for key, value in environment.items())
    hashes = {}
    for name, value in files.items():
        private_write(output / name, value)
        hashes[name] = hashlib.sha256(value.encode()).hexdigest()
    plan = {
        "version": 1,
        "tenant_id": tenant_id,
        "domain": profile["domain"],
        "email": profile["email"],
        "public_ip": profile["public_ip"],
        "numbers": len(profile["sip"]["numbers"]),
        "operators": len(operators),
        "channels": profile["channels"],
        "calls_enabled": profile["calls_enabled"],
        "files": hashes,
    }
    private_write(output / "plan.json", json_text(plan))
    return plan


def verify_bundle(folder):
    if folder.is_symlink() or stat.S_IMODE(folder.stat().st_mode) & 0o077:
        raise ProfileError("Bundle directory must be private (chmod 700)")
    plan = read_private(folder / "plan.json")
    if plan.get("version") != 1:
        raise ProfileError("Unsupported bundle version")
    if set(plan.get("files", {})) != BUNDLE_FILES:
        raise ProfileError("Incomplete deployment bundle")
    if hostname(plan.get("domain"), "domain") != plan["domain"]:
        raise ProfileError("Invalid deployment domain")
    from uuid import UUID

    UUID(plan["tenant_id"])
    for name, digest in plan["files"].items():
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
            raise ProfileError("Invalid bundle filename")
        path = folder / name
        if path.is_symlink() or not path.is_file() or stat.S_IMODE(path.stat().st_mode) & 0o077:
            raise ProfileError("Bundle files must be private regular files")
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ProfileError(
                "Bundle changed after rendering; render a new bundle from the profile"
            )
    return plan


def initialize(path):
    if path.exists() or path.is_symlink():
        raise ProfileError(
            "Choose a new profile filename; existing credentials are never overwritten"
        )
    host = input("SIP server: ").strip()
    try:
        default_network = str(ipaddress.IPv4Network(host + "/32"))
    except ValueError:
        default_network = ""
    raw = {
        "customer_name": input("Customer name: ").strip(),
        "domain": input("ATS domain (DNS must point to VPS): ").strip(),
        "email": input("Email for HTTPS certificate: ").strip(),
        "public_ip": input("VPS public IPv4: ").strip(),
        "channels": int(input("Provider simultaneous channels [3]: ").strip() or "3"),
        "calls_enabled": False,
        "sip": {
            "server": host,
            "port": 5060,
            "auth_mode": "registration",
            "username": input("SIP login: ").strip(),
            "password": getpass.getpass("SIP password: "),
            "networks": (
                input(f"Provider signaling CIDRs [{default_network}]: ").strip() or default_network
            ).split(),
            "numbers": re.split(
                r"[,\s]+", input("Issued numbers, separated by spaces or commas: ").strip()
            ),
        },
        "operators": [{"name": "Оператор 1", "extension": "711"}],
    }
    # Keep the original +7 notation for readability in the customer profile.
    validate(raw)
    private_write(path, json_text(raw))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    init = sub.add_parser("init")
    init.add_argument("--config", required=True, type=Path)
    build = sub.add_parser("render")
    build.add_argument("--config", required=True, type=Path)
    build.add_argument("--output", required=True, type=Path)
    check = sub.add_parser("verify")
    check.add_argument("--bundle", required=True, type=Path)
    check.add_argument(
        "--field", choices=["domain", "email", "tenant_id", "public_ip", "operators"]
    )
    args = parser.parse_args()
    try:
        if args.action == "init":
            initialize(args.config)
            print(f"Private profile created: {args.config}")
        elif args.action == "render":
            plan = render(read_private(args.config), args.output)
            print(
                f"Private deployment bundle: {args.output}\nNumbers: {plan['numbers']}; channels: {plan['channels']}"
            )
        else:
            plan = verify_bundle(args.bundle)
            print(plan[args.field] if args.field else "Bundle hashes and permissions verified")
    except (ProfileError, OSError, ValueError, KeyError) as exc:
        # Never echo parser exceptions containing SIP passwords or profile text.
        detail = str(exc) if isinstance(exc, ProfileError) else type(exc).__name__
        raise SystemExit("Customer setup failed: " + detail) from None


if __name__ == "__main__":
    main()
