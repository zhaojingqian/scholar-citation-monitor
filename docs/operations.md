# Operations and recovery

## Normal schedule

Install one managed cron entry:

```bash
workspace-ctl scholar cron-install
crontab -l
```

It runs at minute 17 every 12 hours through `workspace-ctl scholar check` and
uses an exclusive lock to prevent overlapping checks.

## Diagnose a missing notification

1. Inspect the last log entries.
2. Run a live dry run.
3. Distinguish an unchanged count, fetch failure, parse failure, and SMTP
   failure; do not equate “no email” with scheduler failure.

```bash
tail -50 /root/.local/state/scholar-citations/monitor.log
workspace-ctl scholar dry-run
```

Use `workspace-ctl scholar notify` only when an end-to-end SMTP test is
explicitly required; it sends a real message.

## State recovery

The state file is append-bounded and written atomically. If it becomes invalid,
preserve it for diagnosis, then initialize a new baseline only after confirming
the current live profile:

```bash
workspace-ctl scholar init
```

A new baseline cannot reconstruct historical per-paper changes.
