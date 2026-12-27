Сюда кладутся дополнительные компоненты, см. stage_extras в build.sh

xrdp/      — xrdp 0.10.7 и xorgxrdp 0.10.5 (H.264) поверх пакетов Ubuntu. Сборка: build-xrdp.sh,
             правка: avix-gfx-32bpp.patch. Закрытых ключей в архиве нет, их создаёт
             avix-remote-access на каждом компьютере при первом включении RDP.
camera/    — камера компьютера, с которого подключились по RDP (сборка: build-camera.sh).
picom/     — композитор picom v13: анимации окон (сборка: build-picom.sh).
plank/     — док Plank из Ubuntu с затухающим отскоком значков (сборка: build-plank.sh).
gallery/   — «Галерея»: фото и видео пользователя, просмотр и правка (Ubuntu 24.04, x86 и arm64).
next/      — AVIX NEXT: лёгкий видеоредактор (Ubuntu 24.04, x86 и arm64). Только себе, без root — install-user.sh.
multidisk/ — «Мультидиск»: Яндекс Диск, Google Диск и OneDrive в одном окне (Ubuntu 24.04, x86 и arm64).
avix-keys/ — «Ключи AVIX»: расширение Chromium, ключи доступа под паролем, закреплено на панели.
Пакеты xrdp, xorgxrdp и Plank закреплены (apt-mark hold): обновления безопасности для них
нужно переносить пересборкой.
