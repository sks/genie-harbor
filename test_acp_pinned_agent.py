"""Tests for AcpPinned's patch of Harbor's setup command.

They need Harbor installed (``uv pip install harbor==0.24.0``) and are skipped
without it. They also run the patched apt step against a fake apt-get, so
the fallback is checked without a container.
"""

from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    from acp_pinned_agent import AcpPinned
except ImportError:  # Harbor is not installed
    AcpPinned = None

# The apt branch of Harbor's script, with only `apt-get` faked.
_FAKE_APT = """#!/bin/sh
echo "$*" >> "$APT_LOG"
case "$*" in
  *" -t "*) exit 0 ;;
  install*) exit "${FIRST_INSTALL_EXIT:-0}" ;;
esac
exit 0
"""


@unittest.skipIf(AcpPinned is None, "harbor is not installed")
class AcpPinnedTest(unittest.TestCase):
    def command(self) -> str:
        agent = AcpPinned.__new__(AcpPinned)
        return agent._build_dependencies_command("uvx")

    def test_pins_sdk_and_installs_without_upgrades(self):
        command = self.command()
        self.assertIn("'agent-client-protocol<1'", command)
        self.assertNotIn("agent-client-protocol\n", command)
        self.assertIn("apt-get install -y --no-upgrade python3 curl ca-certificates tar ||", command)

    def run_apt_step(self, first_install_exit: int) -> tuple[subprocess.CompletedProcess, list[str]]:
        apt_lines = [line for line in self.command().splitlines() if "apt-get install" in line]
        self.assertEqual(len(apt_lines), 1)
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp, "apt-get")
            fake.write_text(_FAKE_APT)
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
            os_release = Path(tmp, "os-release")
            os_release.write_text("ID=debian\nVERSION_CODENAME=bullseye\n")
            log = Path(tmp, "apt.log")
            script = "set -euo pipefail\n" + apt_lines[0].strip().replace("/etc/os-release", str(os_release))
            result = subprocess.run(
                ["bash", "-c", script],
                env={**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "APT_LOG": str(log),
                     "FIRST_INSTALL_EXIT": str(first_install_exit)},
                capture_output=True, text=True, check=False,
            )
            calls = log.read_text().splitlines() if log.exists() else []
        return result, calls

    def test_no_retry_when_install_succeeds(self):
        result, calls = self.run_apt_step(first_install_exit=0)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls), 1)

    def test_retries_from_release_suite_when_install_fails(self):
        result, calls = self.run_apt_step(first_install_exit=100)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls), 2)
        self.assertIn("-t bullseye", calls[1])
        self.assertIn("retrying from the bullseye suite", result.stderr)


if __name__ == "__main__":
    unittest.main()
