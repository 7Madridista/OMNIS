"""Privacy guard for OMNIS screen streaming (in-memory only, auto-pauses on sensitive windows)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

DEFAULT_SENSITIVE_KEYWORDS = (
    "password",
    "1password",
    "bitwarden",
    "lastpass",
    "keepass",
    "incognito",
    "inprivate",
    "private browsing",
    "bank",
    "netbanking",
    "checkout",
    "payment",
    "razorpay",
    "stripe",
    "paypal",
    ".env",
    "secret",
    "credential",
)


@dataclass
class PrivacyGuard:
    """Checks whether screen frames should be withheld for privacy."""

    manual_shield: bool = False
    sensitive_keywords: tuple[str, ...] = field(default_factory=lambda: DEFAULT_SENSITIVE_KEYWORDS)

    @classmethod
    def from_env(cls) -> "PrivacyGuard":
        raw = os.getenv("PRIVACY_KEYWORDS", "").strip()
        if not raw:
            return cls()
        extra = tuple(k.strip().lower() for k in raw.split(",") if k.strip())
        return cls(sensitive_keywords=DEFAULT_SENSITIVE_KEYWORDS + extra)

    def check_window_title(self, title: str) -> tuple[bool, str]:
        """Return (should_block, reason) for a given active window title."""
        if self.manual_shield:
            return True, "Manual Privacy Shield ON"
        lower = title.lower()
        for kw in self.sensitive_keywords:
            if kw in lower:
                return True, f"Sensitive window detected ({kw})"
        return False, ""
