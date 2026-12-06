"""Install a public Genie release and exec ``genie acp`` with Harbor's settings."""

from __future__ import annotations

import hashlib
import io
import os
import platform
import re
import sys
import tarfile
import tempfile
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

# The formula GoReleaser bumps on every stable Genie release. Its version line
# is the source of truth for "latest", and the tap is public.
TAP_FORMULA_URL = (
    "https://raw.githubusercontent.com/stackgenhq/homebrew-stackgen/main/genie.rb"
)
RELEASES_URL = "https://releases.stackgen.com/binaries/genie"

_VERSION_PATTERN = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
_FORMULA_VERSION = re.compile(r'^\s*version\s+"([^"]+)"', re.MULTILINE)
_ARCHES = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}
_DOWNLOAD_TIMEOUT_SECONDS = 120

# Harbor model names are "<provider>/<model>". Each provider maps to the env var
# Genie reads for that provider's model when it builds its config from env.
_MODEL_ENV = {
    "openai": "OPENAI_MODEL",
    "anthropic": "ANTHROPIC_MODEL",
    "gemini": "GOOGLE_MODEL",
    "google": "GOOGLE_MODEL",
    "ollama": "OLLAMA_AGENT_MODEL",
}

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
# Plain HTTP is allowed only to the host machine as seen from a local
# container, so a dev build can be served without TLS during local tests.
_LOCAL_HTTP = re.compile(
    r"^http://(localhost|127\.0\.0\.1|host\.docker\.internal|host\.lima\.internal)(:[0-9]+)?/"
)

Fetch = Callable[[str], bytes]


@dataclass(frozen=True)
class ArchiveSource:
    """One Genie tar.gz to install: where it is and the sha256 it must have."""

    url: str
    label: str
    cache_key: str
    expected_sha256: Callable[[], str]


def _http_get(url: str) -> bytes:
    """Fetch url over HTTPS and return the body."""
    request = urllib.request.Request(url, headers={"User-Agent": "genie-harbor"})
    with urllib.request.urlopen(request, timeout=_DOWNLOAD_TIMEOUT_SECONDS) as resp:
        return resp.read()


def _read_cpuinfo() -> str:
    """Return /proc/cpuinfo, or "" where there is none (macOS, locked-down /proc)."""
    try:
        return Path("/proc/cpuinfo").read_text(errors="replace")
    except OSError:
        return ""


def _log(message: str) -> None:
    """Write a progress line to stderr; stdout carries ACP."""
    print(f"genie-harbor: {message}", file=sys.stderr, flush=True)


@dataclass
class Launcher:
    """Resolves, installs and starts one Genie release for a Harbor trial.

    environ is the process environment (copied, never mutated in place).
    fetch downloads a URL; tests replace it so no test touches the network.
    cpuinfo returns /proc/cpuinfo; tests replace it to fake the host CPU.
    """

    environ: dict[str, str]
    fetch: Fetch = _http_get
    system: str = field(default_factory=lambda: platform.system().lower())
    machine: str = field(default_factory=lambda: platform.machine().lower())
    cpuinfo: Callable[[], str] = _read_cpuinfo

    def exec(self, args: list[str]) -> None:
        """Install the release and replace this process with ``genie acp``.

        Definition of Done: never returns on success. Raises before exec when
        the version, platform, download or checksum is not usable, so Harbor
        never runs an unverified binary.
        """
        binary = self.install()
        env = self.child_env()
        _log(f"starting {binary} acp")
        os.execve(binary, [str(binary), "acp", *args], env)

    def version(self) -> str:
        """Return the Genie version to run: GENIE_VERSION, else the tap's latest.

        Definition of Done: returns a stable version such as 0.1.21 (a leading
        v is accepted and dropped) or raises naming the bad value or source.
        """
        raw = self.environ.get("GENIE_VERSION", "").strip()
        source = "GENIE_VERSION"
        if not raw or raw == "latest":
            match = _FORMULA_VERSION.search(self.fetch(TAP_FORMULA_URL).decode())
            if match is None:
                raise RuntimeError(f"no version line in {TAP_FORMULA_URL}")
            raw, source = match.group(1), TAP_FORMULA_URL
        version = raw.removeprefix("v")
        if not _VERSION_PATTERN.match(version):
            raise RuntimeError(f"{source} gave {raw!r}, not a release like 0.1.21")
        return version

    def arch(self) -> str:
        """Return the Genie build architecture to install: amd64 or arm64.

        GENIE_ARCH (amd64 or arm64) wins. Otherwise it is this machine's,
        except for an amd64 Linux container running under emulation on an
        arm64 kernel (Docker Desktop or colima on Apple Silicon, arm64 cloud
        hosts). There the kernel runs the arm64 build natively, while the
        amd64 build would run under the emulator, which is slower and, with
        qemu-user, crashed Go programs at random. The kernel's CPU shows
        through /proc/cpuinfo, which emulation does not rewrite.

        Definition of Done: returns amd64 or arm64, or raises for a machine or
        GENIE_ARCH value Genie publishes no build for.
        """
        explicit = self.environ.get("GENIE_ARCH", "").strip().lower()
        if explicit:
            if explicit not in ("amd64", "arm64"):
                raise RuntimeError(f"GENIE_ARCH is {explicit!r}; use amd64 or arm64")
            return explicit
        arch = _ARCHES.get(self.machine)
        if arch is None:
            raise RuntimeError(f"no Genie release for {self.system}/{self.machine}")
        if arch == "amd64" and self.system == "linux" and self.emulated_on_arm64():
            _log("amd64 is emulated on an arm64 kernel; installing the native arm64 build (GENIE_ARCH=amd64 to override)")
            return "arm64"
        return arch

    def emulated_on_arm64(self) -> bool:
        """Report whether /proc/cpuinfo describes an arm64 CPU.

        Definition of Done: true only when cpuinfo has the per-core lines an
        arm64 kernel writes; false when it is missing or unreadable.
        """
        info = self.cpuinfo()
        return "CPU implementer" in info and "CPU architecture: 8" in info.replace("\t", "")

    def archive_name(self, version: str) -> str:
        """Return the release archive name for this machine.

        Definition of Done: names a linux or darwin, amd64 or arm64 tar.gz, or
        raises for any platform Genie does not publish a tar.gz for.
        """
        if self.system not in ("linux", "darwin"):
            raise RuntimeError(f"no Genie release for {self.system}/{self.machine}")
        return f"genie_{version}_{self.system}_{self.arch()}.tar.gz"

    def cache_dir(self) -> Path:
        """Return where installed releases are kept between trials."""
        explicit = self.environ.get("GENIE_HARBOR_CACHE")
        if explicit:
            return Path(explicit)
        xdg = self.environ.get("XDG_CACHE_HOME")
        if xdg:
            return Path(xdg) / "genie-harbor"
        home = self.environ.get("HOME")
        if home:
            return Path(home) / ".cache" / "genie-harbor"
        return Path(tempfile.gettempdir()) / "genie-harbor"

    def install(self) -> Path:
        """Download, verify and unpack the release; reuse it when present.

        Definition of Done: returns the path of an executable ``genie`` whose
        archive matched the release's published sha256. A failed download or
        checksum leaves no binary at the returned path, so a later call starts
        clean rather than running a partial file.
        """
        source = self.archive_source()
        binary = self.cache_dir() / source.cache_key / "genie"
        if binary.is_file() and os.access(binary, os.X_OK):
            _log(f"using cached Genie {source.label}")
            return binary

        _log(f"downloading {source.url}")
        expected = source.expected_sha256()
        archive = self.fetch(source.url)
        actual = hashlib.sha256(archive).hexdigest()
        if actual != expected:
            raise RuntimeError(f"{source.url} sha256 is {actual}, expected {expected}")

        binary.parent.mkdir(parents=True, exist_ok=True)
        partial = binary.with_name("genie.partial")
        partial.write_bytes(self.extract_binary(archive))
        partial.chmod(0o755)
        partial.replace(binary)
        _log(f"installed Genie {source.label} at {binary}")
        return binary

    def archive_source(self) -> ArchiveSource:
        """Return which archive to install and how to get the sha256 it must have.

        GENIE_ARCHIVE_URL with GENIE_ARCHIVE_SHA256 selects a specific build
        (for example one not yet released). Otherwise the archive is the
        release for version() and its sha256 comes from the release's
        checksums.txt, fetched only when a download is needed.

        Definition of Done: returns a source whose expected_sha256 yields a
        64-char hex digest, or raises when a custom URL lacks one or is not
        HTTPS (or plain HTTP to a local test host).
        """
        url = self.environ.get("GENIE_ARCHIVE_URL", "").strip()
        if url:
            digest = self.environ.get("GENIE_ARCHIVE_SHA256", "").strip().lower()
            if not _SHA256.match(digest):
                raise RuntimeError("GENIE_ARCHIVE_URL needs GENIE_ARCHIVE_SHA256 (64 hex chars)")
            if not url.startswith("https://") and not _LOCAL_HTTP.match(url):
                raise RuntimeError("GENIE_ARCHIVE_URL must be https:// (or http:// to a local test host)")
            return ArchiveSource(
                url=url, label=f"build {digest[:12]}", cache_key=f"sha-{digest}", expected_sha256=lambda: digest
            )

        version = self.version()
        name = self.archive_name(version)
        base = f"{RELEASES_URL}/v{version}"
        return ArchiveSource(
            url=f"{base}/{name}",
            label=version,
            cache_key=name.removesuffix(".tar.gz"),
            expected_sha256=lambda: self.expected_sha256(self.fetch(f"{base}/checksums.txt"), name),
        )

    @staticmethod
    def expected_sha256(checksums: bytes, name: str) -> str:
        """Return name's sha256 from GoReleaser's checksums.txt.

        Definition of Done: returns a 64-char lowercase hex digest or raises
        when the file has no well-formed line for name.
        """
        for line in checksums.decode().splitlines():
            fields = line.split()
            if len(fields) == 2 and fields[1].lstrip("*") == name and len(fields[0]) == 64:
                return fields[0].lower()
        raise RuntimeError(f"checksums.txt has no entry for {name}")

    @staticmethod
    def extract_binary(archive: bytes) -> bytes:
        """Return the bytes of the top-level ``genie`` file in a tar.gz.

        Reads only that one regular file, so an archive with links or paths
        outside its root cannot write anywhere.
        """
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
            for member in tar.getmembers():
                if member.isfile() and member.name.removeprefix("./") == "genie":
                    extracted = tar.extractfile(member)
                    if extracted is not None:
                        return extracted.read()
        raise RuntimeError("release archive has no top-level genie binary")

    def child_env(self) -> dict[str, str]:
        """Return the env for ``genie acp``: Harbor's model and credentials mapped.

        Harbor passes the trial's model as HARBOR_ACP_REQUESTED_MODEL
        ("<provider>/<model>"). In Harbor Hub's gateway mode the credentials
        arrive as HOSTED_INFERENCE_URL and HOSTED_INFERENCE_TOKEN; they are
        handed to Genie as an OpenAI-compatible endpoint, with the model name
        passed through unchanged so the gateway can route it. Otherwise the
        provider's own key (for example OPENAI_API_KEY) is already in the env
        and only the model name is set.

        Definition of Done: returns a new dict; values the caller already set
        are never overwritten, so a run can always pin them explicitly.
        """
        env = dict(self.environ)
        requested = env.get("HARBOR_ACP_REQUESTED_MODEL", "").strip()
        provider, _, model = requested.partition("/")
        gateway_url = env.get("HOSTED_INFERENCE_URL", "").strip()
        if gateway_url:
            env.setdefault("OPENAI_BASE_URL", gateway_url)
            env.setdefault("OPENAI_API_KEY", env.get("HOSTED_INFERENCE_TOKEN", ""))
            if requested:
                env.setdefault("OPENAI_MODEL", requested)
            return env
        if model and provider in _MODEL_ENV:
            env.setdefault(_MODEL_ENV[provider], model)
        return env
