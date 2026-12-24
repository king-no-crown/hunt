# `hunt-skill`

[![Version](https://img.shields.io/badge/version-1.0.1-blue.svg)](CHANGELOG.md)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

**hunt-skill is a Claude Code skill for reproducing and localizing device-feature bugs on firewall / gateway appliances across the Web config plane → Agent control plane → VPP data plane.** It works in two modes — **Learning Mode**, which captures a real user workflow as a reusable feature archive, and **Positioning Mode**, which reproduces a reported bug and pins the exact layer where it breaks — and its core is a **hard gate system** (1 archive gate + 4 state-machine gates, `pass` / `blocked` only) that forbids any conclusion without timestamped, file-level evidence, and requires the user's own words before a gap can be waived.

Pipeline details live in `SKILL.md`; this file covers installation, usage and maintenance.

## 1. Repository layout

```text
hunt-skill/
├── SKILL.md                          # Core: three-layer model / atoms / gates overview / 3 modes / report template
├── README.md                         # This file
├── CHANGELOG.md                      # Release history
├── LICENSE                           # MIT license
├── .gitignore / .gitattributes       # Repo config
├── scripts/
│   ├── api_inventory.py              # nginx.log → API inventory (engine for the 3-phase capture session)
│   ├── gate.py                       # Sole implementation of the hard gates (init/set/approve/check/hook)
│   └── archive_lint.py               # Archive structure lint + index reconciliation (Gate 0)
└── references/
    ├── gates.md                      # Single source of truth for gate rules: pass/blocked, waiver binding, hooks
    ├── gotchas.md                    # Known pitfalls index (one line + where to read details)
    ├── report_template.md            # Stage 5 report template
    ├── modes/
    │   ├── learning.md               # Learning Mode: 5 steps
    │   └── positioning.md            # Positioning Mode: 5 stages + Stage 6 AAR
    ├── archive/
    │   ├── _index.md                 # Feature routing + archive status (official / draft / —) + Gate 0
    │   └── domain_template.md        # Archive template: §0 completeness checklist + effectiveness criteria
    ├── evidence/
    │   ├── atoms.md                  # Atom library; every stage is composed from it
    │   ├── device_access.md          # Data collection via Web API / SSH / vppctl / etcdctl
    │   ├── device_logs.md            # Device log inventory + symptom → log mapping
    │   └── chrome-devtools-playbook.md  # Browser reproduction playbook (MCP tool reference)
    └── features/
        ├── _generic.md               # Generic fallback for undocumented features
        └── _example.md               # Fully filled archive example (fictional feature, exempt from Gate 0)
```

> **One feature, one document**: `features/<feature>.md`. `_generic.md` is the "undocumented" feature and always exists. To add a new archive, copy `references/archive/domain_template.md` and fill it in; a completed example is in `references/features/_example.md`.

Install location: global `~/.claude/skills/hunt-skill/`, or project-level `<project-root>/.claude/skills/hunt-skill/`.

## 2. Capabilities and atoms

| Capability | Atom | Description |
| :--- | :--- | :--- |
| Operation log | `oplog_pull(A1)` | Reconstructs who clicked what and when; `time` is the alignment anchor for every log |
| Agent / VPP logs | `debug_toggle(A2)` + `log_window(A9)` | Debug **auto-disables after 60 seconds**; the order must be open → reproduce → collect |
| Browser reproduction | `page_open/page_act/net_dump` (A4–A8) | Via the `chrome-devtools` MCP; captures Network / Console automatically |
| API inventory | `api_inventory(A15)` | Aggregates `nginx.log`; `referer` maps APIs back to pages automatically |
| Effectiveness check | `evidence/device_access.md` | Before/after snapshots with `vppctl` / `etcdctl` |

Prerequisites: device management address + JWT token (copy `Authorization` from any request in browser DevTools), SSH account, `chrome-devtools` MCP.

## 3. Gates: 1 archive frontier + 4 state-machine gates (hard gates)

**`references/gates.md` is the single source of truth for gate rules; `scripts/gate.py` is the only implementation.**

* Only two states exist: `pass` / `blocked`. **There is no "partially passed".**
* To proceed with gaps, the user must personally say "pass with gaps"; the agent copies the exact words into `--user-approved`. The approval is bound to the gap list hash — if the gaps change, the approval is void.
* On failure the script exits with code 2 and prints every gap to stderr; wired into the Stop hook, that forces the turn to keep working instead of ending.

| Gate | Boundary | What the script verifies |
| :--- | :--- | :--- |
| **0** Archive | Before a Learning Mode archive is used / referenced by Positioning Mode | `archive_lint.py` verdict is `official` |
| **1** Case open | Stage 1 → 2 | All six fields present + user's own confirmation quote; scenario must be `action -> symptom` |
| **2** Reproduce | Stage 2 → 3 | Log file exists and keyword hits within the anchor ±120 s; oplog anchor; before/after data-plane baseline |
| **3** Scope | Stage 3 → 4 | Evidence file exists, log hits, search record ≥ 3 rows, assertion id |
| **4** Ownership | Stage 4 → 5 | Owner enum, direct evidence file, ≥ 2 adjacent layers proven normal, assertion id |

```bash
python scripts/gate.py init/set/approve/check/status   # Hard-gate state machine
python scripts/gate.py hook stop                       # Stop hook entry
python scripts/gate.py hook pretool                    # PreToolUse hook entry
python scripts/archive_lint.py [--check|--fix-index]   # Archive structure lint (Gate 0)
```

## 4. Example prompts

**Learn a feature (build the archive)**

> "Use hunt-skill in Learning Mode — I want to test [whitelist/blacklist]."

**Report a bug (positioning)**

> "Use hunt-skill to position: I added a block rule for 1.1.1.1 in [whitelist/blacklist]. Save succeeded and the status shows active, but traffic still passes. Device 10.x.x.x, account admin, around 14:50."

**Add a rule (gets more accurate over time)**

> "R&D confirmed: after saving, this feature waits for a 30-second scheduled task before syncing to VPP; it is only effective when `policy sync` appears in `agent.log`. Add this to the whitelist/blacklist archive."

**Feature not archived yet**

> Just describe the symptom. The skill automatically falls back to the generic flow, reports which layer it stopped at, and suggests creating an archive.

## 5. Maintenance notes

* **Hooks are installed in user-level `~/.claude/settings.json`**: `PreToolUse` blocks device tools, `Stop` forces rework. The state file records `session_id` and **only applies to the session that opened the case**; other sessions, stale state (older than 8 hours) and corrupted state files all pass through, so other work is not affected. Behavior contract: `gates.md` §5.1.
* **The semantic gate lives in the `prompt` hook of the `SKILL.md` frontmatter**: scripts cannot detect "presenting speculation as a conclusion" or "forging user approval" — the model adjudicates that.
* **`archive/_index.md` is the only entry point for Positioning Mode**; every new archive must add a row, otherwise it always falls into the generic fallback.
* **The status column is written by `archive_lint.py --fix-index`** — do not edit it by hand. A draft is a draft; marking it official will skew positioning.
* **§2 of an archive (effectiveness criteria) is the most important part**: write down "dispatch API → query method → expected value". Without it, assertion 4 cannot be judged.
* **Describe error codes / enums by meaning only** — do not record version-specific measured counts (device IP, model, rule counts, container IDs). `[Pending confirmation]` cannot be used as evidence during scoping.
* When changing assertions or stage order in `SKILL.md`, update the section structure in `archive/domain_template.md` accordingly.
* New capabilities go into `evidence/atoms.md` first, then into the flow; never bolt ad-hoc one-off scripts into a stage.

## 6. Known limitations

| Item | Current state | Impact |
| :--- | :--- | :--- |
| `vppctl` subcommands | Only `show version` and some plugin names are confirmed; exact query syntax depends on the device output | Use `vpp.log` first for data-plane effectiveness checks |
| Upgrade task vs. component management | Upgrade scheduling and component installation live in two different logs | Upgrade / install issues need both logs |
| `debugconf` `id` | Only `"0"` has been used; per-module debug is unverified | Cannot enable debug for a single module |
| Log-service cache cleanup | See cleanup stats (`scanned/removed/cacheSize`) | Needed to tell normal cleanup from log loss |
| Live log directory may stop entirely | Observed to stop while archived logs kept writing | Checking only live logs can wrongly suggest "the service is down"; always do a freshness self-check first |

## 7. Versioning and updates

Current version: **1.0.1**; see [CHANGELOG.md](CHANGELOG.md) for release history.

Update workflow:

1. Edit docs / scripts, update `CHANGELOG.md`, and bump the version in `README.md` and `SKILL.md`
2. Commit and push:
   ```bash
   git add .
   git commit -m "feat: describe the change"
   git tag -a v1.0.2 -m "v1.0.2"
   git push origin main --follow-tags
   ```
3. Version rules: fixes bump the patch (1.0.x), new capabilities bump the minor (1.x.0), breaking changes bump the major (2.0.0)
4. To use locally, copy or link this directory to `~/.claude/skills/hunt-skill/`
