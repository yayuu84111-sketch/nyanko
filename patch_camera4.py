import io
p = "camera_links.py"
s = io.open(p, encoding="utf-8", newline="").read()
old = 'if body.get("status") == 1 and body.get("shorturl"):'
new = 'if body.get("shorturl"):'
if old in s:
    s = s.replace(old, new, 1)
    print("applied")
else:
    print("MISS")
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
