"""Join fresh diagnostic observations; receive no intervention or oracle inputs."""


def join_flow(token, facts, start, origin):
    # Flow identity becomes usable only once the collector has the client tuple.
    owners = {flow for rid, name, _, flow in facts if token and rid == token and name == "client_flow"}
    if len(owners) != 1:
        return []
    flow, = owners
    clients = [(stamp, receipt) for (rid,name,stamp,f),receipt in facts.items()
               if name=="client_flow" and f==flow and rid==token]
    if len(clients)!=1 or any(rid!=token and f==flow and name=="client_flow" for rid,name,_,f in facts):
        return []
    client_stamp, client_receipt = clients[0]
    return [dict(name="matched_syn",event_us=stamp-origin,
                 received_us=max(client_stamp,client_receipt,receipt)-origin,
                 arrival_received_us=receipt-origin, tuple_received_us=client_receipt-origin)
            for (_,name,stamp,f),receipt in facts.items()
            if name=="syn_arrival" and f==flow and stamp>=start]


def extend(result, failure_end, events, cutoff):
    """Use only the target failure selected by the replay engine."""
    decisions = result["decisions"]
    choice = decisions["security_plus_timing"]
    arrivals = [
        event["event_us"] for event in events
        if event["name"] == "matched_syn"
        and max(event["received_us"], event["event_us"]) <= cutoff
    ]
    if (choice == "insufficient_evidence" and failure_end is not None
            and arrivals and min(arrivals) > failure_end + 50_000):
        choice = "non_policy_path_failure"
    decisions["security_timing_connection"] = choice
    result["connection_observed"] = bool(arrivals)
    return result
