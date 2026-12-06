"""Harbor ``acp`` agent with two setup fixes to Harbor's install command.

1. **ACP SDK pin.** Harbor's ACP runner (``acp_runner.py``) imports
   ``text_block`` from ``agent-client-protocol``, but Harbor installs that
   package unpinned, and every release from 1.0.0 on dropped ``text_block``.
   With harbor 0.24 through at least 0.28, every local ``-a acp`` trial fails
   at import before the agent starts. This installs ``agent-client-protocol<1``.
2. **Apt setup that survives stale security mirrors.** Harbor runs
   ``apt-get install -y python3 curl ca-certificates tar``, which also
   upgrades those packages when they are already installed. On images of an
   older Debian release, the security suite's index can name builds its pool
   no longer serves (404), and setup failed before the agent started. This
   installs with ``--no-upgrade``, so apt only adds what is missing, and if
   that install still fails it retries once preferring the release's own
   suite (``-t $VERSION_CODENAME``), whose packages are still served.

Nothing else changes. Use it in place of ``-a acp``, with this repository on
``PYTHONPATH``: ``-a acp_pinned_agent:AcpPinned``. Delete it once Harbor
ships both fixes.
"""

from __future__ import annotations

from harbor.agents.installed.acp import AcpAgent

_SDK_UNPINNED = "pip install --python {} agent-client-protocol\n"
_SDK_PINNED = "pip install --python {} 'agent-client-protocol<1'\n"
_APT_INSTALL = "apt-get install -y python3 curl ca-certificates tar\n"
_APT_INSTALL_RESILIENT = (
    "apt-get install -y --no-upgrade python3 curl ca-certificates tar"
    " || { . /etc/os-release && echo 'apt install failed; retrying from the' \"$VERSION_CODENAME\" 'suite' >&2"
    " && apt-get install -y --no-upgrade -t \"$VERSION_CODENAME\" python3 curl ca-certificates tar; }\n"
)


class AcpPinned(AcpAgent):
    """Stock Harbor ACP agent with the two install-command fixes above.

    Definition of Done: the dependency command is Harbor's own with only the
    two lines above changed. If Harbor's command no longer contains a line
    this patches, this raises instead of running an unpatched install.
    """

    def _build_dependencies_command(self, kind):  # noqa: ANN001 - Harbor's signature
        """Return Harbor's install command with both fixes applied."""
        command = super()._build_dependencies_command(kind)
        python = f"{self._RUNNER_VENV_PATH}/bin/python"
        for old, new in (
            (_SDK_UNPINNED.format(python), _SDK_PINNED.format(python)),
            (_APT_INSTALL, _APT_INSTALL_RESILIENT),
        ):
            if command.count(old) != 1:
                raise RuntimeError(f"Harbor's ACP install command changed; update AcpPinned ({old.strip()!r})")
            command = command.replace(old, new)
        return command
