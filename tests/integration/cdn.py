"""Fake CDN (HTTP, HTTPS that requires SNI) and fake DNS server for the cache tests.

Behaviour is selected per request by query parameters, see Handler.do_GET.
Usage: cdn.py <ip1> <ip2> [cert.pem key.pem]
  *.test resolves to ip1, two.test to ip1 and ip2. Without certificate only HTTP is served.
"""
import hashlib, http.server, json, socket, socketserver, ssl, struct, sys, threading, time, urllib.parse

LOG, SEEN, LOCK = [], {}, threading.Lock()


def content(size, seed):
    block = b"".join(hashlib.sha256(f"{seed}{i}".encode()).digest() for i in range(2048))
    return (block * (size // len(block) + 1))[:size]


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    sni = None

    def log_message(self, *args):
        pass

    def simple(self, status, body=b"", **headers):
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        q = dict(urllib.parse.parse_qsl(url.query))
        if url.path == "/_log":
            return self.simple(200, json.dumps([e for e in LOG if e["path"] == q["path"]]).encode())
        rng = self.headers.get("Range")
        host = self.headers.get("Host", "")
        own_ip = self.connection.getsockname()[0]
        with LOCK:
            LOG.append({"path": url.path, "host": host, "range": rng, "tls": isinstance(self.connection, ssl.SSLSocket)})
            attempt = SEEN[url.path, rng] = SEEN.get((url.path, rng), 0) + 1

        if "need" in q and host != q["need"]:                       # CDN that checks the Host header
            return self.simple(404, b"wrong host")
        if "loop" in q:                                             # endless redirect
            return self.simple(302, Location=f"http://{host}{self.path}")
        if "redir" in q:                                            # redirect with status "redir"
            return self.simple(int(q["redir"]), Location=q["to"])
        if q.get("bad") == own_ip and (rng or "").startswith("bytes=" + q.get("from", "")):
            return self.simple(503, b"broken node")                 # only this node is broken
        if "hang" in q and q["node"] == own_ip:                     # only this node accepts and never answers
            time.sleep(float(q["hang"]))
            self.close_connection = True
            return

        size = int(q.get("size", 1000))
        body = content(size, url.path)
        status = 200
        if rng and "norange" not in q:
            first, last = rng[6:].split("-")[:2]
            first, last = int(first or 0), min(int(last or size), size - 1)
            if first >= size:
                return self.simple(416)
            status, body = 206, body[first:last + 1]
        self.send_response(status)
        if status == 206:
            self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
        if "cookie" in q:
            self.send_header("Set-Cookie", "__cf_bm=x; path=/")

        if "abort" in q:                                            # no Content-Length, first transfer dies half way
            self.close_connection = True
            part = body[:len(body) // 2] if attempt == 1 else body
            if self.request_version == "HTTP/1.1":
                self.send_header("Transfer-Encoding", "chunked")
                part = b"%x\r\n%s\r\n" % (len(part), part) + (b"0\r\n\r\n" if attempt > 1 else b"")
            self.end_headers()
            self.wfile.write(part)
            return

        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if "pause" in q:                                            # silence in the middle of the transfer
            half = len(body) // 2
            self.wfile.write(body[:half])
            time.sleep(float(q["pause"]))
            body = body[half:]
        if "rate" in q:                                             # bytes per second
            step = int(q["rate"]) // 10
            for i in range(0, len(body), step):
                self.wfile.write(body[i:i + step])
                time.sleep(0.1)
            return
        self.wfile.write(body)

    do_HEAD = do_GET


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    request_queue_size = 256
    tls = None

    def get_request(self):
        conn, addr = super().get_request()
        if self.tls:
            conn = self.tls.wrap_socket(conn, server_side=True, do_handshake_on_connect=False)
        return conn, addr

    def handle_error(self, *args):
        pass


def serve(ip, port, cert=None, key=None):
    server = Server((ip, port), Handler)
    if cert:
        server.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.tls.load_cert_chain(cert, key)
        server.tls.sni_callback = lambda s, name, c: None if name else ssl.ALERT_DESCRIPTION_HANDSHAKE_FAILURE
    threading.Thread(target=server.serve_forever, daemon=True).start()


def dns(ip, port, ip1, ip2):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((ip, port))

    def run():
        while True:
            try:
                data, addr = sock.recvfrom(2048)
            except OSError:
                continue
            pos, labels = 12, []
            while data[pos]:
                labels.append(data[pos + 1:pos + 1 + data[pos]].decode())
                pos += data[pos] + 1
            name = ".".join(labels)
            is_a = data[pos + 1:pos + 3] == b"\0\1"
            ips = ([ip1, ip2] if name == "two.test" else [ip1]) if is_a and name.endswith(".test") else []
            answers = b"".join(b"\xc0\x0c" + struct.pack(">HHIH", 1, 1, 60, 4) + socket.inet_aton(x) for x in ips)
            sock.sendto(data[:2] + (b"\x81\x80" if ips else b"\x81\x83") + struct.pack(">HHHH", 1, len(ips), 0, 0)
                        + data[12:pos + 5] + answers, addr)
    threading.Thread(target=run, daemon=True).start()


if __name__ == "__main__":
    ip1, ip2, *cert = sys.argv[1:]
    serve("0.0.0.0", 80)
    if cert:
        serve("0.0.0.0", 443, *cert)
    dns("0.0.0.0", 53, ip1, ip2)
    print("fake CDN ready", flush=True)
    threading.Event().wait()
