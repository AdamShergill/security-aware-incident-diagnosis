"""Study entry point. Attribute an outgoing IPv4 connection to its HTTP request."""
import socket
import threading

import app

context = threading.local()
original_event = app.emit_event
original_connect = socket.socket.connect


def emit_event(event, **fields):
    if event == "dependency_request_started":
        context.request_id = fields["request_id"]
    original_event(event, **fields)


def connect(sock, address):
    try:
        return original_connect(sock, address)
    finally:
        token = getattr(context, "request_id", None)
        if token and sock.family == socket.AF_INET and isinstance(address, tuple) and address[1] == 8080:
            local_ip, local_port = sock.getsockname()
            if local_port and local_ip != "0.0.0.0":
                original_event("client_flow", request_id=token,
                               flow=[local_ip, local_port, address[0], address[1]])


app.emit_event = emit_event
socket.socket.connect = connect
app.ThreadingHTTPServer(("0.0.0.0", app.PORT), app.UpstreamHandler).serve_forever()
