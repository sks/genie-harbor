# genie-harbor

Run [Genie](https://github.com/stackgenhq/homebrew-stackgen) on
[Harbor](https://pypi.org/project/harbor/) and
[Harbor Hub](https://hub.harborframework.com/).

This repository is a Harbor custom ACP agent. It holds no Genie source. When
Harbor starts the agent in a task container, it installs the latest public
Genie release and runs `genie acp`.

## How it works

Harbor copies this repository into the task container and runs
`python -m genie_harbor` (see `harbor-agent.json`). The launcher then:

1. Picks the version. `GENIE_VERSION` wins (for example `0.1.21`). If it is
   unset or `latest`, the launcher reads the `version` line of the public
   Homebrew formula,
   [`stackgenhq/homebrew-stackgen/genie.rb`](https://github.com/stackgenhq/homebrew-stackgen/blob/main/genie.rb).
2. Downloads `genie_<version>_<os>_<arch>.tar.gz` and `checksums.txt` from
   `releases.stackgen.com`. These are the archives the formula installs.
3. Checks the sha256. On a mismatch it stops and runs nothing.
4. Maps Harbor's model and credentials onto Genie's zero-config env vars (see
   below).
5. Replaces itself with `genie acp`. Harbor then drives Genie over ACP on
   stdin and stdout.

The binary is cached under `$GENIE_HARBOR_CACHE`, or `~/.cache/genie-harbor`
if that is unset. The launcher's own messages go to stderr, because stdout
carries ACP.

## Models and credentials

Harbor passes `-m <provider>/<model>` to the agent as
`HARBOR_ACP_REQUESTED_MODEL`.

| Mode | What the launcher sets |
| --- | --- |
| A provider key passed with `--ae`, or a Hub `direct` secret | The provider's model variable, taken from the requested name: `openai/x` sets `OPENAI_MODEL=x`. The others are `ANTHROPIC_MODEL`, `GOOGLE_MODEL` (`gemini/`, `google/`) and `OLLAMA_AGENT_MODEL` (`ollama/`). |
| Hub `gateway` mode (`HOSTED_INFERENCE_URL` is set) | `OPENAI_BASE_URL` = gateway URL, `OPENAI_API_KEY` = `HOSTED_INFERENCE_TOKEN`, `OPENAI_MODEL` = the full requested name |

The launcher never overwrites a variable you set yourself. That includes
`OPENAI_BASE_URL`, which can point at any OpenAI-compatible endpoint.

## Run on Harbor Hub

In **Add agent**, choose **Custom GitHub agent**:

| Field | Value |
| --- | --- |
| Repository | `sks/genie-harbor` |
| Branch, tag or commit | `main`, or a commit SHA for a reproducible run |
| Source directory | `.` |
| Manifest path | `harbor-agent.json` |
| Model | `<provider>/<model>`, for example `openai/gpt-5` |
| Extra allowed hosts | `releases.stackgen.com` and `raw.githubusercontent.com`. With a `direct` key, also add your model API's host. |

The launcher downloads Genie at startup. If either release host is blocked,
the trial fails with a download error before Genie starts. If you set
`GENIE_VERSION`, the launcher skips the tap and only needs
`releases.stackgen.com`.

The same agent in a submitted job config:

```json
{
  "agents": [{
    "name": "acp",
    "source": {"type": "github", "repo": "sks/genie-harbor", "path": ".", "manifest": "harbor-agent.json"},
    "model_name": "openai/<model>",
    "secrets": [{"name": "OPENAI_API_KEY", "tag": "default", "as": "OPENAI_API_KEY"}]
  }]
}
```

## Run locally

Harbor 0.24 through 0.28 installs its ACP runner's SDK
(`agent-client-protocol`) unpinned. The runner imports `text_block`, which
the SDK dropped in 1.0, so every local `-a acp` trial fails at import.
`acp_pinned_agent.py` is the stock agent with the SDK pinned below 1.0. Run
the trial from a clone of this repository:

```bash
PYTHONPATH="$PWD" harbor run -d terminal-bench-sample@2.0 -i sqlite-with-gcov \
  -a acp_pinned_agent:AcpPinned -m openai/<model> \
  --ak 'source={"repo_url": "https://github.com/sks/genie-harbor.git", "ref": "main"}' \
  --ae OPENAI_API_KEY="$OPENAI_API_KEY" --ae OPENAI_BASE_URL="$OPENAI_BASE_URL" \
  -o jobs
```

On colima, put the `-o` folder under your home directory. Otherwise the
verifier's output never reaches the host.

## Test

```bash
python3 -m unittest test_genie_harbor
```

The tests fake every download, so they need no network access.
