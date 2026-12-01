import io
p = "camera_links.py"
s = io.open(p, encoding="utf-8", newline="").read().replace("\r\n", "\n")

OLD = '''        port = int(os.environ.get("PORT", "8080"))
        site = web.TCPSite(self.runner, "0.0.0.0", port)
        await site.start()
        print(f"camera server listening on 0.0.0.0:{port}")'''

NEW = '''        host = os.environ.get("HOST", "0.0.0.0")
        port = int(os.environ.get("PORT", "8080"))
        site = web.TCPSite(self.runner, host, port)
        await site.start()
        print(f"camera server listening on {host}:{port}")'''

if OLD in s:
    s = s.replace(OLD, NEW, 1)
    print("host/port: applied")
else:
    print("host/port: MISS")

io.open(p, "w", encoding="utf-8", newline="\n").write(s)
