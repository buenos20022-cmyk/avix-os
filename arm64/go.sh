set -euo pipefail
M=/var/lib/machines/avix
S="sudo -n"
$S rm -rf $M/root/avix-os
$S cp -a ~/avix-arm/avix-os $M/root/avix-os
$S chown -R root:root $M/root/avix-os
$S install -d -m 755 $M/etc/avix
if ! $S test -s $M/etc/avix/key-token; then
  $S sh -c "umask 077; /usr/local/sbin/avix-key client avix-oracle > $M/etc/avix/key-token"
fi
$S stat -c '%a %s' $M/etc/avix/key-token
$S systemd-run -M avix --unit avix-install -q bash -c 'bash /root/avix-os/arm64/avix-in-container.sh > /root/avix-install.log 2>&1; echo EXIT=$? >> /root/avix-install.log'
sleep 20; $S tail -3 $M/root/avix-install.log
