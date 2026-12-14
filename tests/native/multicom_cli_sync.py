"""Run with ATS_NATIVE_ASTERISK_IMAGE and python3 tests/native/multicom_cli_sync.py."""

import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).parents[2]


class NativePoolSyncTest(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("ATS_NATIVE_ASTERISK_IMAGE"), "Requires an isolated Asterisk image")
    def test_udp_pool_sync(self):
        self.exercise("udp")

    @unittest.skipUnless(os.environ.get("ATS_NATIVE_ASTERISK_IMAGE"), "Requires an isolated Asterisk image")
    def test_tcp_pool_sync(self):
        self.exercise("tcp")

    def exercise(self, protocol):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            (path / "asterisk.conf").write_text(
                "[directories]\nastetcdir=/input\nastmoddir=/usr/lib/asterisk/modules\n"
                "astvarlibdir=/var/lib/asterisk\nastdatadir=/usr/share/asterisk\nastdbdir=/tmp\n"
                "astlogdir=/tmp\nastrundir=/var/run/asterisk\nastspooldir=/var/spool/asterisk\n"
            )
            (path / "modules.conf").write_text("[modules]\nautoload=yes\n")
            (path / "extensions.conf").write_text("[ats-phone-deny]\nexten => _.,1,Hangup(21)\n")
            original = (f"[transport-{protocol}]\ntype=transport\nprotocol={protocol}\nbind=127.0.0.1:5060\n"
                        "[mcm-aor]\ntype=aor\ncontact=sip:127.0.0.1:5099\n"
                        "[mcm-auth]\ntype=auth\nauth_type=userpass\nusername=fixture\npassword=fixture-secret\n"
                        f"[mcm]\ntype=endpoint\ntransport=transport-{protocol}\naors=mcm-aor\noutbound_auth=mcm-auth\n"
                        "from_domain=95.128.224.47\nfrom_user=00000001\ncontext=ats-phone-deny\n"
                        "disallow=all\nallow=alaw,ulaw\ndirect_media=no\nrtp_symmetric=yes\nforce_rport=yes\n"
                        '[mcm-cli-9990000101](mcm)\nfrom_user=9990000101\n')
            (path / "pjsip.conf").write_text(original)
            (path / "pool.txt").write_text("9990000101\n9990000102\n9990000103\n")
            (path / "sync.py").write_bytes((ROOT / "scripts/sync-multicom-cli.py").read_bytes())
            name = "ats-native-pool-" + uuid4().hex[:10]
            def execute(*args):
                result = subprocess.run(["docker", "exec", name, *args], capture_output=True, text=True)
                if result.returncode:
                    logs = subprocess.run(["docker", "logs", name], capture_output=True, text=True)
                    print((logs.stdout + logs.stderr)[-6000:])
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return result.stdout
            subprocess.run(["docker", "run", "--pull=never", "-d", "--network", "none", "--name", name,
                            "--mount", f"type=bind,src={path},dst=/input", "--entrypoint", "sh",
                            os.environ["ATS_NATIVE_ASTERISK_IMAGE"], "-c",
                            "mkdir -p /var/run/asterisk /usr/share/asterisk; "
                            "cp -an /var/lib/asterisk/. /usr/share/asterisk/; "
                            "exec asterisk -f -n -C /input/asterisk.conf"], check=True, capture_output=True)
            try:
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    result = subprocess.run(["docker", "exec", name, "asterisk", "-rx", "pjsip show endpoint mcm"], capture_output=True, text=True)
                    logs = subprocess.run(["docker", "logs", name], capture_output=True, text=True)
                    if "00000001" in result.stdout and "Asterisk Ready." in logs.stdout + logs.stderr:
                        break
                    time.sleep(.2)
                else:
                    self.fail("Native Asterisk did not load the reference trunk")
                self.assertIn("Unable to find object", execute("asterisk", "-rx", "pjsip show endpoint mcm-cli-9990000102"))
                report = execute("python3", "/input/sync.py", "--numbers-file", "/input/pool.txt",
                                 "--asterisk-dir", "/input", "--backup-parent", "/tmp")
                self.assertIn("Added pool endpoints: 9990000102, 9990000103", report)
                after = (path / "pjsip.conf").read_text()
                self.assertTrue(after.startswith(original))
                for number in ("9990000101", "9990000102", "9990000103"):
                    loaded = execute("asterisk", "-rx", "pjsip show endpoint mcm-cli-" + number)
                    self.assertRegex(loaded, r"from_user\s*:\s*" + number)
                    self.assertRegex(loaded, r"outbound_auth\s*:\s*mcm-auth")
                second = execute("python3", "/input/sync.py", "--numbers-file", "/input/pool.txt",
                                 "--asterisk-dir", "/input", "--backup-parent", "/tmp")
                self.assertIn("already loaded", second)
                self.assertEqual((path / "pjsip.conf").read_text(), after)
                self.assertEqual(len(list(path.glob("pjsip-ats-pool-*.conf"))), 1)
                print(f"PASS: native Ubuntu Asterisk/{protocol}, new aliases loaded, old route and auth preserved; repeat is unchanged")
            finally:
                subprocess.run(["docker", "rm", "-f", name], capture_output=True)


if __name__ == "__main__":
    unittest.main()
