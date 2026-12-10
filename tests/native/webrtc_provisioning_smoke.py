"""Real PJSIP reload, SIP authentication and live Local-channel preservation.

Build tests/native/Dockerfile.ubuntu as ats-regression-asterisk-ubuntu:24.04,
then run explicitly with PYTHONPATH=tests:tests/native and ATS_TEST_DATABASE_URL.
The container has no external network; no real calls are placed.
"""

import configparser
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from test_customer_setup import module
from test_customer_setup import profile as profile_fixture
from test_webrtc_autoprovision import auto_config as auto_config_fixture
from test_webrtc_autoprovision import operator_command
from test_webrtc_setup import script

profile, auto_config = profile_fixture, auto_config_fixture

CAPABILITY_LAUNCHER = r'''
import ctypes, os, sys

class Header(ctypes.Structure):
    _fields_ = [('version', ctypes.c_uint32), ('pid', ctypes.c_int)]

class Data(ctypes.Structure):
    _fields_ = [('effective', ctypes.c_uint32), ('permitted', ctypes.c_uint32),
               ('inheritable', ctypes.c_uint32)]

libc = ctypes.CDLL(None, use_errno=True)
header, data = Header(0x20080522, 0), (Data * 2)()
assert libc.capget(ctypes.byref(header), ctypes.byref(data)) == 0
requested = [int(value) for value in sys.argv[1].split(',') if value]
# Reproduce the VPS: root, SETUID allowed in the bounding set and NoNewPrivileges,
# but SETUID
# absent from permitted/effective capabilities unless explicitly retained.
if 7 not in requested:
    data[0].permitted &= ~(1 << 7)
    data[0].effective &= ~(1 << 7)
for cap in requested:
    data[cap // 32].inheritable |= 1 << (cap % 32)
assert libc.capset(ctypes.byref(header), ctypes.byref(data)) == 0
for cap in requested:
    assert libc.prctl(47, 2, cap, 0, 0) == 0, 'PR_CAP_AMBIENT_RAISE failed'
os.execv(sys.executable, [sys.executable, '-c', sys.argv[2]])
'''

EXPORT_DRIVER = r'''
import ctypes, json, os, pwd, runpy, stat, subprocess, sys
from pathlib import Path
assert ctypes.CDLL(None).prctl(39, 0, 0, 0, 0) == 1, 'no_new_privs must be enabled'
account = pwd.getpwnam('ats-beta')
identity = subprocess.run([sys.executable, '-c',
    'import json, os; from pathlib import Path; '
    'print(json.dumps({"uid": os.geteuid(), "capabilities": [line for line in '
    'Path("/proc/self/status").read_text().splitlines() '
    'if line.startswith(("CapEff:", "CapPrm:", "CapAmb:"))]}))'],
    user=account.pw_uid, group=account.pw_gid, extra_groups=[],
    capture_output=True, text=True, check=True)
identity = json.loads(identity.stdout)
assert identity['uid'] == account.pw_uid
assert all(int(line.split(':', 1)[1].strip(), 16) == 0 for line in identity['capabilities'])
values = json.loads(Path('/input/export.json').read_text())
folder = Path('/tmp/export')
folder.mkdir(mode=0o700)
os.chown(folder, account.pw_uid, account.pw_gid)
config = Path('/tmp/service.env')
config.write_text('\n'.join(f'{key}={value}' for key, value in values.items()) + '\n')
os.chown(config, 0, account.pw_gid)
config.chmod(0o640)
installer = runpy.run_path('/opt/ats-beta/scripts/install-widget-webrtc.py')
snapshots = []
for number in range(2):
    private = folder / f'devices-{number}.json'
    installer['export_devices'](config, private, quiet=True)
    assert private.stat().st_uid == account.pw_uid
    assert stat.S_IMODE(private.stat().st_mode) == 0o600
    snapshots.append(json.loads(private.read_text()))
assert len(snapshots[0]) == 8 and snapshots[0] == snapshots[1]
print('Real service UID/GID export passed with read-only root and no_new_privs')
'''

REGISTER = r'''
import hashlib, json, re, socket
from uuid import uuid4
device = json.load(open('/input/test-device.json'))
username, password = device['username'], device['password']
sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.bind(('127.0.0.1', 0))
sock.settimeout(4)
port = sock.getsockname()[1]
uri = 'sip:ats.example.invalid'
call = uuid4().hex
def exchange(cseq, auth=''):
    message = (f'REGISTER {uri} SIP/2.0\r\n'
        f'Via: SIP/2.0/UDP 127.0.0.1:{port};rport;branch=z9hG4bK{uuid4().hex}\r\n'
        f'From: <sip:{username}@ats.example.invalid>;tag={call}\r\n'
        f'To: <sip:{username}@ats.example.invalid>\r\nCall-ID: {call}\r\n'
        f'CSeq: {cseq} REGISTER\r\nContact: <sip:{username}@127.0.0.1:{port}>\r\n'
        f'Expires: 300\r\n{auth}Content-Length: 0\r\n\r\n')
    sock.sendto(message.encode(), ('127.0.0.1', 5060))
    return sock.recv(16384).decode()
challenge = exchange(1)
assert challenge.startswith('SIP/2.0 401'), challenge.splitlines()[0]
header = next(line for line in challenge.splitlines() if line.lower().startswith('www-authenticate:'))
fields = dict(re.findall(r'(\w+)="([^"]*)"', header))
nonce, realm, cnonce = fields['nonce'], fields['realm'], uuid4().hex
def md5(text): return hashlib.md5(text.encode()).hexdigest()
ha1, ha2 = md5(f'{username}:{realm}:{password}'), md5(f'REGISTER:{uri}')
extra = ''
if fields.get('qop'):
    digest = md5(f'{ha1}:{nonce}:00000001:{cnonce}:auth:{ha2}')
    extra = f', qop=auth, nc=00000001, cnonce="{cnonce}"'
else:
    digest = md5(f'{ha1}:{nonce}:{ha2}')
if fields.get('opaque'): extra += f', opaque="{fields["opaque"]}"'
auth = (f'Authorization: Digest username="{username}", realm="{realm}", nonce="{nonce}", '
        f'uri="{uri}", response="{digest}", algorithm=MD5{extra}\r\n')
answer = exchange(2, auth)
assert answer.startswith('SIP/2.0 200'), answer.splitlines()[0]
print('SIP digest registration succeeded')
'''


def test_real_service_uid_exports_private_devices_under_no_new_privileges_and_readonly_root(
    logged, auto_config, tenants, tmp_path,
):
    import site

    from sqlalchemy.engine import make_url

    project = Path(__file__).parents[2]
    response = logged.post("/api/v2/users/save", json=operator_command())
    assert response.status_code == 200, response.text
    build = tmp_path / "image"
    build.mkdir()
    (build / "Dockerfile").write_text(
        "FROM ats-regression-asterisk-ubuntu:24.04\n"
        # Match the owner of the private read-only source/dependency mounts;
        # the container parent still runs as root and must genuinely drop UID.
        f"RUN groupadd -o -g {os.getegid()} ats-beta && useradd -o -u {os.geteuid()} -g ats-beta -M ats-beta\n"
        "RUN mkdir -p /opt/ats-beta/.venv/bin && ln -s /usr/bin/python3 /opt/ats-beta/.venv/bin/python\n")
    image = "ats-webrtc-export-regression:24.04"
    subprocess.run(["docker", "build", "--network", "none", "-q", "-t", image, str(build)],
                   check=True, capture_output=True, timeout=60)
    url = make_url(os.environ["ATS_TEST_DATABASE_URL"])
    socket = url.query["host"]
    values = {"ATS_DATABASE_URL": url.set(query={"host": "/var/run/postgresql"}).render_as_string(hide_password=False),
              "ATS_TELEPHONY_TENANT_ID": str(tenants[0]), "ATS_AMO_TENANT_ID": str(tenants[0]),
              "ATS_CONNECTION_ENCRYPTION_KEY": os.environ["ATS_CONNECTION_ENCRYPTION_KEY"]}
    source = tmp_path / "export.json"
    source.write_text(json.dumps(values))
    source.chmod(0o600)
    unit = configparser.ConfigParser(interpolation=None)
    unit.read(project / "deploy/ubuntu/ats-beta-webrtc-sync.service")
    names = unit.get("Service", "AmbientCapabilities", fallback="").split()
    capabilities = {"CAP_SETUID": 7, "CAP_SETGID": 6}
    retained = ",".join(str(capabilities[name]) for name in names)
    dependencies = site.getsitepackages()[0]
    result = subprocess.run([
        "docker", "run", "--rm", "--network", "none", "--read-only",
        "--security-opt", "no-new-privileges", "--tmpfs", "/tmp:rw,mode=1777",
        "--mount", f"type=bind,src={source},dst=/input/export.json,readonly",
        "--mount", f"type=bind,src={project / 'scripts'},dst=/opt/ats-beta/scripts,readonly",
        "--mount", f"type=bind,src={project / 'src'},dst=/opt/ats-beta/src,readonly",
        "--mount", f"type=bind,src={dependencies},dst=/deps,readonly",
        "--mount", f"type=bind,src={socket},dst=/var/run/postgresql,readonly",
        "--env", "PYTHONPATH=/deps:/opt/ats-beta/src", "--env", "PYTHONDONTWRITEBYTECODE=1",
        "--entrypoint", "python3", image, "-c", CAPABILITY_LAUNCHER, retained, EXPORT_DRIVER,
    ], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Real service UID/GID export passed" in result.stdout


def test_new_operator_registers_without_restarting_calls_or_changing_existing_devices(
    logged, auto_config, factory, tenants, profile, tmp_path, monkeypatch,
):
    project = Path(__file__).parents[2]
    profile["sip"].update(server="127.0.0.2", port=9, networks=["127.0.0.2/32"], auth_mode="ip")
    bundle = tmp_path / "bundle"
    module("customer-setup.py").render(profile, bundle)
    for path in (project / "deploy/asterisk").glob("extensions-ats-beta*.conf"):
        shutil.copy(path, bundle / path.name)
    installer = script("install-widget-webrtc.py")
    target = bundle / "pjsip-ats-beta-webrtc.conf"
    target.write_text(installer.render_devices([], "ats.example.invalid"))
    pjsip = bundle / "pjsip.conf"
    pjsip.write_text(installer.with_include(pjsip.read_text(), target.name))
    (bundle / "extensions.conf").write_text(
        "[sync-keepalive]\nexten=>s,1,Answer()\nsame=>n,Wait(120)\nsame=>n,Hangup()\n")
    (bundle / "http.conf").write_text("[general]\nenabled=yes\nbindaddr=127.0.0.1\nbindport=8088\n")
    (bundle / "asterisk.conf").write_text(
        "[directories]\nastetcdir=/input\nastmoddir=/usr/lib/asterisk/modules\n"
        "astvarlibdir=/var/lib/asterisk\nastdatadir=/usr/share/asterisk\nastdbdir=/tmp\n"
        "astlogdir=/tmp\nastrundir=/tmp\nastspooldir=/var/spool/asterisk\n[options]\nverbose=2\n")
    (bundle / "logger.conf").write_text("[logfiles]\nconsole=notice,warning,error\n")
    (bundle / "register.py").write_text(REGISTER)
    config = tmp_path / "ats.env"
    config.write_text("\n".join(f"{key}={value}" for key, value in {
        "ATS_DATABASE_URL": os.environ["ATS_TEST_DATABASE_URL"],
        "ATS_TELEPHONY_TENANT_ID": tenants[0], "ATS_AMO_TENANT_ID": tenants[0],
        "ATS_CONNECTION_ENCRYPTION_KEY": os.environ["ATS_CONNECTION_ENCRYPTION_KEY"],
        "ATS_WEBRTC_ENABLED": "true", "ATS_WEBRTC_SIP_DOMAIN": "ats.example.invalid",
    }.items()) + "\n")
    config.chmod(0o600)
    state = tmp_path / "state"
    run = subprocess.run
    name = "ats-webrtc-provision-" + uuid4().hex[:10]
    run(["docker", "run", "-d", "--network", "none", "--name", name, "--mount",
         f"type=bind,src={bundle},dst=/input,readonly", "--entrypoint", "asterisk",
         "ats-regression-asterisk-ubuntu:24.04", "-f", "-n", "-C", "/input/asterisk.conf"],
        check=True, capture_output=True)

    def cli(command):
        result = run(["docker", "exec", name, "asterisk", "-C", "/input/asterisk.conf", "-rx", command],
                     capture_output=True, text=True)
        with (tmp_path / "cli.log").open("a") as output:
            output.write(command + "\n" + result.stdout + result.stderr)
        return result.stdout

    def channels():
        return [row for row in cli("core show channels concise").splitlines() if "!" in row]

    def service_run(command, **kwargs):
        if "user" in kwargs:
            kwargs = {key: value for key, value in kwargs.items() if key not in {"user", "group", "extra_groups"}}
        if command[:2] == ["asterisk", "-rx"]:
            command = ["docker", "exec", name, "asterisk", "-C", "/input/asterisk.conf", "-rx", command[2]]
        return run(command, **kwargs)

    # Keep real private writes and the real unprivileged SQL exporter. The host
    # test user cannot chown root files; the container runs isolated Asterisk.
    account = SimpleNamespace(pw_uid=os.geteuid(), pw_gid=os.getegid(), gr_gid=os.getegid())
    monkeypatch.setattr(installer.pwd, "getpwnam", lambda value: account)
    monkeypatch.setattr(installer.grp, "getgrnam", lambda value: account)
    write = installer.write_private
    monkeypatch.setattr(installer, "write_private", lambda path, contents, uid, gid, mode:
                        write(path, contents, os.geteuid(), os.getegid(), mode))
    monkeypatch.setattr(installer.subprocess, "run", service_run)
    provision = script("provision-webrtc-devices.py").provision
    before = {path.name: path.read_bytes() for path in bundle.glob("*.conf") if path != target}

    def register(device):
        (bundle / "test-device.json").write_text(json.dumps(device))
        result = run(["docker", "exec", name, "python3", "/input/register.py"],
                     capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, result.stdout + result.stderr

    try:
        deadline = time.monotonic() + 20
        while "mcm-cli-9990001015" not in cli("pjsip show endpoints"):
            assert time.monotonic() < deadline, "Asterisk did not load the initial configuration"
            time.sleep(0.2)
        cli("core waitfullybooted")
        assert "20.6.0" in run(["docker", "exec", name, "asterisk", "-V"], capture_output=True, text=True).stdout
        created = logged.post("/api/v2/users/save", json=operator_command(extension="711"))
        assert created.status_code == 200, created.text
        assert installer.sync_devices(config, bundle, state)
        with factory.begin() as db:
            original = provision(db, tenants[0])
        register(original[0])
        cli("channel originate Local/s@sync-keepalive/n application Wait 120")
        deadline = time.monotonic() + 5
        while True:
            current_channels = channels()
            if len(current_channels) == 2 and all("!Up!" in row for row in current_channels):
                break
            assert time.monotonic() < deadline, "The isolated keepalive call did not start"
            time.sleep(0.1)
        channel_ids = {row.split("!")[-1] for row in current_channels}
        added = logged.post("/api/v2/users/save", json=operator_command(login="mikhail", extension="777"))
        assert added.status_code == 200, added.text
        assert installer.sync_devices(config, bundle, state)
        with factory.begin() as db:
            current = provision(db, tenants[0])
        assert len(current) == 16 and all(device in current for device in original)
        fresh = next(device for device in current if device not in original)
        register(fresh)
        register(original[0])
        assert {row.split("!")[-1] for row in channels()} == channel_ids
        assert not installer.sync_devices(config, bundle, state)
        assert logged.post("/api/v2/users/delete", json={"id": added.json()["id"]}).status_code == 200
        assert installer.sync_devices(config, bundle, state)
        assert fresh["endpoint"] not in cli("pjsip show endpoints")
        register(original[0])
        assert {row.split("!")[-1] for row in channels()} == channel_ids
        assert all((bundle / filename).read_bytes() == contents for filename, contents in before.items())
    finally:
        (tmp_path / "asterisk.log").write_text(run(["docker", "logs", name], capture_output=True, text=True).stdout)
        run(["docker", "rm", "-f", name], check=True, capture_output=True)
