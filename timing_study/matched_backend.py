"""Study-only response boundary and one-shot backend delay."""
from pathlib import Path
import time
from app import BackendHandler, ThreadingHTTPServer, emit_event


class Measured(BackendHandler):
    def send_json(self, status, payload):
        token = payload.get("request_id")
        if token:
            flag = Path("/tmp/study-delay-once")
            if flag.exists():
                flag.unlink()
                emit_event("actuator_start", request_id=token)
                time.sleep(3)
                emit_event("actuator_end", request_id=token)
            emit_event("response_ready", request_id=token)
        try:
            super().send_json(status, payload)
        except (BrokenPipeError, ConnectionResetError):
            if not token:
                raise


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Measured).serve_forever()
