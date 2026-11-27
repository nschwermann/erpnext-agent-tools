# Demo: QuickBooks Online to ERPNext, verified

About ten minutes. Needs the local stack (`docker compose -f docker/compose.yml up -d`) and a connected Intuit sandbox company (`uv run eat qbo check`).

## Run it

```sh
demo/migrate-demo.sh            # pauses before each step
NO_PAUSE=1 demo/migrate-demo.sh # straight through, about 2 minutes
```

| Step | What happens | What to say |
|---|---|---|
| 0 | The ERPNext site is rebuilt empty | Nothing up the sleeve. |
| 1 | `eat migrate extract` snapshots QBO | Read-only. Every list and transaction, a trial balance for every month-end, and QBO's journal report. |
| 2 | `eat migrate plan` writes the dry run | 500+ operations, in order, reviewable before anything is written. Records that can't map exactly are flagged (`unmapped.csv`), never guessed. |
| 3 | `eat migrate apply` | About 25 seconds. Every document is stamped with its QBO id, so the run can be resumed. |
| 4 | `eat migrate verify` | QBO's own trial balance against ERPNext's, account by account, at all 35 month-ends across three fiscal years. Customer and vendor balances too. Every one at 0.00. |
| 5 | `apply` again | Idempotent: nothing is created twice. |

## Then show it in ERPNext

Log in at http://localhost:8080 as Administrator / admin.

1. **Trial Balance** (`/desk/query-report/Trial Balance`), fiscal year 2026. It matches QBO to the cent: $51,090.83 total. To match QBO's view *at* a year-end date, untick "Period Closing Entry For Current Period"; ERPNext otherwise shows the year already closed into Retained Earnings.
2. **Chart of Accounts** (`/desk/account/view/tree`). QBO's structure, grouped by QBO account type. A QBO parent account that carries its own postings becomes a group plus an "(Other)" account, because ERPNext posts only to leaf accounts.
3. **A sales invoice**: the *QBO Reference* field links it back to the QBO record. Its payment is a Payment Entry allocated against it.
4. **Year-end closings** (`/desk/period-closing-voucher`): 2024 and 2025 closed into Retained Earnings, the way QBO does it implicitly.

## What QBO's API hides (the hard part)

The verification only reaches 0.00 because of what QBO's API leaves out:

- **Transactions the API can't read.** Sales tax payments and inventory adjustments don't exist as API entities. They're rebuilt from QBO's journal report.
- **Postings behind a document.** Selling inventory makes QBO post cost of goods sold that isn't on the invoice. A residual journal entry adds it.
- **Incomplete records.** One sample invoice comes back from the API with no line items. Its lines are rebuilt from the journal.
- **The bank-feed review queue.** It isn't in QBO's public API at all, so the review work (categorizing bank transactions) stays in QBO's web UI. In ERPNext, bank transactions are ordinary API documents. That's where the agent tools come in.

## Part two: an agent works the bank queue

Run after the migration. Needs the `claude` CLI; the run costs well under a dollar.

```sh
demo/agent-demo.sh            # pauses before each step
NO_PAUSE=1 demo/agent-demo.sh
```

| Step | What happens | What to say |
|---|---|---|
| 1 | `eat agent provision` | The agent gets its own ERPNext user: Auditor (read-only) plus Agent, which can only file proposals. |
| 2 | `eat bank import` a 13-line checking statement and a 3-line Mastercard statement | The queue the bookkeeper would otherwise work by hand. Re-importing adds nothing. |
| 3 | `eat agent rules`, the rules engine | No model. Rules, transfers and card payments, matches, payee history. 14 scored proposals: 7 Bulk, 4 Review, 3 Hold. The card payment is paired across both statements; the car wash is held as a possible duplicate. Zoom is left over. |
| 4 | Claude Code works what's left with the `eat` MCP tools only | It declines to guess on Zoom and says what a person needs to decide. It may also flag proposals the rules engine filed. Yellow lines would be proposals, not postings. |
| 5 | A direct journal entry with the agent's key | HTTP 403. The server enforces this, not the client. |

Then in ERPNext:

1. **Agent Proposal** (`/desk/agent-proposal`): each one shows the exact lines that will post, written by the server, with the agent's rationale and confidence. Approve or Reject from the buttons on each row, from the form, or select several and approve in bulk from Actions. Approval posts as you, through ERPNext's own bank reconciliation.
2. **Bank Transaction**: the approved ones are now Reconciled.
3. **Agent Action Log** (`/desk/agent-action-log`): every call the agent made, including the 403, logged by the server. Nobody can edit or delete a row.

## The videos

The published video is [on YouTube](https://youtu.be/cfwKiii5rdk) (6:27): `full`, seven chapters from [`video/script.md`](video/script.md), reusing the four scenes below. Only `migration-demo.mp4` is committed; the others render locally into [`docs/media/`](../docs/media/), each with a poster image.

| Video | Length | Sources |
|---|---|---|
| `full-demo.mp4` | 6:27 | the four scenes below, chapter cards and slides; also writes `full-demo-chapters.txt` for YouTube |
| `migration-demo.mp4` | 2:03 | `shots/qbo*.jpg`, `shots/erp*.jpg`, `migration.cast.json` |
| `agent-demo.mp4` | 1:33 | `agent.cast.json`, `shots/agent*.jpg` |
| `eval-demo.mp4` | 1:45 | `eval/v2/footage/full-run.cast.json`, and slides drawn from `eval/v2/report.md` at render time |
| `cost-demo.mp4` | 1:45 | `bench/footage/trial-sonnet-300.cast.json`, and slides drawn from `bench/results/report.md` at render time |

They're rendered from the files in `video/`. The voice-over script is [`narration.json`](video/narration.json), one line per scene; `joined` plays several lines back to back as one, so a lead-in can go in front of a take without voicing it again.

```sh
uv run --no-project --with pillow python demo/video/render.py full docs/media/full-demo.mp4
uv run --no-project --with pillow python demo/video/render.py migration docs/media/migration-demo.mp4
uv run --no-project --with pillow python demo/video/render.py agent docs/media/agent-demo.mp4
uv run --no-project --with pillow python demo/video/render.py eval docs/media/eval-demo.mp4    # optional 3rd argument: the eval report, default eval/v2/report.md
uv run --no-project --with pillow python demo/video/render.py cost docs/media/cost-demo.mp4
```

Each render also writes `<name>-poster.jpg` next to the video.

Each line is spoken once by ElevenLabs and cached in `video/voice/`, keyed by a hash of its text and voice settings, so a re-render only pays for lines you changed. A changed line needs `ELEVENLABS_API_KEY` in the environment. Scenes stretch to fit their line. In a terminal replay, each step's line is keyed to text in the recording, and the replay holds until the line has been said, so the voice never runs ahead of what's on screen. The track is normalized to -16 LUFS.

The agent part is recorded against its own site, `video.localhost` in the same Docker bench, so it never touches the site you work in. [`video/agent-site.sh`](video/agent-site.sh) sets it up: the site, an nginx on :8081 for it, the migration, and a backup to return to. It uses its own `EAT_DATA_DIR`. `agent-site.sh restore` puts it back to the migrated state for another take; the script's header has the record command. Screenshots of it are taken at http://video.localhost:8081.

The eval video replays the recording of the full v2 run, sped up, and the cost video replays one recorded benchmark run. Their slides are drawn from `eval/v2/report.md` and `bench/results/report.md` when the video renders, so re-render after either report is regenerated, and check the narration's numbers against it.

[`eval-demo.sh`](eval-demo.sh) is a quick live demo of the v1 eval, not used by the videos: the cases, the dry run's cost quote, and a few live calls through `eval/ask.py`, which logs nothing. It needs `TYPESAFE_API_KEY` and `ANTHROPIC_API_KEY` and costs about a cent.

## Reset

`docker/reset-site.sh` rebuilds the site empty. The sandbox history used here (2024 to 2025) was posted by `scripts/seed_sandbox.py`.
