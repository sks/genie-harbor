# genie-harbor

Run [Genie](https://github.com/stackgenhq/homebrew-stackgen) on
[Harbor](https://pypi.org/project/harbor/) and
[Harbor Hub](https://hub.harborframework.com/).

This repository is a Harbor custom ACP agent and holds no Genie source. In
each task container it installs the latest public Genie release, the same
archive `brew install stackgenhq/stackgen/genie` installs, and runs
`genie acp`. Harbor then drives Genie over the Agent Client Protocol.

- [Quick start (local)](#quick-start-local)
- [Run on Harbor Hub](#run-on-harbor-hub)
- [Models and keys](#models-and-keys)
- [Choosing the Genie build](#choosing-the-genie-build)
- [How it works](#how-it-works)
- [Troubleshooting](#troubleshooting)

## Quick start (local)

**Prerequisites:**
- Docker: Docker Desktop, or colima.
- [uv](https://docs.astral.sh/uv/).
- Harbor, installed with `uv tool install harbor==0.24.0`.
- A model key.

1. Clone this repository and create a `.env` file. It is git-ignored, so
   don't commit it anywhere else.

   ```bash
   git clone https://github.com/sks/genie-harbor && cd genie-harbor
   cat > .env <<'EOF'
   MODEL=ollama/glm-5.3-flash
   OLLAMA_CLOUD_KEY=<your Ollama Cloud key>
   EOF
   ```

   Any OpenAI-compatible endpoint also works. See
   [Models and keys](#models-and-keys).

2. Run one task:

   ```bash
   ./run-local.sh -i sqlite-with-gcov
   ```

3. Read the result. The table at the end shows `Mean` (1.000 means solved).
   Per-trial files are under `jobs/<run>/<task>__<id>/`:

   | File | What it holds |
   | --- | --- |
   | `result.json` | Reward, tokens, timings |
   | `agent/acp.txt` | Genie's log |
   | `agent/trajectory.json` | Every step and tool call |
   | `verifier/test-stdout.txt` | Why the task passed or failed |

To run more tasks, use `./run-local.sh -l 6 -n 3`, which runs the first 6
tasks of `terminal-bench-sample@2.0`, three at a time. Add `--n-attempts 3`
to repeat each one. Every other argument goes straight to `harbor run`.

## Run on Harbor Hub

1. **Store your key** under Hub's secrets, for example `OLLAMA_CLOUD_KEY` or
   `OPENAI_API_KEY`.
2. **Add the agent.** In **Add agent**, choose **Custom GitHub agent**:

   | Field | Value |
   | --- | --- |
   | Repository | `sks/genie-harbor` |
   | Branch, tag or commit | `main`, or a commit SHA for a reproducible run |
   | Source directory | `.` |
   | Manifest path | `harbor-agent.json` |
   | Model | `<provider>/<model>`, for example `ollama/glm-5.3-flash` |
   | Options → secrets | The key from step 1, with the same name |
   | Extra allowed hosts | `releases.stackgen.com`, `raw.githubusercontent.com` and your model API's host (`ollama.com`, `api.openai.com`, …) |

   The launcher downloads Genie when the trial starts. If either release
   host is blocked, the trial fails before Genie runs.
3. **Pick tasks and launch.**

The same agent as a submitted job config:

```json
{
  "credential_mode": "direct",
  "agents": [{
    "name": "acp",
    "source": {"type": "github", "repo": "sks/genie-harbor", "path": ".", "manifest": "harbor-agent.json"},
    "model_name": "ollama/glm-5.3-flash",
    "secrets": [{"name": "OLLAMA_CLOUD_KEY", "tag": "default", "as": "OLLAMA_CLOUD_KEY"}]
  }]
}
```

Use `direct` credentials for providers Hub's gateway doesn't proxy, such as
Ollama Cloud.

## Models and keys

Harbor passes the model name (`-m <provider>/<model>`) to the agent. The
launcher maps it onto the env vars Genie reads:

| You set | Model name | Genie gets |
| --- | --- | --- |
| `OLLAMA_CLOUD_KEY` | `ollama/<model>` | `OLLAMA_AGENT_MODEL=<model>`; the endpoint defaults to `https://ollama.com/v1` |
| `OPENAI_API_KEY` (+ `OPENAI_BASE_URL` for a compatible endpoint) | `openai/<model>` | `OPENAI_MODEL=<model>` |
| `ANTHROPIC_API_KEY` | `anthropic/<model>` | `ANTHROPIC_MODEL=<model>` |
| `GEMINI_API_KEY` | `gemini/<model>` | `GOOGLE_MODEL=<model>` |
| Hub gateway (`HOSTED_INFERENCE_URL`, `HOSTED_INFERENCE_TOKEN`) | `<provider>/<model>` | `OPENAI_BASE_URL`, `OPENAI_API_KEY`, `OPENAI_MODEL=<provider>/<model>` |

The launcher never overwrites a variable you set yourself.

## Choosing the Genie build

| Variable | Effect |
| --- | --- |
| *(none)* | Latest release: the `version` line of [`genie.rb`](https://github.com/stackgenhq/homebrew-stackgen/blob/main/genie.rb) |
| `GENIE_VERSION=0.1.21` | That release. The launcher skips the formula lookup. |
| `GENIE_ARCHIVE_URL` + `GENIE_ARCHIVE_SHA256` | A specific `tar.gz` with a top-level `genie` binary, for example an unreleased build. HTTPS only, except plain HTTP to `localhost` or `host.docker.internal` for local tests. |

To test a local Genie build, follow these steps. Serve it on loopback only,
which keeps it off your network; Docker Desktop and colima route
`host.docker.internal` to it.

```bash
CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -o /tmp/genie-dev/genie .   # in the Genie checkout
tar -C /tmp/genie-dev -czf /tmp/genie-dev/genie.tar.gz genie
(cd /tmp/genie-dev && python3 -m http.server 8765 --bind 127.0.0.1 &)
GENIE_ARCHIVE_URL=http://host.docker.internal:8765/genie.tar.gz \
GENIE_ARCHIVE_SHA256=$(shasum -a 256 /tmp/genie-dev/genie.tar.gz | cut -d' ' -f1) \
./run-local.sh -i sqlite-with-gcov
```

## How it works

1. Harbor copies this repository into the task container, runs `uv sync`,
   and starts `python -m genie_harbor` (see `harbor-agent.json`).
2. The launcher resolves the build (above) and downloads the archive. It
   checks the archive's sha256 against the release's `checksums.txt`, or
   against `GENIE_ARCHIVE_SHA256`. On a mismatch it stops before running
   anything.
3. It extracts only the `genie` file into `$GENIE_HARBOR_CACHE`, or
   `~/.cache/genie-harbor` if that is unset.
4. It execs `genie acp` with the mapped env. Harbor creates an ACP session
   in the task's working directory, sets the model, and sends the task.
   Genie's ACP auto mode approves tool calls, so the trial runs unattended.

The launcher writes only to stderr, because stdout is the ACP channel. It
has no Python dependencies.

## Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `cannot import name 'text_block' from 'acp'` | Harbor installs its runner's ACP SDK unpinned, and 1.0 removed `text_block`. Use `run-local.sh`, which runs `acp_pinned_agent:AcpPinned` (SDK `<1`), instead of `-a acp`. |
| Setup fails with `apt-get` 404s before the agent starts | Harbor's `apt-get install` also upgraded packages the image already had, from a mirror that no longer served them. `AcpPinned` (used by `run-local.sh`) installs with `--no-upgrade`. |
| `No reward file found` and empty `verifier/` | The jobs folder is outside what Docker shares (colima shares only your home directory). Keep `JOBS_DIR` under your home directory. |
| `repo_url must not contain embedded credentials` | Harbor rejects `ssh://git@...`. Use the `https://` URL. |
| Download error on Hub before Genie starts | Add `releases.stackgen.com` and `raw.githubusercontent.com` to **Extra allowed hosts**. |
| `set_model_error` in `agent/acp-summary.json` | The model name doesn't match a model Genie configured from your keys. Check the provider prefix and key (see [Models and keys](#models-and-keys)). |

## Develop

```bash
python3 -m unittest test_genie_harbor
```

The tests fake every download, so they need no network access.
