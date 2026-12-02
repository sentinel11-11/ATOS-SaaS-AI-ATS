"""Package the public deployment entry point, example profile and server exporter."""

import argparse
import subprocess
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = {
    "bootstrap-customer.sh": "deploy/ubuntu/bootstrap-customer.sh",
    "customer.example.json": "deploy/customer.example.json",
    "export-asterisk.py": "scripts/export-asterisk.py",
    "README_RU.md": "docs/CUSTOMER_DEPLOY_RU.md",
}


def build(output):
    output.parent.mkdir(parents=True, exist_ok=True)
    revision = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, source in FILES.items():
            archive.write(ROOT / source, name)
        archive.writestr("VERSION.txt", f"Source revision: {revision}\nBootstrap clones the main branch on a new VPS.\n")
    with zipfile.ZipFile(output) as archive:
        if archive.testzip() is not None or set(archive.namelist()) != {*FILES, "VERSION.txt"}:
            raise RuntimeError("Deployment archive verification failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/ats-deployment-kit.zip")
    args = parser.parse_args()
    build(args.output)
    print(args.output)


if __name__ == "__main__":
    main()
