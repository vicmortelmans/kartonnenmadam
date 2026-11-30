#!/usr/bin/env python3
"""Run a command on the Kartonnen Madam Raspberry Pi over SSH.

Usage:
    ./pi.py 'command'            # run command, print stdout/stderr
    echo 'cmds' | ./pi.py -       # read commands from stdin

Connection defaults can be overridden with env vars:
    PI_HOST (192.168.68.158), PI_USER (vic), PI_PASSWORD (alllivesmatter)
"""
import os
import sys

import paramiko

HOST = os.environ.get("PI_HOST", "192.168.68.158")
USER = os.environ.get("PI_USER", "vic")
PASSWORD = os.environ.get("PI_PASSWORD", "alllivesmatter")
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
        allow_agent=False,
        look_for_keys=False,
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
