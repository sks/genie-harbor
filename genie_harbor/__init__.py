"""Run the latest public Genie release as an ACP agent under Harbor.

Genie's source is private, so Harbor cannot build it. This package downloads
the published release binary (the same archive the stackgenhq/homebrew-stackgen
formula installs), verifies its sha256 against the release's checksums.txt,
maps Harbor's model and credentials onto the env vars Genie reads, and
replaces itself with ``genie acp``. Harbor then talks ACP to Genie over the
same stdin/stdout.

stdout is the ACP channel: everything this package prints goes to stderr.
"""
