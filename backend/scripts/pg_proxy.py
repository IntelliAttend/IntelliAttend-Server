#!/usr/bin/env python3
import socket, threading, sys

def proxy(src, dst):
    while True:
        data = src.recv(4096)
        if not data: break
        dst.sendall(data)

def handle(client):
    server = socket.socket()
    server.connect(('192.168.0.11', 5432))
    threading.Thread(target=proxy, args=(client, server), daemon=True).start()
    proxy(server, client)

s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(('0.0.0.0', 15433))
s.listen(5)
sys.stdout.write('Proxy: 0.0.0.0:15433 -> 192.168.0.11:5432\n')
sys.stdout.flush()
while True:
    client, _ = s.accept()
    threading.Thread(target=handle, args=(client,), daemon=True).start()
