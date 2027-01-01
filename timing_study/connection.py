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


def extend(result, slots, events, cutoff):
    previous = result["decisions"]["security_plus_timing"]
    failures = [s for s in slots if s["kind"]=="request_status" and s["value"]==502
                and s["collected_us"] is not None and s["collected_us"]<=cutoff]
    arrivals = [e["event_us"] for e in events if e["name"]=="matched_syn"
                and max(e["received_us"],e["event_us"])<=cutoff]
    choice = previous
    if (previous=="insufficient_evidence" and len(failures)==1 and arrivals
            and min(arrivals)>failures[0]["end_us"]+50_000):
        choice="non_policy_path_failure"
    result["decisions"]["security_timing_connection"]=choice
    result["connection_observed"]=bool(arrivals)
    return result


def guarded_decision(result, slots, events, cutoff):
    """Secondary comparator: early HTTP delivery contradicts late first arrival."""
    baseline = result["decisions"]["security_timing_connection"]
    if baseline != "non_policy_path_failure":
        return baseline
    for slot in slots:
        if slot["kind"] != "request_status" or slot["value"] != 502:
            continue
        if any(e["name"] == "request_received" and e["received_us"] <= cutoff
               and e["event_us"] < slot["end_us"] - 50_000 for e in events):
            return result["decisions"]["security_plus_timing"]
    return baseline
