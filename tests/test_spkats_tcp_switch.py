import re

import pytest
from test_customer_setup import module


def source():
    setup = module("customer-setup.py")
    return setup.render_pjsip(
        {
            "public_ip": "192.0.2.20",
            "sip": {
                "server": "192.0.2.30",
                "port": 5060,
                "auth_mode": "registration",
                "username": "fixture-account",
                "password": "FixturePasswordOnly.123",
                "networks": ["192.0.2.30/32"],
                "numbers": [str(9990001000 + i) for i in range(1, 10)],
            },
        },
        [
            {"extension": str(710 + i), "sip_password": "FixturePhonePasswordOnly.123"}
            for i in range(1, 4)
        ],
    )


def test_switches_entire_pool_and_preserves_operator_accounts_and_auth():
    original = source()
    updated = module("spkats-switch-tcp.py").convert(original)
    assert updated.count("transport=transport-mcm-tcp\n") == 11
    assert "server_uri=sip:192.0.2.30:5060\\;transport=tcp" in updated
    assert "contact=sip:192.0.2.30:5060\\;transport=tcp" in updated
    for name in (
        "mcm-auth",
        "711",
        "712",
        "713",
        "phone-auth-711",
        "phone-auth-712",
        "phone-auth-713",
    ):
        blocks = re.findall(r"(?ms)^\[" + name + r"\]\n.*?(?=^\[|\Z)", original)
        assert blocks and all(block in updated for block in blocks)


def test_rejects_repeat_or_unexpected_pool_before_any_installation():
    helper = module("spkats-switch-tcp.py")
    original = source()
    with pytest.raises(ValueError, match="already exists"):
        helper.convert(helper.convert(original))
    without_last_number = re.sub(r"(?ms)^\[mcm-cli-9990001009\]\n.*?(?=^\[|\Z)", "", original)
    with pytest.raises(ValueError, match="nine caller IDs"):
        helper.convert(without_last_number)


def test_active_calls_stop_before_backup_write_or_service_restart(tmp_path, monkeypatch):
    helper = module("spkats-switch-tcp.py")
    path = tmp_path / "customer.conf"
    original = source()
    path.write_text(original)
    monkeypatch.setattr(helper.os, "geteuid", lambda: 0)
    monkeypatch.setattr(helper, "Path", lambda _: path)
    monkeypatch.setattr(
        helper.subprocess, "check_output", lambda *a, **k: "2 active channels\n1 active call\n"
    )
    with pytest.raises(SystemExit, match="Active or unverified"):
        helper.main()
    assert path.read_text() == original
    assert list(tmp_path.iterdir()) == [path]
