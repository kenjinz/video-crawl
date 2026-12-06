"""Video Auto-Downloader - Tkinter GUI Application."""

# IMPORTANT: point Playwright/crawl4ai at the per-user browsers dir BEFORE any
# module that imports Playwright is loaded. Playwright reads
# PLAYWRIGHT_BROWSERS_PATH exactly once at import; the imports below
# (browser/orchestrator/marker_range) transitively import it, so this must come
# first. See bootstrap.set_browser_env / design decision D-B3.
import bootstrap
bootstrap.set_browser_env()

import re
import sys
import asyncio
import threading
import queue
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext
from typing import Optional

from config import (
    load_config, save_config,
    auto_detect_adguard_extension_path, ensure_download_dir,
    add_url_to_history, remove_url_from_history,
    get_marker_checkpoint, normalize_marker_checkpoint_url, set_marker_checkpoint,
)
from browser import BrowserManager
from orchestrator import DownloadOrchestrator
from marker_range import MarkerRangeDownloader, marker_run_is_complete
import gui_theme

# Logged lines that start with one of these report a failure the user must see.
# Matching is anchored, so a video title that contains "ERROR" never matches.
_PROBLEM_PREFIXES = (
    "ERROR: ",
    "ERROR launching browser: ",
    "Marker checkpoint could not be saved: ",
    "[dl] FAILED after ",
)
# Width of the wrapping hint. It fits the narrowest panel at the 700-px minimum.
_HINT_WIDTH = 300


# The one log line that says a marker run has found its title and starts
# downloading. It must match completely, so a video title can't imitate it.
# DOTALL: a title may contain a newline, and the message is one queue item.
_MARKER_DOWNLOADING = re.compile(
    r"Marker matched: '.*'\. Downloading [1-9]\d* video\(s\)\.", re.DOTALL)
# orchestrator.py logs this, with its leading blank line, before every video.
_VIDEO_STARTED = re.compile(r"\n--- Video [1-9]\d*/[1-9]\d* ---")


def _log_line(message) -> str:
    """The text of a log message. An object that can't be printed gets a placeholder."""
    try:
        return str(message)
    except Exception:  # noqa: BLE001 - a broken __str__ must not stop the log
        return "<log message could not be displayed>"


def _screen_room(widget):
    """(width, height) a window may use: the screen less a title bar and taskbar."""
    width, height = widget.winfo_screenwidth(), widget.winfo_screenheight()
    return width, height - max(80, height // 8)


def _is_problem(line: str) -> bool:
    """Tell whether a logged line reports a failure the user must see."""
    if line.startswith("[scan] page "):
        return " failed to render twice" in line
    return line.startswith(_PROBLEM_PREFIXES)


class App:
    """Main application window."""

    def __init__(self):
        self.config = load_config()
        self.root = tk.Tk()
        try:
            from version import __version__ as _ver
        except Exception:
            _ver = "dev"
        self.root.title(f"Video Auto-Downloader v{_ver}")
        self.root.minsize(700, 500)

        # Message queue for thread-safe logging
        self._log_queue = queue.Queue()

        # State
        self._browser_manager: Optional[BrowserManager] = None
        self._orchestrator: Optional[DownloadOrchestrator] = None
        self._marker_dl: Optional[MarkerRangeDownloader] = None
        self._running = False
        self._async_loop: Optional[asyncio.AbstractEventLoop] = None

        self._build_ui()
        self._set_opening_size()
        self._check_first_run()
        self._poll_log_queue()

    def _set_opening_size(self):
        """Derive the minimum size from the layout, then open with some air.

        At ordinary scaling the layout needs less than 700x500, so that stays
        the minimum. At higher scaling the minimum grows to what the layout
        requests, so no control is squeezed or cut off; the screen limits both.
        """
        self.root.update_idletasks()
        room_w, room_h = _screen_room(self.root)
        min_w = min(max(700, self.root.winfo_reqwidth()), room_w)
        min_h = min(max(500, self.root.winfo_reqheight()), room_h)
        self.root.minsize(min_w, min_h)
        width = min(max(900, min_w), room_w)
        height = min(max(min_h, self.root.winfo_reqheight() + self._theme.pad * 4), room_h)
        self.root.geometry(f"{width}x{height}")

    def _panel(self, parent, title, row, column, **grid):
        """Add a panel to parent's grid and return it. Without a title it has no heading."""
        # Rows are tighter than columns so that the panels fit a short window.
        pad, gap = self._theme.pad, max(1, self._theme.pad // 2)
        if title:
            panel = ttk.Labelframe(
                parent, text=title, style="Panel.TLabelframe", padding=(pad, gap, pad, gap))
        else:
            panel = ttk.Frame(parent, style="Panel.TFrame", padding=(pad, gap, pad, gap))
        panel.grid(row=row, column=column, sticky="nsew", **grid)
        return panel

    def _labeled(self, parent, row, text, widget, sticky="ew"):
        """Grid a muted label and its field as one row of a two-column panel."""
        gap = max(1, self._theme.pad // 2)
        above = {"pady": (gap, 0)} if row else {}
        ttk.Label(parent, text=text, style="Muted.TLabel").grid(
            row=row, column=0, sticky="w", padx=(0, gap), **above)
        widget.grid(row=row, column=1, sticky=sticky, **above)

    def _text_line(self, parent, variable, style="TLabel"):
        """A label for variable text: long text is clipped, never widens a row."""
        return ttk.Label(parent, textvariable=variable, style=style, width=1, anchor="w")

    def _build_ui(self):
        """Build the main UI: a static grid of panels plus a Details window."""
        self._theme = gui_theme.apply_theme(self.root)
        gap = max(1, self._theme.pad // 2)

        # Rows 0-3 keep their size; row 4 takes any extra height.
        main = ttk.Frame(self.root, padding=(self._theme.pad, gap, self._theme.pad, gap))
        main.pack(fill=tk.BOTH, expand=True)
        main.columnconfigure(0, weight=1, uniform="modes")
        main.columnconfigure(1, weight=1, uniform="modes")
        main.rowconfigure(4, weight=1)

        # --- Header ---
        header = ttk.Frame(main)
        header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, gap))
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text="Video Auto-Downloader", style="Title.TLabel").grid(
            row=0, column=0, sticky="w")
        self._details_btn = ttk.Button(header, text="Details", command=self._show_details)
        self._details_btn.grid(row=0, column=1, padx=(gap, 0))
        self._settings_btn = ttk.Button(header, text="Settings", command=self._open_settings)
        self._settings_btn.grid(row=0, column=2, padx=(gap, 0))

        # --- Source ---

        source = self._panel(main, None, 1, 0, columnspan=2, pady=(0, gap))
        source.columnconfigure(1, weight=1)
        self._url_var = tk.StringVar()
        # Editable combobox: type a new URL or pick a previously-used one.
        self._url_combo = ttk.Combobox(
            source, textvariable=self._url_var, width=20,
            values=self.config.get("url_history", []),
        )
        self._labeled(source, 0, "URL", self._url_combo)
        self._bind_marker_checkpoint_events()

        # Remove the current URL from saved history.
        self._url_remove_btn = ttk.Button(
            source, text="Remove", command=self._remove_current_url
        )
        self._url_remove_btn.grid(row=0, column=2, sticky="ew", padx=(gap, 0))

        self._path_var = tk.StringVar(value=self.config.get("download_dir", ""))
        self._labeled(
            source, 1, "Save to",
            ttk.Entry(source, textvariable=self._path_var, width=20))
        ttk.Button(source, text="Browse...", command=self._browse_path).grid(
            row=1, column=2, sticky="ew", padx=(gap, 0), pady=(gap, 0))

        # --- Download up to title ---
        marker = self._panel(
            main, "Download up to title", 2, 0, padx=(0, gap), pady=(0, gap))
        marker.columnconfigure(1, weight=1)
        self._marker_title_var = tk.StringVar()
        self._labeled(
            marker, 0, "Stop at title",
            ttk.Entry(marker, textvariable=self._marker_title_var, width=10))

        self._saved_checkpoint_var = tk.StringVar(
            value="Saved checkpoint: none for this URL"
        )
        self._text_line(marker, self._saved_checkpoint_var, "Muted.TLabel").grid(
            row=1, column=0, columnspan=2, sticky="ew", pady=(gap, 0))
        ttk.Label(
            marker, style="Muted.TLabel", wraplength=_HINT_WIDTH, justify="left",
            text="Newer videos only. The matching title is skipped.",
        ).grid(row=2, column=0, columnspan=2, sticky="ew", pady=(gap, 0))

        # The spacer row keeps both action buttons on the panels' bottom line.
        marker.rowconfigure(3, weight=1)
        self._marker_btn = ttk.Button(
            marker, text="Download up to title", style="Primary.TButton",
            command=self._start_marker_download)
        self._marker_btn.grid(row=4, column=0, columnspan=2, sticky="e", pady=(gap, 0))

        # --- Pagination ---
        pagination = self._panel(
            main, "Pagination (Start download all)", 2, 1, pady=(0, gap))
        pagination.columnconfigure(3, weight=1)
        self._pagination_enabled_var = tk.BooleanVar(
            value=self.config.get("pagination", {}).get("enabled", False)
        )
        ttk.Checkbutton(
            pagination, text="Enable pagination",
            variable=self._pagination_enabled_var
        ).grid(row=0, column=0, columnspan=4, sticky="w")
        self._start_page_var = tk.StringVar(
            value=str(self.config.get("pagination", {}).get("start_page", 1))
        )
        self._end_page_var = tk.StringVar(
            value=str(self.config.get("pagination", {}).get("end_page", 1))
        )
        self._page_selector_var = tk.StringVar(
            value=self.config.get("pagination", {}).get("page_number_selector", "")
        )
        # Start and end page share a row; the selector below spans the same width.
        ttk.Label(pagination, text="Start page", style="Muted.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, gap), pady=(gap, 0))
        ttk.Entry(pagination, textvariable=self._start_page_var, width=4).grid(
            row=1, column=1, sticky="w", pady=(gap, 0))
        ttk.Label(pagination, text="End page", style="Muted.TLabel").grid(
            row=1, column=2, sticky="w", padx=(gap, gap), pady=(gap, 0))
        ttk.Entry(pagination, textvariable=self._end_page_var, width=4).grid(
            row=1, column=3, sticky="w", pady=(gap, 0))
        ttk.Label(pagination, text="Page selector", style="Muted.TLabel").grid(
            row=2, column=0, sticky="w", padx=(0, gap), pady=(gap, 0))
        ttk.Entry(pagination, textvariable=self._page_selector_var, width=4).grid(
            row=2, column=1, columnspan=3, sticky="ew", pady=(gap, 0))

        pagination.rowconfigure(3, weight=1)
        self._start_btn = ttk.Button(
            pagination, text="Start download all", style="Primary.TButton",
            command=self._start_download)
        self._start_btn.grid(row=4, column=0, columnspan=4, sticky="e", pady=(gap, 0))

        # --- Status ---
        status = self._panel(main, None, 3, 0, columnspan=2)
        status.columnconfigure(0, weight=1)
        self._status_var = tk.StringVar(value="Ready")
        self._text_line(status, self._status_var, "Status.TLabel").grid(
            row=0, column=0, sticky="ew")
        self._stop_btn = ttk.Button(
            status, text="Stop", style="Danger.TButton",
            command=self._stop_download, state=tk.DISABLED)
        self._stop_btn.grid(row=0, column=1, sticky="e", padx=(gap, 0))

        self._progress_var = tk.StringVar(value="")
        self._text_line(status, self._progress_var).grid(
            row=1, column=0, columnspan=2, sticky="ew", pady=(gap, 0))

        self._problem_var = tk.StringVar(value="")
        self._text_line(status, self._problem_var, "Problem.TLabel").grid(
            row=2, column=0, columnspan=2, sticky="ew", pady=(gap, 0))

        self._build_details_window()
        self._url_combo.focus_set()

    def _build_details_window(self):
        """Create the window that holds the transcript. It starts hidden."""
        theme = self._theme
        self._details_placed = False
        self._log_window = tk.Toplevel(self.root)
        # Withdraw before the first idle pass: nothing flashes or takes focus.
        self._log_window.withdraw()
        self._log_window.title("Details: Video Auto-Downloader")
        self._log_window.geometry("760x420")
        self._log_window.minsize(420, 240)
        self._log_window.configure(background=gui_theme.PALETTE["canvas"])
        self._log_window.protocol("WM_DELETE_WINDOW", self._hide_details)
        self._log_window.bind("<Escape>", lambda _event: self._hide_details())

        frame = ttk.Frame(self._log_window, padding=theme.pad)
        frame.pack(fill=tk.BOTH, expand=True)
        # Packed first and at the bottom, so Clear Log stays reachable however
        # small the window gets; the transcript takes whatever space is left.
        ttk.Button(frame, text="Clear Log", command=self._clear_log).pack(
            side=tk.BOTTOM, anchor=tk.E, pady=(max(1, theme.pad // 2), 0))
        # width and height only seed the requested size; they are kept tiny so
        # the window can shrink to its minimum size.
        self._log_text = scrolledtext.ScrolledText(
            frame, width=1, height=1, font=theme.mono, wrap=tk.WORD, state=tk.DISABLED,
            background=gui_theme.PALETTE["surface"], foreground=gui_theme.PALETTE["ink"],
            selectbackground=gui_theme.PALETTE["signal"],
            selectforeground=gui_theme.PALETTE["surface"],
            insertbackground=gui_theme.PALETTE["ink"], relief=tk.FLAT,
            borderwidth=0, highlightthickness=0, padx=theme.pad, pady=theme.pad,
        )
        self._log_text.pack(fill=tk.BOTH, expand=True)

    def _show_details(self):
        """Show the transcript window, next to the main window the first time."""
        if not self._details_placed:
            # Later showings keep wherever the user moved the window.
            self._details_placed = True
            offset = self._theme.pad * 3
            self._log_window.geometry(
                f"+{self.root.winfo_rootx() + offset}+{self.root.winfo_rooty() + offset}")
        self._log_window.deiconify()
        self._log_window.lift()

    def _hide_details(self):
        """Hide the transcript window. Its text is kept for the next showing."""
        self._log_window.withdraw()

    def _check_first_run(self):
        """Auto-detect AdGuard extension path on first run."""
        # Responsible-use reminder — this is a general-purpose downloader; the
        # user is responsible for respecting site terms of service and copyright.
        # See the LICENSE / README "Legal / Responsible use" section.
        self._log_message(
            "General-purpose downloader — you are responsible for respecting "
            "each site's terms of service and copyright. Provided as-is, no "
            "warranty (MIT). See LICENSE."
        )
        if not self.config.get("adguard_extension_path"):
            detected = auto_detect_adguard_extension_path()
            if detected:
                self.config["adguard_extension_path"] = detected
                save_config(self.config)
                self._log_message(f"Auto-detected AdGuard AdBlocker: {detected}")

    def _refresh_url_history(self):
        """Update the URL combobox dropdown from the persisted history."""
        self._url_combo["values"] = self.config.get("url_history", [])

    def _bind_marker_checkpoint_events(self):
        """Load the URL-specific checkpoint after URL selection or entry."""
        self._url_combo.bind(
            "<<ComboboxSelected>>", self._load_marker_checkpoint
        )
        self._url_combo.bind("<FocusOut>", self._load_marker_checkpoint)

    def _display_marker_checkpoint(self, label: str):
        """Show a checkpoint in both the editable field and status line."""
        self._marker_title_var.set(label)
        self._saved_checkpoint_var.set(
            f"Saved checkpoint: {label}"
            if label else "Saved checkpoint: none for this URL"
        )

    def _load_marker_checkpoint(self, _event=None):
        """Load the checkpoint associated with the current category URL."""
        self._display_marker_checkpoint(
            get_marker_checkpoint(self.config, self._url_var.get())
        )

    def _persist_marker_checkpoint(self, url: str, summary: dict) -> bool:
        """Save the run's checkpoint using the active configuration on the Tk thread."""
        if not marker_run_is_complete(summary):
            return False
        candidate = summary["checkpoint_candidate"]
        updated = dict(self.config)
        key = set_marker_checkpoint(updated, url, candidate)
        if not key:
            return False
        try:
            save_config(updated)
        except (OSError, TypeError, ValueError) as exc:
            self._log_message(
                f"Marker checkpoint could not be saved: {exc}"
            )
            return False
        self.config = updated
        if normalize_marker_checkpoint_url(self._url_var.get()) == key:
            self._display_marker_checkpoint(get_marker_checkpoint(updated, url))
        self._log_message(f"Saved checkpoint: {candidate}")
        return True

    def _remove_current_url(self):
        """Remove the URL currently shown in the field from saved history."""
        url = self._url_var.get().strip()
        if not url:
            return
        remove_url_from_history(self.config, url)
        save_config(self.config)
        self._refresh_url_history()
        self._url_var.set("")
        self._display_marker_checkpoint("")

    def _browse_path(self):
        """Open directory picker for download location."""
        directory = filedialog.askdirectory(
            initialdir=self._path_var.get() or "C:\\",
            title="Select Download Directory"
        )
        if directory:
            self._path_var.set(directory)
            self.config["download_dir"] = directory
            save_config(self.config)

    def _log_message(self, message: str):
        """Thread-safe logging to the text widget."""
        self._log_queue.put(message)

    # --- Run status -------------------------------------------------------
    # Only the Tk thread touches this. A run is tracked from its valid start to
    # its finish callback. When a second run starts while another is active,
    # the status goes neutral until every run has ended, because the shared
    # logs and results can't be told apart per run.

    def _run_info(self) -> dict:
        return self.__dict__.setdefault(
            "_run_state", {"runs": {}, "serial": 0, "combined": False})

    def _begin_run(self, kind: str, status: str, pages=None) -> int:
        """Record a run that is really starting and show its first stage.

        pages is the number of pages a Download all run was asked to process.
        run["stop"] is "" until Stop is pressed, then "requested" when a worker
        received it or "not_sent" when none existed yet.
        """
        info = self._run_info()
        info["serial"] += 1
        run_id = info["serial"]
        if info["runs"]:
            info["combined"] = True
        info["runs"][run_id] = {
            "kind": kind, "stop": "", "downloading": False, "result": False,
            "pages": pages}
        if info["combined"]:
            self._status_var.set("Multiple runs active")
            self._progress_var.set("")
        else:
            self._status_var.set(status)
            self._progress_var.set("")
        return run_id

    def _live_run(self, run_id=None):
        """The run whose status may be shown now, or None.

        None while runs overlap or when the run is not active. Without an id,
        the only active run counts.
        """
        info = self._run_info()
        if info["combined"]:
            return None
        runs = info["runs"]
        if run_id is None and len(runs) == 1:
            return next(iter(runs.values()))
        return runs.get(run_id)

    def _set_stage(self, run_id, text: str):
        run = self._live_run(run_id)
        # A later stage never replaces a stop request or a further stage.
        if run is not None and run["stop"] != "requested" and not run["downloading"]:
            self._status_var.set(text)

    def _set_result(self, run_id, text: str):
        run = self._live_run(run_id)
        if run is not None:
            run["result"] = True
            self._progress_var.set(text)

    def _note_stage(self, text: str):
        """Move a clean single run on to downloading when its own log line says so.

        The whole queue item must match, so a title can't imitate the line.
        """
        info = self._run_info()
        if info["combined"] or len(info["runs"]) != 1:
            return
        run = next(iter(info["runs"].values()))
        if run["stop"] == "requested" or run["downloading"]:
            return
        if run["kind"] == "marker" and _MARKER_DOWNLOADING.fullmatch(text):
            run["downloading"] = True
            self._status_var.set("Downloading newer videos...")
        elif run["kind"] == "all" and _VIDEO_STARTED.fullmatch(text):
            run["downloading"] = True
            self._status_var.set("Downloading videos...")

    def _show_download_result(self, run_id, results: dict):
        """Summarise a Download all run in one line, from the counts it reports."""
        run = self._live_run(run_id)
        if run is None:
            return
        done, failed = len(results["downloaded"]), len(results["failed"])
        skipped = len(results["skipped"])
        counts = f"{done} downloaded, {failed} failed, {skipped} skipped"
        pages, requested = results.get("pages_processed"), run["pages"]
        if pages == 0:
            text = "No pages processed. See Details."
        elif run["stop"] == "requested" and skipped:
            # Stop reached the worker and it left videos unfinished: only then
            # is the run stopped. A late stop leaves no skipped videos.
            text = f"Stopped: {done} downloaded, {failed} failed, {skipped} unfinished"
        elif pages and requested and pages < requested:
            tail = counts if failed or skipped else f"{done} downloaded."
            text = f"Processed {pages} of {requested} pages. {tail}"
        elif results.get("videos_found") == 0 or not (done or failed or skipped):
            text = "No videos found."
        elif not failed and not skipped:
            text = f"Completed: {done} downloaded"
        else:
            text = f"Partial: {counts}"
        self._set_result(run_id, text)

    def _note_problem(self, message):
        """Show the first line of a logged failure in the problem line.

        Returns True when the problem line was set. Never raises: a message
        that can't be read leaves the problem line alone.
        """
        try:
            line = str(message).partition("\n")[0].rstrip("\r")
            if self._run_info()["combined"]:
                return False  # which run failed is unknown; Details has the line
            if _is_problem(line):
                self._problem_var.set("Last error: " + line)
                return True
        except Exception:  # noqa: BLE001 - the transcript must still get the line
            pass
        return False

    def _drain_log_queue(self):
        """Move every queued message into the transcript. The text stays read-only."""
        try:
            while True:
                text = _log_line(self._log_queue.get_nowait())
                self._note_problem(text)
                try:
                    self._note_stage(text)
                except Exception:  # noqa: BLE001 - the transcript must still get the line
                    pass
                self._log_text.config(state=tk.NORMAL)
                try:
                    self._log_text.insert(tk.END, text + "\n")
                    self._log_text.see(tk.END)
                finally:
                    self._log_text.config(state=tk.DISABLED)
        except queue.Empty:
            pass

    def _poll_log_queue(self):
        """Poll the log queue and update the text widget."""
        try:
            self._drain_log_queue()
        finally:
            self.root.after(100, self._poll_log_queue)

    def _clear_log(self):
        """Clear the log text area."""
        self._log_text.config(state=tk.NORMAL)
        self._log_text.delete(1.0, tk.END)
        self._log_text.config(state=tk.DISABLED)

    def _start_download(self):
        """Start the download process in a background thread."""
        url = self._url_var.get().strip()
        if not url:
            messagebox.showwarning("No URL", "Please enter a URL to process.")
            return

        if not url.startswith(("http://", "https://")):
            url = "https://" + url
            self._url_var.set(url)

        # Update config with current download path
        download_dir = self._path_var.get().strip()
        if download_dir:
            self.config["download_dir"] = download_dir

        # Update pagination settings from UI
        try:
            start_page = int(self._start_page_var.get())
            end_page = int(self._end_page_var.get())
        except ValueError:
            messagebox.showerror("Invalid", "Page numbers must be integers.")
            return

        if start_page < 1 or end_page < 1:
            messagebox.showerror("Invalid", "Page numbers must be >= 1.")
            return
        if end_page < start_page:
            messagebox.showerror("Invalid", "End page must be >= start page.")
            return

        self.config.setdefault("pagination", {})
        self.config["pagination"]["enabled"] = self._pagination_enabled_var.get()
        self.config["pagination"]["start_page"] = start_page
        self.config["pagination"]["end_page"] = end_page
        page_selector = self._page_selector_var.get().strip()
        if page_selector:
            self.config["pagination"]["page_number_selector"] = page_selector

        # Remember the normalized URL for future sessions (most-recent-first).
        add_url_to_history(self.config, url)
        self._refresh_url_history()

        save_config(self.config)
        ensure_download_dir(self.config)

        # Only a run that really starts clears the last problem. Messages still
        # queued from the previous run are shown first, so none can reappear later.
        if getattr(self, "_problem_var", None) is not None:
            self._drain_log_queue()
            self._problem_var.set("")
        self._running = True
        self._start_btn.config(state=tk.DISABLED)
        self._stop_btn.config(state=tk.NORMAL)
        # Pages this run is asked to process, to tell a short result from a full one.
        requested = (end_page - start_page + 1) if self._pagination_enabled_var.get() else 1
        run_id = self._begin_run("all", "Opening browser...", pages=requested)

        # Run in background thread
        thread = threading.Thread(
            target=self._run_download_thread, args=(url, run_id), daemon=True)
        thread.start()

    def _run_download_thread(self, url: str, run_id=None):
        """Background thread that runs the async download orchestrator."""
        loop = asyncio.new_event_loop()
        self._async_loop = loop
        asyncio.set_event_loop(loop)

        try:
            loop.run_until_complete(self._async_download(url, run_id))
        except Exception as e:
            self._log_message(f"ERROR: {e}")
        finally:
            loop.close()
            self._async_loop = None
            self.root.after(0, lambda: self._on_download_finished(run_id))

    async def _async_download(self, url: str, run_id=None):
        """Async download flow."""
        # Launch browser
        self._log_message("Launching browser...")
        self._browser_manager = BrowserManager(self.config, self._log_message)

        try:
            await self._browser_manager.launch()
        except Exception as e:
            self._log_message(f"ERROR launching browser: {e}")
            self._log_message(
                "The browser component may be missing or corrupt. Restart the "
                "app to re-run setup (it re-downloads Chromium automatically)."
            )
            return

        # Create orchestrator and run
        self._orchestrator = DownloadOrchestrator(
            self.config, self._browser_manager, self._log_message
        )

        self.root.after(0, lambda: self._set_stage(run_id, "Working on the page..."))

        try:
            results = await self._orchestrator.run(url)

            # Update progress display
            self.root.after(0, lambda: self._show_download_result(run_id, results))
        finally:
            # Close browser
            await self._browser_manager.close()
            self._browser_manager = None
            self._orchestrator = None

    def _start_marker_download(self):
        """Start a marker-range download (page 1 → first title match)."""
        url = self._url_var.get().strip()
        if not url:
            messagebox.showwarning("No URL", "Please enter a URL to process.")
            return
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
            self._url_var.set(url)

        title = self._marker_title_var.get().strip()
        if not title:
            messagebox.showwarning(
                "No title", "Enter part of the title of the video to stop at.")
            return

        download_dir = self._path_var.get().strip()
        if download_dir:
            self.config["download_dir"] = download_dir

        add_url_to_history(self.config, url)
        self._refresh_url_history()
        save_config(self.config)
        ensure_download_dir(self.config)

        # Only a run that really starts clears the last problem. Messages still
        # queued from the previous run are shown first, so none can reappear later.
        if getattr(self, "_problem_var", None) is not None:
            self._drain_log_queue()
            self._problem_var.set("")
        self._running = True
        self._start_btn.config(state=tk.DISABLED)
        self._marker_btn.config(state=tk.DISABLED)
        self._stop_btn.config(state=tk.NORMAL)
        run_id = self._begin_run("marker", "Searching for title...")

        thread = threading.Thread(
            target=self._run_marker_thread, args=(url, title, run_id), daemon=True)
        thread.start()

    def _run_marker_thread(self, url: str, title: str, run_id=None):
        """Background thread running the async marker-range download."""
        loop = asyncio.new_event_loop()
        self._async_loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._async_marker(url, title, run_id))
        except Exception as e:
            self._log_message(f"ERROR: {e}")
        finally:
            loop.close()
            self._async_loop = None
            self.root.after(0, lambda: self._on_download_finished(run_id))

    async def _async_marker(self, url: str, title: str, run_id=None):
        """Async marker-range flow. crawl4ai self-manages its browser — no
        BrowserManager needed here."""
        self.root.after(0, lambda: self._set_stage(run_id, "Searching for title..."))
        self._marker_dl = MarkerRangeDownloader(self.config, self._log_message)
        try:
            summary = await self._marker_dl.run(url, title)
            self.root.after(0, lambda: self._show_marker_result(url, summary, run_id))
        finally:
            self._marker_dl = None

    def _marker_result_text(self, summary: dict) -> str:
        """One line for a marker run, using only what the summary reports."""
        done, failed = summary.get("completed", 0), summary.get("failed", 0)
        skipped, total = summary.get("skipped", 0), summary.get("total", 0)
        counts = f"{done} downloaded, {failed} failed, {skipped} skipped"
        # After a stop the backend counts what it never got to as skipped.
        unfinished_counts = f"{done} downloaded, {failed} failed, {skipped} unfinished"
        reason, pages = summary.get("reason"), summary.get("pages_scanned", 0)
        if summary.get("matched"):
            # A stop asked for after the last video does not make the run stopped.
            if reason == "stopped" and (skipped or total != done + failed):
                return f"Stopped: {unfinished_counts}"
            if total == 0:
                return "No new videos since the marker."
            return f"Finished: {counts}"
        if reason == "stopped":
            return f"Stopped: {unfinished_counts}"
        if reason == "cap_reached":
            return f"Title not found in {pages} pages (search limit)."
        if reason == "empty_page":
            return f"Title not found; listing ended at page {pages}."
        if reason == "render_failed":
            return "Search failed: a page did not load."
        return "Title not found. Nothing downloaded."

    def _show_marker_result(self, url: str, summary: dict, run_id=None):
        """Save the checkpoint and report the result on the Tk thread."""
        saved = self._persist_marker_checkpoint(url, summary)
        self._set_result(run_id, self._marker_result_text(summary))

        failures = summary.get("failures", [])
        if failures:
            details = "\n".join(
                f"{failure['title']} — {failure['reason']}" for failure in failures)
            message = f"These videos failed after five retries.\n\n{details}"
            if saved:
                message += (
                    "\n\nFailed videos older than the saved checkpoint may "
                    "fall outside the next download range.")
            message += "\n\nSee the log for details."
            messagebox.showwarning("Video downloads failed", message, parent=self.root)

    def _stop_download(self):
        """Request stop of the download process (either mode)."""
        # Stop reaches a worker only once one exists; during browser launch or
        # setup there is none, and the request is not forwarded.
        sent = bool(self._orchestrator or self._marker_dl)
        if self._orchestrator:
            self._orchestrator.request_stop()
        if self._marker_dl:
            self._marker_dl.request_stop()
        info = self._run_info()
        pending = [run for run in info["runs"].values() if not run["result"]]
        for run in pending:
            run["stop"] = "requested" if sent else (run["stop"] or "not_sent")
        if not info["combined"] and pending:
            # Asked for, not confirmed: the run ends when its current video does.
            # A run whose result is already shown is only closing; leave it be.
            self._status_var.set("Stop requested" if sent else "Stop not sent: still starting")
        self._stop_btn.config(state=tk.DISABLED)

    def _on_download_finished(self, run_id=None):
        """Called when a download thread completes (either mode)."""
        self._running = False
        self._start_btn.config(state=tk.NORMAL)
        self._marker_btn.config(state=tk.NORMAL)
        self._stop_btn.config(state=tk.DISABLED)
        self._end_run(run_id)

    def _end_run(self, run_id):
        """Update the status for a finished run; a run that overlapped stays neutral."""
        info = self._run_info()
        runs = info["runs"]
        if run_id not in runs and len(runs) == 1:
            run_id = next(iter(runs))
        run = runs.pop(run_id, None)
        if info["combined"]:
            if runs:
                self._status_var.set("Download still active")
                return
            if hasattr(self, "_log_text"):
                # Lines logged during the overlap are shown while the neutral
                # status still holds, so none of them sets the problem line later.
                self._drain_log_queue()
            info["combined"] = False
            self._progress_var.set("Runs ended. See Details.")
        elif run is not None and not run["result"]:
            self._progress_var.set("Ended with no result. See Details.")
        self._status_var.set("Ready")

    def _open_settings(self):
        """Open settings dialog."""
        # The dialog reads the live config when it saves, so anything written
        # while it was open (a checkpoint, a URL) is kept.
        SettingsDialog(
            self.root, self.config, self._on_settings_saved,
            current_config=lambda: self.config)

    def _on_settings_saved(self, new_config: dict):
        """Called when settings are saved."""
        # "Save to" is not a setting here, so what is typed in it stays.
        self.config = new_config
        self._log_message("Settings saved.")

    def run(self):
        """Start the Tkinter main loop."""
        self.root.mainloop()


class SettingsDialog:
    """Settings dialog window."""

    def __init__(self, parent, config: dict, on_save_callback, current_config=None):
        self.config = config.copy()
        self.on_save = on_save_callback
        # Returns the config to merge into on Save; defaults to the one passed in.
        self._current_config = current_config or (lambda: config)

        self.window = tk.Toplevel(parent)
        self.window.title("Settings")
        self.window.transient(parent)
        self.window.grab_set()

        self._build_ui()
        self._fit_to_content()

    def _fit_to_content(self):
        """Size the window from its real layout, within what the screen allows.

        The window opens at 650x500, or larger when the fields need it. When the
        screen is too small for all of them, the fields scroll and Save and
        Cancel stay in view.
        """
        self.window.update_idletasks()
        room_w, room_h = _screen_room(self.window)
        pad, gap = self._pad, self._gap
        bar_h = self._buttons.winfo_reqheight()
        want_w = self._content.winfo_reqwidth() + self._scrollbar.winfo_reqwidth() + 2 * pad + gap
        want_h = self._content.winfo_reqheight() + bar_h + 2 * pad + gap
        min_w, min_h = min(want_w, room_w), min(want_h, room_h)
        self.window.minsize(min_w, min_h)
        width, height = min(max(650, want_w), room_w), min(max(500, want_h), room_h)
        parent = self.window.master
        left = max(0, min(parent.winfo_rootx() + 3 * pad, self.window.winfo_screenwidth() - width))
        top = max(0, min(parent.winfo_rooty() + 3 * pad, room_h - height))
        self.window.geometry(f"{width}x{height}+{left}+{top}")

    def _on_content_resized(self, _event=None):
        self._viewport.configure(scrollregion=(
            0, 0, self._content.winfo_reqwidth(), self._content.winfo_reqheight()))
        self._update_scrollbar()

    def _on_viewport_resized(self, event):
        self._viewport.itemconfigure(self._content_id, width=event.width)
        self._update_scrollbar()

    def _update_scrollbar(self):
        """Show the scrollbar only while the fields are taller than the viewport."""
        too_tall = self._content.winfo_reqheight() > self._viewport.winfo_height()
        if too_tall and not self._scrollbar.winfo_ismapped():
            self._scrollbar.grid(row=0, column=1, sticky="ns", padx=(self._gap, 0))
        elif not too_tall and self._scrollbar.winfo_ismapped():
            self._scrollbar.grid_remove()
            self._viewport.yview_moveto(0)

    def _reveal_focus(self, event):
        """Scroll the field that just got focus into the viewport."""
        widget = event.widget
        if not str(widget).startswith(str(self._content) + "."):
            return
        total = self._content.winfo_reqheight()
        shown = self._viewport.winfo_height()
        if total <= shown:
            return
        top = widget.winfo_rooty() - self._content.winfo_rooty()
        bottom = top + widget.winfo_height()
        first = self._viewport.canvasy(0)
        if top < first:
            self._viewport.yview_moveto(max(0, top - self._gap) / total)
        elif bottom > first + shown:
            self._viewport.yview_moveto((bottom + self._gap - shown) / total)

    def _on_mouse_wheel(self, event):
        if self._scrollbar.winfo_ismapped():
            self._viewport.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def _build_ui(self):
        theme = gui_theme.apply_theme(self.window)
        pad, gap = theme.pad, max(1, theme.pad // 2)
        self.window.configure(background=gui_theme.PALETTE["canvas"])

        self._pad, self._gap = pad, gap
        outer = ttk.Frame(self.window, padding=pad)
        outer.pack(fill=tk.BOTH, expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(0, weight=1)

        # The fields scroll inside a viewport; Save and Cancel stay below it.
        # The canvas asks for almost no size, so the window can shrink freely.
        self._viewport = tk.Canvas(
            outer, width=1, height=1, borderwidth=0, highlightthickness=0,
            background=gui_theme.PALETTE["canvas"])
        self._scrollbar = ttk.Scrollbar(
            outer, orient=tk.VERTICAL, command=self._viewport.yview)
        self._viewport.configure(yscrollcommand=self._scrollbar.set)
        self._viewport.grid(row=0, column=0, sticky="nsew")
        frame = ttk.Frame(self._viewport)
        self._content = frame
        self._content_id = self._viewport.create_window(0, 0, window=frame, anchor="nw")
        frame.columnconfigure(0, weight=1)
        frame.bind("<Configure>", self._on_content_resized)
        self._viewport.bind("<Configure>", self._on_viewport_resized)
        # Tab into a field that is out of view and it scrolls into view.
        self.window.bind("<FocusIn>", self._reveal_focus)
        self.window.bind("<MouseWheel>", self._on_mouse_wheel)

        def group(title, row):
            box = ttk.Labelframe(frame, text=title, style="Panel.TLabelframe", padding=pad)
            box.grid(row=row, column=0, sticky="ew", pady=(0, gap))
            box.columnconfigure(1, weight=1)
            return box

        def above(row):
            return {"pady": (gap, 0)} if row else {}

        def field(box, row, text, variable, width=10, stretch=True, buttons=()):
            """One row: a muted label, its entry, then any buttons after it."""
            ttk.Label(box, text=text, style="Muted.TLabel").grid(
                row=row, column=0, sticky="w", padx=(0, gap), **above(row))
            ttk.Entry(box, textvariable=variable, width=width).grid(
                row=row, column=1, sticky="ew" if stretch else "w", **above(row))
            for column, (label, command) in enumerate(buttons, start=2):
                ttk.Button(box, text=label, command=command).grid(
                    row=row, column=column, padx=(gap, 0), **above(row))

        def hint(box, row, text):
            ttk.Label(box, text=text, style="Muted.TLabel", wraplength=380).grid(
                row=row, column=1, columnspan=3, sticky="w", **above(row))

        # Browser
        browser = group("Browser", 0)
        self._chrome_dir_var = tk.StringVar(value=self.config.get("chrome_user_data_dir", ""))
        field(browser, 0, "Chrome user data directory", self._chrome_dir_var,
              buttons=[("Browse", self._browse_chrome)])
        hint(browser, 1, "Leave it empty to use a temporary profile.")
        self._adguard_path_var = tk.StringVar(value=self.config.get("adguard_extension_path", ""))
        field(browser, 2, "AdGuard extension path (optional)", self._adguard_path_var,
              buttons=[("Browse", self._browse_adguard),
                       ("Auto-Detect", self._auto_detect_adguard)])

        # yt-dlp format
        formats = group("yt-dlp format", 1)
        self._ytdlp_format_var = tk.StringVar(
            value=self.config.get("yt_dlp_format", "bv*+ba/b")
        )
        field(formats, 0, "Format string", self._ytdlp_format_var)
        hint(formats, 1, "The default, bv*+ba/b, takes the best video+audio. It needs ffmpeg.")

        # Timeouts
        timeouts = group("Timeouts (milliseconds)", 2)
        self._timeout_page = tk.StringVar(value=str(self.config.get("timeout_page_load", 30000)))
        field(timeouts, 0, "Page load", self._timeout_page, width=8, stretch=False)
        self._timeout_between = tk.StringVar(value=str(self.config.get("timeout_between_videos", 3000)))
        field(timeouts, 1, "Between videos", self._timeout_between, width=8, stretch=False)

        # Buttons, pinned at the bottom right
        buttons = ttk.Frame(outer)
        self._buttons = buttons
        buttons.grid(row=1, column=0, columnspan=2, sticky="e", pady=(gap, 0))
        ttk.Button(buttons, text="Cancel", command=self.window.destroy).pack(
            side=tk.LEFT, padx=(0, gap))
        ttk.Button(buttons, text="Save", style="Primary.TButton", command=self._save).pack(
            side=tk.LEFT)

    def _browse_adguard(self):
        path = filedialog.askdirectory(title="Select AdGuard AdBlocker Extension Directory")
        if path:
            self._adguard_path_var.set(path)

    def _browse_chrome(self):
        path = filedialog.askdirectory(title="Select Chrome User Data Directory")
        if path:
            self._chrome_dir_var.set(path)

    def _auto_detect_adguard(self):
        detected = auto_detect_adguard_extension_path()
        if detected:
            self._adguard_path_var.set(detected)
            messagebox.showinfo("Found", f"AdGuard AdBlocker detected:\n{detected}")
        else:
            messagebox.showwarning("Not Found", "Could not auto-detect AdGuard AdBlocker path.")

    def _save(self):
        try:
            timeout_page = int(self._timeout_page.get())
            timeout_between = int(self._timeout_between.get())
        except ValueError:
            messagebox.showerror("Invalid", "Timeout values must be integers.")
            return

        # Merge only this dialog's settings into the config as it is now, so the
        # download folder, URL history, checkpoints and the rest are untouched.
        merged = dict(self._current_config())
        merged["adguard_extension_path"] = self._adguard_path_var.get()
        merged["chrome_user_data_dir"] = self._chrome_dir_var.get()
        merged["yt_dlp_format"] = self._ytdlp_format_var.get().strip() or "bv*+ba/b"
        merged["timeout_page_load"] = timeout_page
        merged["timeout_between_videos"] = timeout_between

        try:
            save_config(merged)
        except Exception as exc:  # noqa: BLE001 - keep the dialog open on any write error
            messagebox.showerror("Error", f"Settings could not be saved:\n{exc}")
            return
        self.config = merged
        self.on_save(merged)
        self.window.destroy()


def _run_bootstrap_with_splash():
    """Run first-run provisioning, showing a minimal progress window.

    On BootstrapError, show the actionable message and exit non-zero (the GUI
    can't run without Chromium).
    """
    splash = tk.Tk()
    splash.title("Video Auto-Downloader — setup")
    splash.geometry("460x120")
    splash.resizable(False, False)
    # Provisioning can't be cancelled mid-flight; make the window unclosable so
    # clicking the X can't destroy the root out from under us (which would make
    # the teardown destroy() below raise TclError and crash main()).
    splash.protocol("WM_DELETE_WINDOW", lambda: None)
    label = ttk.Label(splash, text="Starting…", padding=16, wraplength=430)
    label.pack(fill=tk.BOTH, expand=True)

    def progress(msg: str):
        # Guard against the window having gone away (defensive; the
        # WM_DELETE_WINDOW handler already blocks user close).
        try:
            if not splash.winfo_exists():
                return
            label.config(text=msg)
            splash.update_idletasks()
            splash.update()
        except tk.TclError:
            pass

    error = {"exc": None}

    # Render the splash once before the (blocking) provisioning call so the
    # window is visible while ensure_runtime runs. Run provisioning exactly once
    # on the UI thread; progress() pumps the event loop to keep the window
    # responsive. (Do NOT also schedule work() via after() — that re-enters
    # ensure_runtime mid-download.)
    splash.update_idletasks()
    splash.update()
    try:
        bootstrap.ensure_runtime(progress=progress)
    except bootstrap.BootstrapError as exc:
        error["exc"] = exc
    try:
        splash.destroy()
    except tk.TclError:
        pass

    if error["exc"] is not None:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("Setup failed", str(error["exc"]))
        root.destroy()
        sys.exit(1)


def main():
    # --version / --selftest: headless, no GUI, no provisioning download.
    if "--version" in sys.argv:
        try:
            from version import __version__
        except Exception:
            __version__ = "unknown"
        print(__version__)
        return
    if "--selftest" in sys.argv:
        sys.exit(bootstrap.selftest())

    _run_bootstrap_with_splash()
    app = App()
    app.run()


if __name__ == "__main__":
    main()
