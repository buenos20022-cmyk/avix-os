Сюда кладутся дополнительные компоненты, см. stage_extras в build.sh

rustdesk/  — удалённый доступ AVIX Connect: наша сборка открытого RustDesk (AGPL-3.0),
             https://github.com/buenos20022-cmyk/avix-connect. Пакет скачивается при сборке
             со стабильного релиза и проверяется по SHA-256 (install.sh). Внутри Linux пакет
             называется rustdesk, в меню — «AVIX Connect». Сервер AVIX и ключ встроены.
             Подключение: на AVIX OS открыть AVIX Connect → номер (ID) и пароль;
             на другом компьютере тоже AVIX Connect (macOS, Windows, Linux) → ввести их.
             Работает за NAT без проброса портов, через сервер AVIX.

xrdp/      — xrdp 0.10.7 и xorgxrdp 0.10.5 (H.264) поверх пакетов Ubuntu. Сборка: build-xrdp.sh,
             правка: avix-gfx-32bpp.patch. Закрытых ключей в архиве нет, их создаёт
             avix-remote-access на каждом компьютере при первом включении RDP.
picom/     — композитор picom v13: анимации окон (сборка: build-picom.sh).
plank/     — док Plank из Ubuntu с затухающим отскоком значков (сборка: build-plank.sh).
Пакеты xrdp, xorgxrdp и Plank закреплены (apt-mark hold): обновления безопасности для них
нужно переносить пересборкой.
