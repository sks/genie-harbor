"""Entrypoint: ``python -m genie_harbor`` installs Genie and execs ``genie acp``."""

from __future__ import annotations

import os
import sys

from genie_harbor.launcher import Launcher


def main() -> None:
    """Install the Genie release Harbor asked for and become ``genie acp``.

    Definition of Done: on success the process image is ``genie acp`` with the
    mapped environment and never returns. On failure the reason is printed to
    stderr and the process exits 1, which Harbor records as an agent error.
    """
    try:
        Launcher(environ=dict(os.environ)).exec(sys.argv[1:])
    except Exception as exc:  # noqa: BLE001 - report any setup failure, then exit
        print(f"genie-harbor: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
