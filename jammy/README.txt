AVIX для готового сервера с Ubuntu 22.04 (jammy) — отдельная версия; сборка под 24.04 (extras/, scripts/) не меняется.
Наши пакеты пересобираются в чистом chroot jammy (debootstrap) по сценариям из extras/ с теми же правками.
Сборка на insgames: bash jammy/build-in-chroot.sh <xrdp|plank|thunar|camera>  → готовое в jammy/out/
