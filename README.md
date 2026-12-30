# OMNIS — Full-Control Silent Desktop AI Co-Pilot

**OMNIS** is a real-time, voice-and-text desktop AI co-pilot for Windows inspired by OpenAI Skydive. It streams your screen continuously over a persistent **Gemini Live API** WebSocket, understands **English** and **Hinglish (mixed Hindi + English)** voice commands, and operates your computer through a **custom 60 FPS on-screen cursor** and **silent visual reply cards**—never talking over speakers.

---

## Key Features

- **100% Silent Visual-First Output:** Connects to `gemini-live-1` (`v1alpha` `BidiGenerateContent`) with `response_modalities=["AUDIO"]`, discards incoming PCM audio locally, and communicates exclusively via crisp, click-through floating text cards (`show_message`), highlights, and arrows (`output_audio_transcription` shown as a subtle backup caption).
- **Hinglish & English Voice + Live Toggle:** Understands mixed Hinglish (*"OMNIS YouTube kholo"*, *"awaz kam karo"*, *"thoda niche scroll karo"*) and English automatically. Switch reply language on the fly between **EN** (English) and **HI** (Romanized Hinglish).
- **Always-Ready Voice Listening:** Responds directly to your voice commands without requiring a wake word (optional wake-word gate can be enabled via `WAKE_WORD_ENABLED=true` in `.env`).
- **Custom 60 FPS OMNIS Cursor:** Glides smoothly with cubic ease-out and click ripples on a transparent click-through overlay, posting clicks/drags directly to the target window without moving your inbuilt Windows cursor.
- **2-Stage Precision Visual Grounding:** Uses `gemini-3.5-flash-lite` (`thinking_level="MINIMAL"`) alongside an in-memory `0–1000` coordinate grid to pinpoint exact UI element centers before clicking.
- **Smart Fast-Path Tools:**
  - `open_url(url)` — opens websites once with a 10s duplicate guard.
  - `youtube_search(query)` — searches YouTube directly in the active tab via URL (no clicking the search bar or `Ctrl+A` issues).
  - `open_app(app_name)` — launches apps via direct command or Windows Start Search (avoids guessing desktop icons unless asked).
  - `open_path(path)` — navigates File Explorer directly to drives/folders (`Alt+D`).
  - `window_control(action)` — Win32 `maximize`, `minimize`, `restore`, `close` with `IsIconic`/`IsZoomed` verification (`focus_window` preserves maximized windows).
  - `scroll_screen` / `set_scroll_speed` / `stop_scroll` — smooth 60–100Hz Win32 wheel scrolling (repositions to screen center first) with voice-regulated speed (`slow`, `medium`, `fast`).
  - `adjust_volume` & `media_control` — system-wide volume (`up`, `down`, `mute`, `unmute`) and media playback (`play_pause`, `next`, `prev`, `stop`).
  - `open_settings_page(page)` & `maps_directions(place)` — instant Windows Settings pages (`wifi`, `bluetooth`, `display`, `sound`, `battery`, etc.) and Google Maps directions.
  - `set_text_size` — resize OMNIS on-screen reply cards live by voice (`increase`, `decrease`, `reset`, `set`).
- **Skydive UX & Polish:**
  - **Animated `OmnisOrb`:** Collapse the pill (`—`) into a draggable glowing energy orb with rotating orbital arcs that reacts live to status and mic voice level.
  - **Live Mic Pulse:** Emerald-green glow around the mic button when your voice is detected via RMS audio monitoring.
  - **Live Speed Toggle (`⚡` / `🐢`) & Latency Badge (`ms`):** Toggle Lightning vs Smooth cursor speeds and view color-coded reaction latency right on the pill.
  - **System Tray Icon:** Quick access menu (**Expand Pill**, **Minimize to Orb**, **Stop / Start**, **Quit OMNIS**).
- **Multi-Tab Browser, WhatsApp Web & Email Drafting (`browser.py`):**
  - `list_browser_tabs` / `switch_browser_tab` / `close_browser_tab` / `web_search` (supports Chrome DevTools Protocol + automatic `Ctrl+Shift+A` tab-search fallback).
  - `whatsapp_draft_message` & `whatsapp_send_confirmed` — switches to WhatsApp Web, finds the contact, types the message without sending, and pauses for explicit confirmation.
  - `draft_email` — opens a pre-filled `mailto:` draft for review without auto-sending.
- **Direct OS-Level File Mastery (`file_ops.py`):**
  - `list_dir`, `create_folder`, `copy_item`, `move_item`, `rename_item`, `search_files`, `organize_folder` (smart batch-categorization), `open_file`, and `delete_item` (requires explicit `confirm=True` guardrail).
- **Dual-Brain Reasoning Planner (`planner.py`):**
  - `plan_and_execute(goal)` delegates complex/multi-step tasks to **`gemini-3.5-flash-lite`** (with `gemini-4-hydrogen` fallback), breaks them into ordered tool steps with live on-screen progress cards, and pauses safely at confirmation gates.
- **Built-In Countdown Timers (`timers.py`):**
  - `set_timer`, `list_timers`, and `cancel_timer` run non-blocking background timers with visual overlay alerts and Windows tray balloon notifications.
- **Canvas Drawing Engine (`drawing.py`):**
  - `draw_shape` draws smoothly in MS Paint, JS Paint, Excalidraw, or any canvas app using real mouse drags—supports presets (`smiley`, `house`, `sun`, `star`, `heart`, `stick_figure`), shapes (`circle`, `ellipse`, `rectangle`, `triangle`, `line`), and custom freehand `polyline` points.
- **Runtime Logging:** Logs tool calls, timings, and errors to `omnis.log` (gitignored, no screen frames or audio).
- **Privacy Shield & Human-First Safety:**
  - Auto-withholds screen frames whenever sensitive window titles are focused (e.g., `password`, `bitwarden`, `incognito`, `bank`, `checkout`, `.env`), plus a one-click `👁` / `🔒` **Privacy Shield** button on the pill.
  - Screen frames and mic audio are streamed strictly in memory and never saved to disk.
  - `pyautogui.FAILSAFE = True`, **double-`Esc`**, `Ctrl + Space`, physical mouse/key takeover pause, Desktop `Alt+F4` protection, and **Stop / Start** + **Quit (`×`)** pill controls.

---

## Project Structure

```text
OMNIS/
├── omnis/
│   ├── __init__.py
│   ├── main.py          # Qt overlay, draggable floating pill, and asyncio loop
│   ├── live_client.py   # Persistent Gemini Live WebSocket, wake-word gate, & turn guards
│   ├── grounding.py     # gemini-3.5-flash-lite precision UI coordinate grounder
│   ├── screen.py        # Adaptive JPEG screen capture (mss) + in-memory 0-1000 grid
│   ├── audio.py         # 16kHz mono PCM mic capture (20ms chunks, zero speaker output)
│   ├── executor.py      # Custom cursor, smooth scrolling, Win32 window/app/volume tools
│   ├── browser.py       # Multi-tab browser control, WhatsApp Web & email drafting
│   ├── file_ops.py      # Direct OS file operations & batch folder organizer
│   ├── planner.py       # Dual-Brain TaskPlanner (gemini-3.5-flash-lite / gemini-4-hydrogen)
│   ├── timers.py        # Background countdown timers with visual & tray alerts
│   ├── drawing.py       # Smooth canvas drawing engine (MS Paint, JS Paint, etc.)
│   ├── overlay.py       # Transparent click-through PySide6 overlay & dismissible cards
│   ├── tools.py         # Gemini Live FunctionDeclarations & async ToolDispatcher
│   ├── privacy.py       # Sensitive window & manual Privacy Shield guard
│   ├── latency.py       # End-to-end reaction latency tracker
│   ├── benchmark.py     # Phase 4 local subsystem latency benchmark suite
│   └── config.py        # .env loader & dynamic English/Hinglish system instructions
├── tests/
│   ├── test_phase1.py   # Phase 1 unit tests (pytest)
│   ├── test_phase2.py   # Phase 2 unit tests (file_ops, browser, WhatsApp, email)
│   ├── test_phase4.py   # Phase 4 tests (latency stats, grid cache, workflows, helpers)
│   ├── test_drawing.py  # Canvas drawing engine tests
│   └── test_planner_and_timers.py  # TaskPlanner & TimerManager tests
├── Launch OMNIS.bat     # One-click silent desktop launcher (pythonw.exe)
├── LICENSE              # MIT License
├── .env.example         # Environment variable template
├── requirements.txt     # Python dependencies
└── omnis_project_specification.md
```

---

## Quick Start (Windows)

### 1. Create Virtual Environment & Install Dependencies
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2. Configure Environment
Copy `.env.example` to `.env` and add your Google AI Studio API key:
```powershell
Copy-Item .env.example .env
```
Edit `.env`:
```env
GEMINI_API_KEY=your_google_ai_studio_api_key_here
LIVE_MODEL=gemini-live-1
FALLBACK_MODEL=gemini-4-live
RESPONSE_LANGUAGE=english
TYPING_LANGUAGE=auto
SPEED_MODE=lightning
WAKE_WORD_ENABLED=false
```

### 3. Launch OMNIS
- **One-click:** Double-click `Launch OMNIS.bat`
- **Or via terminal:**
  ```powershell
  .\.venv\Scripts\pythonw.exe -m omnis.main
  ```

---

## Controls & Shortcuts

| Control / Shortcut | Action |
| :--- | :--- |
| **Text box + `Enter`** | Send a typed command mid-session (bypasses wake word) |
| **Mic button / `Ctrl + D`** | Mute / unmute microphone |
| **`👁` / `🔒` button** | Toggle manual Privacy Shield (hides screen from AI) |
| **`EN` / `HI` button** | Switch on-screen reply language (English / Romanized Hinglish) |
| **`⚡` / `🐢` button** | Toggle Lightning vs Smooth cursor speed |
| **`—` button** | Minimize pill into the animated draggable `OmnisOrb` |
| **`Stop` / `Start` button** | Pause or resume OMNIS & clear annotations |
| **`×` button** | Cleanly close and exit OMNIS |
| **Double-tap `Esc`** | Emergency stop & clear overlay |
| **`Ctrl + Space`** | Global toggle stop / resume |

---

## Running Tests & Benchmarks

```powershell
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe -m omnis.benchmark
```

---

## License

This project is licensed under the [MIT License](LICENSE).
