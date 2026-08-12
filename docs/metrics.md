# Metric semantics

## Source observations

- `profile_total`: the headline citation count reported by Google Scholar.
- `listed_paper_total`: the sum of citation counts on public paper rows loaded
  from the profile.
- `profile_citation_gap`: `profile_total - listed_paper_total`.

The gap is a reconciliation property of Scholar's public presentation. A
nonzero value is an error signal that must be diagnosed before notification.
It can mean a parser defect or records counted by the headline but absent from
public rows; it must never be assigned to a paper without source evidence.

The state materializes citation accounts for a strict invariant:

```text
sum(listed paper accounts) + profile-only Scholar account = profile_total
```

The synthetic profile-only account is not presented as a real paper. It makes
the accounting complete without inventing attribution.

## Change attribution

Notifications explain changes, not the historical gap:

```text
aggregate_delta = current profile total - previous profile total
listed_paper_delta = current listed sum - previous listed sum
profile_only_delta = aggregate_delta - listed_paper_delta
```

- `profile_only_delta == 0`: attribution is complete. The listed paper changes
  fully explain the profile change.
- `profile_only_delta != 0`: attribution is incomplete. Report only that new
  residual change; never present the stable historical gap as a new anomaly.

For the 2026-08-10 event, the profile moved `156 -> 157` and
`Multi-modal stance detection: New datasets and model` moved `38 -> 39`.
The four listed papers moved from `80 + 38 + 34 + 4 = 156` to
`80 + 39 + 34 + 4 = 157`, so attribution is complete. The former 34-point gap
was a parser defect: Scholar rendered one merged paper as `34*`, and the old
parser included the asterisk when converting the citation count.

When a parser correction leaves the profile total unchanged, restores exactly
the previous gap into listed papers, and reduces the gap to zero, the monitor
updates its baseline without sending a citation-change notification.
