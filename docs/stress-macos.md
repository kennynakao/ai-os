# Offline stress results on macOS

Measured on 18 December 2026 with macOS 26.5.1 arm64 and Apple Python 3.9.6.
All checks passed. Timings are single runs on a shared host. Run from the repository root.

## Concurrent HTTP requests

Run `python3 -B scripts/stress_workspace.py --seed 154 --clients 8 --rounds 5`
with each combination below. The seed controls inputs and delays. Scheduling can change
the number of approvals needing a fresh preview, so request counts can vary.

| Seed | Clients | Rounds | Requests | Expected HTTP 400s | Request p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 154 | 8 | 5 | 583 | 344 | 6.54 ms |
| 747 | 16 | 10 | 2,161 | 1,440 | 51.19 ms |
| 20261218 | 24 | 10 | 3,046 | 2,088 | 97.62 ms |

Across 5,790 requests, the harness verified single-use approvals, handoffs,
concurrent edits, replay receipts and stale requests after deletion. It reopened
the encrypted workspace 25 times and observed exactly 25 approved mock provider
calls. It checked that a private note marker stayed out of the sampled transcript,
mock requests and stored snapshot bytes.

## CLI transport

Run `python3 -B tests/stress_cli_pipes.py`. Eight workers ran 24 isolated
Python subprocesses per case. The transport wrote up to 2 MiB to stdin.

| Case | Expected result | p95 | Maximum |
| --- | --- | ---: | ---: |
| Both output pipes fill before stdin is read | Exact stdout, stderr and input digest | 564.19 ms | 579.45 ms |
| Early stdin close | Incomplete message rejected | 450.93 ms | 474.14 ms |
| Combined output exceeds 4 MiB by one byte | Output rejected | 362.21 ms | 373.71 ms |
| Cancel while child ignores stdin | InterruptedError | 112.83 ms | 131.40 ms |

Cancellation measures from setting the stop event until the call returns.
Other rows include process startup and result checks. The harness enables stderr
capture to exercise the combined limit. Normal generation discards stderr.

A separate boundary check used the synthetic programs from `tests/test_cli_cloud.py`.
A 4 MiB PNG fixture and 6,000-character ASCII prompt passed HTTP submission, preview,
approval and byte-for-byte image checks through Claude stdin (2.49 s) and Codex
temporary file delivery (2.58 s). Both routes rejected a 4 MiB plus one byte fixture.

## Workflow queue and recovery

Run `python3 -B tests/stress_workflow_queue.py`. A gate paused the consumer while
24 callers raced to submit three save rules each. With 64 slots, 21 submissions
entered in 117 ms. Three were refused in full. Draining took 1.446 s. Reopening
the workspace recovered all 63 expected filename and content pairs, including
multiplicities, with no extra files. The marker was absent from the sealed snapshot.

## Review scope

Reviewed the selector loop, cancellation cleanup, image review digest, inbox
admission lock and transactional dispatch. These checks exercise loopback HTTP
with a test backlog of 48, temporary keys, a clean engine reopen and synthetic
children. They do not measure provider latency, production connection limits,
abrupt power loss, orphaned descendants or sustained memory use. Checking for a
plaintext marker only tests that sample. No cryptographic assessment was performed.

## Mac app regression checks

The extended run used `AIOS_TEST_BROWSER=1 AIOS_BENCH=1 ./"Run Tests.command"`.
There were 706 passes and one skip for the optional NIST sample set, plus nine
passing viewer checks. The test launched isolated Chrome with a local synthetic
fixture. Workspace checks included 1, 10 and 100 MB fixtures. Reopening the
100 MB fixture took 0.69 seconds on this run.

All 34 CLI regression tests passed separately on the system Python 3.9.6
and the app's bundled Python 3.14. The simulated programs launch through
a quoted interpreter path so they also work from a directory named AI OS.app.

The disk image checks covered strict code signature verification after copying,
WebKit state, selection review, Monitor and the example container. The example
kept its workspace ID and starter file after recreation. Automated checks did
not exercise physical Finder drops, pasting from another app, or the Save panel.
The Linux desktop and Pi image were not booted on this Mac.

## Mac 0.9.6 release checks

On Apple silicon with macOS 26.5.1, 792 workspace and native tests and nine
viewer tests passed. This run enabled the browser and storage benchmarks
and used the [pinned sample files](platforms.md#reproduce-the-provider-checks)
for the optional provider checks. The 100 MB fixture reopened in 0.29 seconds.

The DMG was mounted read-only. A copied app passed strict signature checks
and launched after ejection. We compared its workspace assets with the source
and tested WebKit, selection review, Monitor, OCR and scanned PDFs. In a
temporary folder we interrupted the pinned Ollama engine download, resumed it,
verified its signature and checked that a second install worked offline.
This test did not download a model.

Isolated browser and WebKit sessions used synthetic accounts and responses.
Tests covered switching after a quota error, early replies from both CLIs,
draft recovery, consent dismissal and restart, and preserving a missing image
until the author explicitly removes or replaces it. These checks measure the
app's handling of replies. Live account limits and inference times vary.

## Mac 0.9.7 release checks

The 0.9.7 candidate passed 825 workspace and native tests plus nine viewer
tests on an Apple silicon Mac. This included the optional Chromium checks,
pinned provider samples and storage benchmarks. We repeated 125 tests using
Python 3.14.10 and the service code extracted from the packaged app. Both
signature checks passed, before and after running the tests.

The disk image passed the copy, eject, launch and workspace asset checks.
Separate WebKit probes verified 14 immediate reopens of keyboard search,
retention of a pending desktop selection while editing a skill, approval
cancellation, and recovery after relaunch. A disposable Docker example kept
the same workspace identity, sample file and chat across restarts.

To check the CLI response path, we ran both providers through temporary
local executables with simulated status and generation output. We exercised
conflicting login reports, interrupted streams, invalid UTF-8, trailing
errors, delayed process exit and cancellation. The first visible words are
provisional. The app still checks the final event and exit code before
saving a successful answer. These checks do not predict provider speed or
remaining account quota.

A separate local test downloaded Qwen 2.5 0.5B into a temporary Ollama
library. The engine answered two short prompts with cloud access off.
The model remained available after restarting the local service. The test
removed that temporary library afterward. No model weights ship in the DMG.
