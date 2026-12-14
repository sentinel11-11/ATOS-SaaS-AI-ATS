"""Standalone repair tests: python3 -m unittest discover -s tests/ops."""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

spec = importlib.util.spec_from_file_location("cli_sync", Path(__file__).parents[2] / "scripts/sync-multicom-cli.py")
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)

REFERENCE = {"aors": "mcm-aor", "transport": "transport-mcm-tcp", "context": "from-mcm",
             "from_domain": "95.128.224.47", "outbound_auth": "mcm-auth", "allow": "(alaw|ulaw)",
             "direct_media": "no", "rtp_symmetric": "yes", "force_rport": "yes"}


class PoolSyncTest(unittest.TestCase):
    def test_render_uses_actual_transport_and_references_without_passwords(self):
        generated = sync.render(["9990000102"], REFERENCE)
        self.assertIn("transport=transport-mcm-tcp\n", generated)
        self.assertIn("outbound_auth=mcm-auth\n", generated)
        self.assertIn("from_user=9990000102\n", generated)
        self.assertIn("allow=alaw,ulaw\n", generated)
        self.assertNotIn("password", generated)
        self.assertNotIn("transport-udp", generated)
        self.assertNotIn("outbound_auth", sync.render(["9990000102"], {**REFERENCE, "outbound_auth": ""}))

    def test_empty_cli_parameter_does_not_consume_the_next_parameter(self):
        with patch.object(sync, "cli", return_value=" aors : mcm-aor\n outbound_auth : \n from_domain : 95.128.224.47\n"):
            self.assertEqual(sync.endpoint("mcm")["outbound_auth"], "")

    def test_query_is_scoped_to_the_call_tenant_and_approved_outgoing_pool(self):
        ident = uuid4()
        with patch.object(sync, "command", return_value="9990000102\n") as command:
            self.assertEqual(sync.numbers_for_call(ident), ["9990000102"])
        sql = command.call_args.args[0][-1]
        self.assertIn("a.tenant_id=n.tenant_id", sql)
        self.assertIn(str(ident), sql)
        self.assertIn("n.enabled AND n.verified", sql)
        self.assertIn("n.enabled_outgoing AND NOT n.quarantined", sql)

    def test_active_calls_reject_changes(self):
        with patch.object(sync, "cli", return_value="1 active channels\n1 active calls\n"), self.assertRaises(sync.SyncError):
            sync.sync(["9990000102"], "mcm", Path("/unused"), Path("/unused"))

    def exercise(self, *, reject_load=False, busy_second=False):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            main = root / "pjsip.conf"
            original = b"; Existing private configuration\n#include old.conf\n"
            main.write_bytes(original)
            (root / "old.conf").write_text("existing endpoint unchanged")
            state = {"reloaded": 0, "idles": 0}

            def cli(action):
                if action == "core show channels count":
                    state["idles"] += 1
                    return f"{1 if busy_second and state['idles'] > 1 else 0} active channels\n"
                if action == "module reload res_pjsip.so":
                    state["reloaded"] += 1
                    return "Reloaded"
                if action == "pjsip show endpoint mcm":
                    return "\n".join(f" {key} : {value}" for key, value in REFERENCE.items())
                if action == "pjsip show endpoint mcm-cli-9990000101":
                    return " aors : mcm-aor\n from_user : 9990000101\n"
                if state["reloaded"] and not reject_load:
                    return " aors : mcm-aor\n from_user : 9990000102\n"
                return "Unable to find object mcm-cli-9990000102."

            with patch.object(sync, "cli", side_effect=cli), patch.object(sync.os, "fchown"), patch.object(sync.grp, "getgrnam", return_value=SimpleNamespace(gr_gid=os.getgid())):
                if reject_load or busy_second:
                    with self.assertRaises(sync.SyncError):
                        sync.sync(["9990000101", "9990000102"], "mcm", root, root)
                    self.assertEqual(main.read_bytes(), original)
                    self.assertEqual(list(root.glob("pjsip-ats-pool-*.conf")), [])
                    self.assertEqual(state["reloaded"], 0 if busy_second else 2)
                else:
                    sync.sync(["9990000101", "9990000102"], "mcm", root, root)
                    generated = next(root.glob("pjsip-ats-pool-*.conf")).read_text()
                    self.assertIn("[mcm-cli-9990000102]", generated)
                    self.assertNotIn("[mcm-cli-9990000101]", generated)
                    backup = next(root.glob("ats-mcm-cli-backup-*/pjsip.conf"))
                    self.assertEqual(backup.read_bytes(), original)
                    self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
                    sync.sync(["9990000101", "9990000102"], "mcm", root, root)
                    self.assertEqual(state["reloaded"], 1)
                    self.assertEqual(len(list(root.glob("pjsip-ats-pool-*.conf"))), 1)
            self.assertEqual((root / "old.conf").read_text(), "existing endpoint unchanged")

    def test_add_only_missing_endpoints_and_repeat_without_changes(self):
        self.exercise()

    def test_failed_load_restores_configuration(self):
        self.exercise(reject_load=True)

    def test_new_active_call_before_apply_does_not_reload(self):
        self.exercise(busy_second=True)


if __name__ == "__main__":
    unittest.main()
