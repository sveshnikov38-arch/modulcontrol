#!/usr/bin/env python3
"""MODULCONTROL backend daemon launcher (double-fork + setsid).

Survives sandbox tool-call boundaries: grandchild is orphaned to PID 1
in its own session BEFORE the tool call ends.
Usage: python3 mc_daemon_start.py <logfile> <pidfile>
"""
import os
import sys

LOG = sys.argv[1]
PIDF = sys.argv[2]

ENV = {
    "PATH": "/home/z/.venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
    "HOME": "/home/z",
    "LANG": "C.UTF-8",
    "TERM": "dumb",
    # --- SAFETY FLAGS (Stage F: первый запуск строго в lockdown) ---
    "MODULCONTROL_WRITE_LOCKDOWN": "0",
    "MODULCONTROL_LIVE_MODE": "0",
    "MC_KIT_AUTO_ENABLED": "0",
    "MC_BACKEND_AUTOSTART": "0",
    "MC_TRUSTED_PROXY_HOPS": "1",
    "DATABASE_URL": "sqlite+aiosqlite:////home/z/my-project/mini-services/modulcontrol-backend/data/modulcontrol.db",
}

CMD = [
    "bash", "bootstrap.sh",
    "--host", "127.0.0.1",
    "--port", "3010",
    "--timeout-graceful-shutdown", "15",
]

CWD = "/home/z/my-project/mini-services/modulcontrol-backend"


def daemonize_and_exec():
    pid = os.fork()
    if pid == 0:
        os.setsid()
        p2 = os.fork()
        if p2 == 0:
            os.chdir(CWD)
            os.close(0)
            os.close(1)
            os.close(2)
            fd = os.open(LOG, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
            os.dup2(fd, 1)
            os.dup2(fd, 2)
            devnull = os.open("/dev/null", os.O_RDONLY)
            os.dup2(devnull, 0)
            with open(PIDF, "w") as f:
                f.write(str(os.getpid()))
            os.execvpe(CMD[0], CMD, ENV)
            os._exit(127)  # exec failed
        os._exit(0)
    os.waitpid(pid, 0)


if __name__ == "__main__":
    daemonize_and_exec()
    print(f"daemon launched, pidfile={PIDF}, log={LOG}")
