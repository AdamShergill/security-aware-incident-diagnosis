# R3B multicall frontend failure and fix

The preserved attempt at `results/r3b/r3b-85ba5102793543e5` failed during preparation before evidence collection. Its preflight recorded `iptables` as `/usr/sbin/xtables-nft-multi`. The H episode remained preflight_failed, its predictions were not_run, and the four other conditions remained not_attempted. This investigation made no changes to the attempt directory.

## Exact failure path

`Runtime.prepare()` invokes its initial `verify_rules()` after reading the clean queue and filter inventory. That method requests `net(upstream, "iptables", "-S", "OUTPUT")`. The namespace wrapper then executes the stored tool path with that same path as argv[0].

On this host the effective tool invocation was:

```text
/usr/sbin/xtables-nft-multi -S OUTPUT
```

Its surrounding process was sudo → nsenter → isolated Python NET_GUARD → execv. The old preflight recorded the Python executable as /usr/bin/python3.12. The failed attempt does not preserve the complete transient PID/namespace command line, so those arguments cannot be reconstructed exactly from its artifacts.

The defect was in `system_tool()`, which returned `os.path.realpath(frontend)`. Here the iptables frontend is a symlink through /etc/alternatives to xtables-nft-multi. The multicall binary selects its operation from argv[0], and receiving its generic binary name loses the iptables selection. The command was a read-only rule inspection. Its failure supplied no evidence that OUTPUT was empty.

Unprivileged reproduction confirmed the dispatch behavior:

- /usr/sbin/xtables-nft-multi --version exited 1 with the same no-valid-subcommand message.
- /usr/sbin/iptables --version exited 0 and reported iptables v1.8.10 (nf_tables).

These version queries did not read or modify firewall state.

## Minimal change

The resolver now validates the resolved binary for root ownership, regular-file/executable type and non-writable group/other permissions. It also checks root ownership of the frontend entry. It returns the absolute frontend path, preserving dispatch through the system's symlink. Requested names must be supported logical tools and the located path must have the corresponding frontend basename.

NET_GUARD still performs its namespace checks and executes the absolute supplied path. It now receives /usr/sbin/iptables for an iptables read. Other symlink-based tools retain their frontend names as well, including python3, ip and a possible multicall timeout. No command subcommand is synthesized and no shell evaluation is added.

Healthy-only mode still rejects non-allowlisted commands before execution. Rule/counter reads raise on execution or parsing failure. Only a successful, verified empty policy scope can yield zero counters. The mutation guard, exact namespace, interface, project and port checks are unchanged.

## Verification and handoff

The full safe suite passed 212 tests, with two opt-in live tests skipped. Regressions cover symlink dispatch, absolute frontend paths, invalid frontend names, untrusted targets, other symlinked utilities, the wrapper's execv arguments, successful rule inspection, failed reads and rejected H-only mutation.

Both preserved Milestone 1 diagnoses reproduced. H-only dry-run selected H alone for execution. The milestone archive checksum passed. The failed-attempt tree hash remained:

```text
15fd2380cd51dbdd16a7d061459b0b19a5e8cf2e1e709ac2933a8672faa67218
```

The hash covers sorted relative filenames and contents in the preserved attempt. It is an investigation integrity check, not a replacement for the attempt's existing metadata.

Safe verification commands:

```bash
python3 -c 'from diagnosis.pilot_runtime import system_tool; print(system_tool("iptables"))'
/usr/sbin/iptables --version
COMP8800_LIVE=0 python3 -m unittest discover -s tests -q
python3 -m diagnosis.benchmark_pilot --healthy-only --dry-run --seed 17
```

In the authenticated local terminal, repeat the existing read-only H-only preflight before a separately authorized fresh attempt:

```bash
python3 -m diagnosis.benchmark_pilot --healthy-only --preflight --seed 17
```

The demonstrated dispatch defect is corrected. A fresh H-only deployment, namespace rule read, packet capture, timing and recovery remain unverified in this investigation. The normal race between root-managed alternatives changing and execution is still governed by the trusted-host assumption. This patch does not certify live feasibility. No live run, privileged mutation, Docker operation, ranking change or milestone artifact change was performed.
