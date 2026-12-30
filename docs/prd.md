# PRD - podscribe

Source: grill session 2026-11-20. Glossary: `SpotifyTranscriber/CONTEXT.md` (private docs root). Decisions: `SpotifyTranscriber/docs/adr/`.

## Problem

I listen to professional podcasts on Spotify and want their content in my Obsidian vault as searchable, linkable notes. Spotify gives no export and no audio download. Copying by hand is not an option.

## Solution

`podscribe` is a CLI and background service on the Mac mini. I send an **episode link** from my laptop (via Rex or ssh). The service finds the same episode in the **show**'s public **feed**, downloads the audio, and hands it to one config-selected analyzer (`analyzer.backend` in `config.yaml`: `superwhisper`, `command` or `module`). The analyzer produces the **transcript** and, optionally, the analysis Markdown. podscribe writes an **episode note** with the transcript and, when the analyzer gives an analysis, an **analysis note** linked to it in the Personlig vault (`raw/8 - Læring/1 - Podkaster/`). Obsidian Sync brings both notes to my laptop.

## Audience

Alex, the single user on the Mac mini, and anyone who clones the public repo. All paths, hosts and the analyzer choice live in a gitignored `config.yaml` and the repo carries `config.example.yaml`. Another person plugs in a `command` or `module` analyzer of their own and sets their own vault paths without touching the code.

## User stories

1. As Alex, I run `podscribe add <episode link>` on the Mac mini, or `podscribe remote add <episode link>` from my laptop, and the job is queued.
2. As Alex, I get an **episode note** named `YY-MM-DD <Episode title>.md` (publish date) in `paths.output_dir`, flat, no subfolders; its **analysis note** is `<same stem> - Analysis.md`.
3. As Alex, the **episode note** has frontmatter (show, episode, publish date, Spotify URL, feed URL, duration, language, speech model, analyzer, transcribed_at, analysis_note), the transcript with `[hh:mm:ss]` timestamps when the analyzer reports segment times, and a link to the **analysis note**; the analysis note carries its own frontmatter and the analyzer's Markdown, and is skipped when the analyzer gives no analysis.
4. As Alex, a Spotify exclusive becomes an **unmatched episode**: no episode note, but a **failure note** in `paths.failure_notes_dir` and a macOS notification when enabled.
5. As Alex, `podscribe status` shows the queue: queued / running / done / unmatched / failed.
6. As Alex, adding the same episode link again is harmless: `add` reports `already done`, `already queued` or `already running`.
7. As Alex, two different episodes with the same date and title don't overwrite each other (` - <Show>` suffix, then a number, applied to the note pair).
8. As Alex, I choose the analyzer in `config.yaml` (`superwhisper`, `command` or `module`); podscribe calls that one backend for every episode, and an analyzer failure leaves a **failure note** instead of switching to another engine.
9. As Alex, all paths, hosts, models and analyzer settings live in `config.yaml`, which is never committed, so the repo can be public; secrets live in the macOS Keychain as service and account references.

## Implementation decisions

* **Audio source** (ADR 0001): metadata from the public Spotify episode page (meta tags, no key) -> iTunes Search API -> feed -> match by title + date -> download the enclosure. Fallback if the page breaks: Spotify Web API (second Keychain secret). Audio never comes from Spotify.
* **Analyzer backends** (ADR 0003): one config-selected backend at `analyzer.backend` in `config.yaml` runs for every episode and produces the transcript and optional analysis; there is no other transcription or text-processing stage.
  * `superwhisper` - Superwhisper Podcast mode is the default on the Mac mini. podscribe calls SuperwhisperObsidianWF at `analyzer.superwhisper.wf_path` with the Podcast mode `mode_key` (default `podcast`) and reads both results of one pass as passthrough: `rawResult` is the transcript and `llmResult` is the analysis Markdown, neither rewritten by podscribe. The mode emits no `CATEGORY:` or `FILENAME:` header lines; its analysis starts with a `---` metadata block (`title`, `podcast`, `guest`, `host`, `topics`) followed by the prompt sections.
  * `command` - any executable; podscribe replaces `{audio}` in its argv, runs it without a shell, and reads stdout as one JSON object with a required `transcript` plus optional `analysis` and `segments`.
  * `module` - `package.module:Class`; podscribe instantiates it and calls `analyze(audio, ref)`, which returns an `AnalyzerResult` or a `(transcript, analysis_or_None)` pair.
* **Segments and timestamps**: `segments` is an optional list of `{start, text}` entries; word-level entries (with `end`) are grouped into lines of about 20-40 seconds. Segment lines are rendered as `[hh:mm:ss] <text>`. When the analyzer reports no segment times, the transcript is plain paragraphs with no fabricated `00:00:00` prefix.
* **Notes**: the episode note and its analysis note are named together (`note_names()`), so a show or numbered suffix applies to both. An existing note for the same Spotify URL raises `NoteExistsError`; nothing is overwritten.
* **Episode note content**: frontmatter with show, episode, publish_date, spotify_url, feed_url, duration, language, speech_model, analyzer, transcribed_at, analysis_note when there is an analysis note, and tags when present. The transcript is rendered from the analyzer's segments with the timestamp rules above.
* **Optional analysis note**: the analysis note is written only when the analyzer returns a non-empty analysis; without an analysis the episode note has no analysis note link and no analysis note file is created. Its frontmatter carries show, episode, publish_date, spotify_url, analyzer, analyzed_at, analyzer_title, guest, host, topics and a wikilink back to the episode note. A leading YAML block from the analyzer is promoted into the frontmatter; `CATEGORY:` and `FILENAME:` header lines are stripped when present.
* **Failure reasons**: an episode link that produces no note leaves a failure note named `_Failed - <episode title>.md` in `paths.failure_notes_dir` with the episode link, show, one reason - `unmatched` (no feed match, e.g. a Spotify exclusive), `download` (fetch or audio download failed), `analyzer` (non-zero exit, timeout, import failure, invalid JSON, non-object payload, missing or empty transcript or another backend error) or `write` (vault write failed) - plus time and the last 20 lines of `paths.log_file`. When `notifications.macos` is true every failure also raises a macOS notification. Sending the link again retries it; a successful run removes the failure note.
* **Queue and service**: SQLite queue at `paths.data_dir/queue.db`; `add` enqueues and returns at once, a worker processes one job at a time (`run`, `run --once`), `status` lists jobs, `requeue` returns a finished job to the queue, and `install-service` writes the LaunchAgent plist. While a job runs and the meetings daemon holds `~/.superwhisper.lock`, Superwhisper is not called. Downloaded audio is kept for `paths.audio_keep_days` after a job finishes.
* **Remote**: `podscribe remote add` and `podscribe remote status` run on the laptop over Rex (default) or ssh, driven by the `remote` section of the laptop's `config.yaml`.
* **Secrets**: macOS Keychain only. Config holds `keychain_service` + `keychain_account`, never the value. The service runs as a LaunchAgent in the user session so it can read the login Keychain.
* **Runtime**: Python 3.13, `uv` + `pyproject.toml`; RecordingAnalyser patterns (config loader, launchd, retry handling) are copied, not imported.
* **Code location**: repo `thegostev/spotify-transcriber`, cloned into `SpotifyTranscriber/spotify-transcriber/` on the Mac mini.
* **Method**: AI Hero flow (grill -> PRD -> vertical-slice tickets -> TDD -> review). Overrides workspace Spec Kit.
* **SDLC guardrails**: commits carry 20-80 production LOC (hard fail above 80, warning below 20). Tests come first in their own `test:` commit (red, marked `xfail(strict=True)`), then the `feat`/`fix` commit makes them pass and removes the marker. `commit-msg` requires a conventional type and `LAG-###`. pytest must pass before every commit.

## Testing decisions

* Tests describe behaviour before it is built; they are the validator, not a confirmation of existing code.
* Test through public seams: CLI commands, `resolve_feed_match()`, `Analyzer.analyze(audio, ref)`, `note_names()`, `render_episode_note()` and `render_analysis_note()`. External services (Spotify page, iTunes, feeds) are faked at the HTTP boundary with recorded fixtures; unit tests never touch the network.
* Analyzer backends are tested without a real speech engine: `command` runs a script that prints the JSON contract, `module` loads a fake class, and the Superwhisper adapter runs against a fake `superwhisper_client` module instead of recorded engine output. Tests that load a real speech model or real audio are marked `slow` and skipped by default.
* Layout follows the source: `tests/unit`, `tests/integration`, `tests/contract`, fixtures in `tests/fixtures/`. Prior art: `RecordingAnalyser/tests/`.

## Out of scope (v1)

* Speaker labels (diarization) - later ticket.
* Following a show / automatic new episodes - later ticket.
* Spotify show links that queue a whole back catalogue - never.
* Spotify-exclusive audio, scraping Spotify transcripts, recording streams - never (ADR 0001).
* A built-in speech model or automatic fallback between analyzers - one backend selected in `config.yaml`; an analyzer failure leaves a failure note until the link is sent again or the backend is changed.
* Post-processing passes over the transcript, or a separate note-writing pass beyond the analyzer's own output - the analyzer returns the transcript and analysis in one run.
* More than one episode at a time - the worker processes one job at a time.

## Further notes

* Long files: Superwhisper's ElevenLabs Scribe model returned an empty transcript for file imports longer than 15 minutes on the Mac mini; the Podcast mode uses Deepgram Nova 3, which transcribed a 60-minute file (70,296 chars) and its analysis in one pass. See `docs/superwhisper-podcast-mode.md`.
* Superwhisper's `meta.json` is not a public API and can change with app versions.
* Mac mini paths (user `harald`, confirmed 2026-11-20): root `/Users/harald/Documents/Obsidian/Utvikling/1 - Code/SpotifyTranscriber`, repo `.../spotify-transcriber`, output `/Users/harald/Documents/Obsidian/Personlig/raw/8 - Læring/1 - Podkaster`. Set in `config.yaml` (gitignored).
