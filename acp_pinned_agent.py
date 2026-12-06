"""Harbor ``acp`` agent with the runner's ACP SDK pinned below 1.0.

Harbor's ACP runner (``acp_runner.py``) imports ``text_block`` from the
``agent-client-protocol`` package, but Harbor installs that package unpinned,
and every release from 1.0.0 on dropped ``text_block``. So with harbor 0.24
through at least 0.28, every local ``-a acp`` trial fails at import before the
agent starts. This subclass installs ``agent-client-protocol<1`` instead.
Nothing else changes.

Use it in place of ``-a acp``, with this repository on ``PYTHONPATH``:
``-a acp_pinned_agent:AcpPinned``. Delete it once Harbor pins
the SDK itself.
"""

from __future__ import annotations

from harbor.agents.installed.acp import AcpAgent

_UNPINNED = "pip install --python {} agent-client-protocol\n"
_PINNED = "pip install --python {} 'agent-client-protocol<1'\n"


class AcpPinned(AcpAgent):
    """Stock Harbor ACP agent whose runner venv gets an SDK it can import.

    Definition of Done: the dependency command is Harbor's own, with only the
    SDK requirement pinned. If Harbor's command no longer has the unpinned
    install line, this raises instead of running an unpatched install.
    """

    def _build_dependencies_command(self, kind):  # noqa: ANN001 - Harbor's signature
        """Return Harbor's install command with the ACP SDK pinned below 1.0."""
        command = super()._build_dependencies_command(kind)
        python = f"{self._RUNNER_VENV_PATH}/bin/python"
        unpinned = _UNPINNED.format(python)
        if unpinned not in command:
            if "agent-client-protocol" not in command:
                return command
            raise RuntimeError("Harbor's ACP SDK install line changed; update AcpPinned")
        return command.replace(unpinned, _PINNED.format(python))
