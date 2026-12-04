"""Video Auto-Downloader - Tkinter GUI Application."""

# IMPORTANT: point Playwright/crawl4ai at the per-user browsers dir BEFORE any
# module that imports Playwright is loaded. Playwright reads
# PLAYWRIGHT_BROWSERS_PATH exactly once at import; the imports below
# (browser/orchestrator/marker_range) transitively import it, so this must come
# first. See bootstrap.set_browser_env / design decision D-B3.
import bootstrap
bootstrap.set_browser_env()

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
        self.root.geometry("900x700")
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
        self._check_first_run()
        self._poll_log_queue()

    def _build_ui(self):
        """Build the main UI."""
        # Main frame with padding
        main_frame = ttk.Frame(self.root, padding=10)
        main_frame.pack(fill=tk.BOTH, expand=True)

        # --- URL Input Section ---
        url_frame = ttk.LabelFrame(main_frame, text="Target Page", padding=5)
        url_frame.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(url_frame, text="URL:").pack(side=tk.LEFT, padx=(0, 5))
        self._url_var = tk.StringVar()
        # Editable combobox: type a new URL or pick a previously-used one.
        self._url_combo = ttk.Combobox(
            url_frame, textvariable=self._url_var, width=70,
            values=self.config.get("url_history", []),
        )
        self._url_combo.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))
        self._bind_marker_checkpoint_events()

        # Remove the current URL from saved history.
        self._url_remove_btn = ttk.Button(
            url_frame, text="✕", width=3, command=self._remove_current_url
        )
        self._url_remove_btn.pack(side=tk.LEFT)

        # --- Download Path Section ---
        path_frame = ttk.LabelFrame(main_frame, text="Download Location", padding=5)
        path_frame.pack(fill=tk.X, pady=(0, 10))

        self._path_var = tk.StringVar(value=self.config.get("download_dir", ""))
        path_entry = ttk.Entry(path_frame, textvariable=self._path_var, width=60)
        path_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))

        browse_btn = ttk.Button(path_frame, text="Browse...", command=self._browse_path)
        browse_btn.pack(side=tk.LEFT)

        # --- Pagination Section ---
        pagination_frame = ttk.LabelFrame(main_frame, text="Pagination", padding=5)
        pagination_frame.pack(fill=tk.X, pady=(0, 10))

        self._pagination_enabled_var = tk.BooleanVar(
            value=self.config.get("pagination", {}).get("enabled", False)
        )
        ttk.Checkbutton(
            pagination_frame, text="Enable pagination",
            variable=self._pagination_enabled_var
        ).pack(side=tk.LEFT, padx=(0, 15))

        ttk.Label(pagination_frame, text="Start page:").pack(side=tk.LEFT, padx=(0, 3))
        self._start_page_var = tk.StringVar(
            value=str(self.config.get("pagination", {}).get("start_page", 1))
        )
        ttk.Entry(pagination_frame, textvariable=self._start_page_var, width=5).pack(
            side=tk.LEFT, padx=(0, 10))

        ttk.Label(pagination_frame, text="End page:").pack(side=tk.LEFT, padx=(0, 3))
        self._end_page_var = tk.StringVar(
            value=str(self.config.get("pagination", {}).get("end_page", 1))
        )
        ttk.Entry(pagination_frame, textvariable=self._end_page_var, width=5).pack(
            side=tk.LEFT, padx=(0, 10))

        ttk.Label(pagination_frame, text="Page selector:").pack(side=tk.LEFT, padx=(0, 3))
        self._page_selector_var = tk.StringVar(
            value=self.config.get("pagination", {}).get("page_number_selector", "")
        )
        ttk.Entry(pagination_frame, textvariable=self._page_selector_var, width=30).pack(
            side=tk.LEFT, fill=tk.X, expand=True)

        # --- Marker Range Download Section ---
        marker_frame = ttk.LabelFrame(
            main_frame, text="Marker Range Download", padding=5)
        marker_frame.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(marker_frame, text="Stop at title:").pack(side=tk.LEFT, padx=(0, 5))
        self._marker_title_var = tk.StringVar()
        ttk.Entry(marker_frame, textvariable=self._marker_title_var, width=40).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))

        self._marker_btn = ttk.Button(
            marker_frame, text="⏬ Download up to title",
            command=self._start_marker_download)
        self._marker_btn.pack(side=tk.LEFT)

        self._saved_checkpoint_var = tk.StringVar(
            value="Saved checkpoint: none for this URL"
        )
        ttk.Label(
            main_frame,
            textvariable=self._saved_checkpoint_var,
            font=("Segoe UI", 8),
            foreground="gray",
        ).pack(anchor=tk.W)

        ttk.Label(
            main_frame,
            text="(downloads videos newer than the first title match; "
                 "the matching video is not downloaded)",
            font=("Segoe UI", 8), foreground="gray",
        ).pack(anchor=tk.W, pady=(0, 10))

        # --- Control Buttons ---
        ctrl_frame = ttk.Frame(main_frame)
        ctrl_frame.pack(fill=tk.X, pady=(0, 10))

        self._start_btn = ttk.Button(ctrl_frame, text="▶ Start Download All",
                                     command=self._start_download)
        self._start_btn.pack(side=tk.LEFT, padx=(0, 5))

        self._stop_btn = ttk.Button(ctrl_frame, text="■ Stop",
                                    command=self._stop_download, state=tk.DISABLED)
        self._stop_btn.pack(side=tk.LEFT, padx=(0, 5))

        ttk.Separator(ctrl_frame, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=10)

        self._settings_btn = ttk.Button(ctrl_frame, text="⚙ Settings",
                                        command=self._open_settings)
        self._settings_btn.pack(side=tk.LEFT, padx=(0, 5))

        # --- Progress ---
        progress_frame = ttk.Frame(main_frame)
        progress_frame.pack(fill=tk.X, pady=(0, 5))

        self._status_var = tk.StringVar(value="Ready")
        ttk.Label(progress_frame, textvariable=self._status_var,
                  font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)

        self._progress_var = tk.StringVar(value="")
        ttk.Label(progress_frame, textvariable=self._progress_var).pack(side=tk.RIGHT)

        # --- Log Area ---
        log_frame = ttk.LabelFrame(main_frame, text="Log", padding=5)
        log_frame.pack(fill=tk.BOTH, expand=True)

        self._log_text = scrolledtext.ScrolledText(
            log_frame, height=20, font=("Consolas", 9),
            wrap=tk.WORD, state=tk.DISABLED
        )
        self._log_text.pack(fill=tk.BOTH, expand=True)

        # Clear log button
        clear_btn = ttk.Button(log_frame, text="Clear Log", command=self._clear_log)
        clear_btn.pack(anchor=tk.E, pady=(5, 0))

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

    def _poll_log_queue(self):
        """Poll the log queue and update the text widget."""
        try:
            while True:
                message = self._log_queue.get_nowait()
                self._log_text.config(state=tk.NORMAL)
                self._log_text.insert(tk.END, message + "\n")
                self._log_text.see(tk.END)
                self._log_text.config(state=tk.DISABLED)
        except queue.Empty:
            pass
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

        self._running = True
        self._start_btn.config(state=tk.DISABLED)
        self._stop_btn.config(state=tk.NORMAL)
        self._status_var.set("Starting...")

        # Run in background thread
        thread = threading.Thread(target=self._run_download_thread, args=(url,), daemon=True)
        thread.start()

    def _run_download_thread(self, url: str):
        """Background thread that runs the async download orchestrator."""
        loop = asyncio.new_event_loop()
        self._async_loop = loop
        asyncio.set_event_loop(loop)

        try:
            loop.run_until_complete(self._async_download(url))
        except Exception as e:
            self._log_message(f"ERROR: {e}")
        finally:
            loop.close()
            self._async_loop = None
            self.root.after(0, self._on_download_finished)

    async def _async_download(self, url: str):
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

        self.root.after(0, lambda: self._status_var.set("Downloading..."))

        try:
            results = await self._orchestrator.run(url)

            # Update progress display
            self.root.after(0, lambda: self._progress_var.set(
                f"Done: {len(results['downloaded'])} downloaded, "
                f"{len(results['failed'])} failed, "
                f"{len(results['skipped'])} skipped"
            ))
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

        self._running = True
        self._start_btn.config(state=tk.DISABLED)
        self._marker_btn.config(state=tk.DISABLED)
        self._stop_btn.config(state=tk.NORMAL)
        self._status_var.set("Scanning...")

        thread = threading.Thread(
            target=self._run_marker_thread, args=(url, title), daemon=True)
        thread.start()

    def _run_marker_thread(self, url: str, title: str):
        """Background thread running the async marker-range download."""
        loop = asyncio.new_event_loop()
        self._async_loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._async_marker(url, title))
        except Exception as e:
            self._log_message(f"ERROR: {e}")
        finally:
            loop.close()
            self._async_loop = None
            self.root.after(0, self._on_download_finished)

    async def _async_marker(self, url: str, title: str):
        """Async marker-range flow. crawl4ai self-manages its browser — no
        BrowserManager needed here."""
        self.root.after(0, lambda: self._status_var.set("Scanning..."))
        self._marker_dl = MarkerRangeDownloader(self.config, self._log_message)
        try:
            summary = await self._marker_dl.run(url, title)
            self.root.after(0, lambda: self._show_marker_result(url, summary))
        finally:
            self._marker_dl = None

    def _show_marker_result(self, url: str, summary: dict):
        """Save the checkpoint and report the result on the Tk thread."""
        saved = self._persist_marker_checkpoint(url, summary)
        if summary.get("reason") == "stopped" or summary.get("matched"):
            status = "Stopped" if summary.get("reason") == "stopped" else "Done"
            self._progress_var.set(
                f"{status}: {summary['completed']} downloaded, "
                f"{summary['failed']} failed, {summary['skipped']} skipped")
        else:
            self._progress_var.set(
                f"Marker not found ({summary.get('pages_scanned', 0)} "
                f"pages scanned) — nothing downloaded")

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
        if self._orchestrator:
            self._orchestrator.request_stop()
        if self._marker_dl:
            self._marker_dl.request_stop()
        self._status_var.set("Stopping...")
        self._stop_btn.config(state=tk.DISABLED)

    def _on_download_finished(self):
        """Called when a download thread completes (either mode)."""
        self._running = False
        self._start_btn.config(state=tk.NORMAL)
        self._marker_btn.config(state=tk.NORMAL)
        self._stop_btn.config(state=tk.DISABLED)
        self._status_var.set("Ready")

    def _open_settings(self):
        """Open settings dialog."""
        SettingsDialog(self.root, self.config, self._on_settings_saved)

    def _on_settings_saved(self, new_config: dict):
        """Called when settings are saved."""
        self.config = new_config
        self._path_var.set(self.config.get("download_dir", ""))
        self._log_message("Settings saved.")

    def run(self):
        """Start the Tkinter main loop."""
        self.root.mainloop()


class SettingsDialog:
    """Settings dialog window."""

    def __init__(self, parent, config: dict, on_save_callback):
        self.config = config.copy()
        self.on_save = on_save_callback

        self.window = tk.Toplevel(parent)
        self.window.title("Settings")
        self.window.geometry("650x500")
        self.window.transient(parent)
        self.window.grab_set()

        self._build_ui()

    def _build_ui(self):
        frame = ttk.Frame(self.window, padding=15)
        frame.pack(fill=tk.BOTH, expand=True)

        # Download directory
        ttk.Label(frame, text="Download Directory:").pack(anchor=tk.W)
        self._dl_dir_var = tk.StringVar(value=self.config.get("download_dir", ""))
        dl_frame = ttk.Frame(frame)
        dl_frame.pack(fill=tk.X, pady=(0, 10))
        ttk.Entry(dl_frame, textvariable=self._dl_dir_var, width=60).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))
        ttk.Button(dl_frame, text="Browse", command=self._browse_dl_dir).pack(side=tk.LEFT)

        # AdGuard Extension Path
        ttk.Label(frame, text="AdGuard AdBlocker Extension Path (optional):").pack(anchor=tk.W)
        self._adguard_path_var = tk.StringVar(value=self.config.get("adguard_extension_path", ""))
        adguard_frame = ttk.Frame(frame)
        adguard_frame.pack(fill=tk.X, pady=(0, 10))
        ttk.Entry(adguard_frame, textvariable=self._adguard_path_var, width=60).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))
        ttk.Button(adguard_frame, text="Browse", command=self._browse_adguard).pack(side=tk.LEFT)
        ttk.Button(adguard_frame, text="Auto-Detect", command=self._auto_detect_adguard).pack(
            side=tk.LEFT, padx=(5, 0))

        # Chrome User Data Dir
        ttk.Label(frame, text="Chrome User Data Directory (leave empty for temp profile):").pack(
            anchor=tk.W)
        self._chrome_dir_var = tk.StringVar(value=self.config.get("chrome_user_data_dir", ""))
        chrome_frame = ttk.Frame(frame)
        chrome_frame.pack(fill=tk.X, pady=(0, 10))
        ttk.Entry(chrome_frame, textvariable=self._chrome_dir_var, width=60).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))
        ttk.Button(chrome_frame, text="Browse", command=self._browse_chrome).pack(side=tk.LEFT)

        # yt-dlp format
        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=10)
        ttk.Label(
            frame,
            text="yt-dlp format string (default: bv*+ba/b — best video+audio, requires ffmpeg):",
        ).pack(anchor=tk.W)
        self._ytdlp_format_var = tk.StringVar(
            value=self.config.get("yt_dlp_format", "bv*+ba/b")
        )
        ttk.Entry(frame, textvariable=self._ytdlp_format_var, width=40).pack(
            anchor=tk.W, pady=(0, 10))

        # Timeouts
        ttk.Separator(frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=10)
        ttk.Label(frame, text="Timeouts (milliseconds):").pack(anchor=tk.W)

        timeout_frame = ttk.Frame(frame)
        timeout_frame.pack(fill=tk.X, pady=(0, 10))

        ttk.Label(timeout_frame, text="Page Load:").grid(row=0, column=0, padx=(0, 5))
        self._timeout_page = tk.StringVar(value=str(self.config.get("timeout_page_load", 30000)))
        ttk.Entry(timeout_frame, textvariable=self._timeout_page, width=8).grid(row=0, column=1, padx=(0, 15))

        ttk.Label(timeout_frame, text="Between Videos:").grid(row=0, column=2, padx=(0, 5))
        self._timeout_between = tk.StringVar(value=str(self.config.get("timeout_between_videos", 3000)))
        ttk.Entry(timeout_frame, textvariable=self._timeout_between, width=8).grid(row=0, column=3)

        # Buttons
        btn_frame = ttk.Frame(frame)
        btn_frame.pack(fill=tk.X, pady=(20, 0))
        ttk.Button(btn_frame, text="Save", command=self._save).pack(side=tk.RIGHT, padx=(5, 0))
        ttk.Button(btn_frame, text="Cancel", command=self.window.destroy).pack(side=tk.RIGHT)

    def _browse_dl_dir(self):
        path = filedialog.askdirectory(title="Select Download Directory")
        if path:
            self._dl_dir_var.set(path)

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
        self.config["download_dir"] = self._dl_dir_var.get()
        self.config["adguard_extension_path"] = self._adguard_path_var.get()
        self.config["chrome_user_data_dir"] = self._chrome_dir_var.get()
        self.config["yt_dlp_format"] = self._ytdlp_format_var.get().strip() or "bv*+ba/b"

        try:
            self.config["timeout_page_load"] = int(self._timeout_page.get())
            self.config["timeout_between_videos"] = int(self._timeout_between.get())
        except ValueError:
            messagebox.showerror("Invalid", "Timeout values must be integers.")
            return

        save_config(self.config)
        self.on_save(self.config)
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
