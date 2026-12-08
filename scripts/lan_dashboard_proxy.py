#!/usr/bin/env python3
"""Forward LAN dashboard traffic to the loopback Next.js server, including WebSockets."""
from __future__ import annotations

import ipaddress
import os
import select
import socket
import threading

LISTEN = (os.environ.get('STAR_DASHBOARD_LISTEN_HOST', '10.1.60.61'), 3000)
UPSTREAM = ('127.0.0.1', 3000)
ALLOWED = ipaddress.ip_network('10.1.0.0/16')


def forward(client):
    try:
        with client, socket.create_connection(UPSTREAM, timeout=10) as server:
            client.settimeout(None)
            server.settimeout(None)
            while True:
                ready, _, _ = select.select((client, server), (), (), 60)
                for source in ready:
                    data = source.recv(65536)
                    if not data:
                        return
                    destination = server if source is client else client
                    destination.sendall(data)
    except (OSError, ValueError):
        client.close()


def main():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(LISTEN)
        listener.listen(128)
        print(f'LAN dashboard proxy listening on {LISTEN[0]}:{LISTEN[1]}', flush=True)
        while True:
            client, address = listener.accept()
            if ipaddress.ip_address(address[0]) not in ALLOWED:
                client.close()
                continue
            threading.Thread(target=forward, args=(client,), daemon=True).start()


if __name__ == '__main__':
    main()
