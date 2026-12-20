"""Offline saved sign-in regressions through the real Qt and worker entry points."""

import asyncio
import copy
import threading
from types import SimpleNamespace
from urllib.parse import urlunsplit

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractButton, QDialog, QLabel, QMessageBox

import app
import bootstrap
from engine import session, site_profile
from ui import logic, worker_bridge

HOST = "saved-signin.example.test"
ORIGIN = urlunsplit(("https", HOST, "", "", ""))
FOREIGN_ORIGIN = urlunsplit(("https", "foreign.example.test", "", "", ""))
USERINFO_ORIGIN = urlunsplit(("https", "name@" + HOST, "", "", ""))
URL = ORIGIN + "/listing?private=synthetic-marker"
TITLE = "Episode"
LISTING = '<main><a href="/watch/a">Episode A</a></main>'
LOGIN_FORM = '<form action="/login"><input type="password"></form>'


@pytest.fixture(params=[logic.MODE_RANGE, logic.MODE_TITLE])
def mode(request):
    return request.param


@pytest.fixture
def offline(monkeypatch, tmp_path):
    events = []
    state = SimpleNamespace(
        events=events, status=200, success=True, html=LISTING, url=URL,
        positive=False, observed_url=None, evaluate_error=None, start_error=None,
        evaluate=None, close_error=None,
        entered=threading.Event(), release=threading.Event(),
        closing=threading.Event(), close_release=threading.Event(),
    )
    state.release.set()
    state.close_release.set()
    monkeypatch.setattr(bootstrap, "app_data_dir", lambda: tmp_path)

    class BrowserPage:
        @property
        def url(self):
            return state.observed_url or state.url

        async def evaluate(self, *args):
            events.append(("evaluate",))
            if state.evaluate_error:
                raise state.evaluate_error
            if state.evaluate is not None:
                return await state.evaluate(*args)
            return state.positive

    class Crawler:
        def __init__(self, config):
            assert config.headless
            self.crawler_strategy = self
            events.append(("browser", config))

        async def start(self):
            if state.start_error:
                raise state.start_error

        def set_hook(self, name, hook):
            assert name == "after_goto"
            self.hook = hook

        async def arun(self, *, url, config):
            events.append(("render", url, config))
            state.entered.set()
            assert await asyncio.to_thread(state.release.wait, 5)
            await self.hook(BrowserPage())
            return SimpleNamespace(
                url=state.url, redirected_url=state.url, html=state.html,
                cleaned_html=state.html, links={}, media={}, metadata={},
                success=state.success, status_code=state.status,
                error_message="synthetic-marker" if not state.success else "",
                markdown="",
            )

        async def close(self):
            state.closing.set()
            assert await asyncio.to_thread(state.close_release.wait, 5)
            events.append(("closed",))
            if state.close_error:
                raise state.close_error

    monkeypatch.setattr(session, "AsyncWebCrawler", Crawler)

    class Flow:
        def __init__(self, config, log, on_progress=None, **borrowed):
            events.append(("flow", copy.deepcopy(config), borrowed))

        async def run(self, url, *args, **kwargs):
            events.append(("run", url, args, kwargs))
            result = {
                "matched": True, "reason": "matched", "completed": 1,
                "failed": 0, "skipped": 0, "total": 1, "failures": [],
                "downloaded": ["Episode A"], "downloads": [],
                "videos_found": 1, "pages_processed": 1,
                "checkpoint_candidate": TITLE, "page_url": url,
            }

            if not args:
                result.update(failed=[], skipped=[])
            return result

        def request_stop(self):
            events.append(("flow stop",))

    monkeypatch.setattr(worker_bridge, "PageRangeRun", Flow)
    monkeypatch.setattr(worker_bridge, "MarkerRangeDownloader", Flow)
    return state


@pytest.fixture
def signed_config(sample_config):
    config = copy.deepcopy(sample_config)
    config["signin_origins"] = [ORIGIN]
    config[site_profile.RUNTIME_ORIGIN_KEY] = ORIGIN
    return config


def start(worker, mode, run_id, config):
    if mode == logic.MODE_TITLE:
        return worker.start_marker(run_id, URL, TITLE, config, exact=False)
    return worker.start_page_range(run_id, URL, config)


def kinds(offline):
    return [event[0] for event in offline.events]


@pytest.fixture
def signed_window(qtbot, mode, signed_config, offline):
    signed_config.pop(site_profile.RUNTIME_ORIGIN_KEY)
    worker = worker_bridge.DownloadWorker()
    win = app.MainWindow(config=signed_config, worker=worker)
    qtbot.addWidget(win)
    win.show()
    page = win.download_page
    page.set_mode(mode)
    page.set_url_text(URL)
    page.title_edit.setText(TITLE)
    win._refresh_sign_in()
    assert page.use_sign_in_check.isChecked()
    yield win
    offline.release.set()
    offline.close_release.set()
    worker.request_stop()
    qtbot.waitUntil(lambda: win.current_run is None, timeout=5000)


def visible_questions(win):
    return [box for box in win.findChildren(QDialog) if box.isVisible()]


def question(win, qtbot):
    qtbot.waitUntil(lambda: len(visible_questions(win)) == 1, timeout=5000)
    return visible_questions(win)[0]


def button(box, text):
    return next(b for b in box.findChildren(QAbstractButton) if b.text() == text)


def question_text(box):
    if isinstance(box, QMessageBox):
        return box.text() + " " + box.informativeText()
    return " ".join(label.text() for label in box.findChildren(QLabel))


def assert_cancelled(win, dialog_calls):
    assert not win.config["marker_checkpoints"]
    assert not win.config["download_records"]
    assert not win.last_problem
    assert not dialog_calls.by_name("show_warning_box")
    page = win.download_page
    assert page.use_sign_in_check.isChecked()
    assert page.use_sign_in_check.isEnabled()
    assert "cancel" in page.result_label.text().lower()


def test_unchecked_saved_preference_keeps_public_path(qtbot, mode, offline, signed_config):
    worker = worker_bridge.DownloadWorker()
    signed_config.pop(site_profile.RUNTIME_ORIGIN_KEY)
    with qtbot.waitSignal(worker.bridge.finished, timeout=5000) as finished:
        start(worker, mode, 1, signed_config)
    assert finished.args == [1]
    assert kinds(offline) == ["flow", "run"]
    assert offline.events[0][1] == signed_config
    assert offline.events[0][2] == {}
    assert not worker.running


def test_positive_probe_reuses_signed_session(qtbot, mode, offline, signed_config):
    offline.positive = True
    worker = worker_bridge.DownloadWorker()
    with qtbot.waitSignal(worker.bridge.finished, timeout=5000):
        start(worker, mode, 1, signed_config)
    assert kinds(offline) == ["browser", "render", "evaluate", "flow", "run", "closed"]
    assert offline.events[0][1].use_persistent_context
    assert offline.events[1][1] == URL
    assert offline.events[1][2].cache_mode == session.CacheMode.BYPASS
    assert offline.events[3][1] == signed_config
    borrowed = offline.events[3][2]
    assert isinstance(borrowed["session"], session.EngineSession)
    assert borrowed["first_page"].raw_html == LISTING
    assert offline.events[4][1] == URL
    if mode == logic.MODE_TITLE:
        assert offline.events[4][2:] == ((TITLE,), {"exact": False})


@pytest.mark.parametrize(("case", "copy_fragment"), [
    ("401", "signed out"),
    ("login", "signed out"),
    ("403", "verify your saved sign-in"),
    ("no-evidence", "verify your saved sign-in"),
    ("evaluation-failed", "verify your saved sign-in"),
    ("foreign-port", "verify your saved sign-in"),
    ("different-page", "verify your saved sign-in"),
])
def test_guest_consent_follows_teardown_and_cleans_config(
        qtbot, signed_window, offline, case, copy_fragment):
    win = signed_window
    if case in {"401", "403"}:
        offline.status, offline.html, offline.success = int(case), "", False
        offline.positive = True
    elif case == "login":
        offline.url, offline.html, offline.success = ORIGIN + "/login", LOGIN_FORM, False
        offline.positive = True
    elif case == "evaluation-failed":
        offline.evaluate_error = RuntimeError("synthetic-marker")
    elif case == "foreign-port":
        offline.url = ORIGIN + ":9443/listing"
        offline.positive = True
    elif case == "different-page":
        offline.observed_url = ORIGIN + "/other"
        offline.positive = True

    assert win.start_run()
    box = question(win, qtbot)
    text = question_text(box)
    assert copy_fragment in text
    assert "Some videos may be unavailable." in text
    assert "synthetic-marker" not in text
    assert kinds(offline)[-1] == "closed"
    assert kinds(offline).count("render") == 1
    assert "flow" not in kinds(offline)
    assert not win.config["marker_checkpoints"]
    assert win.start_run() is False
    with site_profile.profile_lock(site_profile.profile_dir(ORIGIN)):
        pass

    original = copy.deepcopy(win.config)
    with qtbot.waitSignal(win.bridge.finished, timeout=5000):
        button(box, "Continue without sign-in").click()

    assert kinds(offline).count("run") == 1
    guest = next(event for event in offline.events if event[0] == "flow")
    expected = copy.deepcopy(original)
    expected.update(signin_origins=[], chrome_user_data_dir="")
    assert guest[1] == expected
    assert guest[2] == {}
    assert not session.build_browser_config(guest[1], URL).use_persistent_context
    assert win.config["signin_origins"] == original["signin_origins"]
    assert win.config["chrome_user_data_dir"] == original["chrome_user_data_dir"]
    assert site_profile.RUNTIME_ORIGIN_KEY not in win.config
    assert win.download_page.use_sign_in_check.isChecked()
    assert TITLE in win.config["marker_checkpoints"].values()
    assert "synthetic-marker" not in win.activity_page.text()


@pytest.mark.parametrize("dismiss", ["cancel", "escape", "default", "close", "stop"])
def test_declining_guest_run_is_neutral(
        qtbot, signed_window, offline, dialog_calls, dismiss):
    win = signed_window
    assert win.start_run()
    box = question(win, qtbot)
    with qtbot.waitSignal(win.bridge.finished, timeout=5000):
        if dismiss == "cancel":
            button(box, "Cancel").click()
        elif dismiss == "escape":
            qtbot.keyClick(box, Qt.Key.Key_Escape)
        elif dismiss == "default":
            qtbot.keyClick(box, Qt.Key.Key_Return)
        elif dismiss == "close":
            box.close()
        else:
            win.stop_run()

    assert "flow" not in kinds(offline)
    assert not visible_questions(win)
    assert_cancelled(win, dialog_calls)

    with qtbot.waitSignal(win.bridge.finished, timeout=5000):
        assert win.start_run()
        button(question(win, qtbot), "Cancel").click()
    assert kinds(offline).count("render") == 2
    assert "flow" not in kinds(offline)


@pytest.mark.parametrize("action", ["stop", "close"])
def test_stop_or_window_close_during_probe_waits_for_cleanup(
        qtbot, signed_window, offline, dialog_calls, action):
    win = signed_window
    offline.release.clear()
    try:
        assert win.start_run()
        qtbot.waitUntil(offline.entered.is_set, timeout=5000)
        with qtbot.waitSignal(win.bridge.finished, timeout=5000):
            if action == "stop":
                win.stop_run()
            else:
                win.close()
                assert win.isVisible()
            assert win.current_run is not None
            offline.release.set()
        assert kinds(offline)[-1] == "closed"
        assert "flow" not in kinds(offline)
        assert not visible_questions(win)
        if action == "close":
            qtbot.waitUntil(lambda: not win.isVisible(), timeout=5000)
        else:
            assert_cancelled(win, dialog_calls)
    finally:
        offline.release.set()


def test_stop_immediately_after_start_reserves_cancellation(
        qtbot, mode, offline, signed_config, monkeypatch):
    worker = worker_bridge.DownloadWorker()
    entry_point = "_run_marker" if mode == logic.MODE_TITLE else "_run_page_range"
    target = getattr(worker, entry_point)
    entered = threading.Event()
    release = threading.Event()

    def delayed_entry(*args, **kwargs):
        entered.set()
        if release.wait(5):
            target(*args, **kwargs)

    monkeypatch.setattr(worker, entry_point, delayed_entry)
    try:
        with qtbot.waitSignal(worker.bridge.finished, timeout=5000) as finished:
            start(worker, mode, 17, signed_config)
            qtbot.waitUntil(entered.is_set, timeout=5000)
            assert worker.running
            assert worker.request_stop()
            release.set()
        assert finished.args == [17]
    finally:
        release.set()
    assert not offline.events
    assert not worker.running
    assert not worker.request_stop()


def test_stop_while_signed_teardown_blocks_guest_handoff(qtbot, signed_window, offline):
    win = signed_window
    offline.close_release.clear()
    try:
        assert win.start_run()
        qtbot.waitUntil(offline.closing.is_set, timeout=5000)
        assert not visible_questions(win)
        assert "flow" not in kinds(offline)
        with qtbot.waitSignal(win.bridge.finished, timeout=5000):
            win.stop_run()
            offline.close_release.set()
        assert not visible_questions(win)
        assert "flow" not in kinds(offline)
    finally:
        offline.close_release.set()


@pytest.mark.parametrize("failure", ["launch", "teardown"])
def test_probe_operational_failure_settles_safely(qtbot, signed_window, offline, failure):
    win = signed_window
    if failure == "launch":
        offline.start_error = RuntimeError("BrowserType.launch synthetic-marker")
    else:
        offline.close_error = RuntimeError("synthetic-marker")
    with qtbot.waitSignal(win.bridge.finished, timeout=5000):
        assert win.start_run()
    assert kinds(offline)[-1] == "closed"
    assert "flow" not in kinds(offline)
    assert not visible_questions(win)
    assert not win.worker.running
    assert not win.config["marker_checkpoints"]
    activity = win.activity_page.text()
    assert "synthetic-marker" not in activity
    if failure == "launch":
        assert worker_bridge.RESTART_HINT in activity
    with site_profile.profile_lock(site_profile.profile_dir(ORIGIN)):
        pass


def test_worker_rejects_stale_duplicate_and_late_answers(
        qtbot, mode, offline, signed_config):
    worker = worker_bridge.DownloadWorker()
    bridge = worker.bridge
    finished_ids = []
    bridge.finished.connect(finished_ids.append)

    try:
        with qtbot.waitSignal(bridge.signin_prompt, timeout=5000) as prompt:
            start(worker, mode, 1, signed_config)
        assert prompt.args == [1, site_profile.UNVERIFIED]
        assert kinds(offline)[-1] == "closed"
        assert "flow" not in kinds(offline)
        start(worker, mode, 2, signed_config)
        with qtbot.waitSignal(bridge.finished, timeout=5000) as finished:
            assert worker.answer_signin_prompt(1, False)
            assert not worker.answer_signin_prompt(1, True)
        assert finished.args == [1]

        with qtbot.waitSignal(bridge.signin_prompt, timeout=5000) as prompt:
            start(worker, mode, 3, signed_config)
        assert prompt.args == [3, site_profile.UNVERIFIED]
        assert not worker.answer_signin_prompt(1, True)
        assert not worker.answer_signin_prompt(2, True)
        assert "flow" not in kinds(offline)
        with qtbot.waitSignal(bridge.finished, timeout=5000) as finished:
            assert worker.answer_signin_prompt(3, True)
            assert not worker.answer_signin_prompt(3, True)
        assert finished.args == [3]
        assert not worker.answer_signin_prompt(3, True)
        assert finished_ids == [1, 3]
        assert kinds(offline).count("flow") == kinds(offline).count("run") == 1
    finally:
        worker.request_stop()
        qtbot.waitUntil(lambda: not worker.running, timeout=5000)


def test_gui_ignores_stale_prompt_and_asks_on_gui_thread(
        qtbot, qapp, signed_window, offline, monkeypatch):
    win = signed_window
    from ui import dialogs

    original = dialogs.ask_continue_without_signin
    invocations = []

    def record(parent, status, on_answer):
        invocations.append((parent, status, threading.get_ident()))
        return original(parent, status, on_answer)

    monkeypatch.setattr(dialogs, "ask_continue_without_signin", record)
    offline.release.clear()
    try:
        assert win.start_run()
        qtbot.waitUntil(offline.entered.is_set, timeout=5000)
        win.bridge.signin_prompt.emit(win.current_run.run_id - 1, site_profile.UNVERIFIED)
        qapp.processEvents()
        assert not invocations
        assert not visible_questions(win)

        offline.release.set()
        box = question(win, qtbot)
        assert invocations == [(win, site_profile.UNVERIFIED, threading.get_ident())]
        with qtbot.waitSignal(win.bridge.finished, timeout=5000):
            button(box, "Cancel").click()
    finally:
        offline.release.set()


LOGOUT = '<a href="/logout">Log out</a>'
SIGN_IN = '<a href="/login">Sign in</a>'
ACCOUNT_BUTTON = (
    '<button type="button" aria-controls="account-panel" '
    'aria-expanded="false">My account</button>'
)
NATIVE_ACCOUNT = '<details><summary>Account</summary>' + LOGOUT + '</details>'
# Forty-five controls exceed the disclosure limit of forty.
FILTER_BUTTONS = '<button type="button">Filter</button>' * 45
FAQ_DISCLOSURES = '<details><summary>Question</summary><p>Answer</p></details>' * 45


def account_panel(action=LOGOUT, *, trigger=ACCOUNT_BUTTON, state="hidden"):
    return f'{trigger}<div id="account-panel" {state}>{action}</div>'


@pytest.mark.integration
@pytest.mark.parametrize(("control", "verified"), [
    ('<a href="/logout" aria-label=" Log OUT ">Account action</a>', True),
    ('<form action="/logout"><button type="submit">Sign out</button></form>', True),
    pytest.param(
        """<button type="button" onclick="location.href='/logout'">Log out</button>""",
        True, id="visible-js-only-explicit-button"),
    pytest.param(
        """<button onclick="location.href='/logout'">Log out</button>""",
        True, id="visible-js-only-default-button"),
    pytest.param(
        '<a href="/logout" title="Log out"><span aria-hidden="true">↪</span></a>',
        True, id="visible-logout-icon-title"),
    pytest.param(
        '<a href="/logout"><img src="data:image/gif;base64,'
        'R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7" alt="Sign out"></a>',
        True, id="visible-logout-image-alt"),
    pytest.param(
        '<span id="icon-label">Sign in</span>'
        '<a href="/logout" title="Log out" aria-labelledby="icon-label">'
        '<span aria-hidden="true">↪</span></a>',
        False, id="visible-logout-icon-labelled-by-overrides-title"),
    ('<div style="opacity: 0"><a href="/logout">Log out</a></div>', False),
    ('<div inert><a href="/logout">Log out</a></div>', False),
    ('<div aria-hidden="true"><a href="/logout">Log out</a></div>', False),
    ('<template><a href="/logout">Log out</a></template>', False),
    ('<button disabled>Sign out</button>', False),
    (f'<a href="{ORIGIN}:9443/logout">Log out</a>', False),
    (f'<form action="{FOREIGN_ORIGIN}"><input type="submit" value="Sign out"></form>', False),
    ('<span>Log out</span>', False),
    pytest.param(
        '<div style="height:0; overflow:hidden"><a href="/logout">Log out</a></div>',
        False, id="clipped-logout"),
    pytest.param(
        '<span id="label">Sign in</span>'
        '<a href="/logout" aria-labelledby="label">Log out</a>',
        False, id="labelled-by-sign-in"),
    pytest.param(
        f'<form action="{FOREIGN_ORIGIN}/logout">'
        '<button type="invalid">Sign out</button></form>',
        False, id="invalid-button-type-foreign-form"),
    pytest.param(account_panel(), True, id="collapsed-account-link"),
    pytest.param(
        FILTER_BUTTONS + account_panel(),
        True, id="filter-buttons-before-account"),
    pytest.param(
        account_panel() + FILTER_BUTTONS,
        True, id="filter-buttons-after-account"),
    pytest.param(
        FAQ_DISCLOSURES + NATIVE_ACCOUNT,
        True, id="faq-disclosures-before-native-account"),
    pytest.param(NATIVE_ACCOUNT, True, id="collapsed-native-account-link"),
    pytest.param(
        NATIVE_ACCOUNT.replace('<a ', '<a style="scale:0" '),
        False, id="collapsed-native-account-individual-zero-scale"),
    pytest.param(
        '<details><summary>Help</summary>' + LOGOUT + '</details>',
        False, id="collapsed-native-unrelated-summary"),
    pytest.param(
        account_panel(
            '<form action="/logout"><button type="submit">Sign out</button></form>',
            trigger=ACCOUNT_BUTTON.replace('>My account<', ' aria-label="Account menu"><'),
            state='style="display:none"'),
        True, id="collapsed-icon-account-submit"),
    pytest.param(
        account_panel('<ul><li>' + LOGOUT + '</li></ul>'),
        True, id="collapsed-account-list"),
    pytest.param(
        account_panel(trigger=ACCOUNT_BUTTON.replace('"false"', '"true"'), state=""),
        True, id="expanded-account-link"),
    pytest.param(account_panel(SIGN_IN), False, id="collapsed-account-signed-out"),
    pytest.param(
        account_panel(SIGN_IN) + '<div hidden>' + LOGOUT + '</div>',
        False, id="unrelated-hidden-logout"),
    pytest.param(
        account_panel(trigger=ACCOUNT_BUTTON.replace('My account', 'Menu')),
        False, id="generic-menu"),
    pytest.param(
        account_panel(trigger=ACCOUNT_BUTTON.replace('aria-controls="account-panel"', '')),
        False, id="no-explicit-ownership"),
    pytest.param(
        account_panel(trigger=ACCOUNT_BUTTON.replace('"account-panel"', '"missing"')),
        False, id="missing-panel"),
    pytest.param(
        account_panel(trigger=ACCOUNT_BUTTON.replace(
            'aria-controls="account-panel"', 'id="trigger" aria-controls="trigger"')),
        False, id="self-controlled-trigger"),
    pytest.param(
        account_panel(trigger=ACCOUNT_BUTTON.replace('>My account<', '><')),
        False, id="unlabeled-account-trigger"),
    pytest.param(
        account_panel(trigger='<form action="/account">' +
                      ACCOUNT_BUTTON.replace('type="button"', 'type="submit"') + '</form>'),
        False, id="submit-trigger"),
    pytest.param(
        account_panel() + '<div id="account-panel" hidden></div>',
        False, id="duplicate-panel-id"),
    pytest.param(
        account_panel(trigger=ACCOUNT_BUTTON.replace('"account-panel"', '"account-panel other"'))
        + '<div id="other" hidden></div>',
        False, id="multiple-panel-ids"),
    pytest.param(
        account_panel(trigger=ACCOUNT_BUTTON.replace('"false"', '"true"')),
        False, id="expanded-but-hidden-panel"),
    pytest.param(
        account_panel(trigger='<fieldset disabled>' + ACCOUNT_BUTTON + '</fieldset>'),
        False, id="disabled-trigger-ancestor"),
    pytest.param(
        account_panel(trigger='<div hidden>' + ACCOUNT_BUTTON + '</div>'),
        False, id="hidden-trigger"),
    pytest.param(
        ACCOUNT_BUTTON + '<div hidden>' + account_panel(trigger="") + '</div>',
        False, id="hidden-panel-ancestor"),
    pytest.param(
        ACCOUNT_BUTTON + '<details><summary>Help</summary>' +
        account_panel(trigger="") + '</details>',
        False, id="closed-details-panel-ancestor"),
    pytest.param(
        ACCOUNT_BUTTON + '<div style="height:0;overflow:hidden">' +
        account_panel(trigger="") + '</div>',
        False, id="clipped-panel-ancestor"),
    pytest.param(
        account_panel(LOGOUT.replace('<a ', '<a hidden ')),
        False, id="independently-hidden-action"),
    pytest.param(
        account_panel('<ul><li style="display:none">' + LOGOUT + '</li></ul>'),
        False, id="independently-hidden-list-item"),
    pytest.param(
        account_panel('<details><summary>More account options</summary>' +
                      LOGOUT + '</details>'),
        False, id="nested-collapsed-disclosure"),
    pytest.param(
        account_panel(LOGOUT.replace('<a ', '<a style="opacity:0" ')),
        False, id="transparent-action"),
    pytest.param(
        account_panel(LOGOUT.replace('<a ', '<a style="transform:scale(0)" ')),
        False, id="collapsed-action-zero-scale"),
    pytest.param(
        '<style>.logout { display: inline-block; transform: scale(0); }</style>'
        + account_panel(LOGOUT.replace('<a ', '<a class="logout" ')),
        False, id="collapsed-action-stylesheet-zero-scale"),
    pytest.param(
        account_panel(LOGOUT.replace('<a ', '<a style="filter:opacity(0)" ')),
        False, id="collapsed-action-opacity-filter"),
    pytest.param(
        account_panel(LOGOUT.replace('<a ', '<a aria-hidden="true" ')),
        False, id="aria-hidden-action"),
    pytest.param(
        account_panel(LOGOUT.replace('<a ', '<a style="clip-path:inset(50%)" ')),
        False, id="clipped-action"),
    pytest.param(
        account_panel('<form action="/logout"><button type="submit" disabled>'
                      'Log out</button></form>'),
        False, id="disabled-action"),
    pytest.param(account_panel(state="hidden inert"), False, id="inert-panel"),
    pytest.param(
        account_panel('<template>' + LOGOUT + '</template>'),
        False, id="template-in-panel"),
    pytest.param(
        account_panel('<noscript>' + LOGOUT + '</noscript>'),
        False, id="noscript-in-panel"),
    pytest.param(
        account_panel('<a href="/logout"><span hidden>Log out</span></a>'),
        False, id="hidden-logout-label"),
    pytest.param(
        '<span id="login-name">Sign in</span>' + account_panel(
            '<a href="/logout" aria-labelledby="login-name" aria-label="Log out">Log out</a>'),
        False, id="labelled-by-overrides-logout"),
    pytest.param(
        account_panel(LOGOUT.replace('/logout', ORIGIN + ':9443/logout')),
        False, id="collapsed-foreign-port"),
    pytest.param(
        f'<base href="{FOREIGN_ORIGIN}/">' + account_panel(),
        False, id="collapsed-foreign-base"),
    pytest.param(
        account_panel(LOGOUT.replace('/logout', '#logout')),
        False, id="collapsed-fragment"),
    pytest.param(
        account_panel(LOGOUT.replace('/logout', ' ')),
        False, id="collapsed-blank-href"),
    pytest.param(
        account_panel(LOGOUT.replace('/logout', 'javascript:void(0)')),
        False, id="collapsed-script-placeholder"),
    pytest.param(
        account_panel(LOGOUT.replace('/logout', USERINFO_ORIGIN + "/logout")),
        False, id="collapsed-credential-bearing-target"),
    pytest.param(
        account_panel('<button type="button">Log out</button>'),
        False, id="collapsed-targetless-button"),
    pytest.param(
        account_panel('<form><button type="submit">Log out</button></form>'),
        False, id="collapsed-submit-without-explicit-action"),
    pytest.param(
        account_panel('<form method="dialog" action="/logout">'
                      '<button type="submit">Log out</button></form>'),
        False, id="collapsed-submit-dialog-method"),
    pytest.param(
        account_panel('<form action="/logout"><button type="submit" '
                      f'formaction="{FOREIGN_ORIGIN}/">Sign out</button></form>'),
        False, id="collapsed-foreign-submit-override"),
    pytest.param(SIGN_IN + LOGOUT, False, id="visible-login-before-logout"),
    pytest.param(LOGOUT + SIGN_IN, False, id="visible-login-after-logout"),
    pytest.param(
        account_panel() + '<form action="/login"><button>Log in</button></form>',
        False, id="visible-login-conflicts-with-collapsed-logout"),
    pytest.param(
        account_panel() + '<form action="/login">'
        '<input type="image" alt="Sign in" src="data:image/gif;base64,'
        'R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"></form>',
        False, id="visible-image-submit-conflicts-with-collapsed-logout"),
    pytest.param(
        account_panel() + '<a href="/login">'
        '<span style="display:inline-block;overflow:hidden">Sign in</span></a>',
        False, id="visible-overflow-label-conflicts-with-collapsed-logout"),
    pytest.param(
        account_panel() + '<template>' + SIGN_IN + '</template>',
        True, id="hidden-login-template-is-not-a-conflict"),
    pytest.param(
        account_panel() + '<div hidden>' + SIGN_IN + '</div>',
        True, id="hidden-login-is-not-a-conflict"),
])
async def test_probe_checks_rendered_logout_controls(
        offline, signed_config, monkeypatch, control, verified):
    expected = site_profile.SIGNED_IN if verified else site_profile.UNVERIFIED
    await assert_rendered_signin_probe(offline, signed_config, monkeypatch, control, expected)


WATCHED_BADGE = '<span class="watchedVideoText">Watched</span>'
VIDEO_CARD = ('<ul><li class="videoBox">'
              '<a href="/view_video.php?viewkey=fixture-key">Episode A</a>'
              '{} </li></ul>')
WATCHED_CARD = VIDEO_CARD.format(WATCHED_BADGE)
COLLAPSED_HEADER = '<header><nav>Browse<div style="display:none">{}</div></nav></header>'
HIDDEN_LOGOUT = COLLAPSED_HEADER.format(LOGOUT)


@pytest.mark.integration
@pytest.mark.parametrize(("markup", "status", "expected"), [
    pytest.param(HIDDEN_LOGOUT + WATCHED_CARD, 200, site_profile.SIGNED_IN,
                 id="watched-text-in-video-box-with-hidden-logout"),
    pytest.param(
        COLLAPSED_HEADER.format('<a href="/logout.php?csrf=fixture-token">Log out</a>')
        + WATCHED_CARD, 200, site_profile.SIGNED_IN, id="logout-php-with-csrf"),
    pytest.param(
        COLLAPSED_HEADER.format(
            '<a href="/account?action=logout&amp;csrf=fixture-token">Log out</a>')
        + WATCHED_CARD, 200, site_profile.SIGNED_IN, id="account-logout-action-with-csrf"),
    pytest.param(
        HIDDEN_LOGOUT + WATCHED_CARD.replace(
            '</ul>', '<li class="videoBox"><a href="/view_video.php?viewkey=">'
            'Episode B</a>' + WATCHED_BADGE + '</li></ul>'),
        200, site_profile.SIGNED_IN, id="valid-watched-card-with-malformed-sibling"),
    pytest.param(
        HIDDEN_LOGOUT + WATCHED_CARD.replace('class="videoBox"', 'data-video-vkey="fixture-key"')
        .replace('watchedVideoText', 'watchedVideo'),
        200, site_profile.SIGNED_IN, id="watched-icon-in-keyed-card-with-hidden-logout"),
    pytest.param(WATCHED_CARD, 200, site_profile.UNVERIFIED, id="watched-only"),
    pytest.param(HIDDEN_LOGOUT + VIDEO_CARD.format(''), 200, site_profile.UNVERIFIED,
                 id="hidden-logout-only"),
    pytest.param(HIDDEN_LOGOUT + WATCHED_CARD.replace('<span ', '<span hidden '),
                 200, site_profile.UNVERIFIED, id="hidden-badge"),
    pytest.param(HIDDEN_LOGOUT + VIDEO_CARD.format('') + WATCHED_BADGE,
                 200, site_profile.UNVERIFIED, id="badge-outside-card"),
    pytest.param(HIDDEN_LOGOUT + WATCHED_CARD.replace('/view_video.php?viewkey=fixture-key',
                                                     '/watch/unrelated'),
                 200, site_profile.UNVERIFIED, id="badge-on-unrelated-link"),
    pytest.param(COLLAPSED_HEADER.format(LOGOUT.replace('/logout',
                                                       FOREIGN_ORIGIN + "/logout"))
                 + WATCHED_CARD, 200, site_profile.UNVERIFIED, id="foreign-logout"),
    pytest.param(COLLAPSED_HEADER.format(LOGOUT.replace('/logout', '#logout')) + WATCHED_CARD,
                 200, site_profile.UNVERIFIED, id="placeholder-logout"),
    pytest.param(HIDDEN_LOGOUT.replace('<header>', '<header hidden>') + WATCHED_CARD,
                 200, site_profile.UNVERIFIED, id="hidden-header"),
    pytest.param(
        HIDDEN_LOGOUT.replace('<header>', '<header style="height:0;overflow:hidden">')
        + WATCHED_CARD, 200, site_profile.UNVERIFIED, id="overflow-clipped-header"),
    pytest.param(HIDDEN_LOGOUT + WATCHED_CARD + SIGN_IN, 200, site_profile.UNVERIFIED,
                 id="visible-sign-in-conflict"),
    pytest.param(HIDDEN_LOGOUT + WATCHED_CARD, 401, site_profile.SIGNED_OUT,
                 id="http-sign-in-wall"),
])
async def test_probe_checks_watched_cards_with_hidden_logout(
        offline, signed_config, monkeypatch, markup, status, expected):
    offline.status = status
    await assert_rendered_signin_probe(offline, signed_config, monkeypatch, markup, expected)


async def assert_rendered_signin_probe(offline, signed_config, monkeypatch, markup, expected):
    from pathlib import Path

    from playwright.async_api import async_playwright

    async with async_playwright() as playwright:
        executable = Path(playwright.chromium.executable_path)
    if not executable.is_file():
        monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)

    async with async_playwright() as playwright:
        executable = Path(playwright.chromium.executable_path)
        if not executable.is_file():
            pytest.skip("No installed Playwright Chromium")
        browser = await playwright.chromium.launch(
            headless=True, executable_path=str(executable))
        try:
            context = await browser.new_context(service_workers="block")
            requests = []

            async def route_fixture(route):
                requests.append((route.request.method, route.request.url))
                if route.request.url == URL:
                    await route.fulfill(status=offline.status, content_type="text/html",
                                        body=offline.html)
                else:
                    await route.abort()

            await context.route("**/*", route_fixture)
            page = await context.new_page()
            offline.html = '<link rel="icon" href="data:,">' + LISTING + markup
            await page.goto(URL)
            await page.evaluate("""() => {
                window.probeEffects = [];
                const observer = new MutationObserver(records => {
                    window.probeEffects.push(...records.map(record => record.type));
                });
                observer.observe(document, {
                    subtree: true, childList: true, attributes: true, characterData: true
                });
                for (const event of ["click", "submit", "focusin", "mouseover", "toggle"]) {
                    document.addEventListener(event, () => window.probeEffects.push(event), true);
                }
            }""")
            offline.evaluate = page.evaluate

            async with session.EngineSession(signed_config, url=URL) as engine:
                result = await engine.probe_signin(URL)
            assert await page.evaluate("window.probeEffects") == []
            assert requests == [("GET", URL)]
            assert page.url == URL
            assert result.status == expected
            if expected == site_profile.SIGNED_IN:
                assert result.page.url == URL
                assert result.page.raw_html == offline.html
            else:
                assert result.page is None
            events = ["browser", "render"]
            if expected != site_profile.SIGNED_OUT:
                events.append("evaluate")
            assert kinds(offline) == events + ["closed"]
        finally:
            await browser.close()


def test_cancelled_result_cannot_offer_download_or_checkpoint(
        qtbot, qapp, mode, signed_window, offline, dialog_calls):
    win = signed_window
    assert win.start_run()
    box = question(win, qtbot)
    run_id = win.current_run.run_id

    cancelled = {
        "reason": "signin_cancelled", "signin_cancelled": True,
        "page_url": URL, "checkpoint_candidate": TITLE,
        "downloads": [{"filename": "Episode.mp4", "card_text": TITLE}],
    }
    if mode == logic.MODE_TITLE:
        cancelled.update(matched=True, completed=1, failed=0, skipped=0, total=1)
        win.bridge.marker_result.emit(run_id, URL, cancelled)
    else:
        cancelled.update(downloaded=["Episode.mp4"], failed=[], skipped=[])
        win.bridge.download_result.emit(run_id, cancelled)
    qapp.processEvents()
    assert not win.config["marker_checkpoints"]
    assert not win.config["download_records"]

    with qtbot.waitSignal(win.bridge.finished, timeout=5000):
        button(box, "Cancel").click()
    assert_cancelled(win, dialog_calls)


def test_closing_window_dismisses_pending_question(qtbot, signed_window, offline):
    win = signed_window
    assert win.start_run()
    question(win, qtbot)
    with qtbot.waitSignal(win.bridge.finished, timeout=5000):
        win.close()
        assert win.isVisible()
        assert not visible_questions(win)
    qtbot.waitUntil(lambda: not win.isVisible(), timeout=5000)
    assert "flow" not in kinds(offline)
    assert not win.config["marker_checkpoints"]


def test_inconsistent_opt_in_fails_closed(qtbot, mode, offline, signed_config):
    worker = worker_bridge.DownloadWorker()
    signed_config[site_profile.RUNTIME_ORIGIN_KEY] = ORIGIN + ":9443"
    with qtbot.waitSignal(worker.bridge.finished, timeout=5000):
        start(worker, mode, 1, signed_config)
    assert not offline.events
    assert not worker.running


def test_later_signin_wall_does_not_request_guest_consent(
        qtbot, mode, signed_window, offline, monkeypatch):
    from functools import partial
    from pathlib import Path

    import marker_range
    from engine.page_range import PageRangeRun
    from engine.signin import SIGN_IN_WALL_MESSAGE, SignInWallError

    win = signed_window
    win.download_page.set_page_range(1, 1)
    win.download_page.title_edit.setText("Tin Roof")
    offline.positive = True
    offline.html = (Path(__file__).parent / "fixtures/sites/grid/list.html").read_text(
        encoding="utf-8")

    class LaterWallResolver:
        def __init__(self, *_args, **_kwargs):
            pass

        async def fetch(self, card):
            offline.events.append(("fetch", card.text))
            raise SignInWallError(SIGN_IN_WALL_MESSAGE)

    monkeypatch.setattr(worker_bridge, "PageRangeRun",
                        partial(PageRangeRun, resolver_cls=LaterWallResolver))
    monkeypatch.setattr(worker_bridge, "MarkerRangeDownloader",
                        marker_range.MarkerRangeDownloader)
    monkeypatch.setattr(marker_range, "VideoResolver", LaterWallResolver)
    prompts = []
    win.bridge.signin_prompt.connect(lambda *args: prompts.append(args))

    with qtbot.waitSignal(win.bridge.finished, timeout=5000):
        assert win.start_run()

    assert kinds(offline) == ["browser", "render", "evaluate", "fetch", "closed"]
    assert offline.events[3][1] == "Blue Hour: A Walk"
    assert not prompts
    assert not win.config["marker_checkpoints"]
    assert SIGN_IN_WALL_MESSAGE in win.activity_page.text()


def test_stop_after_consent_before_guest_flow_installation(
        qtbot, signed_window, offline, monkeypatch):
    win = signed_window
    original = site_profile.guest_config
    entered = threading.Event()
    release = threading.Event()

    def delayed_guest_config(config):
        entered.set()
        assert release.wait(5)
        return original(config)

    monkeypatch.setattr(site_profile, "guest_config", delayed_guest_config)
    try:
        assert win.start_run()
        button(question(win, qtbot), "Continue without sign-in").click()
        qtbot.waitUntil(entered.is_set, timeout=5000)
        with qtbot.waitSignal(win.bridge.finished, timeout=5000):
            win.stop_run()
            release.set()
    finally:
        release.set()

    assert "flow" not in kinds(offline)
    assert not win.config["marker_checkpoints"]


def test_verified_activity_reports_safe_status(qtbot, signed_window, offline):
    win = signed_window
    offline.positive = True
    with qtbot.waitSignal(win.bridge.finished, timeout=5000):
        assert win.start_run()

    activity = win.activity_page.text()
    assert any("saved sign-in" in line.lower() and "verified" in line.lower()
               for line in activity.splitlines())
    assert "synthetic-marker" not in activity
    assert not visible_questions(win)


def test_retry_after_signing_in_rechecks_and_uses_fresh_listing(
        qtbot, signed_window, offline):
    win = signed_window
    offline.status, offline.html, offline.success = 401, LOGIN_FORM, False
    prompts = []
    win.bridge.signin_prompt.connect(lambda *args: prompts.append(args))

    assert win.start_run()
    box = question(win, qtbot)
    assert prompts[0][1] == site_profile.SIGNED_OUT
    with qtbot.waitSignal(win.bridge.finished, timeout=5000):
        button(box, "Cancel").click()

    listing = LISTING + account_panel()
    offline.status, offline.html, offline.success = 200, listing, True
    offline.positive = {"logout_control": True, "url": URL}
    with qtbot.waitSignal(win.bridge.finished, timeout=5000):
        assert win.start_run()

    assert len(prompts) == 1
    assert not visible_questions(win)
    assert kinds(offline).count("render") == 2
    assert kinds(offline).count("run") == 1
    flow = next(event for event in offline.events if event[0] == "flow")
    assert flow[2]["first_page"].raw_html == listing


def test_worker_cancellation_result_omits_listing_url(
        qtbot, mode, signed_window, offline, dialog_calls):
    win = signed_window
    bridge = win.bridge
    result_signal = (bridge.marker_result if mode == logic.MODE_TITLE
                     else bridge.download_result)
    assert win.start_run()
    box = question(win, qtbot)
    with qtbot.waitSignal(bridge.finished, timeout=5000):
        with qtbot.waitSignal(result_signal, timeout=5000) as result:
            button(box, "Cancel").click()

    assert result.args[-1]["reason"] == "signin_cancelled"
    assert "synthetic-marker" not in repr(result.args)
    assert URL not in repr(result.args)
    assert not result.args[-1].get("checkpoint_candidate")
    assert not result.args[-1].get("downloads")
    assert win.download_page.result_label.text() == logic.SIGNIN_CANCELLED_TEXT
    assert "synthetic-marker" not in win.activity_page.text()
    assert "flow" not in kinds(offline)
    assert_cancelled(win, dialog_calls)
