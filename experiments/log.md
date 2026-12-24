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
