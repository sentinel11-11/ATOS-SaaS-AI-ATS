import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SPEC = importlib.util.spec_from_file_location("ringback_installer", ROOT / "scripts/install-browser-ringback.py")
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


def files(tmp_path, version="v4"):
    original = (ROOT / f"tests/fixtures/mobile-callback-{version}.conf").read_bytes()
    prefix = b"[ats-beta]\n[ats-beta-answer]\n[ats-beta-echo]\nexten => s,1,Echo()\n\n"
    paths = [tmp_path / "extensions-ats-beta.conf", tmp_path / "extensions-ats-beta-callback.conf"]
    paths[0].write_bytes(prefix + original)
    paths[1].write_bytes(original)
    for path in paths:
        path.chmod(0o640)
    return paths, prefix


@pytest.mark.parametrize("version", ["v4", "v5"])
def test_ringback_updates_both_inline_and_included_contexts_with_private_backups(tmp_path, version):
    paths, prefix = files(tmp_path, version)
    before = [path.read_bytes() for path in paths]
    backups = installer.install(paths)
    assert [path.read_bytes() for path in backups] == before
    assert all(path.stat().st_mode & 0o777 == 0o600 for path in backups)
    assert all(path.stat().st_mode & 0o777 == 0o640 for path in paths)
    published = installer.callback.SOURCE.read_bytes().strip()
    assert paths[0].read_bytes().strip() == prefix + published
    assert paths[1].read_bytes().strip() == published
    assert b",30,${ATS_CALLBACK_RINGBACK}b(ats-beta-callback-created^s^1(customer))" in published
    assert b'ExecIf($["${ATS_BROWSER_CALL}" = "1"]?Set(ATS_CALLBACK_RINGBACK=))' in published
    assert installer.install(paths) == []


def test_ringback_validates_all_contexts_before_writing_any_file(tmp_path):
    paths, _ = files(tmp_path)
    paths[1].write_text(paths[1].read_text().replace("30,b(", "25,b(", 1))
    before = [path.read_bytes() for path in paths]
    with pytest.raises(ValueError, match="Existing callback"):
        installer.install(paths)
    assert [path.read_bytes() for path in paths] == before
    assert not list(tmp_path.glob("*.bak"))


def test_ringback_restores_first_file_if_second_write_fails(tmp_path, monkeypatch):
    paths, _ = files(tmp_path)
    before = [path.read_bytes() for path in paths]
    write = installer.callback.atomic_write

    def fail_second(path, *args):
        if path == paths[1]:
            raise PermissionError("fixture")
        return write(path, *args)

    monkeypatch.setattr(installer.callback, "atomic_write", fail_second)
    with pytest.raises(PermissionError):
        installer.install(paths)
    assert [path.read_bytes() for path in paths] == before
