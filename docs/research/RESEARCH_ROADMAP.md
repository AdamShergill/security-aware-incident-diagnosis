# Request attribution under concurrent traffic

The [single-host evaluation](../../evaluation/README.md) established that a firewall counter can distinguish a policy denial from a stopped backend in the controlled testbed. The [counter sensitivity check](../../evaluation/README.md#can-a-drop-be-tied-to-one-request) exposed a harder question. When a delay and a denial overlap on the same service port, which request should the counter explain?

The experiments below are proposed work. No multi-node results have been collected.

## First experiment

Send two requests to the same backend port. Delay one and block the other. Reverse their order in subsequent runs. Keep the caller timeout, application code and collection window fixed. Start with fresh TCP connections so each connection can be tied to one request.

Repeat with both requests healthy, a delay alone, a denial alone and a denial on another port. Record the intended intervention and independently verify its effect. Keep those records separate from the inputs to the ranker. Record failed attempts, missing observations and recovery failures.

## Comparisons

Replay each request with the same cutoff under three configurations.

1. Service health, application events and dependency-aware scoring.
2. The same observations plus the current port-level counters.
3. The same observations plus request traces joined to connection events.

Check the join separately. A connection can carry several requests under keep-alive or multiplexing. When more than one request fits an event, record the ambiguity and measure how often the system abstains. Select an additional published baseline only if it can use comparable inputs and produce decisions at the same level of detail.

## Evaluation

The primary measure is the fraction of verified delayed requests incorrectly attributed to policy. Report the numerator and denominator alongside the fraction of actual denials identified, abstentions, time to first correct decision and collection overhead. An approach that abstains on every request would avoid false attribution while identifying no denials.

Use development runs to choose the number of independent reset blocks. Freeze the rules, cutoffs and analysis before collecting held-out blocks. Keep requests from one reset together when splitting the data and estimating uncertainty.

## Moving beyond one host

Repeat the experiment on multiple Kubernetes nodes. Measure clock uncertainty before interpreting cross-host event order. Vary request rate and topology separately, starting with a service chain and then a caller with two dependencies. Report each topology separately so a strong result on the original path cannot hide a failure elsewhere.

See the [research notes](README.md) for the original design and [Milestone 1 assessment](RESEARCH_GAP_ANALYSIS.md) for the earlier literature review.
