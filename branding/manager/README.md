# Помощник Менеджера приложений

Робот нарисован в ChatGPT по описанию владельца (16.12.2026), оригинальный персонаж AVIX OS.
`src/` — исходные кадры 512x512 с прозрачным фоном: idle, greeting, search, thinking, install, remove, success, error.
`make-sprites.py` выравнивает их по экрану-лицу, заделывает щели прозрачности и делает моргание (blink) из idle:

    python3 branding/manager/make-sprites.py branding/manager/src overlay/usr/share/avix/manager/robot

Результат — кадры 320x256 в `overlay/usr/share/avix/manager/robot/`.
