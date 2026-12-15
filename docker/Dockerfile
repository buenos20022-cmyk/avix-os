# AVIX OS в контейнере: система из build.sh (avix-os-base) + рабочий стол Xfce через VNC в браузере
# и удалённый доступ RustDesk (подключение по номеру и паролю с Mac, Windows, телефона).
# Проверяется то, что видит пользователь: обои, иконки, док, часы, заставки, браузер, LibreOffice,
# Codex Mint и IMEX. Загрузка, установщик, ядро и драйверы здесь не проверяются (для них нужен ISO).
# Контекст сборки — корень проекта: docker build -f docker/Dockerfile .
FROM avix-os-base:latest

ENV DEBIAN_FRONTEND=noninteractive LANG=ru_RU.UTF-8 LANGUAGE=ru:en TZ=America/Chicago

COPY extras/rustdesk/install.sh /tmp/rustdesk-install.sh
RUN printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d && chmod +x /usr/sbin/policy-rc.d \
 && apt-get update \
 && apt-get install -y --no-install-recommends tigervnc-standalone-server tigervnc-tools novnc websockify \
        dbus-x11 xauth x11-utils \
 && bash /tmp/rustdesk-install.sh \
 && apt-get clean && rm -rf /var/lib/apt/lists/* /usr/sbin/policy-rc.d /tmp/rustdesk-install.sh \
 && ln -sf vnc.html /usr/share/novnc/index.html \
 && dbus-uuidgen > /etc/machine-id

# Свежие файлы AVIX поверх системы: правки оформления проверяются без полной пересборки.
# (Права на запуск файлы с Windows могут не нести — ставим их заново.)
COPY overlay/ /
COPY browser/avix_browser.py browser/avix_webapp.py /opt/avix-browser/
RUN chmod 755 /usr/local/bin/* /usr/local/sbin/* 2>/dev/null || true \
 && chmod 644 /opt/avix-browser/*.py \
 && /opt/avix-browser/venv/bin/python3 -I -m compileall -q /opt/avix-browser/avix_browser.py /opt/avix-browser/avix_webapp.py

# пользователь живого режима, как в ISO: без пароля, с правами администратора
RUN useradd -m -s /bin/bash -G sudo,audio,video,plugdev live \
 && passwd -d live \
 && echo 'live ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/live && chmod 440 /etc/sudoers.d/live

COPY docker/start.sh /usr/local/bin/avix-docker-start
RUN chmod 755 /usr/local/bin/avix-docker-start

EXPOSE 6080
CMD ["/usr/local/bin/avix-docker-start"]
