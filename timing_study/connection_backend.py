"""Record kernel ingress timestamps for IPv4 TCP connection starts at this service."""
from datetime import datetime, timezone
import json
import socket
import struct
import threading

from matched_backend import Measured, ThreadingHTTPServer

# Linux x86-64 SO_TIMESTAMPNS and SCM_TIMESTAMPNS (native timespec).
TIMESTAMPNS = 35


def observe():
    with socket.socket(socket.AF_PACKET, socket.SOCK_DGRAM, socket.htons(0x0800)) as stream:
        stream.setsockopt(socket.SOL_SOCKET, TIMESTAMPNS, 1)
        while True:
            packet, ancillary, _, address = stream.recvmsg(80, socket.CMSG_SPACE(16))
            if address[2] != 0 or len(packet) < 40 or packet[0] >> 4 != 4 or packet[9] != 6:
                continue
            offset = (packet[0] & 15) * 4
            if offset < 20 or len(packet) < offset + 20 or packet[offset+13] & 0x12 != 0x02:
                continue
            sport, dport = struct.unpack_from("!HH", packet, offset)
            if dport != 8080:
                continue
            for level, kind, data in ancillary:
                if level == socket.SOL_SOCKET and kind == TIMESTAMPNS:
                    sec, ns = struct.unpack("@ll", data)
                    stamp = datetime.fromtimestamp(sec, timezone.utc).replace(microsecond=ns//1000)
                    flow = [socket.inet_ntoa(packet[12:16]), sport, socket.inet_ntoa(packet[16:20]), dport]
                    print(json.dumps(dict(service="backend", event="syn_arrival",
                                          flow=flow, timestamp=stamp.isoformat())), flush=True)


if __name__ == "__main__":
    threading.Thread(target=observe, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 8080), Measured).serve_forever()
