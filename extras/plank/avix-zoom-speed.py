# Рост увеличения дока за 100 мс, как у macOS (было 200). Запускается в папке исходников plank-0.11.89.
#
# Эталон владельца (запись Mac 18.12.2026, шаг 50 мс): курсор входит в док — через два кадра значки уже
# полного размера. У Plank DOCK_ZOOM_DURATION = 200 мс (ease-out-cubic) — по сети это ещё и растягивалось.
# Та же постоянная задаёт и спад увеличения, когда мышь уходит из дока.


def edit(path, *pairs):
    text = open(path, encoding="utf-8").read()
    for old, new in pairs:
        assert text.count(old) == 1, (path, text.count(old), old[:80])
        text = text.replace(old, new)
    open(path, "w", encoding="utf-8").write(text)


edit("lib/InternalConsts.vala", (
    "public const uint DOCK_ZOOM_DURATION = 200;",
    "public const uint DOCK_ZOOM_DURATION = 100;   // AVIX: как у macOS (было 200)"))
print("zoom speed patched")
