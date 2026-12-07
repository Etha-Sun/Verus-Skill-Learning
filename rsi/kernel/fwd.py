"""Inside a --unshare-net sandbox: relay 127.0.0.1:PORT to the kernel's allowlist
proxy (a unix socket bound into the sandbox), then exec the given command.

  python3 fwd.py PORT SOCK -- cmd args...
"""
import os
import select
import socket
import sys
import threading


def pipe(a, b):
    socks = [a, b]
    try:
        while True:
            r, _, x = select.select(socks, [], socks, 600)
            if x or not r:
                return
            for s in r:
                d = s.recv(65536)
                if not d:
                    return
                (b if s is a else a).sendall(d)
    except OSError:
        return
    finally:
        for s in socks:
            try:
                s.close()
            except OSError:
                pass


def serve(port, sock):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port))
    srv.listen(64)
    while True:
        c, _ = srv.accept()
        u = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            u.connect(sock)
        except OSError:
            c.close()
            continue
        threading.Thread(target=pipe, args=(c, u), daemon=True).start()


def main():
    port, sock = int(sys.argv[1]), sys.argv[2]
    cmd = sys.argv[sys.argv.index("--") + 1:]
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:  # child: the relay (dies with the sandbox's pid namespace)
        os.close(r)
        srv_ready = threading.Event()

        def run():
            serve(port, sock)
        t = threading.Thread(target=run, daemon=True)
        t.start()
        import time
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.05)
        os.write(w, b"1")
        os.close(w)
        t.join()
        os._exit(0)
    os.close(w)
    os.read(r, 1)
    os.close(r)
    os.execvp(cmd[0], cmd)


if __name__ == "__main__":
    main()
