# KolibriOS (x86) в эмуляторе QEMU на Oracle (aarch64). Вход по RDP: xrdp + PAM (пароль + код Google Authenticator
# через службу ключа avix-key), сеанс Xvnc с экраном Kolibri на весь экран.
FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends qemu-system-x86 p7zip-full socat curl ca-certificates \
        xrdp ssl-cert tigervnc-standalone-server tigervnc-viewer tigervnc-tools \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /kolibri
# Официальная сборка (русская), образ дискеты 1,44 МБ; сумма сверяется со списком сайта сборок
RUN curl -fsSL -o img.7z https://builds.kolibrios.org/ru_RU/latest-img.7z \
    && curl -fsSL -o sums.txt https://builds.kolibrios.org/ru_RU/sha256sums.txt \
    && echo "$(sha256sum img.7z | cut -d' ' -f1)" > got.txt \
    && grep -q -f got.txt sums.txt \
    && 7z x -y img.7z >/dev/null && ls -la && rm -f img.7z got.txt \
    && { [ -f kolibri.img ] || mv "$(ls *.img | head -1)" kolibri.img; }
COPY xrdp.ini /etc/xrdp/xrdp.ini
COPY startwm.sh /etc/xrdp/startwm.sh
COPY pam-xrdp-sesman /etc/pam.d/xrdp-sesman
COPY run.sh gate.sh /kolibri/
RUN chmod 755 /kolibri/gate.sh /etc/xrdp/startwm.sh && useradd -m -s /bin/sh kolibri \
    && sed -i 's/^ListenAddress=.*/ListenAddress=127.0.0.1/; s/^ListenPort=.*/ListenPort=3350/; s/^KillDisconnected=.*/KillDisconnected=false/' /etc/xrdp/sesman.ini
CMD ["/bin/sh", "/kolibri/run.sh"]
