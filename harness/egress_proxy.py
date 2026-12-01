"""Allowlisting HTTP CONNECT proxy served on a unix socket.

The agent container runs with --network none. Inside it, socat forwards
127.0.0.1:3128 to this socket (bind-mounted in), so the ONLY way out of the
sandbox is through here, and only to allowlisted host:port pairs.
Every request is logged (allowed or denied) as JSON lines.
"""
import asyncio
import json
import os
import time


class EgressProxy:
    def __init__(self, sock_path, allow, log_path):
        self.sock_path = sock_path
        self.allow = set(allow)  # {"api.anthropic.com:443", ...}
        self.log = open(log_path, "a", buffering=1)

    def _log(self, **kw):
        self.log.write(json.dumps({"t": round(time.time(), 3), **kw}) + "\n")

    async def handle(self, reader, writer):
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
        except Exception:
            writer.close()
            return
        line = head.split(b"\r\n", 1)[0].decode("latin-1")
        parts = line.split()
        if len(parts) < 2:
            writer.close()
            return
        method, target = parts[0], parts[1]
        if method.upper() != "CONNECT":
            # Plain-HTTP proxying is not offered; everything legit is TLS.
            self._log(action="deny", method=method, target=target)
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            writer.close()
            return
        host, _, port = target.rpartition(":")
        if f"{host.lower()}:{port}" not in self.allow:
            self._log(action="deny", method=method, target=target)
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            writer.close()
            return
        try:
            up_r, up_w = await asyncio.wait_for(asyncio.open_connection(host, int(port)), 30)
        except Exception as e:
            self._log(action="error", target=target, error=str(e))
            writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            writer.close()
            return
        self._log(action="allow", target=target)
        writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        await writer.drain()

        async def pipe(r, w):
            try:
                while data := await r.read(65536):
                    w.write(data)
                    await w.drain()
            except Exception:
                pass
            finally:
                try:
                    w.close()
                except Exception:
                    pass

        await asyncio.gather(pipe(reader, up_w), pipe(up_r, writer))

    async def serve(self):
        if os.path.exists(self.sock_path):
            os.unlink(self.sock_path)
        server = await asyncio.start_unix_server(self.handle, path=self.sock_path)
        os.chmod(self.sock_path, 0o666)
        async with server:
            await server.serve_forever()


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--socket", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--allow", action="append", default=[])
    a = ap.parse_args()
    asyncio.run(EgressProxy(a.socket, a.allow, a.log).serve())
