# Помощник Менеджера приложений

Робот нарисован в ChatGPT по описанию владельца (16.12.2026, второй лист — без пятен свечения), оригинальный персонаж AVIX OS.
`src/` — исходные кадры 512x512 с прозрачным фоном, 16 поз: idle, greeting, search, thinking, install, remove,
success, error (первый лист), wink, cheer, curious, idea, card, rush, gift, sleep (второй лист).
remove и success нарисованы отдельно, крупнее — `make-sprites.py` сам приводит их к общему масштабу.
Нарезаны из листа 4x2 (`split-sheet.py`). `make-sprites.py` выравнивает их по экрану-лицу и заделывает щели прозрачности:

    python3 branding/manager/split-sheet.py ЛИСТ1.png branding/manager/src
    python3 branding/manager/split-sheet.py ЛИСТ2.png branding/manager/src wink,cheer,curious,idea,card,rush,gift,sleep
    python3 branding/manager/make-sprites.py branding/manager/src overlay/usr/share/avix/manager/robot

Результат — кадры 320x256 в `overlay/usr/share/avix/manager/robot/`.
