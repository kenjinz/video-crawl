"""Video Auto-Downloader - PySide6 / Fluent Widgets GUI application."""

# IMPORTANT: point Playwright/crawl4ai at the per-user browsers dir BEFORE any
# module that imports Playwright is loaded. Playwright reads
# PLAYWRIGHT_BROWSERS_PATH exactly once at import; the imports below
# (ui.worker_bridge -> browser/orchestrator/marker_range) transitively import
# it, so this must come first. See bootstrap.set_browser_env / design
# decision D-B3. The call is filesystem-free: the browsers dir itself is
# created inside the guarded paths (the selftest and the setup window's
# provisioning worker), where a failure can be reported instead of crashing
# the process before the flag guard or the splash exists.
import bootstrap
bootstrap.set_browser_env()

import copy
import os
import queue
import sys
import threading

import config as cfg

try:
    from version import __version__ as _APP_VERSION
except Exception:  # noqa: BLE001 - version.py is optional at runtime
    _APP_VERSION = "dev"


def _dispatch_startup_flags() -> bool:
    """Handle --version and --selftest before anything imports Qt.

    The windowed executable shows PyInstaller's error dialog for an uncaught
    startup exception, so a broken frozen Qt payload must surface through
    bootstrap's own "SELFTEST FAIL: qt: ..." reporting and exit code — not
    as an import error outside the guarded check. Returns True when the
    process is done (the caller exits 0); --selftest exits by itself.
    """
    if "--version" in sys.argv:
        print(_APP_VERSION)
        return True
    if "--selftest" in sys.argv:
        sys.exit(bootstrap.selftest())
    return False


if __name__ == "__main__":
    try:
        if _dispatch_startup_flags():
            sys.exit(0)
    except SystemExit:
        raise
    except Exception:  # noqa: BLE001 - never pop the bootloader's dialog
        sys.stderr.write("startup failed before the GUI could load\n")
        sys.exit(1)

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication
from qfluentwidgets import (
    FluentIcon, FluentWindow, NavigationItemPosition, Theme, setTheme,
)

import ui.logic as logic
from engine import site_profile
from marker_range import loose_key, marker_run_is_complete
from ui import dialogs
from ui.activity_page import ActivityPage
from ui.download_page import DownloadPage
from ui.settings_page import SettingsPage
from ui.setup_window import SetupWindow
from ui.worker_bridge import DownloadWorker


def _origin_of(url: str) -> str:
    """The URL's canonical origin, or "" when it is not a valid site URL."""
    try:
        return site_profile.origin_key(url)
    except ValueError:
        return ""


class MainWindow(FluentWindow):
    """The app window: a Download, an Activity and a Settings page.

    One run can be active at a time; the action button starts it and stops
    it. The window owns the live config and the worker; the pages never
    touch either.
    """

    def __init__(self, config: dict | None = None, *, worker=None):
        # The worker's bridge must be created on this (GUI) thread, so the
        # default DownloadWorker is constructed here, before anything else.
        self.config = config if config is not None else cfg.load_config()
        self.worker = worker if worker is not None else DownloadWorker()
        self.bridge = self.worker.bridge
        self.current_run: logic.RunState | None = None
        self.last_problem = ""
        # One serial for both runs and sign-in windows: a finished(run_id)
        # can never be mistaken for the other kind, and the sign-in
        # callbacks stay bound to the id and origin that started the window.
        self._run_serial = 0
        self._problem_bar = None
        self._signin_run_id: int | None = None
        self._signin_origin = ""
        self._signin_closing = False
        self._signin_prompt_dialog = None
        self._signin_prompt_run_id: int | None = None
        self._signin_prompt_seen_run_id: int | None = None
        self._run_opted_in = False
        self._run_closing = False

        super().__init__()

        self.download_page = DownloadPage(self)
        self.activity_page = ActivityPage(self)
        self.settings_page = SettingsPage(lambda: self.config, self)

        self.addSubInterface(
            self.download_page, FluentIcon.DOWNLOAD, "Download")
        self.addSubInterface(
            self.activity_page, FluentIcon.HISTORY, "Activity")
        self.addSubInterface(
            self.settings_page, FluentIcon.SETTING, "Settings",
            NavigationItemPosition.BOTTOM)

        self._connect_signals()
        self._connect_system_theme()
        self._apply_initial_state()
        self._apply_window_metrics()
        self.setWindowTitle(f"Video Auto-Downloader v{_APP_VERSION}")
        icon_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "app.ico")
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))

    # --- wiring ---------------------------------------------------------------

    def _connect_signals(self) -> None:
        page = self.download_page
        page.url_committed.connect(self._on_url_committed)
        page.url_edited.connect(lambda _text: self._refresh_sign_in())
        page.history_remove_requested.connect(self.remove_history_url)
        page.download_dir_chosen.connect(self._on_download_dir_chosen)
        page.action_clicked.connect(
            lambda: self.stop_run() if self.current_run else self.start_run())
        page.sign_in_clicked.connect(self._on_sign_in_clicked)
        page.use_sign_in_toggled.connect(self._on_use_sign_in_toggled)
        self.settings_page.settings_saved.connect(self._on_settings_saved)

        self.bridge.log.connect(self.log)
        self.bridge.stage.connect(self._on_stage)
        self.bridge.progress.connect(self._on_progress)
        self.bridge.download_result.connect(self._on_download_result)
        self.bridge.marker_result.connect(self._on_marker_result)
        self.bridge.finished.connect(self._on_finished)
        self.bridge.signin_result.connect(self._on_signin_result)
        self.bridge.signin_prompt.connect(self._on_signin_prompt)

    def _apply_initial_state(self) -> None:
        page = self.download_page
        page.set_history(self.config.get("url_history", []))
        page.set_download_dir(self.config.get("download_dir", ""))
        pagination = self.config.get("pagination") or {}
        page.set_page_range(
            pagination.get("start_page", 1), pagination.get("end_page", 1))
        self.log(logic.RESPONSIBLE_USE_NOTICE)
        self.settings_page.reload()
        self._refresh_sign_in()

    def _connect_system_theme(self) -> None:
        """Follow the system light/dark setting live.

        ``setTheme(Theme.AUTO)`` resolves the system theme once and is a
        no-op when the mode is already AUTO, so the window would otherwise
        keep the scheme it saw at startup. Qt reports later changes on the
        GUI thread; the signal is mapped to the resolved Fluent theme.
        """
        from PySide6.QtGui import QGuiApplication

        hints = QGuiApplication.styleHints()
        changed = getattr(hints, "colorSchemeChanged", None)
        if changed is not None:
            changed.connect(self._on_system_scheme_changed)

    def _on_system_scheme_changed(self, scheme) -> None:
        """Apply the scheme Qt just reported as the resolved Fluent theme."""
        if scheme == Qt.ColorScheme.Dark:
            setTheme(Theme.DARK)
        elif scheme == Qt.ColorScheme.Light:
            setTheme(Theme.LIGHT)
        # Unknown: nothing to resolve; Windows reports light or dark.

    def _apply_window_metrics(self) -> None:
        """A minimum size that keeps every Download-page control visible.

        The layout minimum is read directly (after invalidate(), because
        minimumSizeHint stays cached until the event loop runs). While a run
        is active the progress bar adds one row, and on a failed start one
        inline warning shows instead — a running run never has a warning
        (start_run clears both warnings), so the allowance is the taller of
        the two rows, not their sum. The 48 is the Fluent title bar offset.
        """
        page = self.download_page
        layout = page.layout()
        layout.invalidate()
        hint = layout.minimumSize()
        extra_row = max(page.progress_bar.minimumSizeHint().height(),
                        page.url_warning.minimumSizeHint().height())
        nav = self.navigationInterface.width() or 48
        # Compact horizontally (the fields carry long text; the window does
        # not), with air between the cards and rows vertically: the owner
        # found the old 700/1000 width too wide and the 4-8px gaps cramped.
        self.setMinimumSize(
            max(600, hint.width() + nav + 12),
            max(420, hint.height() + extra_row + layout.spacing() + 54),
        )
        self.resize(max(640, self.minimumWidth()),
                    max(560, self.minimumHeight()))

    # --- starting and stopping a run -------------------------------------------

    def start_run(self) -> bool:
        """Start one run; False (and nothing else) when it can't start."""
        if self.current_run is not None:
            return False
        if self._signin_run_id is not None:
            return False  # a sign-in window is open; it must close first

        page = self.download_page
        url = logic.normalize_url(page.url_text())
        if not url:
            page.show_url_warning(logic.URL_MISSING_TEXT)
            return False
        page.set_url_text(url)
        self._refresh_sign_in()

        title = ""
        if page.mode() == logic.MODE_TITLE:
            title = page.title_text().strip()
            if not title:
                page.show_title_warning(logic.TITLE_MISSING_TEXT)
                return False

        download_dir = page.download_dir().strip()
        if download_dir:
            self.config["download_dir"] = download_dir
        if page.mode() == logic.MODE_RANGE:
            from_page, to_page = page.page_range()
            self.config.setdefault("pagination", {})
            self.config["pagination"].update(
                logic.page_range_settings(from_page, to_page))

        cfg.add_url_to_history(self.config, url)
        page.set_history(self.config.get("url_history", []))
        cfg.save_config(self.config)
        cfg.ensure_download_dir(self.config)

        # Only a run that really starts clears the last problem.
        page.show_url_warning("")
        page.show_title_warning("")
        page.set_result("")
        self.last_problem = ""
        self.close_problem_bar()

        self._run_serial += 1
        run_id = self._run_serial
        if page.mode() == logic.MODE_TITLE:
            self.current_run = logic.RunState(run_id=run_id, kind=logic.MODE_TITLE)
            status = logic.STAGE_SEARCHING_TITLE
        else:
            pages = logic.requested_pages(from_page, to_page)
            self.current_run = logic.RunState(
                run_id=run_id, kind=logic.MODE_RANGE, pages=pages)
            status = logic.STAGE_OPENING_BROWSER
        page.set_status(status)
        page.set_running(True)
        page.progress_view.reset()

        # The worker gets a snapshot of the config as it is at run start.
        # Editing Save to or the Settings page mutates the live dict after
        # this point; the running flows must keep reading the values the
        # run began with (a range run builds each yt-dlp call from
        # config["download_dir"]).
        run_config = copy.deepcopy(self.config)
        # Private per-run opt-in, derived only on the snapshot so the live
        # config (and any later save of it) never carries it: the origin's
        # dedicated profile overrides the legacy shared dir for this run
        # alone. Public runs keep every existing default.
        run_origin = _origin_of(url)
        opted_in = bool(run_origin and page.use_sign_in_checked())
        if opted_in:
            run_config[site_profile.RUNTIME_ORIGIN_KEY] = run_origin
        self._run_opted_in = opted_in
        self._run_closing = False
        if self.current_run.kind == logic.MODE_TITLE:
            self.worker.start_marker(
                run_id, url, title, run_config, exact=page.exact_title())
        else:
            self.worker.start_page_range(run_id, url, run_config)
        return True

    def stop_run(self) -> None:
        """Ask the live worker to stop after the current video."""
        run = self.current_run
        if run is None:
            return
        # A pending sign-in question settles as Cancel; Stop never authorizes
        # a guest run. The worker's reserved cancel event wakes its waiter.
        self._dismiss_signin_prompt()
        # Stop reaches a worker only once one exists; during browser launch
        # there is none, and the request is not forwarded.
        sent = self.worker.request_stop()
        run.stop = "requested" if sent else (run.stop or "not_sent")
        if not run.has_result:
            page = self.download_page
            page.set_status(logic.stop_status(sent))
        self.download_page.set_stop_pending()

    # --- log, problems and stage ----------------------------------------------

    def log(self, message) -> None:
        """GUI-thread entry for every worker and window message."""
        text = logic.log_line(message)
        self.activity_page.append(text)
        try:
            problem = logic.problem_line(text)
            if problem is not None:
                self.show_problem(problem)
        except Exception:  # noqa: BLE001 - the transcript must still get the line
            pass
        run = self.current_run
        if run is None:
            return
        try:
            stage = logic.stage_from_log(run, text)
            if stage is not None:
                # Once the list has rows, its counts are the status line.
                if not self.download_page.progress_view.model.has_rows:
                    self.download_page.set_status(stage)
                run.downloading = True
        except Exception:  # noqa: BLE001 - the transcript must still get the line
            pass

    def show_problem(self, line: str) -> None:
        """Show one problem line; only one InfoBar is open at a time.

        The raw line is the InfoBar content — the Activity log, last_problem
        and the tests see it unchanged. The bar carries no separate title:
        the line already announces itself ("ERROR: ..."), so a title would
        only repeat it.
        """
        self.close_problem_bar()
        self.last_problem = line
        self._problem_bar = dialogs.show_error_bar(self, "", line)

    def close_problem_bar(self) -> None:
        if self._problem_bar is None:
            return
        bar, self._problem_bar = self._problem_bar, None
        try:
            bar.close()
        except RuntimeError:  # the bar may already be gone
            pass

    def _on_stage(self, run_id: int, text: str) -> None:
        """A stage from the worker, only for the run that is still live."""
        run = self.current_run
        if run is None or run.run_id != run_id:
            return
        # A later stage never replaces a stop request or a downloading stage.
        if run.stop == "requested" or run.downloading:
            return
        # Once the list has rows, its counts are the status line.
        if self.download_page.progress_view.model.has_rows:
            return
        self.download_page.set_status(text)

    def _on_progress(self, run_id: int, event) -> None:
        """A progress event for the live run feeds the Download page list."""
        run = self.current_run
        if run is None or run.run_id != run_id:
            return
        page = self.download_page
        view = page.progress_view
        view.apply(event)
        if not view.model.has_rows:
            return
        page.hide_busy_bar()
        # A stop request's status text stays until the run ends.
        if run.stop != "requested":
            page.set_status(view.model.status_text(run.kind))

    # --- run results -----------------------------------------------------------

    def _on_download_result(self, run_id: int, results: dict) -> None:
        run = self.current_run
        if run is None or run.run_id != run_id:
            return
        run.has_result = True
        # Cancelled at the sign-in gate: neutral copy, no candidate, no
        # download record and no checkpoint mutation.
        if logic.download_result_text(results, run) == logic.SIGNIN_CANCELLED_TEXT:
            self.download_page.set_result(logic.SIGNIN_CANCELLED_TEXT)
            return
        self.record_downloads(results.get("page_url", ""), results.get("downloads"))
        if results.get("checkpoint_candidate"):
            self.save_checkpoint(results.get("page_url", ""),
                                 results["checkpoint_candidate"])
        self.download_page.set_result(
            logic.download_result_text(results, run))

    def _on_marker_result(self, run_id: int, url: str, summary: dict) -> None:
        run = self.current_run
        if run is None or run.run_id != run_id:
            return
        run.has_result = True
        # Guard before records/checkpoints: even a malformed cancelled
        # payload can never offer a candidate or warning.
        if logic.marker_result_text(summary) == logic.SIGNIN_CANCELLED_TEXT:
            self.download_page.set_result(logic.SIGNIN_CANCELLED_TEXT)
            return
        self.record_downloads(url, summary.get("downloads"))
        saved = self.persist_marker_checkpoint(url, summary)
        self.download_page.set_result(logic.marker_result_text(summary))
        message = logic.marker_failures_message(
            summary.get("failures", []), saved)
        if message is not None:
            dialogs.show_warning_box(
                self, "Video downloads failed", message)

    def _dismiss_signin_prompt(self) -> None:
        """Close and dispose the one tracked question without answering Continue."""
        dialog, self._signin_prompt_dialog = self._signin_prompt_dialog, None
        self._signin_prompt_run_id = None
        if dialog is not None:
            try:
                dialog.close()
            except RuntimeError:
                pass
            try:
                dialog.setParent(None)
            except RuntimeError:
                pass
            try:
                dialog.deleteLater()
            except RuntimeError:
                pass

    def _answer_signin_prompt(self, run_id: int, continue_guest: bool) -> bool:
        """Accept one GUI answer for the live, non-stopped pending prompt."""
        run = self.current_run
        if run is None or run.run_id != run_id:
            return False
        if self._signin_prompt_run_id != run_id:
            return False
        can_continue = (continue_guest is True and run.stop != "requested"
                        and not self._run_closing and not self._signin_closing)
        self._dismiss_signin_prompt()
        try:
            return bool(self.worker.answer_signin_prompt(
                run_id, bool(can_continue)))
        except Exception:  # noqa: BLE001 - a failed answer cancels safely
            return False

    def _on_signin_prompt(self, run_id: int, status: str) -> None:
        """Open one nonblocking saved-sign-in question for the live run."""
        run = self.current_run
        if run is None or run.run_id != run_id:
            return
        if run.stop == "requested" or self._run_closing or self._signin_closing:
            return
        if (self._signin_prompt_dialog is not None
                or self._signin_prompt_run_id is not None
                or self._signin_prompt_seen_run_id == run_id):
            return
        self._signin_prompt_seen_run_id = run_id
        self._signin_prompt_run_id = run_id

        def _on_answer(continue_guest):
            self._answer_signin_prompt(run_id, continue_guest)

        try:
            dialog = dialogs.ask_continue_without_signin(
                self, status, _on_answer)
        except Exception:  # noqa: BLE001 - dialog failure settles as Cancel
            dialog = None
        if dialog is None:
            # Settle the worker as Cancel if the question could not open.
            if self._signin_prompt_run_id == run_id:
                self._signin_prompt_run_id = None
                try:
                    self.worker.answer_signin_prompt(run_id, False)
                except Exception:  # noqa: BLE001
                    pass
            return
        self._signin_prompt_dialog = dialog

    def _on_finished(self, run_id: int) -> None:
        """Settle the page when a worker thread is done, either kind."""
        if self._signin_run_id is not None and run_id == self._signin_run_id:
            # The sign-in window's thread settled; its result line already
            # arrived. Both actions are available again.
            self._signin_run_id = None
            self._signin_origin = ""
            self.download_page.set_sign_in_busy(False)
            if self._signin_closing:
                self._signin_closing = False
                self.close()  # the deferred app exit, now that cleanup is done
            return
        run = self.current_run
        if run is None or run.run_id != run_id:
            return
        if self._signin_prompt_run_id == run_id:
            self._dismiss_signin_prompt()
        if self._signin_prompt_seen_run_id == run_id:
            self._signin_prompt_seen_run_id = None
        if not run.has_result:
            self.download_page.set_result(logic.NO_RESULT_TEXT)
        self.download_page.progress_view.finish()
        self.download_page.set_status(logic.STAGE_READY)
        self.download_page.set_running(False)
        self.current_run = None
        self._run_opted_in = False
        self._refresh_sign_in()
        if self._run_closing:
            self._run_closing = False
            self.close()  # deferred exit after the opted-in run fully settled

    # --- optional site sign-in --------------------------------------------------

    def _on_url_committed(self, url: str) -> None:
        """A committed URL loads its checkpoint and re-reads its origin."""
        self.load_marker_checkpoint()
        self._refresh_sign_in()

    def _refresh_sign_in(self) -> None:
        """Push the current URL's sign-in state to the page."""
        url = logic.normalize_url(self.download_page.url_text())
        origin = _origin_of(url)
        enabled = bool(origin) and site_profile.is_enabled(self.config, url)
        self.download_page.refresh_sign_in(bool(origin), origin, enabled)

    def _on_sign_in_clicked(self) -> None:
        """Open the app's own sign-in window for the URL's origin."""
        if self.current_run is not None or self._signin_run_id is not None:
            return
        url = logic.normalize_url(self.download_page.url_text())
        origin = _origin_of(url)
        if not origin:
            return  # the button is disabled for this; nothing to open
        self._run_serial += 1
        run_id = self._run_serial
        if not self.worker.start_signin(run_id, url, copy.deepcopy(self.config)):
            return
        self._signin_run_id = run_id
        self._signin_origin = origin
        self.download_page.set_sign_in_busy(True)
        self.download_page.set_sign_in_note(
            logic.sign_in_window_open_text(origin))

    def _on_use_sign_in_toggled(self, checked: bool) -> None:
        """Persist reuse for the current origin; unticking keeps the profile."""
        url = logic.normalize_url(self.download_page.url_text())
        origin = _origin_of(url)
        if not origin:
            return
        if site_profile.set_origin_enabled(self.config, url, checked):
            self._save_sign_in_origins()
        if not checked:
            self.download_page.set_sign_in_note("")

    def _on_signin_result(self, run_id: int, ok: bool) -> None:
        """One sign-in window completed; a stale id is ignored."""
        if run_id != self._signin_run_id:
            return
        origin = self._signin_origin
        if ok:
            # Reuse is OFFERED, never switched on by the app: the checkbox
            # stays in the user's hands, including right after a login.
            # No job, checkpoint, activity record or URL-history entry
            # comes from a sign-in.
            self._refresh_sign_in()
            self.download_page.set_sign_in_note(logic.sign_in_saved_text(origin))
        else:
            self.download_page.set_sign_in_note(logic.SIGN_IN_FAILED_TEXT)

    def _save_sign_in_origins(self) -> None:
        """Persist the enabled-origins list; a failure surfaces as a problem."""
        try:
            cfg.save_config(self.config)
        except (OSError, TypeError, ValueError):
            self.show_problem("ERROR: the sign-in setting could not be saved")

    # --- checkpoints -----------------------------------------------------------

    def load_marker_checkpoint(self) -> None:
        """Load the checkpoint of the URL in the field into the title panel."""
        self.download_page.display_checkpoint(
            cfg.get_marker_checkpoint(self.config,
                                       self.download_page.url_text()))

    def persist_marker_checkpoint(self, url: str, summary: dict) -> bool:
        """Save the run's checkpoint; False when it was not saved."""
        if not marker_run_is_complete(summary):
            return False
        return self.save_checkpoint(url, summary["checkpoint_candidate"])

    def save_checkpoint(self, url: str, candidate: str) -> bool:
        """Store ``candidate`` as the URL's title point; False when not saved."""
        updated = dict(self.config)
        key = cfg.set_marker_checkpoint(updated, url, candidate)
        if not key:
            return False
        try:
            cfg.save_config(updated)
        except (OSError, TypeError, ValueError) as exc:
            self.log(f"Marker checkpoint could not be saved: {exc}")
            return False
        self.config = updated
        if cfg.normalize_marker_checkpoint_url(
                self.download_page.url_text()) == key:
            self.download_page.display_checkpoint(
                cfg.get_marker_checkpoint(updated, url))
        self.log(f"Saved checkpoint: {candidate}")
        return True

    def remove_history_url(self, url: str) -> None:
        """Forget one URL; the checkpoint itself stays saved."""
        cfg.remove_url_from_history(self.config, url)
        cfg.save_config(self.config)
        self.download_page.set_history(self.config.get("url_history", []))
        if url == self.download_page.url_text().strip():
            self.download_page.set_url_text("")
            self.download_page.display_checkpoint("")
        self._refresh_sign_in()

    # --- settings, first run and close -------------------------------------------

    def _on_download_dir_chosen(self, path: str) -> None:
        self.config["download_dir"] = path
        cfg.save_config(self.config)

    def _on_settings_saved(self, merged: dict) -> None:
        self.config = merged
        self.log("Settings saved.")

    def record_downloads(self, url: str, downloads) -> None:
        """Remember file name -> card text so a pasted file name finds its card."""
        pairs = [(loose_key(d.get("filename", "")), d.get("card_text", ""))
                 for d in downloads or [] if isinstance(d, dict)]
        if not url or not pairs:
            return
        cfg.record_downloads(self.config, url, pairs)
        try:
            cfg.save_config(self.config)
        except Exception as exc:  # noqa: BLE001 - a lost record must not end the run
            self.log(f"Download record could not be saved: {exc}")

    def closeEvent(self, event) -> None:
        """Stop a live run on close; wait for a sign-in window to settle."""
        if self._signin_run_id is not None:
            # The sign-in window is owned by its worker loop: request its
            # cancellation and defer this window's exit until the thread has
            # fully closed the browser and released the profile
            # (finished). Nothing blocks Qt.
            if not self._signin_closing:
                self._signin_closing = True
                self.worker.request_stop()
            event.ignore()
            return
        if self.current_run is not None:
            self._dismiss_signin_prompt()
            if self._run_opted_in:
                # An opted-in run owns profile teardown (and maybe a pending
                # question): defer exit until its matching finished arrives.
                if not self._run_closing:
                    self._run_closing = True
                    self.worker.request_stop()
                event.ignore()
                return
            self.worker.request_stop()
        event.accept()


def run_bootstrap_with_splash(app) -> None:
    """Run first-run provisioning, showing a small progress window.

    Provisioning runs on a worker thread (Chromium installation blocks for
    minutes inside subprocess.run); its progress messages are delivered to
    the setup window on the GUI thread through a queue the loop below drains.
    The window stays unclosable until the work is done. On BootstrapError,
    show the actionable message and exit non-zero (the GUI can't run without
    Chromium).
    """
    window = SetupWindow()
    window.show()

    messages = queue.Queue()
    done = threading.Event()
    errors: list = []

    def work() -> None:
        try:
            bootstrap.ensure_runtime(progress=messages.put)
        except bootstrap.BootstrapError as exc:
            errors.append(exc)
        except Exception as exc:  # noqa: BLE001 - must never read as success
            # Unexpected provisioning failures (e.g. the app-data directory
            # cannot be created, or the installer output cannot be decoded)
            # reach the GUI thread as a setup error too.
            errors.append(bootstrap.BootstrapError(
                f"Setup could not complete: {exc}"))
        finally:
            done.set()

    threading.Thread(target=work, daemon=True).start()

    # Keep the window painting while the worker runs; every message is
    # applied on this, the GUI thread.
    while not done.wait(0.05):
        app.processEvents()
        _drain_setup_messages(window, messages)
    app.processEvents()
    _drain_setup_messages(window, messages)

    window.finish()

    if errors:
        dialogs.show_error_box(None, "Setup failed", str(errors[0]))
        sys.exit(1)


def _drain_setup_messages(window: SetupWindow, messages: queue.Queue) -> None:
    try:
        while True:
            window.set_message(messages.get_nowait())
    except queue.Empty:
        pass


def main() -> None:
    # --version / --selftest: headless, no GUI, no provisioning download.
    if "--version" in sys.argv:
        print(_APP_VERSION)
        return
    if "--selftest" in sys.argv:
        sys.exit(bootstrap.selftest())

    app = QApplication(sys.argv)
    setTheme(Theme.AUTO)
    # Mica is the FluentWindow default on Windows 11; it stays enabled.
    run_bootstrap_with_splash(app)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
