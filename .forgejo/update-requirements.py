"""Propose routine or OSV-backed updates to the pyicloud pin."""

import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

from packaging.version import Version

REQUIREMENTS = Path("requirements.txt")
PACKAGE = "pyicloud[cli]"
OSV_PACKAGE = {"ecosystem": "PyPI", "name": "pyicloud"}


def resolve(requirement, *options):
    result = subprocess.run(
        [
            "uv", "pip", "compile", "--no-config", "--universal",
            "--python-version", "3.10", "--no-build", "--no-header",
            "--no-annotate", *options, "-",
        ],
        input=requirement + "\n",
        stdout=subprocess.PIPE,
        text=True,
    )
    if result.returncode == 1:  # No compatible resolution.
        return None
    result.check_returncode()
    pin, = (line for line in result.stdout.splitlines() if line.startswith("pyicloud=="))
    return Version(pin.removeprefix("pyicloud=="))


def advisories(version):
    query = {"package": OSV_PACKAGE, "version": str(version)}
    findings = {}
    while True:
        request = Request(
            "https://api.osv.dev/v1/query",
            data=json.dumps(query).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(request, timeout=30) as response:
            page = json.load(response)
        findings.update((record["id"], record) for record in page.get("vulns", []))
        if not (token := page.get("next_page_token")):
            return findings
        query["page_token"] = token


def fixed_versions(findings):
    for record in findings.values():
        for affected in record.get("affected", []):
            package = affected.get("package", {})
            if package.get("ecosystem") != "PyPI" or package.get("name", "").lower() != "pyicloud":
                continue
            for entry in affected.get("ranges", []):
                for event in entry["events"]:
                    if fixed := event.get("fixed"):
                        version = Version(fixed)
                        if not version.is_prerelease:
                            yield version


def routine(current):
    candidate = resolve(PACKAGE, "--exclude-newer-package", "pyicloud=7 days")
    if candidate is None or candidate <= current:
        return
    if introduced := advisories(candidate).keys() - advisories(current).keys():
        print("Skipping routine update; it introduces OSV advisories:", ", ".join(sorted(introduced)))
        return
    REQUIREMENTS.write_text(f"{PACKAGE}=={candidate}\n")


def security(current):
    findings = advisories(current)
    for fix in sorted({version for version in fixed_versions(findings) if version > current}):
        remaining = advisories(fix)
        resolved = findings.keys() - remaining.keys()
        if not resolved or remaining.keys() - findings.keys():
            continue
        if resolve(f"{PACKAGE}=={fix}") != fix:
            continue
        links = ", ".join(
            f"[{advisory}](https://osv.dev/vulnerability/{quote(advisory, safe='')})"
            for advisory in sorted(resolved)
        )
        report = f"- `pyicloud` `{current}` to `{fix}`: {links}\n"
        REQUIREMENTS.write_text(f"{PACKAGE}=={fix}\n")
        if path := os.environ.get("UPDATECLI_SECURITY_REPORT"):
            Path(path).write_text(report)
        print(report, end="")
        findings = remaining
        current = fix
        break

    for advisory in sorted(findings):
        print(f"Still affected: pyicloud {current} ({advisory})")


if __name__ == "__main__":
    pin = REQUIREMENTS.read_text().strip()
    prefix = f"{PACKAGE}=="
    if not pin.startswith(prefix):
        raise ValueError(f"Expected a single {PACKAGE} pin in {REQUIREMENTS}")
    current = Version(pin.removeprefix(prefix))
    {"routine": routine, "security": security}[sys.argv[1]](current)
