import importlib.util
import json
import os
import sqlite3
import stat
import subprocess
import tarfile
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from ats.domain import Problem
from ats.models import Audit, CallerNumber, Operator, Tenant, User
from ats.provisioning import CustomerSeed, provision, repair_caller_pool
from ats.security import hasher

ROOT = Path(__file__).parents[1]


def module(filename):
    spec = importlib.util.spec_from_file_location(
        filename.replace("-", "_"), ROOT / "scripts" / filename
    )
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


@pytest.fixture
def profile():
    value = json.loads((ROOT / "deploy/customer.example.json").read_text())
    value["domain"] = "ats.example.org"
    value["email"] = "admin@example.org"
    value["sip"]["username"] = "fixture-login"
    value["sip"]["password"] = "FixtureSipSecret.123"
    value["sip"]["numbers"] = ["+7" + str(9990001000 + i) for i in range(1, 16)]
    return value


def test_profile_renders_all_15_numbers_and_private_generated_credentials(profile, tmp_path):
    setup = module("customer-setup.py")
    folder = tmp_path / "bundle"
    plan = setup.render(profile, folder)
    assert plan["numbers"] == 15 and not plan["calls_enabled"]
    pjsip = (folder / "pjsip-ats-customer.conf").read_text()
    for phone in profile["sip"]["numbers"]:
        assert f"[mcm-cli-{phone[-10:]}]" in pjsip
        assert f"from_user={phone[-10:]}" in pjsip
        assert phone[-10:] in (folder / "extensions-ats-customer.conf").read_text()
    assert pjsip.count("type=registration") == 1
    assert "[mcm-identify]" in pjsip and "match=95.128.224.47/32" in pjsip
    assert "context=ats-phone-deny" in pjsip and "aors=711" in pjsip
    assert pjsip.count("identify_by=ip") == 16
    assert "bindaddr=127.0.0.1" in (folder / "manager.conf").read_text()
    assert setup.verify_bundle(folder) == plan
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in folder.iterdir())
    credentials = json.loads((folder / "credentials.json").read_text())
    seed = CustomerSeed.model_validate_json((folder / "seed.json").read_bytes())
    assert len(seed.numbers) == 15 and seed.tenant_id == __import__("uuid").UUID(plan["tenant_id"])
    environment = (folder / "ats.env").read_text()
    assert f"ATS_TELEPHONY_TENANT_ID={seed.tenant_id}\n" in environment
    assert f"ATS_AMO_TENANT_ID={seed.tenant_id}\n" in environment
    assert len(credentials["admin_password"]) >= 24
    assert credentials["admin_password"] != profile["sip"]["password"]
    assert profile["sip"]["password"] not in (folder / "plan.json").read_text()


def test_ip_authorized_trunk_has_no_registration_or_auth_reference(profile, tmp_path):
    setup = module("customer-setup.py")
    profile["sip"]["auth_mode"] = "ip"
    profile["sip"].pop("username")
    profile["sip"].pop("password")
    setup.render(profile, tmp_path / "bundle")
    pjsip = (tmp_path / "bundle/pjsip-ats-customer.conf").read_text()
    assert (
        "type=registration" not in pjsip
        and "outbound_auth=" not in pjsip
        and "password=Fixture" not in pjsip
    )


@pytest.mark.parametrize(
    "change",
    [
        ("channels", True),
        ("channels", 0),
        ("calls_enabled", "true"),
        ("public_ip", "x"),
        ("domain", "x;include"),
        ("sip.password", "bad\n[evil]"),
        ("sip.username", "user;comment"),
        ("sip.server", "sip:127.0.0.1"),
        ("sip.networks", ["0.0.0.0/0"]),
        ("sip.numbers", ["+79990001001", "89990001001"]),
        ("sip.numbers", ["112"]),
        ("operators", [{"name": "User", "extension": "../711"}]),
    ],
)
def test_invalid_profile_is_rejected_before_rendering(profile, change, tmp_path):
    setup = module("customer-setup.py")
    name, value = change
    section = profile
    if "." in name:
        prefix, name = name.split(".")
        section = profile[prefix]
    section[name] = value
    with pytest.raises(setup.ProfileError):
        setup.render(profile, tmp_path / "bundle")
    assert not (tmp_path / "bundle").exists()


def test_bundle_verification_rejects_changes_and_unsafe_input_permissions(profile, tmp_path):
    setup = module("customer-setup.py")
    folder = tmp_path / "bundle"
    setup.render(profile, folder)
    with (folder / "pjsip.conf").open("a") as output:
        output.write("changed")
    with pytest.raises(setup.ProfileError):
        setup.verify_bundle(folder)
    source = tmp_path / "profile.json"
    source.write_text(json.dumps(profile))
    source.chmod(0o644)
    with pytest.raises(setup.ProfileError):
        setup.read_private(source)


def test_customer_provisioning_fills_pool_and_is_resumable_without_resetting_passwords(
    factory, profile, tmp_path
):
    setup = module("customer-setup.py")
    folder = tmp_path / "bundle"
    setup.render(profile, folder)
    command = CustomerSeed.model_validate_json((folder / "seed.json").read_bytes())
    result = provision(factory, command)
    assert result["numbers"] == 15 and result["operators"] == 1
    with factory.begin() as db:
        assert db.get(Tenant, command.tenant_id).max_channels == 3
        numbers = list(db.scalars(select(CallerNumber)))
        assert len(numbers) == 15 and all(
            row.verified and row.enabled and row.provider == "multicom_ami" for row in numbers
        )
        assert {row.phone for row in numbers} == {phone[-10:] for phone in profile["sip"]["numbers"]}
        pjsip = (folder / "pjsip-ats-customer.conf").read_text()
        assert all(f"[mcm-cli-{row.phone}]" in pjsip for row in numbers)
        admin = db.scalar(select(User).where(User.role == "admin"))
        assert hasher.verify(admin.password_hash, command.admin_password.get_secret_value())
        original_hash = admin.password_hash
        operator = db.scalar(select(Operator))
        assert operator.extension == "711" and operator.status == "break"
    assert provision(factory, command)["already_initialized"]
    with factory() as db:
        assert db.scalar(select(User.password_hash).where(User.role == "admin")) == original_hash
        assert db.scalar(select(func.count()).select_from(Tenant)) == 1
    other = command.model_copy(update={"tenant_id": uuid4()})
    with pytest.raises(ValueError):
        provision(factory, other)


def test_provisioning_never_claims_an_existing_customer(factory, tenants, profile, tmp_path):
    setup = module("customer-setup.py")
    folder = tmp_path / "bundle"
    setup.render(profile, folder)
    command = CustomerSeed.model_validate_json((folder / "seed.json").read_bytes())
    with pytest.raises(ValueError):
        provision(factory, command)
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Tenant)) == 2
        assert db.scalar(select(func.count()).select_from(CallerNumber)) == 0


@pytest.fixture
def seeded_customer(factory, profile, tmp_path):
    module("customer-setup.py").render(profile, tmp_path / "bundle")
    command = CustomerSeed.model_validate_json((tmp_path / "bundle/seed.json").read_bytes())
    provision(factory, command)
    return command.tenant_id


def test_repair_preserves_pool_ids_settings_credentials_and_other_tenants(factory, seeded_customer):
    other_id = uuid4()
    with factory.begin() as db:
        rows = list(db.scalars(select(CallerNumber)))
        original = {row.id: row.phone for row in rows}
        for row in rows:
            row.phone = "+7" + row.phone
            row.daily_limit, row.cooldown_seconds = 99, 123
        db.add(Tenant(id=other_id, name="Other tenant"))
        db.flush()
        db.add(CallerNumber(tenant_id=other_id, phone="+79990001001", provider="multicom_ami"))
        passwords = dict(db.execute(select(User.id, User.password_hash)).all())
    assert repair_caller_pool(factory, seeded_customer)["normalized"] == 15
    assert repair_caller_pool(factory, seeded_customer)["normalized"] == 0
    with factory() as db:
        rows = list(db.scalars(select(CallerNumber).where(CallerNumber.tenant_id == seeded_customer)))
        assert {row.id: row.phone for row in rows} == original
        assert all(row.daily_limit == 99 and row.cooldown_seconds == 123 for row in rows)
        assert dict(db.execute(select(User.id, User.password_hash)).all()) == passwords
        assert db.scalar(select(CallerNumber.phone).where(CallerNumber.tenant_id == other_id)) == "+79990001001"
        assert db.scalar(select(func.count()).select_from(Audit).where(
            Audit.action == "deployment.caller_pool_normalized",
        )) == 15


@pytest.mark.parametrize("provider", ["multicom_ami", "megafon_vats"])
def test_repair_rejects_collisions_without_partial_changes(factory, seeded_customer, provider):
    with factory.begin() as db:
        first = db.scalar(select(CallerNumber).order_by(CallerNumber.phone))
        phone = first.phone
        first.phone = "+7" + phone
        db.add(CallerNumber(tenant_id=seeded_customer, phone=phone, provider=provider))
    with pytest.raises(Problem, match="caller_pool_repair"):
        repair_caller_pool(factory, seeded_customer)
    with factory() as db:
        assert db.scalar(select(CallerNumber.id).where(CallerNumber.phone == "+7" + phone))
        assert not db.scalar(select(Audit.id).where(Audit.action == "deployment.caller_pool_normalized"))


def test_repair_requires_initial_install_marker(factory, tenants):
    with pytest.raises(Problem, match="caller_pool_repair_requires_customer_deployment"):
        repair_caller_pool(factory, tenants[0])


def test_export_preserves_configs_and_symlinks_without_following_external_files(tmp_path):
    exporter = module("export-asterisk.py")
    source = tmp_path / "etc/asterisk"
    source.mkdir(parents=True)
    (source / "pjsip.conf").write_text("private-fixture-password")
    outside = tmp_path / "outside"
    outside.write_text("must-not-follow")
    (source / "link.conf").symlink_to(outside)
    fifo = source / "socket.fifo"
    os.mkfifo(fifo)
    output = tmp_path / "backup.tar.gz"
    report = exporter.export(output, paths=[source], commands={})
    assert report["errors"] == [] and report["skipped_special_files"] == [str(fifo)]
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert output.with_name(output.name + ".sha256").is_file()
    with tarfile.open(output) as archive:
        name = "files/" + str(source).lstrip("/")
        assert archive.extractfile(name + "/pjsip.conf").read() == b"private-fixture-password"
        assert archive.getmember(name + "/link.conf").issym()
        assert not any("outside" in item.name for item in archive.getmembers())
        assert json.load(archive.extractfile("manifest.json"))["errors"] == []
    original = output.read_bytes()
    with pytest.raises(FileExistsError):
        exporter.export(output, paths=[source], commands={})
    assert output.read_bytes() == original


def test_export_uses_consistent_sqlite_backup_without_live_wal_sidecars(tmp_path):
    exporter = module("export-asterisk.py")
    source = tmp_path / "asterisk"
    source.mkdir()
    database = source / "astdb.sqlite3"
    with sqlite3.connect(database) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE fixtures (value text)")
        db.execute("INSERT INTO fixtures VALUES ('committed')")
        db.commit()
        report = exporter.export(tmp_path / "backup.tar.gz", paths=[source], commands={})
    assert report["sqlite_snapshots"] == [str(database)]
    with tarfile.open(tmp_path / "backup.tar.gz") as archive:
        name = "files/" + str(database).lstrip("/")
        restored = tmp_path / "restored.sqlite"
        restored.write_bytes(archive.extractfile(name).read())
        assert not any(item.name.endswith(("-wal", "-shm")) for item in archive.getmembers())
    with sqlite3.connect(restored) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("SELECT value FROM fixtures").fetchone()[0] == "committed"


def test_export_rejects_output_inside_the_source_tree(tmp_path):
    exporter = module("export-asterisk.py")
    with pytest.raises(ValueError):
        exporter.export(tmp_path / "backup.tar.gz", paths=[tmp_path], commands={})


def test_initial_customer_installer_resumes_and_preserves_owned_deployment(profile, tmp_path):
    setup = module("customer-setup.py")
    folder = tmp_path / "bundle"
    setup.render(profile, folder)
    result = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "-i",
            "--network",
            "none",
            "--mount",
            f"type=bind,src={ROOT / 'deploy'},dst=/input/deploy,readonly",
            "--mount",
            f"type=bind,src={folder},dst=/input/bundle,readonly",
            "--entrypoint",
            "bash",
            "postgres:17-alpine",
            "-s",
        ],
        input=(ROOT / "tests/fixtures/customer-install.sh").read_text(),
        text=True,
        capture_output=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (
        "Customer install isolation, resume, permissions and completion guards passed"
        in result.stdout
    )
    assert profile["sip"]["password"] not in result.stdout + result.stderr
