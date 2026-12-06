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

Fetch = Callable[[str], bytes]


def _http_get(url: str) -> bytes:
    """Fetch url over HTTPS and return the body."""
    request = urllib.request.Request(url, headers={"User-Agent": "genie-harbor"})
    with urllib.request.urlopen(request, timeout=_DOWNLOAD_TIMEOUT_SECONDS) as resp:
        return resp.read()


def _log(message: str) -> None:
    """Write a progress line to stderr; stdout carries ACP."""
    print(f"genie-harbor: {message}", file=sys.stderr, flush=True)


@dataclass
class Launcher:
    """Resolves, installs and starts one Genie release for a Harbor trial.

    environ is the process environment (copied, never mutated in place).
    fetch downloads a URL; tests replace it so no test touches the network.
    """

    environ: dict[str, str]
    fetch: Fetch = _http_get
    system: str = field(default_factory=lambda: platform.system().lower())
    machine: str = field(default_factory=lambda: platform.machine().lower())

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

    def archive_name(self, version: str) -> str:
        """Return the release archive name for this machine.

        Definition of Done: names a linux or darwin, amd64 or arm64 tar.gz, or
        raises for any platform Genie does not publish a tar.gz for.
        """
        arch = _ARCHES.get(self.machine)
        if self.system not in ("linux", "darwin") or arch is None:
            raise RuntimeError(f"no Genie release for {self.system}/{self.machine}")
        return f"genie_{version}_{self.system}_{arch}.tar.gz"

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
        version = self.version()
        binary = self.cache_dir() / f"v{version}" / "genie"
        if binary.is_file() and os.access(binary, os.X_OK):
            _log(f"using cached Genie {version}")
            return binary

        name = self.archive_name(version)
        base = f"{RELEASES_URL}/v{version}"
        _log(f"downloading {base}/{name}")
        expected = self.expected_sha256(self.fetch(f"{base}/checksums.txt"), name)
        archive = self.fetch(f"{base}/{name}")
        actual = hashlib.sha256(archive).hexdigest()
        if actual != expected:
            raise RuntimeError(f"{name} sha256 is {actual}, release says {expected}")

        binary.parent.mkdir(parents=True, exist_ok=True)
        partial = binary.with_name("genie.partial")
        partial.write_bytes(self.extract_binary(archive))
        partial.chmod(0o755)
        partial.replace(binary)
        _log(f"installed Genie {version} at {binary}")
        return binary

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
