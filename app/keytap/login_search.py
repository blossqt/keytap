"""Ordering and spelling suggestions for the manual picker. Never used to decide an autofill."""

from __future__ import annotations

import re

from PySide6.QtCore import QUrl

from .matching import NEVER, REGEX


def website(login) -> QUrl | None:
    """First launchable saved website. Exclude match patterns, app handlers and embedded credentials."""
    for i, uri in enumerate(login.uris):
        if i < len(login.uri_match) and login.uri_match[i] in (REGEX, NEVER):
            continue
        if not uri or '\\' in uri or any(ord(c) < 32 for c in uri):
            continue
        url = QUrl(uri if '://' in uri else 'https://' + uri, QUrl.StrictMode)
        if (url.isValid() and url.scheme() in ('http', 'https') and '.' in url.host()
                and not url.userInfo() and not url.host().lower().endswith('.exe')):
            return url
    return None


def _near(a: str, b: str) -> bool:
    """One swapped pair, missing, extra or substituted character."""
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) < len(b):
        a, b = b, a
    for i, ch in enumerate(b):
        if a[i] == ch:
            continue
        if len(a) > len(b):
            return a[i + 1:] == b[i:]
        return (a[i + 1:] == b[i + 1:] or
                (a[i:i + 2] == b[i:i + 2][::-1] and a[i + 2:] == b[i + 2:]))
    return True


class LoginIndex:
    """One sorted snapshot per unlocked vault revision. No persistent search or use history."""

    def __init__(self, logins):
        self.ordered = sorted(logins, key=lambda login: (not login.favorite, login.name.lower(),
                                                        login.username.lower()))
        self._names = None

    def similar(self, word: str) -> set[str]:
        if not word.isalpha() or not 4 <= len(word) <= 32:
            return set()
        if self._names is None:
            self._names = {}
            for login in self.ordered:
                for token in re.findall(r'[^\W\d_]+', login.name.lower()):
                    self._names.setdefault(token, set()).add(login.id)
        result = set()
        for name, ids in self._names.items():
            if _near(word, name):
                result.update(ids)
        return result
