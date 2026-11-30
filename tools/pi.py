#!/usr/bin/env python3
"""Run a command on the Kartonnen Madam Raspberry Pi over SSH.

Usage:
    ./pi.py 'command'            # run command, print stdout/stderr
    echo 'cmds' | ./pi.py -       # read commands from stdin

Uses SSH key authentication by default (the workstation key is installed on
the Pi). Set PI_PASSWORD only to fall back to password auth. Other overrides:
PI_HOST (192.168.68.158), PI_USER (vic), PI_PORT (22).
"""
import os
import sys

import paramiko

HOST = os.environ.get("PI_HOST", "192.168.68.158")
USER = os.environ.get("PI_USER", "vic")
PASSWORD = os.environ.get("PI_PASSWORD")
PORT = int(os.environ.get("PI_PORT", "22"))


def main():
    if len(sys.argv) > 1 and sys.argv[1] != "-":
        command = " ".join(sys.argv[1:])
    else:
        command = sys.stdin.read()

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(
        HOST,
        port=PORT,
        username=USER,
        password=PASSWORD,
        timeout=15,
        allow_agent=True,
        look_for_keys=True,
    )
    try:
        stdin, stdout, stderr = client.exec_command(command, timeout=300)
        stdin.close()
        out = stdout.read().decode("utf-8", "replace")
        err = stderr.read().decode("utf-8", "replace")
        status = stdout.channel.recv_exit_status()
        if out:
            sys.stdout.write(out)
        if err:
            sys.stdout.write("\n--- stderr ---\n" + err)
        sys.stdout.write(f"\n--- exit: {status} ---\n")
        sys.exit(0 if status == 0 else 1)
    finally:
        client.close()


if __name__ == "__main__":
    main()
