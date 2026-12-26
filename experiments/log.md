# Speed climb log (#1109)

Metric: cachetools edit loop, median of 5, wall time. Every verdict must match the reference; cold must not regress.
Machine: M2 Max, 12 cores. All timed runs hold scratch `timing.lock`.

## Baseline (5cfcfad6, main after #1302)

cold 22.2 s (spread 0.8), edit loop 22.1 s (spread 0.3), parity PASS. The edit re-tests 276 of 276: every cachetools
test file imports the edited module, so today the cache saves nothing here.

## Candidates, in order

1. Fork each gremlin from a warm process that has imported pytest but no project code (parallelism, high).
2. Fork after collection for mutants that cannot act at import time (parallelism, high). Needs a sound split.
3. Timeouts scaled to the unmutated run (medium on timeout-heavy projects).
4. Snapshot a process just before the first test that enters the changed function (algorithm, high, unproven).
5. Re-run a gremlin only when a function its run entered changed ("rule A", caching, high for the edit loop).
Fork point: 4 and 5 overlap. Measure both before building either fully.

## Experiment 1 (92fc8571): fork from a warm process holding pytest only. KEPT

Edit loop 22.1 -> 19.9 s (1.11x, spread 0.3), cold 22.2 -> 19.9 s (spread 1.3), parity PASS in all 5 repeats.
Saves about 67 ms per gremlin on the sample; 240-330 ms of pytest config, plugin load and collection remains.
Before landing: the simulated worker-crash test kills its parent, now the template, so it needs rework; the cache guard
digests need recording. Known differences from a spawn: parent pid, one hash secret per template when the hash seed is
unset, startup hooks run once without ACTIVE_GREMLIN, macOS fork without exec.
Reflection: startup was a small slice, as measured. Next, find what bounds the remaining 19.9 s before building more.

## Where the remaining 19.9 s goes (cachetools at 92fc8571, one cold run)

Pre-scan and setup end at 3.6 s. 272 of 276 gremlins are done by 10.9 s. The run then waits until 19.4 s for four
gremlins (lines 82, 105, 122, 201) that deadlock `test_threading.py`; its own 10 s timeout ends them. Median gremlin
0.25 s. So the slow tail is about 8.5 s, more than faster startup can still save here.

Decision: experiment 2 is now "start the slowest gremlins first, from durations recorded on an earlier run". Expected
floor about 14 s (3.6 + 10.3). Shorter timeouts would not clearly help here: a timed-out gremlin is rerun alone,
serially. Going below 14 s on this project needs those four not to run at all (rule A) or a faster pre-scan.

## Experiment 2 (4068a777): slowest-last-time gremlins first. KEPT

Edit loop 19.9 -> 14.6 s (1.36x, spread 0.2), cold unchanged at 19.9 s, parity PASS in all 5 repeats. 1.51x since the
start. This matches the predicted floor of about 14 s: 3.6 s of pre-scan and setup plus one 10.3 s gremlin.
Reflection: faster startup cannot move the edit loop now, because one gremlin's run is the critical path. The edit loop
only gets faster by not re-running gremlins (rule A) or running less of each (snapshot). Measure both next. One project
is also too narrow a target: add attrs and humanize to the corpus now.

## Fork point: rule A or snapshot. Rule A chosen, from recordings, before building either

Snapshot: does not shorten the longest gremlin on cachetools (10.3 s) or attrs, because those gremlins enter their
mutated function in the first test or during collection. Dropped.

Rule A on cachetools: a one-function edit re-runs a median of 14 of 275 gremlins (worst 233). Estimated edit loop for the
scorer's edit 5.9 s against 14.2 s for a full re-run. On attrs it helps little: test modules build classes at import, so
a median of 186 of 681 re-run, about 50 s against 66 s (rough, unlocked timings).

Verdict check, cachetools only: 13 edits written, 9 gave verdicts (the others broke the unmutated suite or left no
report). One miss: an edit made more tests reach a survivor its old run never connected to the edited function. Guard: also
re-run a gremlin whose fresh pre-scan selection changed. With it, 0 misses in 9. Not checked: attrs edits, line shifts,
`inspect.getsource`, files read as data, child processes. The build must cover these with tests or fall back.

## Experiment 3 (ddd792b4): reuse verdicts whose run entered nothing that changed. NOT KEPT, code parked

Code is on `spike-entry-reuse`; this branch is back at experiment 2. Medians of 5, 4068a777 then ddd792b4:

| Project | Cold (s) | Edit loop (s) | Reused in the edit loop |
| --- | --- | --- | --- |
| cachetools | 20.0, 20.5 (noise) | 14.6, 12.2 (1.20x) | 178 to 180 of 276 |
| humanize | 20.3, 22.6 (within its wide spread) | 20.3, 14.9 | 442 of 492 |
| attrs | 140.2, 146.4 (slower) | 138.2, 149.2 (slower) | 0 of 681 |

Why not kept: attrs is slower cold and in the edit loop beyond noise, which breaks the cold constraint.

Verdicts: 16 edits replayed on cachetools and attrs, 0 differences by gremlin id. The scorer reported a parity FAIL on
humanize. Two of its three changes (`number.py:338`) are a scorer bug: it numbers identical gremlins in report order, and
the plugin lists cached results before fresh ones. A separate run compared by gremlin id had 442 reused, 492 of 492 equal.
The third (`number.py:203`, survived to error, 1 repeat of 5) is a flake; experiment 2's build had one too
(`time.py:263`, zapped to error, 1 of 5). Cause unknown, so it may come from experiments 1 or 2, or from main.

Open problem: humanize reuse depends on the setup. The scorer's work tree under `~/.cache` counts Homebrew's standard
library and the test files as covered and reuses 442. A clone under `/private/tmp` covers only `src/humanize`, gets a
new key after the edit, and reuses 0, on Python 3.13 and 3.14, with and without `.git`. So the 14.9 s may not hold for
real users.

Limits seen earlier: an edit that adds or removes a line reuses nothing (0 of 275), and the scorer's edits hide that.

Reflection: the idea works where records survive, but recording costs every run and attrs gets nothing back. Next try:
find the setup dependence, make recording cheap enough for the cold rule, then stop test-file reads (Hypothesis reading
test source) from dropping records.

## Experiment 4 (f14e7438): rule A+ with cheaper recording. NOT KEPT, code parked

Code is on `spike-entry-reuse`; this branch stays at experiment 2. Medians of 5, 4068a777 then f14e7438:

| Project | Cold (s) | Edit loop (s) | Re-tested in the edit loop |
| --- | --- | --- | --- |
| cachetools | 20.01, 19.78 (noise) | 14.64, 6.98 (2.1x) | 93 to 99 of 275 |
| humanize | 20.78, 21.30 (2.5% slower) | 20.76, 7.63 (2.7x) | 50 of 492 |
| attrs | 140.56, 142.72 (1.5% slower) | 138.55, 141.44 (2.1% slower) | 681 of 681 |

Why not kept: on attrs and humanize every cold run was slower than every cold run of the current best, so the cold rule
fails. The gap matches the recorder's own measured cost of about 2%. The rule was set before the run and stays as it is.

Verdicts: cachetools and attrs PASS. humanize FAILS in both builds, one gremlin going from survived to error in 1 of 5
edit loops: `number.py:203` on 4068a777 (which reuses nothing) and `time.py:17` on f14e7438. The current best has the same
kind of failure, so reuse is not needed to cause it. Suspected cause: runs sharing a temporary folder (#1317). Not proven.
Test that by putting the #1317 fix under both builds before the next scoring.

Limits: the builds ran in blocks, not interleaved, so slow drift of the machine could explain part of a 2% gap. Score the
next build in alternating order. attrs gets no reuse because the scorer's edit is in a function every attrs class enters.

Reflection: reuse is worth more than 2x where it applies, so the idea stays. What blocks it is a 2% cost on every first
run. Next: make recording close to free, or stop recording runs that can never be reused.

## Experiment 5 (dc79c9d2, scored as e987ee5e): resolve each covered path once. KEPT, by Mike's decision

Code is on `spike-entry-reuse`; this branch stays at experiment 2. Both builds got the #1317 fix (base 490dc64f). Five
rounds per project in alternating order. Medians, base then candidate:

| Project | Cold (s) | Edit loop (s) | Re-tested in the edit loop |
| --- | --- | --- | --- |
| cachetools | 20.23, 20.11 (noise) | 14.75, 6.97 (2.1x) | 96 to 98 of 276 |
| humanize | 21.03, 21.16 (0.6% slower) | 21.02, 7.50 (2.8x) | 50 of 492 |
| attrs | 141.38, 143.57 (1.5% slower) | 139.35, 141.73 (1.7% slower) | 681 of 681 |

Why it fails: attrs was slower than the base in all five rounds, cold and in the edit loop, so this is not noise.
humanize was also slower cold in all five rounds, by 0.2 to 0.5 s. The cold rule was set before the run and stays as it
is. Whether to trade about 1.5% on a first run for a 2 to 3 times faster edit loop is Mike's decision.

Verdicts: PASS in all 30 runs. The humanize survived-to-error failures of experiments 3 and 4 did not come back in
either build. That fits shared temporary folders (#1317) as their cause, but 10 edit loops cannot prove it.

Reflection: alternating the order shows the attrs cost is real, not machine drift. Children pay most of it (17 to 28 ms
each), so the next cut is there. attrs needs a different idea, because its edit is in a function every class enters:
fork after import and collection (experiment 6).

**Decision (Mike, 2026-12-25): keep it.** First runs may be up to about 2% slower in exchange for the faster edit loop.
The allowance is one total, measured against 490dc64f (experiment 2 plus the #1317 fix), not 2% more per experiment.
Best is now e987ee5e: cachetools edit loop 6.97 s, 3.2x faster than the 22.1 s start. The plateau counter goes back to 0.

## Experiment 6 (f0edbae6): stop importing urllib in every child. KEPT

Children imported `urllib.request` and `urllib.parse` for a check only the parent needs. Moving the import saves 11 to
15 ms per child. Five rounds per project in rotating order. Medians for 490dc64f (the allowance base), e987ee5e (the
previous best) and f0edbae6:

| Project | Cold (s) | Edit loop (s) |
| --- | --- | --- |
| cachetools | 20.54, 20.20, 19.51 | 14.77, 7.30, 6.66 |
| humanize | 20.97, 21.37, 20.49 | 20.96, 7.45, 7.27 |
| attrs | 143.54, 148.58, 144.01 | 139.29, 142.05, 140.14 |

Every cachetools and humanize edit loop of f0edbae6 beat every one of e987ee5e. Cold is inside the 2% total allowance:
5.0% and 2.3% faster than the base on cachetools and humanize, 0.3% slower on attrs.

Noise: attrs rounds 4 and 5 ran while something else loaded the machine (single runs up to 212 s against 140 s). In the
undisturbed rounds 1 to 3 the attrs cold medians are 143.42, 144.88 and 142.46, so the conclusion is the same.

Verdicts: PASS in all 30 comparisons with 490dc64f.

Reflection: a small cut per child pays back most of what recording costs. attrs still reuses nothing in the edit loop.
Next: run fewer tests for the attrs gremlins whose lines run at import, if a sound rule exists.

## Experiment 7 (4b1b4902, then 9f96a9dc): try the last killing test first after an edit. NOT KEPT as built

After an edit, a gremlin that a named test zapped last time first runs that test alone, once the same test has passed
alone on unmutated code. If it does not fail, the gremlin runs as before. Code is on `spike-entry-reuse`; base 943c4f01.
9f96a9dc differs from 4b1b4902 in one thing: the unmutated checks run on the worker pool.

Rule set before the build: keep if the attrs edit loop drops by at least 15 s, kill below 7 s, decide from the noise in
between; and neither the other projects nor the second and third edits may get slower beyond noise.

Three cumulative cachetools edits on one warm cache, medians of 5 rounds, 943c4f01 then 4b1b4902:

| Edit | Seconds | Re-run |
| --- | --- | --- |
| 1 | 7.06, 7.32 | 57, 59 |
| 2 | 8.33, 8.80 | 92, 92 |
| 3 | 7.22, 8.63 | 69, 90 |

On edit 3 the fastest candidate round (8.31 s) was slower than the slowest base round (7.35 s). A gremlin zapped this way
leaves no entry record, so the next edit cannot reuse its verdict. humanize pointed the same way (edit 3: 13.35 and
14.04 s) but was stopped after 1 and 2 rounds.

attrs, medians of 3 rounds, 943c4f01 then 9f96a9dc: edit loop 139.66 and 127.17 s (12.5 s, 9% faster; the ranges do not
overlap), cold 140.86 and 142.83 s (ranges overlap). The 5-round scoring of all projects was not run.

Verdicts: PASS in the 3 attrs comparisons, and no status change in the replays. One known gap: a test that fails alone but
that an earlier test would have hidden is scored zapped here and survived in today's order (synthetic test only).

Reflection: the attrs gain is real but small, and the reuse loss costs more where reuse works. A narrower version (only
for gremlins that can never leave a record) would keep about 187 of 209 attrs candidates and 0 on cachetools. Before
building it: find out why 488 of 681 attrs gremlins leave no record, and settle the known gap with Mike.

**Decision (Mike, 2026-12-25): shelved for good.** An edit run must always give the same verdict as a full run, so no
version that judges a killing test alone will be tried again.

## Experiment 8 (70eefa38): let a run that read a project .py file leave a record. PROVISIONAL

**Correction, 2026-12-26: this entry first said KEPT. That was wrong. See "Correction and repeat" below.**

Before this, any read of a project `.py` file made the recorder refuse the record. Now the record names the file, and
the verdict is reused only while that file's whole content is unchanged. Still refused: a read the recorder cannot name,
a file that holds gremlins, a file outside the gremlin's covered set, an unreadable file, and a file that changed
between the session's first read and the end of the run. Base 943c4f01 (the experiment 6 build plus fixes).

Rule set before timing: keep if the summed attrs time of edits a1, a3, a4 and a5 drops by at least 15%, no other edit
(second and third cumulative ones included) gets slower beyond noise, cold stays in the 2% allowance, no status changes.

attrs edits, medians of 3 alternating rounds:

| Edit | Seconds | Verdicts reused |
| --- | --- | --- |
| a1 | 181.9, 119.3 | 177, 476 |
| a3 | 181.4, 161.9 | 191, 413 |
| a4 | 180.3, 159.9 | 191, 408 |
| a5 | 181.2, 166.5 | 176, 361 |
| Sum | 724.8, 607.6 (-16.2%) | |

The cumulative second and third attrs edits fell 10.6% and 11.9%. The 20 cachetools and humanize cases (5 rounds) moved
by at most 0.2 s either way, inside the spread of single runs.

Scorer medians for 490dc64f, 943c4f01 and 70eefa38 (5 rounds; attrs 3):

| Project | Cold (s) | Edit loop (s) |
| --- | --- | --- |
| cachetools | 19.96, 19.20, 19.34 | 14.65, 6.64, 6.61 |
| humanize | 20.45, 19.89, 19.97 | 20.49, 7.21, 7.19 |
| attrs | 140.53, 141.13, 141.49 | 138.67, 139.34, 140.47 |

Cold is inside the allowance (attrs 0.7% slower than 490dc64f). The scorer's own attrs edit reuses nothing, as expected:
it changes a function every class enters.

Verdicts: PASS in all 13 comparisons with 490dc64f, no status change in 236 timed edit runs or in the 126 replays.

Full suite on 70eefa38: 9422 passed, 2 failed, neither caused by this experiment. The cache-version digests are never
re-recorded on the spike. The crashed-worker test also fails at 490dc64f: it kills its parent process, which has been the
warm template instead of the pool worker since forking came in. #1326 has the updated test, and that version passes here.

Reflection: the gain is real but passed the bar narrowly, and most of it is a1. Runs that end before configure still
leave no record (at most 99 attrs gremlins); that is the next small candidate for attrs.

### Correction and repeat (2026-12-26)

An outside review (Codex) found that this entry broke its own rule. The rule says no other edit may get slower beyond
noise. The scorer's own attrs edit went from 139.343551 to 140.474739 s: +1.131 s against a noise band of 1.096 s, which
`classify()` calls significantly slower. The text above gave both numbers and never said the check had failed.

Repeat, with its rule fixed before the first run: 5 alternating rounds, new data only, all five pooled per build before
`summarize()` and `classify()`. Verdicts matched in every round. Seconds in round order, parent 943c4f01 then 70eefa38:

| Set | Edit loop, parent | Edit loop, experiment 8 | Median change | Noise | `classify()` |
| --- | --- | --- | --- | --- | --- |
| Original | 139.858, 139.344, 138.967 | 140.475, 141.090, 139.994 | +1.131 | 1.096 | significantly slower |
| Repeat | 146.669, 146.329, 146.814, 147.022, 146.811 | 147.701, 146.940, 147.808, 147.633, 147.887 | +0.890 | 0.947 | no significant change |

- Round 1 of the repeat overlapped the setup of two worktrees and their dependency installs. It still counts.
- By the rule set in advance, the repeat did not reproduce the slowdown. It missed the threshold by 0.057 s.
- Not part of that rule, noticed afterwards: experiment 8 was slower in all 8 pairs, 3 original and 5 new. A real cost of
  about 0.6% to 0.8% on edits that reuse nothing is the likely reading.
- The four attrs edits that do reuse verdicts were not timed again. Their 16.2% gain is still the original measurement.

Status: not promoted. Mike decides after the review. Until then the best build is the parent, 943c4f01.
