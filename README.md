# podscribe

Send a Spotify podcast episode link; one config-selected analyzer in `config.yaml` turns the episode audio into a transcript and optional analysis, written as a Markdown note in your Obsidian vault.

Audio comes from the show's public RSS feed, never from Spotify. Spotify-exclusive episodes are reported as unmatched.

Status: early development.

## Setup

```sh
uv sync
cp config.example.yaml config.yaml   # edit paths, models, Keychain references
uv run pytest
```

## Running the tests

Run `uv sync` once to install the dependencies, then `uv run pytest -q` for the suite.
The default suite runs offline: it swaps recorded responses in for the real HTTP calls.
Run `uv run pytest -q tests/unit/test_feed.py` to run one file.

## Queue and service

`podscribe add <episode link>` writes the link to a SQLite queue at `paths.data_dir/queue.db` and returns at once. A worker processes jobs one at a time, so intake never waits for an episode and Superwhisper only handles one file at a time.

```sh
uv run podscribe add https://open.spotify.com/episode/...   # queued: <url>
uv run podscribe run             # poll and process forever
uv run podscribe run --once      # drain the queued jobs and exit
uv run podscribe status          # queued / running / done / unmatched / failed
uv run podscribe requeue <link or job id>    # return a finished job to the queue
uv run podscribe requeue <link or job id> --dry-run   # print "would requeue: <target>"
uv run podscribe prune           # delete cached audio for finished jobs past paths.audio_keep_days
uv run podscribe prune --dry-run # print "would delete audio <path>" without deleting
uv run podscribe install-service --dry-run   # print the plist and target path
uv run podscribe install-service             # write ~/Library/LaunchAgents/com.podscribe.worker.plist
```

Adding the same link again is harmless: `add` prints `already done: <note path>`, `already queued` or `already running`.

`requeue` sends a done, failed or unmatched job back to the queue, matched by episode link in any share form or by job id, so the worker processes it again. A running job is refused with exit 1 on stderr (`refusing to requeue a running job: <url>`), because changing its state would let two workers race for one episode. A queued job is already where it needs to be and is left alone (`already queued: <url>`, exit 0). An unknown target prints `no such job: <target>` on stderr and exits 1. `--dry-run` only prints `would requeue: <target>` and writes nothing.

`prune` deletes cached audio files for done, failed and unmatched jobs whose finish time is older than `paths.audio_keep_days` (default 7). Audio referenced by a queued, running or still-kept job is never deleted. Each removed file is printed as a timestamped `deleted audio <path>` line; `--dry-run` prints `would delete audio <path>` instead and removes nothing. With no queue database yet, `prune` prints nothing and creates no file.

The worker logs every job start, end and failure to `paths.log_file` (default `~/.podscribe/podscribe.log`). The LaunchAgent starts the worker at login and restarts it after a crash; load it once with the `launchctl bootstrap` command that `install-service` prints. While a job runs and the meetings daemon holds `~/.superwhisper.lock`, `status` appends `waiting for Superwhisper`. On a `done` row whose recorded note file is gone, `status` appends `(note missing)` after the note path; such a job can be sent back to the queue with `requeue`. podscribe never loads or unloads the service itself.

## Use it from the laptop

`podscribe remote add` and `podscribe remote status` run on the laptop and forward to the Mac mini over Rex (default) or ssh. The target and transport come from the `remote` section of the laptop's `config.yaml`; a laptop config may hold only that section.

```sh
uv run podscribe remote add https://open.spotify.com/episode/...   # typed into the mini's session
uv run podscribe remote status                                     # read back with rex capture
uv run podscribe remote add <link> --dry-run                       # print the far-side command
bin/podscribe-remote status                                        # same, from any directory in the repo
```

Rex types the line into the session, so that session must be a shell on the Mac mini with the repo available; `remote.cwd` sets the directory, `remote.command` the program (default `python -m podscribe`), and `remote.config`, when set, is appended as `--config` after `add` or `status`. `status` is wrapped in begin/end markers (a fresh token per call) and polled with `rex capture` until that call's markers appear, so an older status in the scrollback cannot answer it. When the session or host is missing Rex exits 3 and podscribe prints the `rex session new ...` command to create the session. The episode link is quoted with `shlex`, so it always stays one argument.

With `transport: ssh`, the same line runs over `ssh <ssh_target>` and stdout carries the answer; no Rex session is needed.

## Plug your own analyzer

One config-selected component, the analyzer, turns downloaded audio into a transcript and an optional analysis. Pick a backend in `config.yaml`:

```yaml
analyzer:
  backend: command   # superwhisper | command | module
```

- `superwhisper` - default; calls the workflow at `analyzer.superwhisper.wf_path` (SuperwhisperObsidianWF) with its `mode_key`.
- `command` - any executable. podscribe runs it with `{audio}` replaced, never through a shell, and reads stdout as JSON:

  ```json
  {
    "transcript": "full text",
    "analysis": "optional Markdown",
    "segments": [{"start": 0.0, "text": "optional timed line"}]
  }
  ```

  `transcript` is required; `analysis` and `segments` are optional. A non-zero exit, timeout, invalid JSON, a non-object payload or a missing transcript fails the episode with `AnalyzerError`.
- `module` - `package.module:Class`; podscribe instantiates it and calls `analyze(audio: Path, ref: EpisodeRef)`. It may return an `AnalyzerResult` or `(transcript_text, analysis_or_None)`.

The transcript may carry timestamps as word-level `segments` (`{"start", "end", "text"}`); they are grouped into lines of about 20-40 seconds. Without timestamps the whole text becomes one untimed segment and is rendered as plain paragraphs, without a fabricated `00:00:00` prefix.

The template's `speech` and `llm` sections are legacy and optional: podscribe uses the configured `analyzer` backend for the transcript and optional analysis.

## Config keys

`config.yaml` holds these top-level keys; `config.example.yaml` carries their nested keys, comments and defaults.

- `paths` - vault output, failure notes, data dir and log file.
- `intake` - iTunes Search URL, feed match window and user agent.
- `analyzer` - one backend (`superwhisper` | `command` | `module`) and its settings.
- `speech` - optional, legacy: speech plans (`plan1`/`plan2`), superseded by the analyzer.
- `llm` - optional, legacy: Ollama cleanup and summary passes. Secrets are Keychain references only (`keychain_service` + `keychain_account`), never key values.
- `notifications` - `macos` on or off for failure alerts.
- `remote` - laptop-to-mini transport (`rex` | `ssh`) and its targets; a laptop config may hold only this section.
- `analysis` - optional name corrections (guest, host, brand, aliases) for the analysis note.

## Failure notes and notifications

An episode link that produces no note leaves a failure note in `paths.failure_notes_dir`, named `_Failed - <episode title>.md`. It records the episode link, show, reason (`unmatched`, `download`, `analyzer` or `write`), time and the last 20 lines of `paths.log_file`. Unmatched episodes never get an episode note.

When `notifications.macos` is true, every failure also raises a macOS notification. Sending a failed episode link again retries it; a successful run removes that failure note.

