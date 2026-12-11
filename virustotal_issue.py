#!/usr/bin/env python3
"""Turn pasted VirusTotal file links into a GitHub false-positive issue draft."""

import argparse
from collections import defaultdict
from dataclasses import dataclass
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time


FILE_URL = "https://www.virustotal.com/gui/file/"
FILE_LINK = re.compile(
    r"""\bhttps?://(?:www\.)?virustotal\.com/gui/file/"""
    r"""([0-9a-f]{64}|[0-9a-f]{40}|[0-9a-f]{32})(?=$|[/?#\s<>()\[\]{}.,;:!'"\x60])""",
    re.IGNORECASE,
)
FLAGGED_NAME = re.compile(r"""^\s*FLAGGED\s+(['"])(.+?)\1(?=\s|$)""")
REQUEST_INTERVAL = 16  # The public API allows four requests per minute.


@dataclass
class FileReport:
    sha: str
    name: str
    results: dict

    @property
    def link(self):
        return f"[{markdown_text(self.name)}]({FILE_URL}{self.sha})"


def extract_files(pasted_text):
    """Keep one lookup per hash and use filenames from scan-summary lines."""
    files = {}
    previous_name = None
    for line in pasted_text.splitlines():
        name_match = FLAGGED_NAME.match(line)
        name = name_match.group(2) if name_match else None
        hashes = FILE_LINK.findall(line)
        for sha in hashes:
            sha = sha.lower()
            files.setdefault(sha, None)
            if len(hashes) == 1 and not files[sha]:
                files[sha] = name or previous_name
        previous_name = name if not hashes else None
    return files


def lookup_file(vt, sha, name):
    """Read the latest report through the user's configured vt CLI."""
    response = subprocess.run(
        [
            vt, "file", "--silent", "--format", "json", "--include",
            "meaningful_name,names,last_analysis_results", sha,
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=45,
        check=False,
    )
    if response.returncode:
        detail = response.stderr.strip() or f"vt exited with status {response.returncode}"
        raise ValueError(detail)
    try:
        [attributes] = json.loads(response.stdout)
        results = attributes["last_analysis_results"]
        if not isinstance(results, dict) or not results:
            raise ValueError
    except (ValueError, KeyError, TypeError) as error:
        detail = response.stderr.strip()
        if "not found" in response.stdout.lower() and not response.stdout.startswith("["):
            detail = detail or "File not found"
        raise ValueError(detail or "No engine results returned by vt") from error

    names = attributes.get("names") or []
    display_name = name or attributes.get("meaningful_name") or next(iter(names), sha)
    return FileReport(sha, display_name, results)


def markdown_text(value):
    """Keep filenames, vendor names, and error messages as literal text."""
    value = " ".join(value.splitlines())
    value = value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    value = value.replace("@", "&#64;")
    return re.sub(r"([\\`*_\[\]~])", r"\\\1", value)


def markdown_code(value):
    value = " ".join(value.split())
    fence = "`" * (1 + max((len(run) for run in re.findall(r"`+", value)), default=0))
    if "`" in value:
        value = f" {value} "
    return f"{fence}{value}{fence}"


def render_issue(reports, failures, release):
    title = "BleachBit"
    if release:
        title += f" {markdown_text(release)}"
    lines = [f"# {title} antivirus false-positive follow-up"]
    by_vendor = defaultdict(list)
    no_detections = []
    no_verdicts = []
    for report in reports:
        flagged = False
        completed_scan = False
        for engine, result in report.results.items():
            category = result.get("category")
            if category in {"malicious", "suspicious"}:
                vendor = result.get("engine_name") or engine
                by_vendor[vendor].append((report, result.get("result"), category))
                flagged = True
            elif category in {"harmless", "undetected"}:
                completed_scan = True
        if not flagged:
            (no_detections if completed_scan else no_verdicts).append(report)

    if by_vendor:
        lines.extend(["", "Suspected false positives from the latest VirusTotal reports."])
    for vendor in sorted(by_vendor, key=lambda name: (name.casefold(), name)):
        lines.extend([
            "", f"## {markdown_text(vendor)}", "",
            "- [ ] Report to vendor", "- [ ] Verify fix on VirusTotal", "",
        ])
        for report, detection, category in sorted(
            by_vendor[vendor], key=lambda row: (row[0].name.casefold(), row[0].sha)
        ):
            verdict = markdown_code(detection) if detection else "Detection name unavailable"
            lines.append(f"- {report.link} · {verdict} ({category})")

    for heading, unflagged in (
        ("No detections", no_detections),
        ("No engine verdicts", no_verdicts),
    ):
        if unflagged:
            lines.extend(["", f"## {heading}", ""])
            for report in sorted(unflagged, key=lambda item: (item.name.casefold(), item.sha)):
                lines.append(f"- {report.link}")
    if failures:
        lines.extend(["", "## Lookups to retry", ""])
        for sha, name, error in failures:
            link = FileReport(sha, name or sha, {}).link
            lines.append(f"- {link} · {markdown_text(error)}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Uses your configured vt CLI. Paste and press Ctrl+D on an empty line, "
        "or pass a text file. Markdown goes to standard output.",
    )
    parser.add_argument(
        "input", nargs="?", default="-", help="scan-summary text file (default: stdin)"
    )
    parser.add_argument("--release", help="BleachBit version to include in the issue heading")
    args = parser.parse_args()

    vt = shutil.which("vt")
    if not vt:
        parser.error("The VirusTotal CLI (vt) is required. Install it and run vt init.")

    try:
        if args.input == "-":
            if sys.stdin.isatty():
                print("Paste scan results, then press Ctrl+D on an empty line.", file=sys.stderr)
            pasted_text = sys.stdin.read()
        else:
            pasted_text = Path(args.input).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as error:
        parser.error(str(error))

    files = extract_files(pasted_text)
    if not files:
        parser.error("No VirusTotal file report links found.")

    reports = []
    failures = []
    next_request = time.monotonic()
    for index, (sha, name) in enumerate(files.items(), 1):
        time.sleep(max(0, next_request - time.monotonic()))
        print(f"Looking up {index}/{len(files)}: {name or sha}", file=sys.stderr)
        next_request = time.monotonic() + REQUEST_INTERVAL
        try:
            reports.append(lookup_file(vt, sha, name))
        except subprocess.TimeoutExpired:
            failures.append((sha, name, "VirusTotal CLI timed out"))
        except (OSError, ValueError) as error:
            failures.append((sha, name, str(error)))

    print(render_issue(reports, failures, args.release))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
