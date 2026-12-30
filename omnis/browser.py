"""Multi-tab browser control, WhatsApp Web drafting, and email drafting for OMNIS."""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
import webbrowser
from typing import Any

import pyautogui

from omnis.executor import ActionExecutor, get_active_window_title


class BrowserController:
    """Controls browser tabs, web searches, WhatsApp Web drafting, and email drafts."""

    def __init__(self, executor: ActionExecutor, cdp_port: int = 9222) -> None:
        self.executor = executor
        self.cdp_port = cdp_port
        self._pending_whatsapp_draft: dict[str, str] | None = None

    def _cdp_get(self, endpoint: str) -> Any | None:
        """Query Chrome/Edge DevTools JSON endpoint if running with --remote-debugging-port."""
        url = f"http://127.0.0.1:{self.cdp_port}{endpoint}"
        try:
            with urllib.request.urlopen(url, timeout=0.35) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception:
            return None

    def _focus_browser_window(self) -> bool:
        for name in ("Chrome", "Edge", "Brave", "Firefox"):
            res = self.executor.focus_window(name)
            if res.get("ok"):
                return True
        return False

    def list_browser_tabs(self) -> dict[str, object]:
        """List open browser tabs via CDP if available, otherwise open browser windows."""
        tabs = self._cdp_get("/json")
        if isinstance(tabs, list):
            page_tabs = [
                {"id": t.get("id", ""), "title": t.get("title", ""), "url": t.get("url", "")}
                for t in tabs
                if t.get("type") == "page"
            ]
            return {"ok": True, "source": "cdp", "tabs": page_tabs[:30]}

        win_res = self.executor.list_open_windows()
        windows = [
            w
            for w in win_res.get("windows", [])  # type: ignore[union-attr]
            if any(b in str(w).lower() for b in ("chrome", "edge", "brave", "firefox", "whatsapp"))
        ]
        return {"ok": True, "source": "windows", "tabs": [{"title": w} for w in windows]}

    def switch_browser_tab(self, query: str) -> dict[str, object]:
        """Switch to an open browser tab matching `query` (by title or URL)."""
        self.executor._ensure_not_paused()
        q = query.strip().lower()
        if not q:
            return {"ok": False, "error": "Empty tab query"}

        tabs = self._cdp_get("/json")
        if isinstance(tabs, list):
            for t in tabs:
                if t.get("type") != "page":
                    continue
                title = str(t.get("title", "")).lower()
                url = str(t.get("url", "")).lower()
                if q in title or q in url:
                    self._focus_browser_window()
                    self._cdp_get(f"/json/activate/{t.get('id')}")
                    return {"ok": True, "switched_to": t.get("title", ""), "method": "cdp"}

        # Fallback: focus browser and use Chrome/Edge Tab Search (Ctrl+Shift+A)
        if not self._focus_browser_window():
            return {"ok": False, "error": "No open browser window found."}
        time.sleep(0.12)
        pyautogui.hotkey("ctrl", "shift", "a")
        time.sleep(0.25)
        pyautogui.write(query.strip(), interval=0.0)
        time.sleep(0.2)
        pyautogui.press("enter")
        time.sleep(0.25)
        active_title = get_active_window_title().lower()
        if q in active_title:
            return {"ok": True, "switched_to": active_title, "method": "tab_search"}
        # Dismiss Tab Search popup if no matching tab existed
        pyautogui.press("esc")
        return {"ok": False, "error": f"No open browser tab matching '{query}' found.", "method": "tab_search"}

    def close_browser_tab(self, query: str | None = None) -> dict[str, object]:
        """Close the matching (or currently active) browser tab reliably."""
        self.executor._ensure_not_paused()
        q = (query or "").strip().lower()
        if q:
            tabs = self._cdp_get("/json")
            if isinstance(tabs, list):
                for t in tabs:
                    if t.get("type") == "page" and (
                        q in str(t.get("title", "")).lower() or q in str(t.get("url", "")).lower()
                    ):
                        self._cdp_get(f"/json/close/{t.get('id')}")
                        return {"ok": True, "action": "closed_tab", "closed": t.get("title", ""), "method": "cdp"}
            self.switch_browser_tab(q)
            time.sleep(0.2)

        if not self._focus_browser_window():
            return {"ok": False, "error": "No open browser window found."}
        time.sleep(0.18)
        pyautogui.hotkey("ctrl", "w")
        return {"ok": True, "action": "closed_tab", "query": query or "active"}

    def web_search(self, query: str) -> dict[str, object]:
        """Open a new browser tab and search Google for `query`."""
        clean = query.strip()
        if not clean:
            return {"ok": False, "error": "Empty search query"}
        url = f"https://www.google.com/search?q={urllib.parse.quote_plus(clean)}"
        return self.executor.open_url(url)

    def youtube_search(self, query: str) -> dict[str, object]:
        """Search YouTube directly in the active browser tab via URL (avoids clicking/Ctrl+A issues)."""
        self.executor._ensure_not_paused()
        clean = query.strip()
        if not clean:
            return {"ok": False, "error": "Empty search query"}
        url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(clean)}"
        if self._focus_browser_window():
            time.sleep(0.15)
            pyautogui.hotkey("ctrl", "l")
            time.sleep(0.1)
            pyautogui.write(url, interval=0.0)
            pyautogui.press("enter")
            return {"ok": True, "query": clean, "url": url, "method": "current_tab"}
        return self.executor.open_url(url)

    def whatsapp_draft_message(self, contact: str, message: str) -> dict[str, object]:
        """Open WhatsApp Web, find `contact`, type `message` without sending, and ask confirmation."""
        self.executor._ensure_not_paused()
        clean_contact = contact.strip()
        clean_msg = message.strip()
        if not clean_contact or not clean_msg:
            return {"ok": False, "error": "Both contact and message are required."}

        switched = self.switch_browser_tab("WhatsApp")
        if not switched.get("ok"):
            self.executor.open_url("https://web.whatsapp.com")
            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline:
                if "whatsapp" in get_active_window_title().lower():
                    break
                time.sleep(0.4)
            if "whatsapp" not in get_active_window_title().lower():
                return {
                    "ok": False,
                    "error": "Opened WhatsApp Web, but it hasn't finished loading yet. Try drafting again once loaded.",
                }

        # Close any stale popup, then focus WhatsApp Web chat search bar (Ctrl+Alt+/)
        pyautogui.press("esc")
        time.sleep(0.2)
        pyautogui.hotkey("ctrl", "alt", "/")
        time.sleep(0.25)
        pyautogui.hotkey("ctrl", "a")
        pyautogui.press("backspace")
        pyautogui.write(clean_contact, interval=0.0)
        time.sleep(0.8)
        pyautogui.press("enter")
        time.sleep(0.4)
        pyautogui.write(clean_msg, interval=0.0)

        self._pending_whatsapp_draft = {"contact": clean_contact, "message": clean_msg}
        return {
            "ok": True,
            "drafted": True,
            "requires_confirmation": True,
            "contact": clean_contact,
            "message": clean_msg,
            "instruction": (
                f"Drafted message for {clean_contact}. Do NOT send yet—ask the user for confirmation via show_message."
            ),
        }

    def whatsapp_send_confirmed(self, confirm: bool = False) -> dict[str, object]:
        """Send the drafted WhatsApp message ONLY when `confirm=True`."""
        self.executor._ensure_not_paused()
        if not confirm:
            return {
                "ok": False,
                "requires_confirmation": True,
                "message": "Confirmation required before sending WhatsApp message.",
            }
        switched = self.switch_browser_tab("WhatsApp")
        if not switched.get("ok") and "whatsapp" not in get_active_window_title().lower():
            return {"ok": False, "error": "WhatsApp Web is not the active tab; send aborted safely."}
        time.sleep(0.15)
        pyautogui.press("enter")
        draft = self._pending_whatsapp_draft
        self._pending_whatsapp_draft = None
        return {"ok": True, "sent": True, "draft": draft}

    def draft_email(self, to: str, subject: str, body: str) -> dict[str, object]:
        """Open a pre-filled email draft via mailto: without sending (awaits user confirmation)."""
        self.executor._ensure_not_paused()
        params = urllib.parse.urlencode({"subject": subject.strip(), "body": body.strip()}, quote_via=urllib.parse.quote)
        mailto_url = f"mailto:{urllib.parse.quote(to.strip())}?{params}"
        opened = webbrowser.open(mailto_url)
        return {
            "ok": bool(opened),
            "drafted": True,
            "requires_confirmation": True,
            "to": to.strip(),
            "subject": subject.strip(),
            "message": "Email draft opened. Never auto-send; let the user review and confirm.",
        }
