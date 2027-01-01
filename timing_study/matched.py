"""Fresh two-cutoff experiment. Invoke from the package root as a module."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import random
import threading
import time
import uuid

from diagnosis import benchmark_contracts as contract
from diagnosis import benchmark_pilot as pilot
from diagnosis import benchmark_replay as benchmark
from diagnosis.pilot_runtime import Runtime, SafetyError, COMPOSE_FILES, ROOT, SOCKET, local_command
from diagnosis.paired_evaluation import ARMS
from diagnosis.pilot_comparison import direct_health

LATER_US = 4_000_000
STAGES = {"dependency_request_started", "dependency_request_failed",
          "dependency_request_succeeded", "request_received", "response_ready"}
FLAG = "/tmp/study-delay-once"


class StudyRuntime(Runtime):
    study_file = "timing_study/matched.compose.yaml"

    def compose(self, *args, timeout=3):
        files = (*COMPOSE_FILES, self.study_file)
        flags = [x for name in files for x in ("-f", str(ROOT / name))]
        return self.docker("compose", "--project-name", self.project, *flags, *args, timeout=timeout)


def collect(rt, connection=False):
    # Capture each parsed event's first collector receipt. Full private messages
    # (including actuator witnesses) stay outside the diagnostic view.
    stop = threading.Event()
    events = {}
    flows = {}
    errors = []
    since = pilot.utc_from_ns(time.time_ns())
    def poll():
        while not stop.is_set():
            for service, container in (("upstream", rt.upstream), ("backend", rt.backend)):
                try:
                    reply = local_command([rt.tools["docker"], "--host", SOCKET, "logs",
                                           "--since", since, container], timeout=1)
                    received = time.time_ns() // 1000
                    for line in (reply.stdout + reply.stderr).splitlines():
                        if not line.startswith("{"):
                            continue
                        row = json.loads(line)
                        if row.get("service") != service:
                            continue
                        event_us = round(datetime.fromisoformat(row["timestamp"]).timestamp()*1e6)
                        if connection and row.get("event") in ("syn_arrival","client_flow"):
                            flow_key = (row.get("request_id"), row["event"], event_us, tuple(row["flow"]))
                            flows.setdefault(flow_key, received)
                        if not row.get("request_id"):
                            continue
                        key = (row["request_id"], row["event"], event_us)
                        events.setdefault(key, received)
                except Exception as exc:
                    errors.append(str(exc))
            stop.wait(0.10)
    worker = threading.Thread(target=poll)
    worker.start()
    try:
        captured = pilot.capture(rt)
        # Receive across the entire late window, even if the oracle capture ends first.
        target = captured["dispatch_wall_ns"] / 1e9
        end = captured["samples"]["request"]["end_us"] / 1e6
        time.sleep(max(0, target + end + LATER_US / 1e6 - time.time()))
    finally:
        stop.set()
        worker.join()
    request = pilot.measured(captured["samples"]["request"])
    token = json.loads(request["body"]).get("request_id") if request else None
    origin = captured["dispatch_wall_ns"] // 1000
    matched = [dict(name=name, event_us=stamp-origin, received_us=receipt-origin)
               for (rid,name,stamp),receipt in events.items() if token and rid==token]
    if connection and token:
        from timing_study.connection import join_flow
        matched.extend(join_flow(token,flows,origin+captured["samples"]["request"]["start_us"],origin))
    return captured, matched, errors


def predictions(slots, events, cutoff, connection=False):
    available = tuple(contract.parse_telemetry(x) for x in slots
                      if x["collected_us"] is not None and x["collected_us"] <= cutoff
                      and x["end_us"] <= cutoff)
    episode = contract.Episode("e1","b1",1,"completed",available)
    results = benchmark.replay([episode])[0]["arms"]
    choices = {arm: next(iter(row["outcome"]["ranked"]), row["outcome"]["status"])
               for arm,row in results.items()}
    choices["direct_health"] = direct_health(episode)
    seen = {}
    for e in events:
        if e["name"] in STAGES and max(e["received_us"], e["event_us"]) <= cutoff:
            seen.setdefault(e["name"], []).append(e["event_us"])
    timing = choices[ARMS[-1][0]]
    required = ["dependency_request_started", "request_received", "response_ready"]
    complete = all(len(seen.get(k, [])) == 1 for k in required)
    failed = any(x.kind=="request_status" and x.value==502 for x in available)
    if failed and complete and timing == "insufficient_evidence":
        start,arrival,ready = [seen[k][0] for k in required]
        ingress,processing = arrival-start,ready-arrival
        if 0 <= ingress <= 30_000 and processing >= 90_000:
            timing = "slow_backend_processing"
        elif ingress >= 90_000 and 0 <= processing <= 30_000:
            timing = "non_policy_path_failure"
    choices["security_plus_timing"] = timing
    result = dict(decisions=choices, timing_complete=complete, visible_events=sorted(seen))
    if connection:
        from timing_study.connection import extend
        return extend(result,slots,events,cutoff)
    return result


def run(root, seed, connection=False):
    rt = StudyRuntime("r3b-"+uuid.uuid4().hex[:16])
    conditions = ["P","T","S","H"] if connection else ["P","T","S"]
    if connection:
        rt.study_file = "timing_study/connection.compose.yaml"
    order = random.Random(seed).sample(conditions,len(conditions))
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    ledger = dict(connection=connection,seed=seed, order=order, later_us=LATER_US, project=rt.project,
                  attempts=[dict(condition=c, execution="not_attempted") for c in order])
    def save():
        tmp=root/"ledger.tmp"
        tmp.write_text(json.dumps(ledger,indent=2)+"\n")
        tmp.replace(root/"ledger.json")
    save()
    try:
        ledger["preflight"] = rt.preflight()
    except Exception as exc:
        ledger["preflight_error"] = str(exc)
        save()
        raise
    for index,row in enumerate(ledger["attempts"]):
        condition=row["condition"]
        row["execution"]="started"
        save()
        intent=None
        try:
            rt.prepare(build=index==0)
            intent=rt.intent("H" if condition=="S" else condition, "r3b-"+uuid.uuid4().hex)
            row["intent"]=intent
            save()
            before=rt.apply(intent)
            if condition=="S":
                rt.verify_backend_identity()
                rt.docker("exec",rt.backend,"python","-c",f"open('{FLAG}', 'x').close()")
            cap,events,errors=collect(rt,connection)
            folder=root/str(index+1)
            folder.mkdir()
            pilot.write_json(folder/"capture.private.json",cap)
            pilot.write_json(folder/"events.private.json",events)
            after=rt.action_state()
            if cap["unsafe"]:
                raise SafetyError("Scope check failed in acquisition")
            if condition=="S":
                private={e["name"]:e["event_us"] for e in events if e["name"].startswith("actuator_")}
                health=pilot.measured(cap["samples"]["oracle_health"])
                expected={"backend_running":True,"delay_active":False,"policy_active":False}
                valid=(before==after==expected and cap["clock_ok"] and health
                       and pilot.body_is(health,service="backend",status="healthy")
                       and health["status"]==200 and "actuator_start" in private and "actuator_end" in private
                       and private["actuator_end"]-private["actuator_start"]>=2_950_000)
            else:
                verdict=pilot.adjudicate(condition,cap,before,after)
                row["oracle_reason"]=verdict["reason"]
                valid=verdict["validity"]=="valid"
            req=cap["samples"]["request"]
            observed=pilot.measured(req)
            row["valid"]=bool(valid and observed and observed["status"]==(200 if condition=="H" else 502))
            row["collector_errors"]=errors
            row["execution"]="collected"
            slots=pilot.telemetry(cap)
            if observed and observed["status"]==(200 if condition=="H" else 502) and cap["clock_ok"]:
                row["failure_us"]=req["end_us"]
                public=[e for e in events if e["name"] in STAGES or e["name"]=="matched_syn"]
                pilot.write_json(folder/"measurements.json",dict(slots=slots,events=public))
                row["at_failure"]=predictions(slots,public,req["end_us"],connection)
                row["later"]=predictions(slots,public,req["end_us"]+LATER_US,connection)
            save()
        except BaseException as exc:
            row["error"]=repr(exc)
            save()
            raise
        finally:
            try:
                if intent is not None:
                    rt.cleanup()
                    if condition=="S":
                        rt.verify_backend_identity()
                        rt.docker("exec",rt.backend,"python","-c",
                                  f"from pathlib import Path; Path('{FLAG}').unlink(missing_ok=True)")
                    row["cleanup"]="passed"
                    rt.ready()
                    row["recovery"]="passed"
                rt.reset()
                row["reset"]="passed"
            finally:
                save()
    return ledger


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--seed",type=int,default=71)
    parser.add_argument("--connection", action="store_true")
    args=parser.parse_args()
    result=run(args.output,args.seed,args.connection)
    print("Artifacts:",args.output)
    for row in result["attempts"]:
        print(row["condition"],row.get("valid"),row.get("at_failure"),row.get("later"))
