#!/bin/sh
# Run once on the agent host with sudo.  Keeps the LAN agent reachable only
# from the local subnet and prevents the always-on host from sleeping.
set -eu

LAN="192.168.68.0/24"
PORT=8787

ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp
ufw allow from "$LAN" to any port "$PORT" proto tcp
ufw --force enable

systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target

ufw status verbose
