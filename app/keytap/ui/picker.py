"""The login picker: search the vault, then type or copy what's chosen."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QCheckBox, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QPushButton,
                               QStyle, QStyledItemDelegate)

from ..matching import HINT, JUST, LINKED, PAGE, SITE, URI, main_site, saved_for, search_site, site_word
from . import icons, theme
from .card import Card
from .suitebloom import Blossom

ROW_HEIGHT = 46
VISIBLE_ROWS = 7
MAX_ROWS = 300
_TAGS = {JUST: 'Just used', LINKED: 'Always', URI: 'Matches', PAGE: 'Matches', SITE: 'Same site',
         HINT: 'Suggested'}

# (action, menu label, shortcut) - the shortcuts work while the search box has the keyboard.
ACTIONS = (
    ('all', 'Type it all', 'Return'),
    ('username', 'Type the username', 'Ctrl+U'),
    ('password', 'Type the password', 'Ctrl+P'),
    ('totp', 'Type the verification code', 'Ctrl+T'),
    (None, None, None),
    ('copy_username', 'Copy the username', 'Ctrl+Shift+U'),
    ('copy_password', 'Copy the password', 'Ctrl+Shift+C'),
    ('copy_totp', 'Copy the verification code', 'Ctrl+Shift+T'),
)


class _Delegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(0, ROW_HEIGHT)          # as wide as the list is now (vault_window._ItemDelegate)

    def paint(self, painter, option, index):
        with theme.mode_of(option.widget):
            self._paint(painter, option, index)

    def _paint(self, painter, option, index):
        login, strength = index.data(Qt.UserRole)
        c = theme.colors()
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)
        rect = QRect(option.rect).adjusted(0, 1, -2, -1)
        painter.save()
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        if selected or hovered:
            painter.setPen(Qt.NoPen)
            painter.setBrush(c.selected if selected else c.hover)
            painter.drawRoundedRect(rect, 8, 8)
        text, dim = (c.selected_text, c.selected_text) if selected else (c.text, c.dim)

        right = rect.right() - 10
        tag = _TAGS.get(strength, '')
        if tag:
            painter.setFont(theme.font(8, QFont.DemiBold))
            width = QFontMetrics(painter.font()).horizontalAdvance(tag) + 14
            chip = QRect(right - width, rect.center().y() - 10, width, 20)
            painter.setPen(Qt.NoPen)
            painter.setBrush(c.chip if not selected else QColor(255, 255, 255, 50))
            painter.drawRoundedRect(chip, 10, 10)
            painter.setPen(text)
            painter.drawText(chip, Qt.AlignCenter, tag)
            right = chip.left() - 8
        if login.reprompt:
            painter.drawPixmap(right - 16, rect.center().y() - 8, icons.glyph('lock', dim, 16, 1.8))
            right -= 22

        left = rect.left() + 12
        width = max(20, right - left)
        painter.setFont(theme.font(9.75, QFont.DemiBold))
        painter.setPen(text)
        name = QFontMetrics(painter.font()).elidedText(login.name, Qt.ElideRight, width)
        theme.draw_line(painter, QRect(left, rect.top() + 5, width, 19), Qt.AlignVCenter, name)
        painter.setFont(theme.font(9))
        painter.setPen(dim)
        detail = login.username or ('no username' if login.password else 'no username or password')
        detail = QFontMetrics(painter.font()).elidedText(detail, Qt.ElideRight, width)
        theme.draw_line(painter, QRect(left, rect.top() + 23, width, 17), Qt.AlignVCenter, detail)
        painter.restore()


class Picker(Card):
    """chosen(login, action, remember) - action is one of ACTIONS' names; remember is '' (no),
    'login' (always this login) or 'site' (any login for its website)."""
    chosen = Signal(object, str, str)
    new_login = Signal()          # a login for this program or page is to be made instead

    def __init__(self, logins, matches, target_label: str, remember_label: str = '', site_choice: bool = False):
        super().__init__(460)
        self._logins = sorted(logins, key=lambda l: (not l.favorite, l.name.lower(), l.username.lower()))
        self._matches = matches
        self._strength = {m.login.id: m.strength for m in matches}
        self._done = False
        self._menu_open = False
        self.header('Choose a login', f'to fill {target_label}' if target_label else '')

        self.search = QLineEdit()
        self.search.setPlaceholderText('Search your vault')
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._refill)
        self.search.installEventFilter(self)
        self.body.addWidget(self.search)

        self.list = QListWidget()
        self.list.setItemDelegate(_Delegate(self.list))
        self.list.setMouseTracking(True)
        self.list.setFixedHeight(ROW_HEIGHT * VISIBLE_ROWS + 4)
        self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setResizeMode(QListWidget.Adjust)
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.itemDoubleClicked.connect(lambda item: self._choose('all'))
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        self.body.addWidget(self.list)

        self.empty = theme.Label()
        self.empty.setProperty('role', 'dim')
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.hide()
        self.body.addWidget(self.empty)

        self.remember = QCheckBox(f'{remember_label}  (Alt+A)' if remember_label else '')
        self.remember.setVisible(bool(remember_label))
        self.remember.setFocusPolicy(Qt.NoFocus)
        self.body.addWidget(self.remember)
        if remember_label:
            QShortcut(QKeySequence('Alt+A'), self, activated=self.remember.toggle)
        # Or every login for the chosen one's website - other accounts there too.
        self._site_choice = bool(remember_label) and site_choice
        self.whole_site = QCheckBox()
        self.whole_site.setFocusPolicy(Qt.NoFocus)
        self.whole_site.setVisible(False)
        self.whole_site.toggled.connect(lambda on: on and self.remember.setChecked(True))
        self.remember.toggled.connect(lambda on: on or self.whole_site.setChecked(False))
        self.body.addWidget(self.whole_site)
        if self._site_choice:
            QShortcut(QKeySequence('Alt+W'), self,
                      activated=lambda: not self.whole_site.isHidden() and self.whole_site.toggle())

        hint = theme.Label('Enter types it all  ·  Ctrl+U username  ·  Ctrl+P password  ·  Ctrl+T code\n'
                      'Right-click a login to copy from it instead')
        hint.setProperty('role', 'dim')
        hint.setFont(theme.font(9))
        hint.setWordWrap(True)
        self.body.addWidget(hint)
        self.new_button = QPushButton(f'New login for {target_label}  (Ctrl+N)' if target_label else 'New login  (Ctrl+N)')
        self.mode_changed()
        self.new_button.setFocusPolicy(Qt.NoFocus)
        self.new_button.setCursor(Qt.PointingHandCursor)
        self.new_button.clicked.connect(self._new)
        self.body.addWidget(self.new_button)
        QShortcut(QKeySequence('Ctrl+N'), self, activated=self._new)

        for action, _, keys in ACTIONS:
            if action and keys != 'Return':
                QShortcut(QKeySequence(keys), self, activated=lambda a=action: self._choose(a))
        self.blossom = Blossom(self, theme.BLOSSOM, corner=(1, 1), strength=(0.95, 0.62), bed=False,
                               under=(0.6, 0.36))
        self._suite_read = theme.FLOWER_READ        # its glass, a little thicker for it
        self.list.currentItemChanged.connect(lambda *_: self._show_site())
        self._refill()
        self._show_site()

    def mode_changed(self) -> None:
        """The card went light or dark (theme.frost's own_mode): its icon is coloured to match."""
        with theme.mode_of(self):
            self.new_button.setIcon(QIcon(icons.glyph('plus', theme.colors().text, 16, 1.8)))

    # ------------------------------------------------------------------ the list

    def _rows(self, query: str):
        words = query.lower().split()
        if not words:
            suggested = [m.login for m in self._matches]
            ids = {login.id for login in suggested}
            return suggested + [login for login in self._logins if login.id not in ids]

        # A website's name ("gmail.com") finds the logins saved for that website, not every
        # username at gmail.com.
        sites = {word: search_site(word) for word in words}

        def hit(login) -> bool:
            named = ' '.join((login.name, *login.uris)).lower()
            haystack = f'{named} {login.username.lower()}'
            return all(saved_for(login, sites[word]) or word in named or site_word(word, login.name)
                       if sites[word] else word in haystack for word in words)
        suggested = [m.login for m in self._matches if hit(m.login)]
        ids = {login.id for login in suggested}
        return suggested + [login for login in self._logins if login.id not in ids and hit(login)]

    def _refill(self) -> None:
        self.list.clear()
        rows = self._rows(self.search.text())[:MAX_ROWS]
        for login in rows:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, (login, self._strength.get(login.id, '')))
            item.setData(Qt.AccessibleTextRole, f'{login.name} {login.username}')
            self.list.addItem(item)
        if rows:
            self.list.setCurrentRow(0)
        self.list.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        if not rows:
            query = self.search.text().strip()
            self.empty.setText(f'Nothing in your vault matches “{query}”' if query
                               else 'Your vault has no logins yet')
            self.empty.setFixedHeight(ROW_HEIGHT * VISIBLE_ROWS + 4)

    def current(self):
        item = self.list.currentItem()
        return item.data(Qt.UserRole)[0] if item else None

    def _show_site(self) -> None:
        login = self.current()
        site = main_site(login) if self._site_choice and login is not None else ''
        self.whole_site.setText(f'Any login for {site}, not only this one  (Alt+W)')
        self.whole_site.setVisible(bool(site))

    # ------------------------------------------------------------------ choosing

    def _choose(self, action: str) -> None:
        login = self.current()
        if login is None or self._done:
            return
        self._done = True
        remember = '' if self.remember.isHidden() or not self.remember.isChecked() else \
            'site' if not self.whole_site.isHidden() and self.whole_site.isChecked() else 'login'
        self.hide()
        self.chosen.emit(login, action, remember)
        self.close()

    def _new(self) -> None:
        if self._done:
            return
        self._done = True
        self.hide()
        self.new_login.emit()
        self.close()

    def _menu(self, pos) -> None:
        item = self.list.itemAt(pos)
        if item is None:
            return
        self.list.setCurrentItem(item)
        login = self.current()
        menu = QMenu(self)
        for action, label, keys in ACTIONS:
            if action is None:
                menu.addSeparator()
                continue
            entry = menu.addAction(label, lambda a=action: self._choose(a))
            entry.setShortcut(QKeySequence(keys))
            if action.endswith('totp') and not login.totp:
                entry.setEnabled(False)
            if action.endswith('username') and not login.username:
                entry.setEnabled(False)
            if action.endswith('password') and not login.password:
                entry.setEnabled(False)
        self._menu_open = True
        try:
            menu.exec(self.list.viewport().mapToGlobal(pos))
        finally:
            self._menu_open = False
            menu.deleteLater()

    def eventFilter(self, watched, event):
        if watched is self.search and event.type() == QEvent.KeyPress:
            key = event.key()
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self._choose('all')
                return True
            if key in (Qt.Key_Up, Qt.Key_Down, Qt.Key_PageUp, Qt.Key_PageDown):
                step = {Qt.Key_Up: -1, Qt.Key_Down: 1, Qt.Key_PageUp: -VISIBLE_ROWS,
                        Qt.Key_PageDown: VISIBLE_ROWS}[key]
                row = max(0, min(self.list.count() - 1, self.list.currentRow() + step))
                self.list.setCurrentRow(row)
                return True
        return super().eventFilter(watched, event)

    def changeEvent(self, event):
        # Clicking anywhere else dismisses the picker, as a menu would.
        if event.type() == QEvent.ActivationChange and not self.isActiveWindow() and self.isVisible():
            if not self._done and not self._menu_open:
                self.close()
        super().changeEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self.search.setFocus()
