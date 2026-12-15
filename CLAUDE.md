# Tableside Video: handoff for Claude Code

**This is the `video-recording` branch: Tableside plus screen recording, shipped as a separate app.** The audio-only Tableside 1.0 stays on `main`, which the owner asked to keep as it was. Don't merge this branch into `main` unless the owner asks. The local folder `Tableside Video` is a git worktree of the repo in `Tableside GitHub upload`.

The two apps install side by side, so everything that identifies the app must stay different: `E.APP_NAME`, `E.APP_ID`, the exe name, the installer's `AppId`, the `Run` registry value and the keyring service. The installers stop running copies by exe name, so sharing a name would close the other app. The one shared thing is the model folder, `%LOCALAPPDATA%\Tableside\models` (`E.MODEL_DIR`), to avoid downloading the same files twice. On first run `copy_from_audio_app()` copies the audio app's settings, voices and Claude key.

Tableside is a Windows desktop app that takes meeting notes for Zoom, Teams, or any call, much like Otter. It records the PC's speaker output and microphone (no bot joins the call), transcribes offline, works out who said what, and writes the transcript plus an optional AI summary to Word and Excel. The owner (David) builds it and hands the installer to coworkers, so they need nothing installed.

- Repo: https://github.com/tycket1/Tableside (single commit `0052379`, 2026-11-04, "Initial commit")
- Built in a Claude chat session on 2026-10-21; this file hands it over to Claude Code.
- `README.txt` is the end-user guide; `README.md` is the GitHub landing page. Keep both in step with behavior changes.

## Owner preferences that apply here

- Excel output: Times New Roman 11 everywhere; no cell shading; headers in bold black font; thick outside border with dotted inside borders; all gridlines showing; negative numbers red in parentheses. `export_xlsx` follows all of these (helpers `style()` and `box()` inside it).
- Spell out "footnote"; never abbreviate it as "fn".
- File names: use spaces, never underscores, for anything a user sees.
- Write user-facing text plainly and keep it short. Users are engineers and office staff, not developers.

## Layout

| Path | What it is |
|---|---|
| `app/tableside.py` | Tk GUI: main window, dialogs, pop-ups, tray, single-instance handling, `--selftest` (about 2,330 lines) |
| `app/worker.py` | Background worker process: transcribes and summarizes meetings (`Worker._process`, `Worker._summarize`); `JobRunner` starts it from the GUI |
| `app/engine.py` | Everything that isn't GUI: transcription, speaker detection, voice memory, name guessing, trimming, summaries, Word/Excel export (about 1,600 lines) |
| `app/video.py` | Screen and window capture (own process), and building and trimming `meeting video.mp4` |
| `app/highlight.py` | The border around what's being recorded (plain Win32 windows) |
| `app/recorder.py` | WASAPI loopback and mic capture, saved as 16 kHz mono WAV |
| `app/watcher.py` | Detects a call starting (an app is using the mic); "Start with Windows" registry key |
| `app/first_names.txt` | Common US first names (SSA data, 1940+), used by name guessing |
| `app/tableside.ico`, `tableside.png`, `icon_*.png` | App icon: coral tile with two speech bubbles |
| `tableside.spec` | PyInstaller recipe (one-folder build, `dist/Tableside Video/Tableside Video.exe`) |
| `installer.iss` | Inno Setup script producing `dist/Tableside Video Setup.exe`, a per-user install with no admin rights |
| `Build Tableside Video Installer.bat` | One-click local build: installs Python 3.12 and Inno Setup through winget if missing |
| `.github/workflows/build-windows.yml` | CI: builds, runs `Tableside Video.exe --selftest`, builds the installer, uploads the `Tableside Video Setup` artifact |
| `version_info.txt` | Windows file-version resource (1.0.0) |
| `CLAUDE.md` | This handoff file |

## Running and building

```bat
:: from source on Windows (Python 3.12 has tkinter)
py -3.12 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python app\tableside.py              :: normal launch
.venv\Scripts\python app\tableside.py --background :: start hidden in the tray (what Windows startup uses)
.venv\Scripts\python app\tableside.py --selftest   :: checks bundled imports; writes %LOCALAPPDATA%\Tableside Video\selftest.txt (PASS/FAIL)

:: installer
"Build Tableside Video Installer.bat"                    :: produces dist\Tableside Video Setup.exe
```

Every push also builds the installer on GitHub Actions (Actions tab, then the latest run, then Artifacts). Artifacts need a GitHub sign-in to download, so coworkers get releases instead: pushing a tag `video-v<version>` publishes a **public** release with the installer. Only do that when the owner asks.

## Where data lives

- `Documents\Tableside Video\<YYYY-MM-DD HHMMSS Title>\` holds one folder per meeting:
  - `meeting.json` is the source of truth (see the schema below).
  - `meeting audio.wav` is the speaker output (other people). `my mic.wav` is the user's mic. Meetings recorded before 2026-11-11 use `meeting_audio.wav` and `my_mic.wav`; always use the names listed in `tracks`.
  - `meeting video.mp4` is the finished video with sound. `screen video.recording.mp4` / `screen video.part.mp4` is the picture only, before the worker has finished it.
  - `<Title YYYY-MM-DD>.docx` and `.xlsx` are regenerated from `meeting.json` by `E.export_files()`.
  - `.original_audio\` is a hidden backup made by trimming, used for "Undo trim".
- `%LOCALAPPDATA%\Tableside Video\`:
  - `settings.json` (keys: `DEFAULT_SETTINGS` in `tableside.py`; `settings_version` = 2)
  - `voices.json` holds remembered voices (name to averaged 256-d voice fingerprint)
  - In `%LOCALAPPDATA%\Tableside\` (shared with the audio app): `models\whisper\<name>\`, `models\pyannote-segmentation-3-0.onnx`, `models\wespeaker_en_voxceleb_resnet34_LM.onnx`, `models\summary-model\`
  - `tableside.log` (stdout/stderr of the frozen app), `instance.port`, `selftest.txt`
- The Claude API key is stored in Windows Credential Manager through `keyring`, service `Tableside Video`, falling back to `settings.json`.

### `meeting.json`

```jsonc
{
  "title": "...", "started": "ISO datetime", "duration": 123.4,      // seconds
  "status": "recording|queued|processing|summarizing|ready|error|interrupted",
  "options": {"video": true, "audio": true, "transcript": true, "summary": false},   // the 4 main-screen checkboxes
  "video": {"file": "meeting video.mp4", "cut": null | [s, e], "error": "shown in the banner"},
  "kept": [s, e],                         // part of the full recording left after trimming; the video matches when cut == kept
  "tracks": [{"file": "meeting audio.wav", "kind": "meeting"}, {"file": "my mic.wav", "kind": "me"}],
  "imported": true,                       // set when made by "Import recording" (track file is an absolute path; never trimmed or deleted)
  "segments": [[start, end, "S1"|"me", "text"], ...],   // speaker *keys*, not names
  "names": {"me": "David", "S1": "Bob"},                // key -> display name
  "fingerprints": {"S1": [256 floats]},                 // per-speaker voice fingerprint for this meeting
  "auto_named": ["S1"],                   // named by voice match
  "guessed": {"S2": {"name": "Alan", "score": 2.5, "from": "S1", "quote": "Alan, how's ...?"}},
  "names_confirmed": false,
  "summary": {"summary": "...", "decisions": [], "action_items": [{"owner","task","due"}], "open_questions": [],
              "basic": true, "note": "..."},           // basic/note only for the no-AI fallback
  "summary_pending": true,                // waiting for the user to name speakers first
  "untrimmed": {...}, "trimmed": {...}, "auto_trimmed": {"start": s, "end": s}, "auto_trim_seen": true,
  "docx": "file name", "xlsx": "file name", "error": "...", "audio_deleted": true
}
```

Use `E.palette_name(key, names)` to show a key; unnamed keys display as "Speaker N" and "Me". Always read and modify meetings through `E.read_meeting()` and `E.write_meeting()`, which writes atomically; `folder` is added on read and stripped on write.

## How a meeting is processed (`Worker._process` in worker.py)

1. **Auto-trim** (live recordings only, setting `auto_trim`): `E.auto_trim_bounds()` cuts more than 60 s of silence at either end before transcribing. Undoing an automatic trim triggers a full re-transcribe.
2. **Whisper**: `E.load_whisper()` uses faster-whisper on CPU with int8; the default model is `small.en`.
3. For each meeting track:
   1. `E.load_audio()`
   2. `SpeakerEngine.diarize()`: sherpa-onnx with pyannote segmentation 3.0 and WeSpeaker ResNet34 embeddings, fast clustering at `CLUSTER_THRESHOLD`.
   3. `E.tidy_turns()` merges over-split speakers by fingerprint similarity (`SAME_VOICE`) and folds blips under `TINY_TALK` into the closest voice.
   4. Transcribe with word timestamps.
   5. `E.assign_speakers()` splits Whisper lines at speaker changes, word by word.
4. **Mic track**: transcribed separately as speaker `me`. `E.remove_echo()` drops mic lines that duplicate the speaker track, which happens when the user isn't wearing headphones.
5. **Naming**, in priority order:
   1. `VoiceBook.match()` matches saved voices (cosine ≥ `VOICE_MATCH` and beating the next-closest voice by `VOICE_MARGIN`).
   2. `E.guess_names()` uses forms of address: "Alan, …?" names the next speaker, "Thanks, Bob." names the previous one, "this is Priya" names the speaker. A candidate counts only if it's a known name, a common first name, or capitalized mid-sentence.
   3. `E.ai_guess_names()` runs only for the Claude or Ollama providers. It's never used with the built-in model, which is too slow. The name must literally appear in the transcript.
6. **Write and export**: write `meeting.json`, then `E.export_files()`. If the Audio box was unticked, delete the WAVs.
7. **Summary** (if the AI summary box was ticked): `E.summarize()`. For a live recording with unnamed voices, the summary waits (`summary_pending`) until the user names or skips them.

### Summary providers (`settings.ai_provider`)

- **`local`** (the default): onnxruntime-genai runs an ONNX Phi model.
  - `E.local_model_choice()` lists `microsoft/Phi-3.5-mini-instruct-onnx` and `microsoft/Phi-4-mini-instruct-onnx` through `HfApi.model_info(files_metadata=True)` and picks the **smallest** `cpu` + `int4` folder by real byte count.
  - The download goes to `models/summary-download` (marked with `choice.txt`) and is then moved to `models/summary-model`.
  - Long transcripts are summarized in chunks of about 3,500 tokens and then combined.
  - If the model can't run, it falls back to `E.basic_summary()`, which is rule-based and makes no AI call.
- **`claude`**: plain `urllib` POST to `https://api.anthropic.com/v1/messages` (`anthropic-version: 2023-06-01`). Models are listed in `E.CLAUDE_MODELS` (Sonnet 5.5 default, Haiku 5.5, Opus 5.5).
- **`ollama`**: `http://localhost:11434/api/chat`.

## Video

- **Recording:** `V.ScreenRecorder` starts `V.capture()` in its own process at normal priority. `windows-capture` (Windows Graphics Capture) supplies pictures; `_GrabSource` (screenshots) is the fallback for whole screens. x264 through PyAV writes a *fragmented* MP4, so a killed recording is still playable up to about the last 2 s. Audio never depends on it: if video fails, the recording page says so and the audio continues.
- **Sync:** the audio recorders and the video process time from the same `t0` on `time.monotonic()`. Measured with a flash-and-beep test: within 0.1 s (one frame), before and after trimming.
- **Finishing:** `V.sync_video()` runs in the worker, first thing in `_process`, or alone as a `("video", folder, False)` job when no transcript is wanted or after a trim. It adds the sound, then cuts the video to `kept`. It only does what's missing (`V.needs_work()`), so it can be repeated after a crash. The WAVs are only deleted once a finished video exists (`Worker._audio_not_needed`).
- **`V.raw_file()` must check the "recording" name before the "part" name.** The recorder renames one to the other when it closes. Checking in the other order could miss both, and the meeting then lost its sound.
- **Trimming** always cuts from the full video kept in `.original_audio\`. If the start moved, the picture is re-encoded so the cut is exact; trimming only the end copies it.
- **Border:** `highlight.Border` draws four click-through strips, marked `WDA_EXCLUDEFROMCAPTURE` so they're in neither the video nor a screen share. If Windows can't do that, no border is drawn on a whole screen. A window's border sits just above that window, so it's hidden when another window covers it. `App._follow_borders()` moves it every 50 ms. Screenshots can't show the border, so to test it, stub `SetWindowDisplayAffinity`.
- **Preview:** pictures pass through shared memory (`V.Picture`), never the message queue, because a full queue could stop the recorder from closing. While recording, they come from the recorder itself. On the main page, `V.LivePreview` runs a separate process only while that page is visible and Video is ticked. `PreviewBox` shrinks or hides so the Start and Stop buttons always fit.
- **Don't use `minimum_update_interval`** in `windows-capture`: over Remote Desktop it dropped nearly all screen updates. `_capture()` paces the frames itself.
- `windows-capture` requires OpenCV only to save screenshots. `video.py` installs an empty `cv2` module and the spec excludes the real one.
- Rough sizes per hour, estimated from synthetic slides with and without moving webcam tiles: small 125-175 MB, standard 190-330 MB, high 265-470 MB.

## Threads and the main event loop (important)

- Tk is single-threaded. **Background threads must never touch widgets.** Hand UI work back with `App.post(kind, ...)`; `App._poll()` drains the queue every 150 ms. Use `self.app.post("call", fn)` to run any function on the Tk thread. A dialog stuck on "Reading the recording…" turned out to be a background thread calling `widget.after()`; replacing those calls with `post("call", fn)` fixed it.
- **Transcription and summaries run in a separate process**, not a thread. `App.jobs` is a `worker.JobRunner`, and `jobs.put(("process", folder, live))` or `("summary", folder, False)` sends the job along with a snapshot of the settings. The worker process (`worker.run`) runs at below-normal priority, keeps Whisper and the speaker models loaded between jobs, and sends back the same message tuples `_poll()` handles. Why: sherpa-onnx's `diarize()` holds Python's GIL for long stretches (9 s at once on a 4.5-minute test call, so roughly 2 minutes for an hour-long one). On a thread, that froze the window and starved a new recording's audio callbacks. Measured after the change: longest main-thread stall 14 ms.
  - If the worker dies (crash or out of memory), `JobRunner._recover()` fails that one meeting with a plain message, starts a new worker, and requeues the remaining jobs.
  - The worker quits by itself within 2 s if the app process is gone, and `main()` calls `jobs.stop()` after the main loop. So no orphaned `Tableside Video.exe` is left running.
  - `main()` must call `multiprocessing.freeze_support()` first: the frozen worker is `Tableside Video.exe` started again with multiprocessing arguments.
  - `worker.py` must stay free of GUI imports. Code in the worker can't touch `App` state; it reads and writes `meeting.json` and posts messages.
- The watcher thread polls `watcher.meeting_apps_in_call()` every 2 s and posts `("mics", frozenset)`, which drives `MeetingToast` (call started) and `CallEndedToast` (call ended or 10 minutes of silence).
- The tray icon runs through `pystray` (`run_detached`). Tray menu actions post `("tray", action)`.
- Single instance: a localhost TCP listener; its port is in `instance.port`. A second launch sends `show` (or `ping` for `--background`) and exits.
- `main()` ends with `os._exit(0)` so that tray and watcher threads can't keep a hidden `Tableside Video.exe` alive.

## Gotchas already hit (don't undo these)

- **`av` must stay below 19.** PyAV 19 breaks `faster_whisper.audio.decode_audio`. It's pinned in `requirements.txt`.
- **`meeting.json` is read and written by two processes.** Windows refuses to replace a file while another process reads it, so `E.save_json()` and `E.load_json()` retry for up to 3 s. Without that, a save could fail and mark a good meeting as failed. Version 1.0 on `main` doesn't have this fix.
- **Import `onnxruntime` before `sherpa_onnx`** (`SpeakerEngine.__init__`) so the two share one runtime instead of clashing.
- **The Whisper model is downloaded into Tableside's own folder** with `faster_whisper.utils.download_model(name, output_dir=...)`, not the Hugging Face cache. On Windows the cache's symlink fallback left a broken `model.bin` ("Unable to open file 'model.bin'"). `load_whisper` checks the files are there and re-downloads once if loading fails.
- **The sv-ttk theme repaints classic Tk widgets** after it loads, and it only notifies the root window. Coloured classic widgets must be registered: `PillButton.instances` and `App.dots` are repainted in `App._recolor()`.
- **Avoid emoji above U+FFFF in Tk text**; Windows Tk can't draw them. Stick to symbols like ▶ ✂ ⚙ ● ■ ☐.
- **The recorder pads gaps with silence by wall clock.** WASAPI loopback delivers no callbacks while nothing is playing, so without padding the meeting and mic tracks drift apart. `StreamRecorder` also records `last_loud` (RMS > 0.01), which the silence auto-stop uses.
- **Audio is saved as 16 kHz mono**, downsampled while streaming with `av.AudioResampler`. Raw 48 kHz stereo was about 11.5 MB/min, which the user flagged as too large. "Shrink saved recordings" in Settings converts older files.
- **The installer force-closes a running Tableside** (`PrepareToInstall` runs `taskkill`, plus `CloseApplications=force`). Before that, the tray copy blocked installs with "Setup was unable to automatically close all applications".
- **Taskbar pinning depends on the AppUserModelID** being `Tableside.MeetingNotes.Video` in both `SetCurrentProcessExplicitAppUserModelID` and the installer's shortcuts. Keep them identical.
- **The installer decides "Start with Windows"** (task `startup`, value `HKCU\...\Run\Tableside Video` set to `"...Tableside Video.exe" --background`). The app must not re-add it on its own. Settings reads the real registry state.
- **Settings migration:** at `settings_version` < 2, `ai_provider` changes from `claude` to `local` when no key is stored.

## What's been verified

Verified **in a Linux sandbox** (Xvfb, with Whisper and audio devices stubbed where needed):

- Diarization on a synthetic three-voice conversation, including recovering a deliberately seven-way over-split down to three people.
- Saved-voice matching in a second meeting (about 0.9 similarity for the same person, under 0.6 for others).
- Unit cases for name guessing.
- Word/Excel export.
- The trim editor and automatic trim with undo.
- The meeting pop-up, end-of-call countdown and silence stop.
- Shrinking old recordings.
- A PyInstaller build passing `--selftest`.

Seen working **on the owner's Windows PC**: the installer, recording, transcription, speaker separation, and mic labelling as the user's name.

**Never verified on real Windows** (most of these were written after the owner's last report):

- Mic-in-use detection from the registry (`CapabilityAccessManager\ConsentStore\microphone`; a key with `LastUsedTimeStop == 0` means in use), and therefore the "meeting started" pop-up.
- The tray icon, the silence stop, and `winsound` playback in the trim and naming dialogs.
- The 16 kHz recorder on real devices.
- The fixes for over-split speakers (owner saw 10 speakers for 4 people).
- Built-in AI model selection, size, speed and summary quality. The owner saw more than 7.4 GB downloading for Phi-4-mini before smallest-model selection was added; real Hugging Face sizes were never checked because Hugging Face was blocked in the sandbox.

Verified for video on the owner's PC (2026-12-15), with the real app window, a test window as the meeting and faked audio devices: recording, sync, trim twice, undo, the video being open in a player, video-only meetings, the recorded window closing, and the recorder being killed. **Not yet verified:** a real Zoom or Teams call with real audio devices, meetings longer than a minute, and PCs other than the owner's.

There is **no test suite in the repo**. All tests were throwaway scripts in the chat session.

## Open items / suggested next steps

1. **Smoke-test the current build on Windows.** Install over the old version, record a short call in Zoom or Teams, and confirm the pop-up, transcript, speaker count, Trim and the 16 kHz files. Check `%LOCALAPPDATA%\Tableside Video\tableside.log` for errors.
2. ~~Make Excel export follow the owner's style~~ Done 2026-11-11.
3. **Built-in AI:** confirm which model `local_model_choice()` picks and its real size, and measure summary time on the owner's laptop. If it's still several GB or slow, consider a smaller ONNX GenAI model (for example a 1.5B–3B instruct model) and keep the smallest-by-bytes rule.
4. **Tune speaker detection on real meetings** (`CLUSTER_THRESHOLD`, `SAME_VOICE`, `TINY_TALK`). The thresholds were tuned on synthetic voices only. The "People in this meeting → Apply" control in the naming dialog (`E.merge_meeting_speakers`) is the manual fallback.
5. ~~File names without underscores~~ Done 2026-11-11: new recordings are `meeting audio.wav` and `my mic.wav`. Old meetings keep their names through `tracks`.
6. **Add a real test suite** (`tests/`, pytest): engine functions run headless. For GUI tests, stub `pyaudiowpatch` and `E.load_whisper`, and on Linux run under `xvfb-run`.
7. **Split `tableside.py`** into dialogs, toasts and the main window if it keeps growing.
8. **Code signing**: installs show "Windows protected your PC" (More info → Run anyway) until the installer is signed with a certificate.

## Conventions

- Keep `engine.py` free of GUI imports so it can be tested headless.
- User-facing wording should be plain English with no jargon ("Telling the voices apart…", not "Diarizing").
- After changing behavior, update `README.txt` (user guide) and `README.md`.
- Bump `AppVersion` in `installer.iss` and `version_info.txt` together for releases.
