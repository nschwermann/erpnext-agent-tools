# Amendments to the v2 pre-registration

[`PREREGISTRATION.md`](PREREGISTRATION.md) is left unedited, so its modification time (2026-11-25 19:12:12 CST, before any v2 model call) stays the record. Its "Amendments" heading points here. Each entry gives the time, the change and why. None changes the cases, labels, split, models, settings, bar, metrics or analysis rules.

## 1. The run was stopped and resumed under a recorder (2026-11-25, about 19:20 CST)

- **What happened.** The full run started as four background processes, one per model, at 4 workers each. Partway through, footage of the run was requested for the demo video. I stopped the processes with SIGTERM after about half the Claude calls were logged:

  | Model | Calls logged when stopped |
  |---|---|
  | Jev | 3,588 of 3,588 |
  | Haiku | 1,913 |
  | Sonnet | 1,450 |
  | Opus | 1,539 |

  I resumed under `demo/video/record.py`, with all models in one process and a live progress table (`run.py --live`).
- **Why it doesn't change results.** The runner resumes by skipping every (case, run) already logged without error. Calls in flight when the processes stopped weren't logged, so they were made again. Every logged line parsed after the stop.
- **Workers went from 4 to 6 per model**, to shorten the recording. This changes only concurrency, not any request.
- **Caps.** The `--max-usd` caps were reset to each model's pre-registered cap minus what it had already spent: Opus $10.20, Sonnet $6.30, Haiku $0.85, Jev $0.35. The pre-registered ceiling of $23.50 still holds.

## 2. Label provenance, adjudication reporting and a random audit (2026-11-25, about 19:20 CST)

- **Wording.** The report now describes the labels accurately. The case author, an AI agent (a Claude subagent), set them by construction when writing each case. They're pending human adjudication. v1's text had called them one person's labels.
- **Decisions.** `label_review.md` keeps Nathan's decisions in its last column across regenerations. Once decisions are in, the report gives the agreement rate between the adjudicated labels and the case author's.
- **A random audit sample was added**: 10 test cases per judgment, seed 20261125, drawn from all test cases without regard to the models' answers. The flagged list is chosen for disagreement, so its agreement rate overstates the label error rate. The audit sample gives an unbiased estimate.
- **What this changes.** It adds reporting only. No label is changed by it, and no score depends on it until labels are deliberately edited.
