"""Noticing when a login box gets the keyboard, in any program.

Two layers, so programs Keytap has no business with are never disturbed:

1. Windows' focus WinEvents, which every program sends anyway and which cost
   nothing to listen to, say which window the keyboard went to.
2. Only for a window that passes the controller's filter (not a browser, not
   muted, the vault signed in) does Keytap ask UI Automation - the interface
   screen readers use - about the focused element: is it a password box, or
   a text box with a password box beside it? Asking can make Chromium-based
   apps switch on their accessibility support, which costs them a little;
   browsers are never asked.

A box on a web page inside a program - an app's built-in browser, or an app
made of web pages, like Discord - also says which page: Chromium gives each
page's document its address as its value. Keytap then goes by that website,
as Bitwarden's extension would in a browser. A page that would not give its
address is reported as unreadable, so nothing is typed there without asking.

Before typing after one of Keytap's own cards had the keyboard (the picker, an
unlock), the box it came from gets it back, and Keytap types only once that
box has it. Some programs put the keyboard elsewhere on coming back: Claude's
desktop app puts it on its own page rather than in the box in its browser.

The UI Automation calls run on a thread of their own (COM's multithreaded
apartment), since another program can take its time answering.
"""

from __future__ import annotations

import ctypes
import itertools
import queue
import re
import sys
import threading
import time
import traceback
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass
from urllib.parse import urlparse

from PySide6.QtCore import QObject, QTimer, Signal

from . import filling, win32
from .matching import UNREADABLE_PAGE, page_site, same_page

EVENT_SYSTEM_FOREGROUND = 0x0003
EVENT_OBJECT_FOCUS = 0x8005
WINEVENT_OUTOFCONTEXT = 0x0000
WINEVENT_SKIPOWNPROCESS = 0x0002

UIA_CONTROL_TYPE_PROPERTY = 30003
UIA_IS_PASSWORD_PROPERTY = 30019
UIA_FRAMEWORK_ID_PROPERTY = 30024
UIA_VALUE_PATTERN = 10002
UIA_EDIT = 50004
UIA_DOCUMENT, UIA_PANE, UIA_CUSTOM, UIA_GROUP = 50030, 50033, 50025, 50026
TREE_SCOPE_DESCENDANTS = 4
_DOCUMENTS_UP = 8               # how far up past documents that give no address
_ANCESTORS_TO_SEARCH = 3        # how far up from a text box to look for its password box
_NOT_LOGIN_WORDS = ('search', 'find', 'filter', 'chat', 'message', 'comment', 'url', 'address')
# ...unless it says it is for signing in: "Username or email address" is a login box.
_LOGIN_WORDS = ('user', 'email', 'e-mail', 'login', 'log in', 'sign in', 'account', 'phone')
# A box for the username alone, on a web page that asks for the password on the next one.
_IDENTIFIER_WORDS = ('user', 'email', 'e-mail', 'phone', 'login', 'identifier')
_CHROMIUM_CLASSES = ('Chrome_RenderWidgetHostHWND', 'Chrome_WidgetWin_1', 'Chrome_WidgetWin_0')

WINEVENTPROC = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG,
                                  wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
win32.user32.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, WINEVENTPROC,
                                         wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
win32.user32.SetWinEventHook.restype = wintypes.HANDLE
win32.user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
win32.user32.UnhookWinEvent.restype = wintypes.BOOL


@dataclass(frozen=True)
class LoginField:
    window: win32.WindowInfo
    # 'password'; 'username', with a password box beside it; or 'identifier', a username box
    # on a web page whose password box comes on the next page (Google's sign-in, say).
    kind: str
    rect: tuple[int, int, int, int]     # the box, in physical screen pixels
    key: tuple                          # UI Automation's id for the box, to know it again
    page: str = ''                      # its web page, as page_address says it ('' for none)


def _automation():
    """UI Automation for the calling thread, which it puts in COM's multithreaded apartment."""
    sys.coinit_flags = 0        # COINIT_MULTITHREADED, read when comtypes is first imported
    import atexit

    import comtypes
    import comtypes.client
    # comtypes would undo COM's setup at exit on the main thread - Qt's thread,
    # which it never set up. Keep only its other job: telling leftover COM
    # pointers not to call into COM while Python shuts down.
    if getattr(comtypes, '_shutdown', None) is not None and not getattr(_automation, 'patched', False):
        atexit.unregister(comtypes._shutdown)

        def quiet_exit():
            meta = getattr(comtypes, '_cominterface_meta', None)
            if meta is not None:
                meta._com_shutting_down = True
        atexit.register(quiet_exit)
        _automation.patched = True
    try:
        from comtypes.gen import UIAutomationClient as uia
    except ImportError:
        uia = comtypes.client.GetModule('UIAutomationCore.dll')
    automation = comtypes.client.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)
    try:
        tuned = automation.QueryInterface(uia.IUIAutomation2)
        tuned.ConnectionTimeout = 1500
        tuned.TransactionTimeout = 2000
    except Exception:  # noqa: BLE001 - older Windows: default timeouts
        pass
    return automation, automation.CreatePropertyCondition(UIA_IS_PASSWORD_PROPERTY, True)


def _in_window(automation, element, window) -> bool:
    """Whether a box is in this window. Its process usually says; a page in a WebView2 app is
    another process's (msedgewebview2), so then its place in the window's tree does."""
    if element.CurrentProcessId == window.pid:
        return True
    return filling.within(automation, element, automation.ElementFromHandle(window.hwnd))


def is_login_name(words: str) -> bool:
    """Whether a text box's name and id leave it possibly a login box: not a search, chat or
    address box - unless it also says it is for signing in."""
    words = words.lower()
    return any(word in words for word in _LOGIN_WORDS) or not any(word in words for word in _NOT_LOGIN_WORDS)


def page_address(automation, element) -> str:
    """The address of the web page a box is on; UNREADABLE_PAGE if it is on a page whose
    address can't be told, or the program would not answer; '' if it is on none, or on a page
    the program makes itself (file:, app:, tauri: and the like), where the program says which
    login it wants.

    Only Chromium's pages count (Chrome, Edge, Electron, WebView2, CEF): their
    documents' value is the page's address. Another program's document - a
    rich text box, say - has its text as its value instead. A part of a page can call itself a
    document (role="document") and has no address: the look goes on up, to the page itself."""
    try:
        pages = automation.CreateAndCondition(
            automation.CreatePropertyCondition(UIA_CONTROL_TYPE_PROPERTY, UIA_DOCUMENT),
            automation.CreatePropertyCondition(UIA_FRAMEWORK_ID_PROPERTY, 'Chrome'))
        # The nearest page around the box: for a box in a frame, the frame's own page. The page
        # itself, if it has the keyboard (a browser's page before anything on it is clicked).
        if (element.CurrentControlType == UIA_DOCUMENT
                and element.CurrentFrameworkId == 'Chrome'):
            page = element
        else:
            page = automation.CreateTreeWalker(pages).GetParentElement(element)
        seen = False
        for _ in range(_DOCUMENTS_UP):
            if not page or page.CurrentProcessId != element.CurrentProcessId:     # comtypes: NULL is falsy
                break
            seen = True
            address = _value_of(page)
            scheme = re.match(r'([A-Za-z][A-Za-z0-9+.-]*):', address)
            scheme = scheme[1].lower() if scheme else ''
            if scheme in ('about', 'data', 'blob', 'javascript'):
                return UNREADABLE_PAGE                  # one that names no website
            if scheme and not re.search(r'\s', address):         # an address, not a part's own words
                if scheme not in ('http', 'https'):
                    return ''
                return address if urlparse(address).hostname else UNREADABLE_PAGE
            if page.CurrentAutomationId == 'RootWebArea':
                break
            page = automation.CreateTreeWalker(pages).GetParentElement(page)
    except Exception:  # noqa: BLE001 - the program went away, or would not answer
        return UNREADABLE_PAGE
    return UNREADABLE_PAGE if seen else ''


def _value_of(page) -> str:
    """A document's value, '' if it gives none."""
    from comtypes.gen import UIAutomationClient as uia
    pattern = page.GetCurrentPattern(UIA_VALUE_PATTERN)
    if not pattern:
        return ''
    return str(pattern.QueryInterface(uia.IUIAutomationValuePattern).CurrentValue or '').strip()


def probe() -> str:
    """'' if UI Automation can be set up here, else why not (the build's self-test)."""
    problem = []

    def run():
        try:
            automation, _ = _automation()
            automation.GetRootElement()
        except Exception as error:  # noqa: BLE001
            problem.append(f'{type(error).__name__}: {error}')
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(20)
    return problem[0] if problem else ('' if not thread.is_alive() else 'UI Automation did not answer')


class _Relay(QObject):
    found = Signal(int, object)         # generation, LoginField or None
    answered = Signal(int, object)      # a hold or give-back request's number, and its answer


class FieldWatcher(QObject):
    """field(LoginField) when a login box gets the keyboard; field(None) when it leaves."""
    field = Signal(object)

    def __init__(self, wanted: Callable[[win32.WindowInfo], bool], parent=None):
        super().__init__(parent)
        self._wanted = wanted
        self._hooks: list = []
        self._proc = WINEVENTPROC(self._event)
        self._generation = 0
        self._target: win32.WindowInfo | None = None
        self._requests: queue.Queue = queue.Queue()
        self._relay = _Relay()
        self._relay.found.connect(self._found)
        self._relay.answered.connect(self._reply)
        self._settle = QTimer(self, singleShot=True, interval=80)
        self._settle.timeout.connect(self._ask)
        self._thread: threading.Thread | None = None
        self._last: LoginField | None = None       # the latest answer, while nothing has moved since
        self._answered = -1
        self._waiting: dict[int, Callable] = {}    # hold and give-back requests, by number
        self._numbers = itertools.count(1)
        self._held_page: tuple[int, str] | None = None     # (hwnd, address) noted by hold()
        self.failed = ''

    # ------------------------------------------------------------------ on and off

    def _ensure_thread(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._work, name='keytap-uia', daemon=True)
            self._thread.start()

    def start(self) -> None:
        if self._hooks:
            return
        self._ensure_thread()
        for event in (EVENT_SYSTEM_FOREGROUND, EVENT_OBJECT_FOCUS):
            hook = win32.user32.SetWinEventHook(event, event, None, self._proc, 0, 0,
                                                WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS)
            if hook:
                self._hooks.append(hook)

    def stop(self) -> None:
        for hook in self._hooks:
            win32.user32.UnhookWinEvent(hook)
        self._hooks.clear()
        self._generation += 1
        self._target = None
        self._last = None
        self.field.emit(None)

    @property
    def running(self) -> bool:
        return bool(self._hooks)

    def current(self, window) -> LoginField | None:
        """The login box in this window that has the keyboard, if Keytap knows of one and the
        keyboard has not moved since it last looked: a hotkey goes by its web page."""
        field = self._last
        if field is None or self._answered != self._generation or field.window.hwnd != window.hwnd:
            return None
        return field

    # ------------------------------------------------------------------ handing the keyboard back

    def hold(self, window, then: Callable[[], None]) -> None:
        """Note which box in this window has the keyboard, before a card of Keytap's takes it,
        so give_back can return it to that same box. then() runs once it is noted."""
        def noted(answer) -> None:
            # None: not noted in time. With no UI Automation at all, only a Chromium window may be a page.
            if answer is None and (not self.failed or window.class_name in _CHROMIUM_CLASSES):
                answer = window.hwnd, UNREADABLE_PAGE
            self._held_page = answer
            then()
        self._held_page = None
        self._request('hold', window, noted, wait_ms=1000, fallback=None)

    def page(self, window) -> str:
        """The web page whose box has the keyboard in this window, as page_address says it. The
        watched box's, else the one hold() noted - in a browser, which is not watched."""
        field = self.current(window)
        if field is not None and field.page:
            return field.page
        held = self._held_page
        return held[1] if held and held[0] == window.hwnd else ''

    def give_back(self, window, then: Callable[[bool | None], None], page: str | None = None) -> None:
        """Hand the keyboard back to the box hold() noted in this window (the window is already in
        front), and say whether that box has it. then(False) if the box is gone or the keyboard
        went elsewhere: Claude's app, say, puts it on its own page rather than back in the box
        in its browser, and typing there would send a password to the wrong place. page: what
        page() said as the login was chosen; then(None) if the box's page is no longer that."""
        self._request('give', window, then, wait_ms=3000, fallback=False, payload=(page,))

    def fill(self, window, username: str | None, password: str | None, send: bool, keys: tuple,
             then: Callable[[filling.Filled | None], None], page: str = '') -> None:
        """Fill the login form in this window box by box (filling.fill), from the box hold()
        noted, and only where its page is still what page() said as the login was chosen.
        then(Filled), or then(None) if the program took too long to answer."""
        self._request('fill', window, then, wait_ms=20000, fallback=None,
                      payload=(username, password, send, keys, page))

    def _request(self, kind: str, window, then, wait_ms: int, fallback, payload=()) -> None:
        unavailable = {'hold': None, 'give': True, 'fill': filling.Filled('nothing')}[kind]
        if kind == 'give' and payload[0] and page_site(payload[0]):
            unavailable = None              # a website was expected, and it cannot be looked at
        if self.failed:                 # no UI Automation here at all: nothing to note, check or fill
            QTimer.singleShot(0, lambda: then(unavailable))
            return
        self._ensure_thread()
        number = next(self._numbers)
        self._waiting[number] = then
        self._requests.put((kind, number, window, *payload))
        # A program slow to answer - or UI Automation turned out not to start, and can't check.
        QTimer.singleShot(wait_ms, lambda: self._reply(number, unavailable if self.failed else fallback))

    def _reply(self, number: int, answer) -> None:
        then = self._waiting.pop(number, None)
        if then is not None:
            then(answer)

    def recheck(self) -> None:
        """Look at whatever has the keyboard now (after unlocking, say)."""
        hwnd = win32.user32.GetForegroundWindow()
        if hwnd:
            self._event(None, EVENT_OBJECT_FOCUS, hwnd, 0, 0, 0, 0)

    # ------------------------------------------------------------------ WinEvents (UI thread)

    def _event(self, hook, event, hwnd, id_object, id_child, thread, when) -> None:
        try:
            window = win32.window_info(hwnd)
            self._generation += 1
            if window is None or window.pid == 0 or window.is_shell or not self._wanted(window):
                self._target = None
                self._last = None
                self._settle.stop()
                self.field.emit(None)
                return
            self._target = window
            self._settle.start()        # focus events come in bursts; ask once they settle
        except Exception:  # noqa: BLE001 - a callback from Windows must never raise
            traceback.print_exc()

    def _ask(self) -> None:
        if self._target is not None:
            self._requests.put(('look', self._generation, self._target, 0))

    def _found(self, generation: int, field) -> None:
        if generation == self._generation and self._hooks:
            self._last, self._answered = field, generation
            self.field.emit(field)

    # ------------------------------------------------------------------ UI Automation (its own thread)

    def _work(self) -> None:
        try:
            automation, password_box = _automation()
        except Exception as error:  # noqa: BLE001
            traceback.print_exc()
            self.failed = str(error)
            return

        # A message queue of its own, which bringing a window to the front needs (AttachThreadInput).
        win32.user32.PeekMessageW(ctypes.byref(wintypes.MSG()), None, 0, 0, 0)
        held = None                 # (hwnd, element): the box a card of Keytap's took the keyboard from
        while True:
            requests = [self._requests.get()]
            while not self._requests.empty():
                requests.append(self._requests.get())
            for kind, number, window, *payload in (r for r in requests if r[0] != 'look'):     # in order
                if kind == 'hold':
                    held, address = self._held_address(automation, window, self._hold(automation, window))
                    self._relay.answered.emit(number, (window.hwnd, address))
                elif kind == 'give':
                    self._relay.answered.emit(number, self._give(automation, window, held, *payload))
                else:
                    self._relay.answered.emit(number, self._fill(automation, window, held, *payload))
            looks = [r for r in requests if r[0] == 'look']
            if not looks:
                continue
            _, generation, window, attempt = looks[-1]      # only the latest matters
            try:
                field, retry = self._inspect(automation, password_box, window)
            except Exception:  # noqa: BLE001 - the program went away, or would not answer
                field, retry = None, False
            if retry and attempt == 0:
                # A Chromium app builds its accessibility tree only when first
                # asked, so the first answer can be the page rather than the box.
                threading.Timer(0.5, lambda g=generation, w=window: self._requests.put(('look', g, w, 1))).start()
                continue
            self._relay.found.emit(generation, field)

    @staticmethod
    def _hold(automation, window):
        """(hwnd, the box with the keyboard); None if none is in this window; (hwnd, None) if
        the program would not say."""
        try:
            element = automation.GetFocusedElement()
            if element and _in_window(automation, element, window):
                return window.hwnd, element
        except Exception:  # noqa: BLE001 - the program went away, or would not answer
            return window.hwnd, None
        return None

    @staticmethod
    def _held_address(automation, window, held) -> tuple:
        """The noted box, and the web page it is on, as page_address says it. A browser builds
        its tree only once first asked, so its first answer can be the window rather than the
        page: then it is asked once more. A box that could not be asked for, or about, counts
        as on an unreadable page, and stays so unless the second answer gives an address."""
        address = ''
        for attempt in range(2):
            if held is not None:
                answer = UNREADABLE_PAGE if held[1] is None else page_address(automation, held[1])
                address = answer or address
            if address not in ('', UNREADABLE_PAGE) or window.class_name not in _CHROMIUM_CLASSES or attempt:
                break
            time.sleep(0.25)
            again = FieldWatcher._hold(automation, window)
            if again is not None and (again[1] is not None or held is None):
                held = again
        return (held if held is not None and held[1] is not None else None), address

    @staticmethod
    def _fill(automation, window, held, username, password, send, keys, page='') -> filling.Filled:
        start = held[1] if held is not None and held[0] == window.hwnd else None
        try:
            return filling.fill(automation, window, start, username, password, send, keys, is_login_name,
                                lambda element: same_page(page_address(automation, element), page))
        except Exception as error:  # noqa: BLE001 - the program went away, or would not answer
            traceback.print_exc()
            return filling.Filled('failed', detail=str(error))

    @staticmethod
    def _give(automation, window, held, page=None) -> bool | None:
        if held is None or held[0] != window.hwnd:
            # Nothing noted for this window (a program UI Automation can't see): as before,
            # unless a website was expected.
            return None if page and page_site(page) else True
        element = held[1]
        try:
            there = automation.CompareElements(automation.GetFocusedElement(), element)
            if not there:
                element.SetFocus()
                deadline = time.monotonic() + 0.8      # a web page moves its focus a moment later
                while not there and time.monotonic() < deadline:
                    there = automation.CompareElements(automation.GetFocusedElement(), element)
                    if not there:
                        time.sleep(0.05)
        except Exception:  # noqa: BLE001 - the box, or its program, is gone
            return False
        if there and page is not None and not same_page(page_address(automation, element), page):
            return None
        return bool(there)

    @staticmethod
    def _inspect(automation, password_box, window) -> tuple[LoginField | None, bool]:
        element = automation.GetFocusedElement()
        if element is None or not _in_window(automation, element, window):
            return None, False
        control = element.CurrentControlType
        if control != UIA_EDIT:
            chromium = window.class_name in _CHROMIUM_CLASSES
            return None, chromium and control in (UIA_DOCUMENT, UIA_PANE, UIA_CUSTOM, UIA_GROUP)
        if not element.CurrentIsEnabled:
            return None, False
        rect = element.CurrentBoundingRectangle
        box = (rect.left, rect.top, rect.right, rect.bottom)
        if box[2] - box[0] < 20 or box[3] - box[1] < 8:
            return None, False
        key = tuple(element.GetRuntimeId() or ())
        if element.CurrentIsPassword:
            return LoginField(window, 'password', box, key, page_address(automation, element)), False
        words = f'{element.CurrentName} {element.CurrentAutomationId}'.lower()
        if not is_login_name(words):
            return None, False
        walker = automation.ControlViewWalker
        node = element
        for _ in range(_ANCESTORS_TO_SEARCH):
            node = walker.GetParentElement(node)
            if node is None or node.CurrentProcessId != element.CurrentProcessId:
                break
            if node.FindFirst(TREE_SCOPE_DESCENDANTS, password_box):
                return LoginField(window, 'username', box, key, page_address(automation, element)), False
        if any(word in words for word in _IDENTIFIER_WORDS):
            # Signing in a step at a time: no password box yet. Only on a web page; the controller
            # decides whether the page is a sign-in.
            page = page_address(automation, element)
            if page and page != UNREADABLE_PAGE:
                return LoginField(window, 'identifier', box, key, page), False
        return None, False
