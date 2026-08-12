#!/usr/bin/env python3
"""Install the managed Scholar citation monitor cron entry."""

import argparse
import subprocess
import sys


BEGIN = "# BEGIN SCHOLAR-CITATIONS MANAGED"
END = "# END SCHOLAR-CITATIONS MANAGED"
CTL = "/usr/local/bin/workspace-ctl"
DEFAULT_LOG = "/root/.local/state/scholar-citations/monitor.log"


def managed_block(log_file):
    return [
        BEGIN,
        "# Low-frequency public-profile check; runtime is owned by workspace-ctl.",
        "17 */12 * * * %s scholar check >> %s 2>&1" % (CTL, log_file),
        END,
    ]


def is_legacy_line(line):
    return (
        "/root/scholar-citation-monitor" in line
        or "workspace-ctl scholar " in line
    )


def render_crontab(existing, log_file):
    kept = []
    in_managed = False
    for line in existing.splitlines():
        if line.strip() == BEGIN:
            in_managed = True
            continue
        if line.strip() == END:
            in_managed = False
            continue
        if in_managed or is_legacy_line(line):
            continue
        value = line.rstrip()
        if not value and (not kept or not kept[-1]):
            continue
        kept.append(value)
    while kept and not kept[-1]:
        kept.pop()
    return "\n".join(kept + ["", *managed_block(log_file), ""])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--log-file", default=DEFAULT_LOG)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    current = subprocess.run(
        ["crontab", "-l"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        universal_newlines=True,
    )
    rendered = render_crontab(
        current.stdout if current.returncode == 0 else "",
        args.log_file,
    )
    if args.dry_run:
        sys.stdout.write(rendered)
        return 0
    installed = subprocess.run(["crontab", "-"], input=rendered, text=True)
    return installed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
