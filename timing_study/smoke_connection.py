"""Verify tuple attribution on a healthy call inside an internal Compose network."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

from timing_study.connection import join_flow
from datetime import datetime

root=Path(__file__).resolve().parents[1]
project="m2-syn-"+uuid.uuid4().hex[:12]
services={}
for service,image in zip(("upstream","backend"), sys.argv[1:],strict=True):
    files=[root/"services"/service/"app.py",root/"timing_study"/f"connection_{service}.py"]
    if service=="backend":
        files.append(root/"timing_study"/"matched_backend.py")
    services[service]=dict(image=image,command=["python","/app/"+files[1].name],
                           volumes=[f"{p}:/app/{p.name}:ro" for p in files])
client="import urllib.request; print(urllib.request.urlopen('http://localhost:8080/request',timeout=4).read().decode())"
with tempfile.TemporaryDirectory() as td:
    file=Path(td)/"compose.json"
    file.write_text(json.dumps(dict(services=services,networks={"default":{"internal":True}})))
    command=["docker","compose","-p",project,"-f",str(file)]
    try:
        subprocess.run(command+["up","-d","--pull","never"],check=True)
        time.sleep(1)
        start=time.time_ns()//1000
        body=json.loads(subprocess.check_output(command+["exec","-T","upstream","python","-c",client]))
        token=body["request_id"]
        logs=subprocess.check_output(command+["logs","--no-color","--no-log-prefix"],text=True)
        facts={}
        receipt=time.time_ns()//1000
        for line in logs.splitlines():
            if not line.startswith("{"):
                continue
            event=json.loads(line)
            if "flow" in event:
                stamp=round(datetime.fromisoformat(event["timestamp"]).timestamp()*1e6)
                facts[event.get("request_id"),event["event"],stamp,tuple(event["flow"])]=receipt
        matches=join_flow(token,facts,start,start)
        if not matches:
            raise RuntimeError("No matching backend connection arrival")
        print(json.dumps(dict(status=body["result"],matched_arrivals=len(matches))))
    finally:
        subprocess.run(command+["down","--timeout","3"],check=True)
