"""Load the generated customer configuration in isolated real Asterisk 20.

Run explicitly: pytest tests/native/customer_setup_smoke.py
No container network or real SIP provider access is permitted by this test.
"""

import json
import shutil
import subprocess
import time
from pathlib import Path
from uuid import uuid4

import pytest
from test_customer_setup import module
from test_customer_setup import profile as profile_fixture

profile = profile_fixture
IMAGE = (
    "andrius/asterisk:20@sha256:05391d46660b1dcadd193e265758fb06a785ad484b7add2a0cb0ba5e50a76929"
)


@pytest.mark.parametrize("mode", ["registration", "ip"])
def test_generated_trunk_and_every_pool_number_load_in_real_asterisk(profile, tmp_path, mode):
    root = Path(__file__).parents[2]
    profile["sip"].update(server="127.0.0.1", port=9, networks=["127.0.0.1/32"], auth_mode=mode)
    bundle = tmp_path / "bundle"
    module("customer-setup.py").render(profile, bundle)
    for path in (root / "deploy/asterisk").glob("extensions-ats-beta*.conf"):
        shutil.copy(path, bundle / path.name)
    (bundle / "asterisk.conf").write_text(
        "[directories]\nastetcdir=/input\nastmoddir=/usr/lib/asterisk/modules\n"
        "astvarlibdir=/var/lib/asterisk\nastdatadir=/var/lib/asterisk\nastdbdir=/tmp\n"
        "astlogdir=/tmp\nastrundir=/tmp\nastspooldir=/var/spool/asterisk\n[options]\nverbose=2\n"
    )
    (bundle / "logger.conf").write_text("[logfiles]\nconsole=notice,warning,error\n")
    container = "atos-customer-native-" + uuid4().hex[:10]
    subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--network",
            "none",
            "--name",
            container,
            "--mount",
            f"type=bind,src={bundle},dst=/input,readonly",
            "--entrypoint",
            "asterisk",
            IMAGE,
            "-f",
            "-n",
            "-C",
            "/input/asterisk.conf",
        ],
        check=True,
        capture_output=True,
    )

    def cli(command):
        return subprocess.run(
            [
                "docker",
                "exec",
                container,
                "asterisk",
                "-C",
                "/input/asterisk.conf",
                "-rx",
                command,
            ],
            capture_output=True,
            text=True,
        ).stdout

    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            output = cli("pjsip show endpoints")
            if "mcm-cli-9990001015" in output:
                break
            time.sleep(0.2)
        assert "Objects found: 17" in output, output
        assert "max_contacts" in cli("pjsip show aor 711")
        assert "context" in cli("pjsip show endpoint mcm")
        alias = cli("pjsip show endpoint mcm-cli-9990001001")
        assert "ats-phone-deny" in alias and "identify_by" in alias
        dialplan = cli("dialplan show ats-client-inbound")
        assert "ats-beta-return-call" in dialplan and "9990001015" in dialplan
        assert ("mcm-registration" in cli("pjsip show registrations")) == (mode == "registration")
        assert "0 modules loaded" in cli("module show like chan_sip")
        logs = subprocess.check_output(
            ["docker", "logs", container], stderr=subprocess.STDOUT, text=True
        )
        assert not any(
            word in logs
            for word in [
                "Could not create an object of type",
                "Unable to find option suitable",
                "parse error",
            ]
        )
        result = {
            "mode": mode,
            "numbers": 15,
            "endpoints": 17,
            "network": "none",
            "calls_placed": False,
        }
        artifact = root / "artifacts" / f"customer-native-{mode}.json"
        artifact.parent.mkdir(exist_ok=True)
        artifact.write_text(json.dumps(result, indent=2))
    finally:
        subprocess.run(["docker", "rm", "-f", container], check=True, capture_output=True)
