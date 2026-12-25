#!/bin/bash
# First-boot script for the three VMs. No packages, no internet needed:
# a systemd service burns one core for 3 minutes every 10 minutes, so the
# CPU charts in each cloud show the same sawtooth.
cat > /usr/local/bin/mcl-load.sh <<'SH'
#!/bin/bash
while true; do
  timeout 180 bash -c 'while :; do :; done'
  sleep 420
done
SH
chmod +x /usr/local/bin/mcl-load.sh
cat > /etc/systemd/system/mcl-load.service <<'UNIT'
[Unit]
Description=Multicloud lab CPU load
[Service]
ExecStart=/usr/local/bin/mcl-load.sh
Restart=always
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now mcl-load.service
