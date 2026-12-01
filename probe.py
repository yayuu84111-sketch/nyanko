import io
s = io.open("api/server/bcsfe.py", encoding="utf-8", newline="").read()
i = s.find("cat.unlock")
print("FILE:", repr(s[i-60:i+20]))
j = s.find("matatabi_998")
print("FILE2:", repr(s[j-40:j+80]))
t = io.open("patch2.py", encoding="utf-8").read()
k = t.find("cat.unlock")
print("PATCH:", repr(t[k-60:k+20]))
