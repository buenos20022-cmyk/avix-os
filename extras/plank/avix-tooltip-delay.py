# Подпись значка дока — только если курсор задержался на нём 1 секунду (было 0,2 с: при движении по доку
# подпись мелькала у каждого значка). Таймер Plank и так начинается заново на каждом новом значке.
# Запускается в папке исходников plank-0.11.89.
p = "lib/Widgets/DockWindow.vala"
s = open(p, encoding="utf-8").read()
old = "const uint HOVER_DELAY_TIME = 200U;"
assert s.count(old) == 1
open(p, "w", encoding="utf-8").write(s.replace(old, "const uint HOVER_DELAY_TIME = 1000U;   // AVIX: подпись через 1 с"))
print("tooltip delay patched")
