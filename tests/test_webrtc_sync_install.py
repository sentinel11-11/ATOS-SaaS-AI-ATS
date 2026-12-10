"""Install the timer on a fresh host and recover a previously failed service."""

import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_webrtc_setup import script


@pytest.fixture
def sync_install(tmp_path, monkeypatch):
    installer = script("install-widget-webrtc.py")
    env_file = tmp_path / "ats.env"
    env_file.write_text("ATS_WEBRTC_ENABLED=true\nATS_WEBRTC_SIP_DOMAIN=ats.example.invalid\n")
    env_file.chmod(0o600)
    pbx = tmp_path / "asterisk"
    pbx.mkdir()
    (pbx / "pjsip.conf").write_text('#include "pjsip-ats-beta-webrtc.conf"\n')
    (pbx / "pjsip-ats-beta-webrtc.conf").write_text(installer.render_devices([], "ats.example.invalid"))
    units = tmp_path / "units"
    units.mkdir()
    state = SimpleNamespace(service="unloaded", timer_enabled=False, timer_active=False,
                            starts=0, commands=[], fail_action=None)
    write = installer.write_private

    def write_unit(path, contents, uid, gid, mode):
        assert path.parent == Path("/etc/systemd/system")
        assert uid == gid == 0 and mode == 0o644
        write(units / path.name, contents, os.geteuid(), os.getegid(), mode)

    def run(command, *, check=False):
        state.commands.append(command)
        action = command[1]
        code = 0
        if command[0] == "systemd-analyze":
            assert action == "verify"
            assert all((units / Path(path).name).is_file() for path in command[2:])
        elif action == "is-failed":
            code = 0 if state.service == "failed" else 1
        elif action == "reset-failed":
            # reset-failed does not load a newly installed, unreferenced unit.
            if state.service == "unloaded":
                code = 5
            else:
                state.service = "inactive"
        elif action == "enable":
            state.timer_enabled = state.timer_active = True
        elif action == "start":
            if state.service == "failed":
                code = 1  # StartLimitHit requires a reset before retrying.
            else:
                state.starts += 1
                state.service = "inactive"  # Successful Type=oneshot.
        else:
            assert action == "daemon-reload"
        if action == state.fail_action:
            code = 1
        if check and code:
            raise subprocess.CalledProcessError(code, command)
        return subprocess.CompletedProcess(command, code)

    monkeypatch.setattr(installer, "write_private", write_unit)
    monkeypatch.setattr(installer.subprocess, "run", run)
    return SimpleNamespace(installer=installer, env_file=env_file, pbx=pbx, units=units, state=state)


@pytest.mark.parametrize("previous", ["unloaded", "inactive", "failed"])
def test_installation_enables_the_timer_and_runs_sync_on_fresh_and_existing_hosts(sync_install, previous):
    s = sync_install
    s.state.service = previous
    s.installer.install_auto_sync(s.env_file, s.pbx)
    assert s.state.timer_enabled and s.state.timer_active
    assert s.state.starts == 1 and s.state.service == "inactive"
    assert len([cmd for cmd in s.state.commands if cmd[1] == "reset-failed"]) == (previous == "failed")
    assert {p.name for p in s.units.iterdir()} == {"ats-beta-webrtc-sync.service", "ats-beta-webrtc-sync.timer"}


def test_installation_can_be_repeated_without_resetting_a_successful_service(sync_install):
    s = sync_install
    s.installer.install_auto_sync(s.env_file, s.pbx)
    s.installer.install_auto_sync(s.env_file, s.pbx)
    assert s.state.starts == 2 and s.state.timer_enabled and s.state.timer_active
    assert not any(cmd[1] == "reset-failed" for cmd in s.state.commands)


@pytest.mark.parametrize("action", ["reset-failed", "enable", "start"])
def test_real_reset_enable_or_start_failures_are_reported(sync_install, capsys, action):
    s = sync_install
    s.state.service = "failed" if action == "reset-failed" else "unloaded"
    s.state.fail_action = action
    with pytest.raises(subprocess.CalledProcessError):
        s.installer.install_auto_sync(s.env_file, s.pbx)
    assert "Automatic browser provisioning enabled" not in capsys.readouterr().out


def test_disabled_webrtc_does_not_install_or_start_units(sync_install):
    s = sync_install
    s.env_file.write_text("ATS_WEBRTC_ENABLED=false\n")
    s.installer.install_auto_sync(s.env_file, s.pbx)
    assert s.state.commands == [] and list(s.units.iterdir()) == []


def test_permission_diagnostic_identifies_the_installer_step_without_exception_values(sync_install, monkeypatch):
    s = sync_install

    def denied(*args, **kwargs):
        raise PermissionError(1, "synthetic-private-password", "/private/customer/env")

    monkeypatch.setattr(s.installer.os, "chown", denied)
    monkeypatch.setattr(s.installer.pwd, "getpwnam", lambda name: SimpleNamespace(pw_uid=1, pw_gid=1))
    monkeypatch.setattr(s.installer.grp, "getgrnam", lambda name: SimpleNamespace(gr_gid=1))
    with pytest.raises(PermissionError) as caught:
        s.installer.sync_devices(s.env_file, s.pbx, s.units / "runtime")
    diagnostic = s.installer.failure_diagnostic(caught.value)
    assert diagnostic.startswith("PermissionError, errno=1, step=sync_devices:")
    assert "synthetic-private-password" not in diagnostic and "/private" not in diagnostic


def test_command_failure_diagnostic_omits_private_arguments(sync_install):
    exc = subprocess.CalledProcessError(17, ["synthetic-private-command", "synthetic-private-password"])
    assert sync_install.installer.failure_diagnostic(exc) == "CalledProcessError, exit_status=17"
