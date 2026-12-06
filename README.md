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
| `GENIE_ARCH=amd64` or `arm64` | Force the build's architecture. By default it matches the kernel; see [Apple Silicon](#apple-silicon-and-other-arm64-hosts). |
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

### Apple Silicon and other arm64 hosts

Terminal-Bench task images are amd64. On an arm64 machine, Docker runs them
under emulation: qemu-user on colima by default, Rosetta on Docker Desktop.
The launcher notices this (`/proc/cpuinfo` still shows the arm64 CPU) and
installs Genie's **arm64** build, which the kernel runs natively inside the
amd64 container. Only the task's own programs are emulated.

This matters. Under qemu-user, the amd64 Genie crashed with random
segmentation faults on long tasks, while the arm64 build ran clean. Set
`GENIE_ARCH=amd64` only to reproduce an amd64-specific problem.

The task's own programs still run emulated, so they are slower. Tasks
that run their own emulator are the worst case. `qemu-startup`, for
example, boots a VM with qemu's software CPU inside an already-emulated
container, which takes minutes instead of seconds and can hit the 900 s
agent timeout. Some programs can also crash under qemu-user. For example,
Python's post-install script can segfault during setup. To cut down on these:
- Use colima with Rosetta: `colima start --vm-type vz --vz-rosetta`.
- Or turn on Docker Desktop's Rosetta setting.
- Or run on an x86 machine.

### Reference run

The `main` branch of this repository, run with Genie 0.1.21 and
`ollama/glm-5.3-flash` on colima (Apple Silicon, qemu-user). The command
was `./run-local.sh -l 6 -n 4 --n-attempts 2`, with no other settings.

| Task | Passed |
| --- | --- |
| chess-best-move | 1/2 (1 timeout) |
| fix-code-vulnerability | 2/2 |
| polyglot-c-py | 2/2 |
| qemu-startup | 0/2 (timeouts: VM boot under double emulation) |
| regex-log | 2/2 |
| sqlite-with-gcov | 2/2 |

Mean was 0.750, with no Genie crashes and no setup failures. An earlier
run of the same tasks averaged 0.556, with 4 Genie crashes under qemu-user
and 3 apt setup failures. That run used the amd64 build and lacked the apt
fallback.

## How it works

1. Harbor copies this repository into the task container, runs `uv sync`,
   and starts `python -m genie_harbor` (see `harbor-agent.json`).
2. The launcher resolves the build and architecture (above) and downloads
   the archive. It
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
| Setup fails with `apt-get` 404s (`exit 100`) before the agent starts | On older Debian images, the security suite's index names packages its mirror no longer serves. `AcpPinned`, used by `run-local.sh`, installs with `--no-upgrade`. If that still fails, it retries from the release's own suite (`-t $VERSION_CODENAME`). |
| Setup fails with `Segmentation fault` in a package's post-install script | The task image is emulated by qemu-user. See [Apple Silicon](#apple-silicon-and-other-arm64-hosts). Rerun the trial, or switch to Rosetta. |
| `Connection closed` and a Go `SIGSEGV` trace in `agent/acp.txt` | An amd64 Genie ran under qemu-user. Remove `GENIE_ARCH=amd64` so the launcher picks the native arm64 build. |
| `No reward file found` and empty `verifier/` | The jobs folder is outside what Docker shares (colima shares only your home directory). Keep `JOBS_DIR` under your home directory. |
| `repo_url must not contain embedded credentials` | Harbor rejects `ssh://git@...`. Use the `https://` URL. |
| Download error on Hub before Genie starts | Add `releases.stackgen.com` and `raw.githubusercontent.com` to **Extra allowed hosts**. |
| `set_model_error` in `agent/acp-summary.json` | The model name doesn't match a model Genie configured from your keys. Check the provider prefix and key (see [Models and keys](#models-and-keys)). |

## Develop

```bash
python3 -m unittest test_genie_harbor
PYTHONPATH=. ~/.local/share/uv/tools/harbor/bin/python -m unittest test_acp_pinned_agent
```

The launcher tests fake every download, so they need no network access.
The `AcpPinned` tests need Harbor installed, and they run the patched apt
step against a fake `apt-get`. CI runs both.
