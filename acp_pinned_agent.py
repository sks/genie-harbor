"""Harbor ``acp`` agent with two setup fixes to Harbor's install command.

1. **ACP SDK pin.** Harbor's ACP runner (``acp_runner.py``) imports
   ``text_block`` from ``agent-client-protocol``, but Harbor installs that
   package unpinned, and every release from 1.0.0 on dropped ``text_block``.
   With harbor 0.24 through at least 0.28, every local ``-a acp`` trial fails
   at import before the agent starts. This installs ``agent-client-protocol<1``.
2. **No upgrades of packages the image already has.** Harbor runs
   ``apt-get install -y python3 curl ca-certificates ...``, which also
   upgrades those packages when they are already installed. On images with
   an older Debian release this fetched security updates that the mirror no
   longer served (404), and setup failed before the agent started. With
   ``--no-upgrade``, apt installs only the packages that are missing.

Nothing else changes. Use it in place of ``-a acp``, with this repository on
``PYTHONPATH``: ``-a acp_pinned_agent:AcpPinned``. Delete it once Harbor
ships both fixes.
"""

from __future__ import annotations

from harbor.agents.installed.acp import AcpAgent

_SDK_UNPINNED = "pip install --python {} agent-client-protocol\n"
_SDK_PINNED = "pip install --python {} 'agent-client-protocol<1'\n"
_APT_INSTALL = "apt-get install -y python3 "
_APT_INSTALL_NO_UPGRADE = "apt-get install -y --no-upgrade python3 "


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
            (_APT_INSTALL, _APT_INSTALL_NO_UPGRADE),
        ):
            if command.count(old) != 1:
                raise RuntimeError(f"Harbor's ACP install command changed; update AcpPinned ({old.strip()!r})")
            command = command.replace(old, new)
        return command
