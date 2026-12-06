"""Unit tests for the Harbor launcher (no network: fetch is faked)."""

from __future__ import annotations

import hashlib
import io
import os
import tarfile
import tempfile
import unittest
from pathlib import Path

from genie_harbor.launcher import RELEASES_URL, TAP_FORMULA_URL, Launcher

FORMULA = b'class Genie < Formula\n  desc "x"\n  version "0.1.21"\n'
BINARY = b"#!/bin/sh\necho genie\n"
X86_CPUINFO = "processor\t: 0\nvendor_id\t: GenuineIntel\nmodel name\t: Intel(R) Xeon(R)\n"
# What an amd64 container sees on an arm64 kernel: the host CPU, not x86.
ARM64_CPUINFO = "processor\t: 0\nBogoMIPS\t: 48.00\nCPU implementer\t: 0x61\nCPU architecture: 8\n"


def _archive(members: dict[str, bytes]) -> bytes:
    """Build a tar.gz with the given regular files."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class FakeFetch:
    """Serves fixed bodies by URL and records what was asked for."""

    def __init__(self, bodies: dict[str, bytes]):
        self.bodies = bodies
        self.urls: list[str] = []

    def __call__(self, url: str) -> bytes:
        self.urls.append(url)
        if url not in self.bodies:
            raise RuntimeError(f"unexpected fetch {url}")
        return self.bodies[url]


def _release(archive: bytes, digest: str | None = None) -> FakeFetch:
    """Fake the tap formula plus a linux/amd64 0.1.21 release."""
    name = "genie_0.1.21_linux_amd64.tar.gz"
    digest = digest or hashlib.sha256(archive).hexdigest()
    base = f"{RELEASES_URL}/v0.1.21"
    return FakeFetch(
        {
            TAP_FORMULA_URL: FORMULA,
            f"{base}/checksums.txt": f"{'0' * 64}  other.tar.gz\n{digest}  {name}\n".encode(),
            f"{base}/{name}": archive,
        }
    )


class VersionTest(unittest.TestCase):
    def test_latest_comes_from_the_tap_formula(self):
        launcher = Launcher(environ={}, fetch=FakeFetch({TAP_FORMULA_URL: FORMULA}))
        self.assertEqual(launcher.version(), "0.1.21")

    def test_pinned_version_skips_the_tap(self):
        fetch = FakeFetch({})
        launcher = Launcher(environ={"GENIE_VERSION": "v0.1.20"}, fetch=fetch)
        self.assertEqual(launcher.version(), "0.1.20")
        self.assertEqual(fetch.urls, [])

    def test_rejects_a_non_release_version(self):
        launcher = Launcher(environ={"GENIE_VERSION": "dev"}, fetch=FakeFetch({}))
        with self.assertRaisesRegex(RuntimeError, "not a release"):
            launcher.version()


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.cache = tempfile.TemporaryDirectory()
        self.env = {"GENIE_HARBOR_CACHE": self.cache.name}

    def tearDown(self):
        self.cache.cleanup()

    def _launcher(self, fetch: FakeFetch) -> Launcher:
        return Launcher(environ=self.env, fetch=fetch, system="linux", machine="x86_64", cpuinfo=lambda: X86_CPUINFO)

    def test_installs_a_verified_binary_then_reuses_it(self):
        fetch = _release(_archive({"genie": BINARY, "README.md": b"x"}))
        binary = self._launcher(fetch).install()
        self.assertEqual(binary.read_bytes(), BINARY)
        self.assertTrue(os.access(binary, os.X_OK))

        again = _release(b"unused")
        self.assertEqual(self._launcher(again).install(), binary)
        self.assertEqual(again.urls, [TAP_FORMULA_URL])

    def test_checksum_mismatch_installs_nothing(self):
        fetch = _release(_archive({"genie": BINARY}), digest="f" * 64)
        with self.assertRaisesRegex(RuntimeError, "sha256"):
            self._launcher(fetch).install()
        self.assertFalse(any(Path(self.cache.name).rglob("genie*")))

    def test_archive_without_the_binary_is_an_error(self):
        fetch = _release(_archive({"bin/other": BINARY}))
        with self.assertRaisesRegex(RuntimeError, "no top-level genie"):
            self._launcher(fetch).install()

    def test_unsupported_platform_is_an_error(self):
        launcher = Launcher(environ={}, fetch=FakeFetch({}), system="windows", machine="x86_64")
        with self.assertRaisesRegex(RuntimeError, "no Genie release"):
            launcher.archive_name("0.1.21")


class ArchTest(unittest.TestCase):
    def arch(self, machine: str, cpuinfo: str, env: dict[str, str] | None = None) -> str:
        return Launcher(environ=env or {}, fetch=FakeFetch({}), system="linux", machine=machine,
                        cpuinfo=lambda: cpuinfo).arch()

    def test_native_machines_get_their_own_build(self):
        self.assertEqual(self.arch("x86_64", X86_CPUINFO), "amd64")
        self.assertEqual(self.arch("aarch64", ARM64_CPUINFO), "arm64")
        self.assertEqual(self.arch("x86_64", ""), "amd64")

    def test_emulated_amd64_on_an_arm64_kernel_gets_the_arm64_build(self):
        self.assertEqual(self.arch("x86_64", ARM64_CPUINFO), "arm64")

    def test_genie_arch_overrides_detection(self):
        self.assertEqual(self.arch("x86_64", ARM64_CPUINFO, {"GENIE_ARCH": "amd64"}), "amd64")
        with self.assertRaisesRegex(RuntimeError, "GENIE_ARCH"):
            self.arch("x86_64", X86_CPUINFO, {"GENIE_ARCH": "riscv64"})

    def test_each_architecture_has_its_own_cache_entry(self):
        fetch = FakeFetch({TAP_FORMULA_URL: FORMULA})
        amd = Launcher(environ={}, fetch=fetch, system="linux", machine="x86_64", cpuinfo=lambda: X86_CPUINFO)
        arm = Launcher(environ={}, fetch=fetch, system="linux", machine="x86_64", cpuinfo=lambda: ARM64_CPUINFO)
        self.assertNotEqual(amd.archive_source().cache_key, arm.archive_source().cache_key)


class CustomArchiveTest(unittest.TestCase):
    def setUp(self):
        self.cache = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.cache.cleanup()

    def test_installs_a_pinned_build_without_the_tap(self):
        archive = _archive({"genie": BINARY})
        url = "https://builds.example/genie.tar.gz"
        fetch = FakeFetch({url: archive})
        env = {
            "GENIE_HARBOR_CACHE": self.cache.name,
            "GENIE_ARCHIVE_URL": url,
            "GENIE_ARCHIVE_SHA256": hashlib.sha256(archive).hexdigest(),
        }
        binary = Launcher(environ=env, fetch=fetch).install()
        self.assertEqual(binary.read_bytes(), BINARY)
        self.assertEqual(fetch.urls, [url])

    def test_requires_a_checksum(self):
        env = {"GENIE_ARCHIVE_URL": "https://builds.example/genie.tar.gz"}
        with self.assertRaisesRegex(RuntimeError, "GENIE_ARCHIVE_SHA256"):
            Launcher(environ=env, fetch=FakeFetch({})).archive_source()

    def test_rejects_plain_http_to_remote_hosts(self):
        env = {"GENIE_ARCHIVE_URL": "http://builds.example/genie.tar.gz", "GENIE_ARCHIVE_SHA256": "a" * 64}
        with self.assertRaisesRegex(RuntimeError, "https"):
            Launcher(environ=env, fetch=FakeFetch({})).archive_source()


class ChildEnvTest(unittest.TestCase):
    def test_direct_mode_sets_the_providers_model(self):
        env = Launcher(
            environ={"HARBOR_ACP_REQUESTED_MODEL": "anthropic/claude-x", "ANTHROPIC_API_KEY": "k"}
        ).child_env()
        self.assertEqual(env["ANTHROPIC_MODEL"], "claude-x")
        self.assertNotIn("OPENAI_BASE_URL", env)

    def test_gateway_mode_points_genie_at_the_gateway(self):
        env = Launcher(
            environ={
                "HARBOR_ACP_REQUESTED_MODEL": "openai/gpt-x",
                "HOSTED_INFERENCE_URL": "https://gw.example/v1",
                "HOSTED_INFERENCE_TOKEN": "t",
            }
        ).child_env()
        self.assertEqual(env["OPENAI_BASE_URL"], "https://gw.example/v1")
        self.assertEqual(env["OPENAI_API_KEY"], "t")
        self.assertEqual(env["OPENAI_MODEL"], "openai/gpt-x")

    def test_explicit_values_win(self):
        env = Launcher(
            environ={"HARBOR_ACP_REQUESTED_MODEL": "openai/gpt-x", "OPENAI_MODEL": "pinned"}
        ).child_env()
        self.assertEqual(env["OPENAI_MODEL"], "pinned")


if __name__ == "__main__":
    unittest.main()
