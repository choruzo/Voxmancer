"""Smoke-test the extracted launcher, private status endpoint and shutdown without Docker."""

from __future__ import annotations

import http.client
import json
import platform
import re
import subprocess
import sys
from pathlib import Path


def check(directory: Path) -> None:
    command = (
        ["cmd.exe", "/d", "/c", "install.cmd"] if sys.platform == "win32" else ["./install.sh"]
    )
    with subprocess.Popen(
        [*command, "--no-browser"],
        cwd=directory,
        stdout=subprocess.PIPE,
    ) as process:
        assert process.stdout is not None
        try:
            for line in process.stdout:
                match = re.search(rb"http://127\.0\.0\.1:(\d+)/#([a-f0-9]{64})", line)
                if match:
                    break
            else:
                raise RuntimeError("The installer did not start")
            connection = http.client.HTTPConnection("127.0.0.1", int(match[1]), timeout=10)
            headers = {"X-Installer-Token": match[2].decode(), "Content-Type": "application/json"}
            connection.request("GET", "/api/status", headers=headers)
            status = json.loads(connection.getresponse().read())
            assert status["phase"] == "idle" and status["platform"] == platform.system()
            connection.request("POST", "/api/close", body=b"{}", headers=headers)
            assert connection.getresponse().status == 200
            connection.close()
            assert process.wait(timeout=30) == 0
            print(f"{platform.system()} installer started and stopped normally")
        finally:
            if process.poll() is None:
                process.terminate()


if __name__ == "__main__":
    check(Path(sys.argv[1]))
