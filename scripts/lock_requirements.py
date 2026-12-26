"""Write requirements.txt and requirements-dev.txt: every package the project
installs, at one exact version, with the fingerprints (SHA-256) of its files.

pip then refuses a file that is not the one locked here. Run it to take updates,
run the tests, and commit both files:

    python scripts/lock_requirements.py
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tomllib
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
#: What `pip install --no-build-isolation -e .` needs besides the project's own list.
BUILD = ["hatchling", "editables"]
#: Newer releases are left for later: a bad one is usually found within days.
MIN_AGE = timedelta(days=14)
HEADER = "# Written by scripts/lock_requirements.py: do not edit by hand.\n"


def resolve(requirements: list[str]) -> list[tuple[str, str]]:
    """pip's own choice of versions, without installing anything."""
    command = [sys.executable, "-m", "pip", "install", "--dry-run", "--ignore-installed"]
    before = (datetime.now(UTC) - MIN_AGE).strftime("%Y-%m-%dT00:00:00Z")
    command += ["--uploaded-prior-to", before]
    command += ["--only-binary=:all:", "--quiet", "--report", "-", *requirements]
    report = json.loads(subprocess.run(command, check=True, capture_output=True).stdout)
    found = [(one["metadata"]["name"], one["metadata"]["version"]) for one in report["install"]]
    return sorted((re.sub(r"[-_.]+", "-", name).lower(), version) for name, version in found)


def locked(package: tuple[str, str]) -> str:
    """One entry, with every wheel's hash, so the lock works on any computer."""
    name, version = package
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=30) as page:
        files = json.load(page)["urls"]
    hashes = sorted(f["digests"]["sha256"] for f in files if f["packagetype"] == "bdist_wheel")
    return " \\\n".join([f"{name}=={version}", *(f"    --hash=sha256:{one}" for one in hashes)])


def main() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    everything = resolve(
        [*project["dependencies"], *project["optional-dependencies"]["dev"], *BUILD]
    )
    # The same versions in both files: what is tested is what is published.
    pins = [f"{name}=={version}" for name, version in everything]
    constraints = ROOT / "requirements-dev.txt"
    constraints.write_text("\n".join(pins) + "\n", encoding="utf-8")
    runtime = resolve(["-c", str(constraints), *project["dependencies"], *BUILD])
    for name, packages in (("requirements.txt", runtime), ("requirements-dev.txt", everything)):
        with ThreadPoolExecutor(8) as pool:
            entries = list(pool.map(locked, packages))
        (ROOT / name).write_text(HEADER + "\n".join(entries) + "\n", encoding="utf-8")
        print(f"{name}: {len(packages)} packages")


if __name__ == "__main__":
    main()
