AVIX OS на сервере ARM (arm64) в контейнере systemd-nspawn — Oracle Cloud (São Paulo), 18.12.2026.
Отдельная версия: сборки для x86 (scripts/avix-on-server.sh, jammy/, ISO) не меняются.

Почему nspawn, а не Docker: оболочке нужен systemd (окно пароля при установке программ, сеансы, RDP).
В Docker systemd не стартует без ослабления защиты сервера (CAP_SYS_ADMIN, без AppArmor) — владелец выбрал nspawn.

Порядок (на сервере ARM, пользователь с sudo; на Oracle ставится только пакет systemd-container):
  1. bash arm64/build-arm64.sh       — xrdp+xorgxrdp, picom, plank, модуль Thunar, камера под arm64 в Docker → arm64/out
  2. bash arm64/make-rootfs.sh       — Ubuntu 24.04 arm64 с systemd в /var/lib/machines/avix (из образа ubuntu:24.04)
  3. bash arm64/container-setup.sh   — avix.nspawn (сеть общая с сервером, пользователи сдвинуты) и пределы:
                                       12 ГБ памяти, до 3,5 ядра из 4 (решение владельца). Поменять: правка 50-avix-limits.conf,
                                       systemctl daemon-reload, systemctl restart systemd-nspawn@avix
  4. sudo machinectl start avix; sudo machinectl enable avix  (запуск вместе с сервером)
  5. проект в /var/lib/machines/avix/root/avix-os, токен клиента службы ключа:
       sudo sh -c 'umask 077; avix-key client avix-oracle > /var/lib/machines/avix/etc/avix/key-token'
  6. внутри: sudo systemd-run -M avix -P --wait bash /root/avix-os/arm64/avix-in-container.sh   (go.sh делает 5–6)

Первый вход (first-login/): у administrator нет пароля. В окне входа RDP (порт 3391): имя administrator,
в поле пароля — 6 цифр Google Authenticator (проверяет avix-key на 127.0.0.1:13690). После входа сразу окно
«Создайте пароль» (не закрывается); пароль задаёт avix-first-password-set через sudo, только пока есть
/var/lib/avix/first-login. Потом вход — обычным паролем, код больше не принимается. Облачный пароль — выключен,
задаётся после, в «Настройки → Удалённый доступ».

Браузер — Chromium (deb из PPA xtradeb, без песочницы, см. browser-chromium.sh); Flatpak убран.
Нет в этой версии: Chrome (нет под ARM), камера RDP (нужен модуль ядра), zram, earlyoom (память ограничивает контейнер),
fail2ban (сеть общая с сервером; частоту подключений ограничивает правило iptables kolibri-rdp на сервере).
