# Scholar Citations

Low-frequency monitoring for one public Google Scholar profile. It records the
profile total and listed-paper counts, attributes each new change to concrete
papers when possible, and sends an SMTP notification only on change.

Merged Scholar rows may show an asterisk beside a citation count. The parser
reads only the numeric citation link, so `34*` is recorded as 34 rather than 0.

## Architecture

| Concern | Canonical location |
|---|---|
| Source | `/root/workspace/apps/scholar-citations` |
| Secrets | `/root/workspace/.env.d/scholar.env` (`600`) |
| State | `/root/.local/state/scholar-citations/state.json` |
| Log | `/root/.local/state/scholar-citations/monitor.log` |
| Operations | `/usr/local/bin/workspace-ctl scholar ...` |
| Schedule | root cron managed by `workspace-ctl scholar cron-install` |

The app uses the workspace `SERVER_PYTHON`. It has no project virtualenv and no
project-local mutable state.

## Commands

```bash
workspace-ctl scholar dry-run       # live fetch; no state or email
workspace-ctl scholar preview       # render email; no state or email
workspace-ctl scholar check         # normal stateful check
workspace-ctl scholar notify        # force one end-to-end email
workspace-ctl scholar init          # replace the baseline; no email
workspace-ctl scholar test
workspace-ctl scholar cron-install
workspace-ctl doctor
```

## References

- [Metric semantics](docs/metrics.md)
- [Operations and recovery](docs/operations.md)

Google Scholar has no supported public profile API. Fetch failures preserve the
previous state; do not increase polling frequency to work around anti-bot pages.
