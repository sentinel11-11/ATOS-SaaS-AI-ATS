import json
import os
import subprocess
from types import SimpleNamespace
from uuid import UUID

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select
from test_webrtc_setup import script

from ats.config import settings
from ats.models import Operator, OperatorDevice, User
from ats.webrtc import SESSION_SLOTS, password_for


@pytest.fixture
def auto_config(tenants, monkeypatch):
    for key, value in {
        "ATS_WEBRTC_ENABLED": "true", "ATS_TELEPHONY_TENANT_ID": str(tenants[0]),
        "ATS_AMO_TENANT_ID": str(tenants[0]),
        "ATS_CONNECTION_ENCRYPTION_KEY": Fernet.generate_key().decode(),
    }.items():
        monkeypatch.setenv(key, value)
    settings.cache_clear()


def operator_command(**changes):
    return {"login": "new-manager", "name": "New manager", "extension": "777",
            "role": "operator", "active": True, "password": "NewFixturePassword.123", **changes}


@pytest.mark.parametrize("route,status", [("/api/v2/users/save", 200), ("/api/v1/workspace/users", 201)])
def test_saving_new_operator_creates_private_browser_devices(logged, auto_config, factory, route, status):
    response = logged.post(route, json=operator_command())
    assert response.status_code == status, response.text
    with factory() as db:
        operator = db.scalar(select(Operator).where(Operator.user_id == UUID(response.json()["id"])))
        devices = db.scalars(select(OperatorDevice).where(OperatorDevice.operator_id == operator.id)).all()
        assert len(devices) == SESSION_SLOTS and len({row.endpoint for row in devices}) == SESSION_SLOTS
        for device in devices:
            assert device.tenant_id == operator.tenant_id and device.enabled
            assert len(password_for(device)) >= 36
            assert password_for(device) not in response.text
            assert device.encrypted_secret != password_for(device)


@pytest.mark.parametrize("changes,foreign,disabled", [
    ({"role": "viewer"}, False, False), ({"active": False}, False, False),
    ({}, True, False), ({}, False, True),
])
def test_browser_provisioning_respects_active_role_tenant_and_feature_flag(
    logged, auto_config, factory, tenants, monkeypatch, changes, foreign, disabled,
):
    if foreign:
        monkeypatch.setenv("ATS_TELEPHONY_TENANT_ID", str(tenants[1]))
    if disabled:
        monkeypatch.setenv("ATS_WEBRTC_ENABLED", "false")
    settings.cache_clear()
    response = logged.post("/api/v2/users/save", json=operator_command(**changes))
    assert response.status_code == 200, response.text
    with factory() as db:
        assert db.scalar(select(User.id).where(User.id == UUID(response.json()["id"])))
        assert not db.scalar(select(OperatorDevice))


def test_activation_and_repeated_edits_keep_existing_browser_credentials(logged, auto_config, factory):
    response = logged.post("/api/v2/users/save", json=operator_command(active=False))
    assert response.status_code == 200, response.text
    command = {**operator_command(password=""), "id": response.json()["id"]}
    assert logged.post("/api/v2/users/save", json=command).status_code == 200
    with factory() as db:
        before = {row.endpoint: password_for(row) for row in db.scalars(select(OperatorDevice))}
        assert len(before) == SESSION_SLOTS
    for active in (True, False, True):
        assert logged.post("/api/v2/users/save", json={**command, "active": active}).status_code == 200
    with factory() as db:
        assert {row.endpoint: password_for(row) for row in db.scalars(select(OperatorDevice))} == before


def test_background_export_backfills_old_operators_without_rotating_or_reenabling_devices(
    logged, auto_config, factory, tenants, monkeypatch,
):
    monkeypatch.setenv("ATS_WEBRTC_ENABLED", "false")
    settings.cache_clear()
    old = logged.post("/api/v2/users/save", json=operator_command())
    assert old.status_code == 200, old.text
    provision = script("provision-webrtc-devices.py").provision
    with factory.begin() as db:
        first = provision(db, tenants[0])
        assert len(first) == SESSION_SLOTS
        db.scalar(select(OperatorDevice).where(OperatorDevice.slot == 1)).enabled = False
    monkeypatch.setenv("ATS_WEBRTC_ENABLED", "true")
    settings.cache_clear()
    added = logged.post("/api/v2/users/save", json=operator_command(login="second", extension="778"))
    assert added.status_code == 200, added.text
    with factory.begin() as db:
        second = provision(db, tenants[0])
        assert len(second) == 2 * SESSION_SLOTS - 1
        assert all(row in second for row in first if row["endpoint"] != first[1]["endpoint"])
    assert logged.post("/api/v2/users/delete", json={"id": old.json()["id"]}).status_code == 200
    assert logged.post("/api/v2/users/delete", json={"id": added.json()["id"]}).status_code == 200
    with factory.begin() as db:
        assert provision(db, tenants[0]) == []


@pytest.fixture
def synchronizer(tmp_path, monkeypatch):
    installer = script("install-widget-webrtc.py")
    config = tmp_path / "ats.env"
    config.write_text('ATS_WEBRTC_ENABLED="true"\nATS_WEBRTC_SIP_DOMAIN="ats.example.invalid"\n')
    config.chmod(0o600)
    pbx = tmp_path / "asterisk"
    pbx.mkdir()
    (pbx / "pjsip.conf").write_text('[existing]\n#include "pjsip-ats-beta-webrtc.conf"\n')
    (pbx / "pjsip-ats-beta-webrtc.conf").write_text(installer.render_devices([], "ats.example.invalid"))
    for name in ("pjsip-ats-customer.conf", "http.conf", "extensions.conf"):
        (pbx / name).write_text("existing production configuration\n")
    devices, commands = [], []
    account = SimpleNamespace(pw_uid=os.geteuid(), pw_gid=os.getegid(), gr_gid=os.getegid())
    monkeypatch.setattr(installer.pwd, "getpwnam", lambda name: account)
    monkeypatch.setattr(installer.grp, "getgrnam", lambda name: account)
    real_write = installer.write_private
    monkeypatch.setattr(installer, "write_private", lambda path, contents, uid, gid, mode:
                        real_write(path, contents, os.geteuid(), os.getegid(), mode))

    def export(env_file, private_output, **kwargs):
        private_output.write_text(json.dumps(devices))

    def cli(command, **kwargs):
        commands.append(command)
        listing = "\n".join(row["endpoint"] for row in devices)
        return subprocess.CompletedProcess(command, 0, "Module 'res_pjsip.so' reloaded successfully.\n" + listing)

    monkeypatch.setattr(installer, "export_devices", export)
    monkeypatch.setattr(installer.subprocess, "run", cli)
    return SimpleNamespace(installer=installer, config=config, pbx=pbx, state=tmp_path / "state",
                           devices=devices, commands=commands)


def test_sync_loads_new_and_removes_deleted_devices_without_touching_trunk_or_reloading_unchanged_files(synchronizer):
    s = synchronizer
    before = {name: (s.pbx / name).read_bytes() for name in
              ("pjsip.conf", "pjsip-ats-customer.conf", "http.conf", "extensions.conf")}
    for suffix in ("a", "b"):
        endpoint = "ats-web-" + suffix * 32
        s.devices.append({"endpoint": endpoint, "username": endpoint, "password": suffix * 48})
        assert s.installer.sync_devices(s.config, s.pbx, s.state)
        rendered = (s.pbx / "pjsip-ats-beta-webrtc.conf").read_text()
        assert all(row["endpoint"] in rendered and row["password"] in rendered for row in s.devices)
        assert not s.installer.sync_devices(s.config, s.pbx, s.state)
    s.devices.clear()
    assert s.installer.sync_devices(s.config, s.pbx, s.state)
    assert (s.pbx / "pjsip-ats-beta-webrtc.conf").read_text() == s.installer.render_devices([], "ats.example.invalid")
    assert s.commands.count(["asterisk", "-rx", "module reload res_pjsip.so"]) == 3
    assert all(command[:2] == ["asterisk", "-rx"] and command[2] in {
        "module reload res_pjsip.so", "pjsip show endpoints", "pjsip show auths", "pjsip show aors",
    } for command in s.commands)
    assert all((s.pbx / name).read_bytes() == contents for name, contents in before.items())
    assert (s.pbx / "pjsip-ats-beta-webrtc.conf").stat().st_mode & 0o777 == 0o640
    assert (s.state / "applied.sha256").stat().st_mode & 0o777 == 0o600


def test_failed_reload_is_retried_even_if_the_include_was_written(synchronizer, monkeypatch):
    s = synchronizer
    original = s.installer.subprocess.run
    monkeypatch.setattr(s.installer.subprocess, "run", lambda command, **kwargs:
                        subprocess.CompletedProcess(command, 0, "No such module\n"))
    with pytest.raises(s.installer.PreparationError, match="retry"):
        s.installer.sync_devices(s.config, s.pbx, s.state)
    assert not (s.state / "applied.sha256").exists()
    monkeypatch.setattr(s.installer.subprocess, "run", original)
    assert s.installer.sync_devices(s.config, s.pbx, s.state)
    assert len(s.commands) == 1


def test_disabled_and_unmanaged_setups_are_not_overwritten(synchronizer):
    s = synchronizer
    s.config.write_text("ATS_WEBRTC_ENABLED=false\n")
    assert not s.installer.sync_devices(s.config, s.pbx / "missing", s.state)
    s.config.write_text("ATS_WEBRTC_ENABLED=true\nATS_WEBRTC_SIP_DOMAIN=ats.example.invalid\n")
    target = s.pbx / "pjsip-ats-beta-webrtc.conf"
    target.write_text("private configuration managed elsewhere\n")
    with pytest.raises(s.installer.PreparationError, match="managed"):
        s.installer.sync_devices(s.config, s.pbx, s.state)
    assert target.read_text() == "private configuration managed elsewhere\n"
    assert not s.commands


def test_reload_acknowledgement_without_loaded_device_objects_is_not_accepted(synchronizer, monkeypatch):
    s = synchronizer
    endpoint = "ats-web-" + "c" * 32
    s.devices.append({"endpoint": endpoint, "username": endpoint, "password": "c" * 48})
    real_cli = s.installer.subprocess.run

    def missing_objects(command, **kwargs):
        if command[2] == "module reload res_pjsip.so":
            return real_cli(command, **kwargs)
        return subprocess.CompletedProcess(command, 0, "Objects found: 0\n")

    monkeypatch.setattr(s.installer.subprocess, "run", missing_objects)
    with pytest.raises(s.installer.PreparationError, match="not loaded"):
        s.installer.sync_devices(s.config, s.pbx, s.state)
    assert not (s.state / "applied.sha256").exists()
    monkeypatch.setattr(s.installer.subprocess, "run", real_cli)
    assert s.installer.sync_devices(s.config, s.pbx, s.state)


@pytest.mark.parametrize("stderr,safe", [
    (b"WebRTC device export failed: private_output (PermissionError, errno=13).\n", "private_output"),
    (b"Traceback containing secret-SIP-password and a private database DSN\n", "status 1"),
])
def test_export_failure_diagnostic_never_relays_arbitrary_child_output(synchronizer, monkeypatch, stderr, safe):
    s = synchronizer
    installer = script("install-widget-webrtc.py")

    def failed(command, **kwargs):
        raise subprocess.CalledProcessError(1, command, stderr=stderr)

    monkeypatch.setattr(s.installer.subprocess, "run", failed)
    with pytest.raises(installer.PreparationError, match=safe) as error:
        installer.export_devices(s.config, s.state / "output.json", quiet=True)
    assert "secret-SIP-password" not in str(error.value) and "database DSN" not in str(error.value)
