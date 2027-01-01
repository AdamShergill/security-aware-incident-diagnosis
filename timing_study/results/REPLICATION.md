# Connection timing replication results

Three fresh reset blocks (seeds 2, 7 and 101) contributed nine matched HTTP 502 faults and three healthy controls on one host, workload and topology. Seed 83 was used during development. All twelve fresh episodes met validity, reset, recovery and cleanup checks; the collectors reported no errors.

At caller response every method abstained on all nine faults and correctly recognized all three controls. At +4 seconds, operational-only, dependency-aware operational and direct-health each resolved 0/9 faults. Adding policy observations resolved 3/9, application timing raised this to 6/9, and connection timing raised it to 9/9. All controls remained correct. Replay at every recorded evidence boundary found zero incorrect issued diagnoses, including for the guarded comparator. Abstentions count as misses for accuracy.

## First correct explanation after caller response

| Seed | Policy denial | Slow backend | Transport delay | Healthy |
|---|---:|---:|---:|---:|
| 2 | 3.927 s | 1.193 s | 1.097 s | 0.000 s |
| 7 | 3.947 s | 1.174 s | 1.192 s | 0.000 s |
| 101 | 3.938 s | 1.222 s | 1.159 s | 0.000 s |

The time includes collection and receipt latency. Policy decisions depend on the scheduled counter snapshot. The results establish repeatability under these controlled conditions. Transfer across workloads, shared traffic and application families remains untested. The separate synthetic spurious-match experiment demonstrates a possible transient error; its frequency in real traffic is unknown.
