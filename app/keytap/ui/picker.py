"""The login picker: search the vault, then type or copy what's chosen."""

from __future__ import annotations

from PySide6.QtCore import QAbstractListModel, QEvent, QModelIndex, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QLineEdit, QListView, QMenu, QPushButton,
                               QStyle, QStyledItemDelegate)

from ..login_search import LoginIndex, website
from ..matching import HINT, JUST, LINKED, PAGE, SITE, URI, main_site, saved_for, search_site, site_word
from . import icons, theme
from .card import Card
from .suitebloom import Blossom

ROW_HEIGHT = 46
VISIBLE_ROWS = 7
_TAGS = {JUST: 'Just used', LINKED: 'Always', URI: 'Matches', PAGE: 'Matches', SITE: 'Same site',
         HINT: 'Suggested'}

# (action, menu label, shortcut) - the shortcuts work while the search box has the keyboard.
ACTIONS = (
    ('all', 'Fill login', 'Return'),
    ('username', 'Fill username', 'Ctrl+U'),
    ('password', 'Fill password', 'Ctrl+P'),
    ('totp', 'Fill verification code', 'Ctrl+T'),
    (None, None, None),
    ('copy_username', 'Copy username', 'Ctrl+Shift+U'),
    ('copy_password', 'Copy password', 'Ctrl+Shift+C'),
    ('copy_totp', 'Copy verification code', 'Ctrl+Shift+T'),
)


class _Logins(QAbstractListModel):
    """Keep the ranked logins in Python. Only visible rows need Qt data."""

    def __init__(self, parent):
        super().__init__(parent)
        self.rows = []
        self.strength = {}
        self.folders = {}
        self.similar = False

    def replace(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self.rows):
            return None
        login = self.rows[index.row()]
        if role == Qt.UserRole:
            return login, self.strength.get(login.id, '')
        if role == Qt.AccessibleTextRole:
            folder = self.folders.get(login.folder_id, '')
            return f'{login.name} {login.username} {folder}'.strip()
        return None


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
        tag = 'Similar' if index.model().similar else _TAGS.get(strength, '')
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
        mark = icons.site_icon(login, 22, text) or icons.glyph('key', dim, 22)
        painter.drawPixmap(left, rect.center().y() - 11, mark)
        left += 34
        if login.favorite:
            painter.drawPixmap(right - 14, rect.center().y() - 7, icons.glyph('star', dim, 14))
            right -= 20
        width = max(20, right - left)
        painter.setFont(theme.font(9.75, QFont.DemiBold))
        painter.setPen(text)
        name = QFontMetrics(painter.font()).elidedText(login.name, Qt.ElideRight, width)
        theme.draw_line(painter, QRect(left, rect.top() + 5, width, 19), Qt.AlignVCenter, name)
        painter.setFont(theme.font(9))
        painter.setPen(dim)
        folder = index.model().folders.get(login.folder_id, '')
        if folder:
            metrics = QFontMetrics(painter.font())
            folder = metrics.elidedText(folder, Qt.ElideRight, width // 3)
            size = metrics.horizontalAdvance(folder)
            theme.draw_line(painter, QRect(right - size, rect.top() + 23, size, 17), Qt.AlignVCenter, folder)
            width -= size + 10
        detail = login.username or ('no username' if login.password else 'no username or password')
        detail = QFontMetrics(painter.font()).elidedText(detail, Qt.ElideMiddle, width)
        theme.draw_line(painter, QRect(left, rect.top() + 23, width, 17), Qt.AlignVCenter, detail)
        painter.restore()


class Picker(Card):
    """chosen(login, action, remember) - action is one of ACTIONS' names; remember is '' (no),
    'login' (always this login) or 'site' (any login for its website)."""
    chosen = Signal(object, str, str)
    new_login = Signal()          # a login for this program or page is to be made instead
    generator = Signal()

    def __init__(self, logins=None, matches=(), target_label: str = '', remember_label: str = '', site_choice: bool = False):
        super().__init__(460, quick=True)
        self.model = _Logins(self)
        self._index = None
        self._selected = None  # An explicit choice, distinct from the first result of a search.
        self._action_login = None
        self._done = False
        self._menu_open = False
        self.body.setSpacing(12)
        self.target = self.header('Choose a login')

        search_row = QHBoxLayout()
        search_row.setSpacing(8)
        self.search = QLineEdit()
        self.search.setAccessibleName('Search logins')
        self.search.setPlaceholderText('Search your vault')
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._refill)
        self.search.installEventFilter(self)
        search_row.addWidget(self.search, 1)
        self.new_button = QPushButton()
        self.new_button.setAccessibleName('New login')
        self.new_button.setToolTip('New login (Ctrl+N)')
        self.new_button.setFixedSize(34, 34)
        self.new_button.setStyleSheet('QPushButton { padding: 0px; }')
        self.new_button.setCursor(Qt.PointingHandCursor)
        self.new_button.clicked.connect(self._new)
        search_row.addWidget(self.new_button)
        self.body.addLayout(search_row)
        self.mode_changed()

        self.list = QListView()
        self.list.setModel(self.model)
        self.list.setAccessibleName('Logins')
        self.list.setUniformItemSizes(True)
        self.list.setEditTriggers(QListView.NoEditTriggers)
        self.list.setItemDelegate(_Delegate(self.list))
        self.list.setMouseTracking(True)
        self.list.setVerticalScrollMode(QListView.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setResizeMode(QListView.Adjust)
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.doubleClicked.connect(lambda _: self._choose('all'))
        self.list.clicked.connect(self._selected_row)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        self.body.addWidget(self.list)

        self.empty = theme.Label()
        self.empty.setProperty('role', 'dim')
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        self.empty.hide()
        self.body.addWidget(self.empty)
        self.body.addStretch(1)  # Keep search in place when the options below disappear.

        self.remember = QCheckBox()
        self.body.addWidget(self.remember)
        QShortcut(QKeySequence('Alt+A'), self,
                  activated=lambda: not self.remember.isHidden() and self.remember.toggle())
        # Or every login for the chosen one's website - other accounts there too.
        self.whole_site = QCheckBox()
        self.whole_site.setVisible(False)
        self.whole_site.toggled.connect(lambda on: on and self.remember.setChecked(True))
        self.remember.toggled.connect(lambda on: on or self.whole_site.setChecked(False))
        self.body.addWidget(self.whole_site)
        QShortcut(QKeySequence('Alt+W'), self,
                  activated=lambda: not self.whole_site.isHidden() and self.whole_site.toggle())

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.fill_button = QPushButton('Fill login')
        self.fill_button.setProperty('role', 'primary')
        self.password_button = QPushButton('Password')
        self.code_button = QPushButton('Code')
        for button, action, hint in (
                (self.fill_button, 'all', 'Fill login (Enter)'),
                (self.password_button, 'password', 'Fill password (Ctrl+P)'),
                (self.code_button, 'totp', 'Fill verification code (Ctrl+T)')):
            button.setToolTip(hint)
            button.setAccessibleName(hint)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda checked=False, a=action: self._choose(a))
            actions.addWidget(button, int(action == 'all'))
        self.more_button = QPushButton('More')
        self.more_button.setToolTip('Quick actions (Ctrl+K)')
        self.more_button.setAccessibleName('Quick actions')
        self.more_button.setCursor(Qt.PointingHandCursor)
        self.more_button.clicked.connect(self._more)
        actions.addWidget(self.more_button)
        # Reached with Tab, but a click leaves the keyboard in the search box, where Enter and the arrows work.
        for part in (self.remember, self.whole_site, self.more_button):
            part.setFocusPolicy(Qt.TabFocus)
        self.clear_button = QPushButton('Clear search')
        self.clear_button.clicked.connect(self._clear_search)
        self.clear_button.setCursor(Qt.PointingHandCursor)
        actions.addWidget(self.clear_button)
        self.body.addLayout(actions)
        QShortcut(QKeySequence('Ctrl+N'), self, activated=self._new)
        QShortcut(QKeySequence('Ctrl+K'), self, activated=self._more)
        QShortcut(QKeySequence('Ctrl+G'), self, activated=self._generate)
        QShortcut(QKeySequence('Ctrl+O'), self, activated=lambda: self._choose('website'))

        for action, _, keys in ACTIONS:
            if action and keys != 'Return':
                QShortcut(QKeySequence(keys), self, activated=lambda a=action: self._choose(a))
        self.blossom = Blossom(self, theme.BLOSSOM, corner=(1, 1), strength=(0.95, 0.62), bed=False,
                               under=(0.6, 0.36))
        self._suite_read = theme.FLOWER_READ        # its glass, a little thicker for it
        self.list.selectionModel().currentChanged.connect(self._selected_row)
        if logins is not None:
            self.prepare(LoginIndex(logins), matches, target_label, remember_label, site_choice)

    def prepare(self, index, matches, target_label, remember_label='', site_choice=False, *, uses=None, folders=None):
        """Attach one snapshot to a fresh card. A used card is never pooled."""
        if self._index is not None:
            raise RuntimeError('This picker has already been used.')
        self._index = index
        self.model.strength = {m.login.id: m.strength for m in matches}
        self._groups = {}
        last, group = None, 0
        for match in matches:
            if match.strength != last:
                group += 1
                last = match.strength
            self._groups[match.login.id] = group
        self.model.folders = folders or {}
        self._uses = uses or {}
        self._logins = [m.login for m in matches]
        self._logins.extend(login for login in index.ordered if login.id not in self.model.strength)
        self.target.setAccessibleName(target_label)
        self.target.setText(self.target.fontMetrics().elidedText(target_label, Qt.ElideMiddle, 380))
        self.target.setVisible(bool(target_label))
        self.list.setFixedHeight(ROW_HEIGHT * min(VISIBLE_ROWS, max(3, len(self._logins))) + 4)
        self.empty.setFixedHeight(self.list.height())
        self._site_choice = bool(remember_label) and site_choice
        if remember_label:
            self._label(self.remember, remember_label, 'Alt+A')
        self._refill()

    @staticmethod
    def _label(box, text, shortcut):
        box.setAccessibleName(text)
        short = box.fontMetrics().elidedText(text, Qt.ElideMiddle, 332)
        box.setText(f'{short.replace("&", "&&")}  ({shortcut})')

    def _clear_search(self):
        self.search.clear()
        self.search.setFocus()

    def mode_changed(self) -> None:
        """The card went light or dark (theme.frost's own_mode): its icon is coloured to match."""
        with theme.mode_of(self):
            self.new_button.setIcon(QIcon(icons.glyph('plus', theme.colors().text, 16, 1.8)))

    # ------------------------------------------------------------------ the list

    def _rows(self, query: str):
        words = query.lower().split()
        if not words:
            return self._logins

        # A website's name ("gmail.com") finds the logins saved for that website, not every
        # username at gmail.com.
        sites = {word: search_site(word) for word in words}
        if len(words) == 1 and not sites[words[0]]:
            word = words[0]
            return [login for login in self._logins
                    if word in login.name.lower() or word in login.username.lower()
                    or any(word in uri.lower() for uri in login.uris)]

        def hit(login) -> bool:
            named = ' '.join((login.name, *login.uris)).lower()
            haystack = f'{named} {login.username.lower()}'
            return all(saved_for(login, sites[word]) or word in named or site_word(word, login.name)
                       if sites[word] else word in haystack for word in words)
        return [login for login in self._logins if hit(login)]

    def _refill(self) -> None:
        query = self.search.text().strip()
        rows = self._rows(query)
        similar = False
        if query and not rows:
            ids = self._index.similar(query.lower())
            if ids:
                similar = True
                rows = [login for login in self._logins if login.id in ids]
        if query and self._uses:
            # Break ties within a match group. A frequent unrelated login cannot outrank this site.
            rows.sort(key=lambda login: (self._groups.get(login.id, len(self._groups) + 1),
                                         -self._uses.get(login.id, 0)))
        if rows and rows == self.model.rows and similar == self.model.similar:
            return  # Same ordered logins, including the selected row and any partial scroll.
        self.model.similar = similar
        selected = self._selected
        row = next((i for i, login in enumerate(rows) if login.id == selected), -1) if selected else -1
        self.model.replace(rows)
        self.list.setCurrentIndex(self.model.index(max(0, row), 0))
        # currentChanged also fires for the automatic choice. Only keep a manual choice.
        self._selected = selected if row >= 0 else None
        self.list.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        if not rows:
            self._update_actions()
            query = self.search.text().strip()
            short = self.empty.fontMetrics().elidedText(query, Qt.ElideMiddle, 364)
            self.empty.setText(f'No logins match “{short}”.' if query else 'Your vault has no logins yet.')

    def current(self):
        index = self.list.currentIndex()
        return self.model.rows[index.row()] if index.isValid() else None

    def _selected_row(self, index):
        if index.isValid():
            self._selected = self.model.rows[index.row()].id
            self._update_actions()

    def _update_actions(self) -> None:
        login = self.current()
        if self._action_login is not login:
            self.remember.setChecked(False)
        self._action_login = login
        for button in (self.fill_button, self.more_button, self.password_button):
            button.setVisible(login is not None)
            button.setEnabled(login is not None)
        self.password_button.setEnabled(bool(login and login.password))
        self.code_button.setVisible(bool(login and login.totp))
        self.clear_button.setVisible(login is None and bool(self.search.text()))
        self.remember.setVisible(bool(self.remember.text()) and login is not None)
        self.remember.setEnabled(login is not None)
        site = main_site(login) if self._site_choice and login is not None else ''
        if site:
            self._label(self.whole_site, f'Use any login for {site}', 'Alt+W')
        self.whole_site.setVisible(bool(site))

    # ------------------------------------------------------------------ choosing

    @staticmethod
    def _available(login, action):
        if action == 'website':
            return login is not None and website(login) is not None
        field = action.removeprefix('copy_')
        return login is not None and (field == 'all' or bool(getattr(login, field, None)))

    def _choose(self, action: str) -> None:
        login = self.current()
        if self._done or not self._available(login, action):
            return
        self._done = True
        remember = '' if action == 'website' or self.remember.isHidden() or not self.remember.isChecked() else \
            'site' if not self.whole_site.isHidden() and self.whole_site.isChecked() else 'login'
        # Release the controller's active card before it tries to open a verification prompt.
        self.close()
        self.chosen.emit(login, action, remember)

    def _new(self) -> None:
        self._leave_for(self.new_login)

    def _generate(self) -> None:
        self._leave_for(self.generator)

    def _leave_for(self, requested) -> None:
        if self._done:
            return
        self._done = True
        self.close()
        requested.emit()

    def _menu(self, pos) -> None:
        index = self.list.indexAt(pos)
        if not index.isValid():
            return
        self.list.setCurrentIndex(index)
        self._open_menu(self.list.viewport().mapToGlobal(pos))

    def _more(self) -> None:
        self._open_menu(self.more_button.mapToGlobal(self.more_button.rect().bottomLeft()))

    def _open_menu(self, point) -> None:
        login = self.current()
        if self._done:
            return
        menu = QMenu(self)
        for action, label, keys in (ACTIONS if login else ()):
            if action is None:
                menu.addSeparator()
                continue
            entry = menu.addAction(label, lambda a=action: self._choose(a))
            entry.setShortcut(QKeySequence(keys))
            entry.setEnabled(self._available(login, action))
        if login:
            menu.addSeparator()
            open_site = menu.addAction('Open website', lambda: self._choose('website'))
            open_site.setShortcut(QKeySequence('Ctrl+O'))
            open_site.setEnabled(self._available(login, 'website'))
        menu.addAction('Generate password', self._generate).setShortcut(QKeySequence('Ctrl+G'))
        menu.addAction('New login', self._new).setShortcut(QKeySequence('Ctrl+N'))
        self._menu_open = True
        try:
            menu.exec(point)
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
                row = max(0, min(self.model.rowCount() - 1, self.list.currentIndex().row() + step))
                self.list.setCurrentIndex(self.model.index(row, 0))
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
