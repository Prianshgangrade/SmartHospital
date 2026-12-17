# Drill <id> - <title>

## Setup
Environment (local native / Azure), revision or git sha, load running (yes/no).

## Injection
Command:
`INJECT_AT`: <UTC time>

## Timeline
| Event | UTC time | Source |
|---|---|---|
| fault injected | | script output |
| first signal seen | | dashboard / log |
| alert fired | | alert history |
| cause identified | | |
| service restored | | script output (`RESTORE_AT`) |

## Times
| Item | Value |
|---|---|
| detected_at (first alert fired) | |
| detect_minutes | |
| diagnosed_at | |
| diagnose_minutes | |
| recovered_at | |
| recover_minutes | |

## Signals seen
Alerts, dashboard panels, trace id, queries (QRY-nnn).

## Evidence
Screenshot filenames under `docs/screenshots/`.

## Outcome
What worked, what did not.

## Follow-ups
