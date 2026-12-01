import io
p = "main.py"
s = io.open(p, encoding="utf-8", newline="").read().replace("\r\n", "\n")
if "from camera_links import CameraLinks" not in s:
    s = s.replace("from ai_chat import AIChat\n", "from ai_chat import AIChat\nfrom camera_links import CameraLinks\n", 1)
if "await bot.add_cog(CameraLinks(bot))" not in s:
    s = s.replace("    await bot.add_cog(AIChat(bot))\n", "    await bot.add_cog(AIChat(bot))\n    await bot.add_cog(CameraLinks(bot))\n", 1)
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("main.py patched")
