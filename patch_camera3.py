import io
p = "camera_links.py"
s = io.open(p, encoding="utf-8", newline="").read()
s = s.replace('name="カメラURL"', 'name="カメラurl"')
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("renamed:", 'name="カメラurl"' in s)
