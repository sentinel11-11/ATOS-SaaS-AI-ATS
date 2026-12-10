import subprocess
from pathlib import Path


def test_managed_return_call_upgrade_preserves_trunk_custom_files_and_active_calls():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        ["docker", "run", "--rm", "-i", "--network", "none", "--mount",
         f"type=bind,src={root},dst=/input,readonly", "--entrypoint", "bash", "postgres:17-alpine", "-s"],
        input=(root / "tests/fixtures/return-call-update.sh").read_text(),
        text=True, capture_output=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Managed return-call upgrade" in result.stdout
