# Upgrade notes and recovery

## What was run on 2026-11-30

```bash
sudo apt-get update                       # refreshed a year-old index
sudo dpkg --remove-architecture armhf      # no armhf packages installed
sudo env DEBIAN_FRONTEND=noninteractive apt-get -y \
  -o Dpkg::Options::=--force-confdef \
  -o Dpkg::Options::=--force-confold full-upgrade
```

The first attempt (before `apt-get update`) produced 404s on almost every
download and was stopped. Logs: `/var/log/km-apt-update.log`,
`/var/log/km-upgrade2.log`.

Scale of the second run: 532 packages upgraded, 94 newly installed, 4 removed
(including `google-cloud-cli-anthoscli` and Chromium leftovers). This is a
point upgrade within bookworm, not a release upgrade.

## After it finishes

```bash
sudo apt-get -y autoremove
sudo apt-get -y clean
ls /var/run/reboot-required*              # if present, reboot when convenient
sudo reboot
```

Do not reboot in the middle of `dpkg` configure. Check that no `apt-get`/`dpkg`
process is running and that the log ends with “Setting up …” lines, not an
error.

## Result of the 2026-11-30/12-01 run

The upgrade completed, but the nightly 04:00 reboot cron fired before `dpkg`
had fully finished. The Pi still came back on the new 6.12.115 kernel with
Wi-Fi and SSH working. Only `google-cloud-cli` and `google-cloud-cli-anthoscli`
were left unconfigured; `gcloud version` segfaults, so both were purged.
Afterwards `dpkg --audit` was empty and `apt-get -f install` /
`apt-get upgrade` reported nothing to do.

If a future upgrade is interrupted like this, the recovery is simply:

```bash
sudo dpkg --configure -a
sudo apt-get -f install
sudo apt-get -y upgrade
```

## If the Pi does not come back after a reboot

1. Give it 2–3 minutes: a Pi 3 with a fresh kernel and 1 GB RAM is slow.
2. From the workstation: `ping 192.168.68.158`, `ssh vic@google.local`.
   mDNS may take longer than DHCP; try `ssh vic@192.168.68.158`.
3. Connect HDMI + keyboard and log in on the console. Then:
   * `systemctl status NetworkManager`, `nmcli device status`;
   * `dmesg | grep -i -E 'brcmfmac|wlan|firmware|mmc'`;
   * `rfkill list` (Wi-Fi blocked?);
   * `ip -4 addr`, `ip route`.
4. If a package was interrupted: `sudo dpkg --configure -a`,
   `sudo apt-get -f install`.
5. If the kernel/firmware is the problem, boot the previous kernel: edit
   `/boot/firmware/config.txt` from another machine or the console and add
   `kernel=kernel8.img.bak` (if a backup exists), or restore `config.txt` from
   `/boot/firmware/config.txt.bak` if `raspi-firmware` left one.
6. Last resort: mount the SD card on the workstation (card reader), copy
   `/var/log/apt`, `/var/log/dpkg.log` and `/boot/firmware/*` off it, then
   reflash a fresh Raspberry Pi OS Lite and restore `/home/vic`.

## Prevention next time

Image the SD card before a large upgrade:

```bash
# on the workstation, with the card in a reader (adjust device!)
sudo dd if=/dev/sdX of=~/kartonnen-madam-$(date +%F).img bs=4M status=progress
```

Or use `rpi-clone` on the Pi to a second card. A 28 GB card takes a while but
is cheaper than a bricked closet box.
