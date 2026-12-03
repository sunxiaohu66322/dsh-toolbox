# -*- coding: utf-8 -*-
import sys, io, socket
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.path.insert(0, r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\项目导航")
import 服务器 as S
print("_already_serving('127.0.0.1', 9181) =", S._already_serving("127.0.0.1", 9181))
# 手写一遍看原始应答
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM); s.settimeout(2)
print("connect_ex =", s.connect_ex(("127.0.0.1", 9181)))
s.sendall(b"GET /health HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")
data = b""
try:
    while True:
        b = s.recv(4096)
        if not b: break
        data += b
        if len(data) > 4000: break
except Exception as e:
    print("recv 异常:", type(e).__name__, e)
s.close()
print("原始应答前 200 字符:", repr(data[:200]))
