# Project Specification: OMNIS — Full-Control Desktop AI Co-Pilot

## 1. Project Vision

Build **OMNIS**, a lightning-fast, silent, real-time desktop AI co-pilot inspired by **OpenAI Skydive**. OMNIS watches my screen continuously via a live video stream, always understands my voice in **Hinglish (mixed Hindi + English)** or **English**, and takes full control of my computer—operating desktop software, managing files, navigating multiple browser tabs (including messaging friends on **WhatsApp Web**), and drafting emails.

By default, OMNIS is **100% silent**—it never talks over speakers and communicates exclusively through crisp, customizable **on-screen text cards, arrows, and highlights**, matching Skydive's fast visual workflow.

---

## 2. AI Backend & Model Strategy (Free Tier First)

* **Primary Real-Time Model:** Google AI Studio **Gemini Live API** using **`gemini-live-1`** (Free Tier, `BidiGenerateContent` WebSocket) for continuous live audio input + 1 FPS screen streaming + mid-session text + tool calling in a single connection.
* **Configurable Fallback:** Keep **`gemini-4-live`** configurable in `.env` (for testing Indian accent tuning or Proactive Video features later).
* **Do NOT use `gemini-live-duplex-1`** as primary because it is English-optimized and weaker for Hinglish.
* **Optional Future Mode Flag:** Keep `MODE=live_silent` in `.env` so a pure text pipeline (`gemini-transcribe-live-1` + `gemini-4-hydrogen`) can be swapped in later if desired.
* **Speed Setting:** Omit `thinking_level` or set it to **`MINIMAL`** for fastest response times; use non-blocking tool calls where supported.
* **Free-Tier Privacy Reminder:** Since Free Tier API data may be used to improve provider models, keep passwords, banking tabs, and private chats off-screen during testing.

---

## 3. Silent On-Screen Output (Zero Audio Playback)

* **No Speaker Output:** Do **not** initialize or play audio through speakers (`AUDIO_OUTPUT=silent` by default).
* **Important Gemini Live API Rule:** Native audio Live models require `response_modalities=["AUDIO"]`. Keep that setting on the WebSocket, **discard all incoming PCM audio chunks locally**, and never play them.
* **Primary Visual Reply Tool (`show_message`):**
  * Add a tool: `show_message(text, x=None, y=None, duration_sec=6, bg_color="#111827", text_color="#FFFFFF")`.
  * Renders a sleek, readable, click-through floating text card anchored near `(x, y)` when pointing at something, or docked right under the floating pill for general replies.
  * Let the user ask OMNIS to customize `bg_color` and `text_color` on the fly.
* **Backup Live Captions:** Enable `output_audio_transcription` and display it subtly inside the floating pill as a backup in case the model responds directly instead of calling `show_message`.
* **Live Mic Input Captions:** Enable `input_audio_transcription` (omitting `language_codes` for auto-detection) and display a subtle line on the floating pill showing what OMNIS heard from the mic so Hinglish commands can be verified instantly.

---

## 4. Language & Hinglish Configuration

Keep **what I speak** and **what OMNIS writes** as separate settings:

* **Voice Input (Always On):** Automatically understands mixed **Hinglish** (e.g., *"khol do"*, *"band karo"*, *"bhej do"*, *"copy karo"*, *"ye wala click karo"*) and plain **English** with no manual toggling required.
* **`RESPONSE_LANGUAGE` (`.env` + Live Toggle in Floating Pill):**
  * **`"english"`:** Replies on screen in short, crisp, natural English.
  * **`"hinglish"`:** Replies on screen in short, crisp, **Romanized Hinglish** (English alphabet ONLY—never Devanagari script unless explicitly asked).
  * *Instant Switching:* Save changes to local config and apply mid-session using `send_context_update(system_instruction=...)` **only** when the user actually flips the toggle (with a clean reconnect fallback if the active endpoint rejects mid-session updates).
* **`TYPING_LANGUAGE` (`"auto"` | `"english"` | `"hinglish"`, default `"auto"`):**
  * When I dictate a casual WhatsApp message in Hinglish, type it in **Romanized Hinglish** even if `RESPONSE_LANGUAGE` is set to `"english"`.
  * Keep professional emails and formal writing clean in English unless specified otherwise.
* **Tool Calls Always Clean:** Keep all function-call arguments (file paths, hotkeys, URLs, search queries, code) in clean English regardless of language settings.

---

## 5. Lightning-Fast Speed & Low-Latency Requirements

Speed is a top priority. Engineer OMNIS around these optimizations:

* **Continuous Persistent Connection:** Always-open bidirectional WebSocket (no reconnecting or cold-starting per command).
* **Sub-Second First Action:** Begin acting (moving cursor, switching tabs, or showing status) in a fraction of a second—starting step 1 while I finish speaking whenever intent is clear.
* **Adaptive Screen Capture:** Stream downscaled, lightweight frames (1 FPS baseline JPEG, bumping FPS briefly when motion/actions occur and throttling when idle).
* **Parallel & Non-Blocking Loops:** Run mic capture, screen capture, AI streaming, overlay rendering, and OS input execution concurrently—never block the live stream while clicking, typing, or running file operations.
* **Zero Artificial Delays:** Remove unnecessary `sleep` pauses in **Lightning/Max Speed** mode. Prefer instant keyboard shortcuts (`Ctrl + T`, `Ctrl + L`, `Alt + Tab`) and direct OS/file commands over slow visual clicking whenever faster.
* **Latency Logging:** Log end-to-end reaction time (command received → first action executed) during development to spot and eliminate bottlenecks.

---

## 6. Core OpenAI Skydive Features to Replicate

* **Live Video Vision:** Continuous screen stream so OMNIS sees animations, loading states, and its own cursor moving in real time.
* **Mid-Session Voice & Text Switching:** Switch freely between talking and typing inside the same session (via shortcut like `Ctrl + D` or the pill text box).
* **Live Steering & Interruptions:** Interrupt or redirect OMNIS mid-task (e.g., *"Nahi, chhota likho aur Rahul ko bhejo"*) without restarting.
* **Dual Mode — Action vs. Guidance:**
  * *Action Mode:* Visible AI cursor clicks, types, scrolls, drags, and triggers shortcuts across any app.
  * *Guidance Mode:* Draws glowing circles, arrows, pointers, and floating notes on a transparent click-through overlay to show me where to click.
  * *Customizable & Dismissible Annotations:* Change colors/styles by voice, clear all drawings by command, or manually dismiss any individual drawing by clicking an `X` in its corner.
* **Minimal Draggable Floating Control Pill:** Summoned at top-center via `Ctrl + Space`, draggable to top corners, minimizable. Shows status (*Listening*, *Thinking*, *Acting*, *Paused*), live mic caption line, backup reply caption, text input box, mic mute/unmute toggle, **English / Hinglish** reply toggle, speed toggle, and prominent **Stop** button.
* **Adjustable Mouse Speed:** Slow/smooth mode (easy to watch) or **Lightning/Max Speed** (instant/zero delay).
* **Custom Instructions:** Persistent user preferences (tone, default apps, favorite shortcuts).

---

## 7. Full Computer, Browser & App Capabilities

* **Browser Tab Access & Messaging (e.g., WhatsApp Web):** See open tabs, open/close/switch tabs, search the web, and fill web forms. For tasks like *"Open WhatsApp tab and message [Name] that I'll be 10 minutes late,"* switch to WhatsApp Web, find the contact, open the chat, type the message, and **pause for confirmation before sending**.
* **Cross-Tab & Cross-App Research:** Gather info across multiple tabs and summarize/paste it into Docs, Notes, or Email.
* **Seamless Software Mastery:** Operate browsers, file explorers, document editors, spreadsheets, email clients, and creative tools using a mix of accurate visual clicking (`0–1000` normalized coordinates) and native OS keyboard shortcuts.
* **Complete File Management:** Open files, create folders, copy, move, rename, batch-organize, and search files using fast direct system-level commands under the hood (opening files visually when requested).
* **Writing & Email Drafting:** Write, rewrite, and format text in any active app or web form; draft complete emails with recipients and subject lines.

---

## 8. Safety, Privacy & Human Control (Non-Negotiable)

* **Human Input Always Wins:** Instant pause the moment I physically move my mouse or press a key.
* **Multiple Instant Stop Options:**
  * Click the **Stop** button on the floating pill.
  * Double-tap `Esc` within 1 second.
  * Press global hotkey `Ctrl + Space`.
  * `pyautogui.FAILSAFE = True` (top-left corner abort).
* **Confirmation Before Risky/External Actions:** Always pause and ask for explicit confirmation before **sending a WhatsApp message**, **sending an email**, **permanently deleting files**, **making payments/checkouts**, or **sharing sensitive info**.
* **Privacy First:** Never save live screen video or microphone audio to disk.

---

## 9. Recommended Build Phases for Antigravity

1. **Phase 1 — Core Live Loop, Silent Mode, Speed Engine & Overlay:** Set up `.venv` and `.env`, connect `gemini-live-1` (with `gemini-4-live` fallback), discard speaker audio for 100% silent mode, add `input_audio_transcription` + `output_audio_transcription`, build the transparent click-through overlay with `show_message`, highlights, and dismissible annotations, wire normalized `0–1000` mouse/keyboard tools with Lightning Speed mode, and implement the double-`Esc` kill switch.
2. **Phase 2 — Browser Tabs, WhatsApp Web & File Mastery:** Add reliable multi-tab browser control, WhatsApp Web chat search & message drafting, direct OS-level file management tools (open, copy, move, rename, search, organize), and fast keyboard-shortcut navigation.
3. **Phase 3 — Skydive Floating Pill, Language Toggle & Safety Guardrails:** Build the draggable top-center floating pill with live mic captions, backup captions, text input, mic mute, Stop button, live **English / Hinglish** reply toggle (`send_context_update`), automatic pause on physical mouse/keyboard input, and confirmation prompts before sending/deleting/paying.
4. **Phase 4 — Speed Tuning & Real-World Testing:** Benchmark and minimize end-to-end reaction latency across real Hinglish workflows—messaging on WhatsApp Web, organizing Desktop files, cross-tab research, and drafting emails—and tune frame rates, DPI scaling, and OS permissions.