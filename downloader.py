"""Downloader - wraps yt-dlp for all video downloading."""

import asyncio
import os
import re
import tempfile
from http.cookiejar import DefaultCookiePolicy
from typing import Optional, Dict, List
from urllib.parse import urlsplit, urlunsplit

import yt_dlp

from engine.site_profile import log_safe_url, origin_key, runtime_origin

# yt-dlp's own words for "this needs an account". Deliberately narrow: a
# generic network failure must not read as a sign-in problem.
_AUTH_REQUIRED_RE = re.compile(
    r"sign in to confirm|sign in if you|log ?in required|sign[- ]?in required"
    r"|only available to registered|only available to members"
    r"|confirm your age|age[- ]restricted",
    re.IGNORECASE)


class _SingleVideoYoutubeDL(yt_dlp.YoutubeDL):
    def process_ie_result(self, ie_result, download=True, extra_info=None):
        # Check extractor results again after redirects and URL delegation.
        if ie_result.get("_type") in ("playlist", "multi_video"):
            self.report_error("Expected a single video but the URL resolved to a collection")
            return None
        return super().process_ie_result(ie_result, download, extra_info)


class _SigninSilenceLogger:
    """yt-dlp's logger for signed jobs: no raw output leaves the process.

    Debug, info and warning lines are dropped outright, and errors are
    suppressed here too — the caller's exception path already reports a
    fixed line, because raw yt-dlp text can embed tokenized URLs. The
    progress hooks are separate and keep working.
    """

    def debug(self, message):
        pass

    def info(self, message):
        pass

    def warning(self, message):
        pass

    def error(self, message):
        pass


class _ExactOriginCookiePolicy(DefaultCookiePolicy):
    """yt-dlp jar policy for a signed job: its cookies reach their EXACT
    origin and nowhere else.

    Every credential-bearing request is gated on the request's canonical
    origin — scheme, normalized host, effective port — matching the
    job's selected origin, so a domain cookie cannot reach a subdomain,
    a changed port or an HTTP downgrade. Host-only cookies stay
    exact-host on top of that (DomainStrictNonDomain), and everything
    else keeps the standard expiry/path/secure rules.
    """

    def __init__(self, selected_origin: str, **kwargs):
        kwargs.setdefault(
            "strict_ns_domain", DefaultCookiePolicy.DomainStrictNonDomain)
        super().__init__(**kwargs)
        self._selected_origin = selected_origin

    def return_ok(self, cookie, request):
        try:
            if origin_key(request.get_full_url()) != self._selected_origin:
                return False
        except ValueError:
            return False
        return super().return_ok(cookie, request)


def _apply_exact_host_cookie_policy(cookiejar, origin: str = "") -> bool:
    """Keep a signed job's cookies inside their exact host — and, when
    ``origin`` is given, inside their exact origin. True when installed.

    http.cookiejar's default policy lets a cookie whose Netscape domain
    does not start with a dot match SUBDOMAINS too, so a site's host-only
    session cookie would be replayed to a sibling host (verified against
    YoutubeDLCookieJar: ``example.test`` matched child.example.test).
    DomainStrictNonDomain restores exact-host matching — the owner still
    gets its cookie, a child host never does, redirects included. With
    the job's selected origin, every request is additionally gated on
    its canonical origin, which also stops domain cookies at subdomains,
    other ports and HTTP downgrades.

    Returns False when the policy could not be installed: a signed job
    treats that as fail closed, never as "close enough".
    """
    if cookiejar is None:
        return False
    try:
        if origin:
            cookiejar.set_policy(_ExactOriginCookiePolicy(origin))
        else:
            cookiejar.set_policy(DefaultCookiePolicy(
                strict_ns_domain=DefaultCookiePolicy.DomainStrictNonDomain))
        return True
    except Exception:  # noqa: BLE001 - the caller decides what failure means
        return False


def _wire_signed_transport(ydl, cookie_file: Optional[str],
                           origin: str) -> bool:
    """Give a signed yt-dlp its own exact-origin transport. False = fail.

    The exported browser cookies — when there are any — are loaded into a
    PRIVATE YoutubeDLCookieJar carrying the exact-origin policy, and that
    jar is wired ONLY into an Urllib-only request director. This is the
    privacy boundary: the Urllib handler serves every request through
    HTTPCookieProcessor, so the jar's policy gates every
    credential-bearing request, and yt-dlp's redirect handler removes
    the Cookie header on every redirect before the processor recalculates
    it for the new target. No Requests or curl-cffi handler ever exists
    in the director, so none can copy the cookies into an unrestricted
    jar; a site that needs an impersonating transport therefore fails
    normally instead of leaking through one.

    The public ``ydl.cookiejar`` is never populated for a signed job, so
    FFmpegFD's ``-cookies`` calculation and any metadata tooling read an
    empty jar — the private cookies exist only inside this transport.
    Local ffmpeg merging is untouched by any of this.

    Returns False when the Urllib transport or the private jar cannot be
    prepared: the caller fails the download rather than fall back to an
    unsafe transport.
    """
    try:
        from yt_dlp.networking._urllib import UrllibRH
    except ImportError:
        return False
    jar = ydl.cookiejar  # the public jar, which a signed job leaves empty
    if cookie_file:
        try:
            from yt_dlp.cookies import YoutubeDLCookieJar

            jar = YoutubeDLCookieJar(cookie_file)
            jar.load()
        except Exception:  # noqa: BLE001 - unreadable export fails closed
            return False
        # A policy that cannot be installed fails the transport: an
        # ungated jar is not "close enough" for a signed job.
        if not _apply_exact_host_cookie_policy(jar, origin):
            return False
    public_jar = ydl.cookiejar
    ydl.cookiejar = jar  # handed to the Urllib handler at director build
    try:
        ydl._request_director = ydl.build_request_director([UrllibRH])
    finally:
        ydl.cookiejar = public_jar  # the public jar stays empty
    return True


class YtDlpDownloader:
    """Downloads videos using yt-dlp with progress reporting.

    Primary path: call download() directly with the video page URL when yt-dlp
    has a native extractor (YouTube, Vimeo, etc.).

    Fallback path: the engine's resolver reads the video page headlessly, finds
    or sniffs the direct stream URL, then calls download() with that URL plus
    captured headers/cookies.
    """

    def __init__(self, config: dict, log_callback=None, on_percent=None):
        self.config = config
        self.log = log_callback or print
        # Optional callable(float): whole-percent progress from yt-dlp. When
        # set it replaces the 10 % log lines.
        self.on_percent = on_percent
        self._last_logged_pct = -1
        self._last_reported_pct = -1
        # Final path of the last downloaded file (after merging), or "".
        self.last_filepath = ""
        # True after a failed download whose yt-dlp error says the video
        # needs a signed-in account; read by the resolver's native path.
        self.auth_required = False
        # The run's private snapshot origin, when this is a signed job.
        # Signed treatment — redacted logging, silenced yt-dlp output and
        # the exact-origin cookie policy — follows the JOB, not the
        # cookie export, so an empty export still gets it.
        self.sign_in_origin = runtime_origin(config)

    # ------------------------------------------------------------------
    # Public helpers
    # ------------------------------------------------------------------

    def is_likely_supported(self, url: str) -> bool:
        """Check URL against yt-dlp's extractor registry without making any
        network requests.

        Returns True only when a *non-generic* extractor matches, meaning
        yt-dlp has dedicated support for this site.  Sites like example-site.com
        (not in yt-dlp's database) return False and are handled by the browser
        fallback in the orchestrator.
        """
        try:
            with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
                for ie in ydl._ies.values():
                    name = getattr(ie, "IE_NAME", "")
                    if ie.suitable(url) and name.lower() not in ("generic", ""):
                        return True
            return False
        except Exception:
            return False

    async def download(
        self,
        url: str,
        *,
        extra_headers: Optional[Dict] = None,
        cookies: Optional[List[dict]] = None,
    ) -> bool:
        """Download a video URL using yt-dlp.

        Args:
            url: The video page URL or a direct stream/file URL.
            extra_headers: Optional HTTP headers to attach (used by fallback
                path when headers were captured from the browser session).
            cookies: Optional list of Playwright cookie dicts (used by fallback
                path when the page is behind a soft auth wall).

        Returns:
            True on success, False on failure.
        """
        # A signed JOB logs the origin only: the path itself can carry
        # tokens, not just the query. A public download with cookies keeps
        # the query-stripped line; a plain public download keeps today's
        # raw URL line.
        signed = bool(self.sign_in_origin)
        if signed:
            shown = log_safe_url(url)
        elif cookies:
            shown = _without_query(url)
        else:
            shown = url
        self.log(f"  yt-dlp: {shown[:80]}...")
        self.last_filepath = ""
        self.auth_required = False

        def _run() -> int:
            # The blocking operation owns the sensitive cookie file end to
            # end: written, used and deleted on this thread alone, in one
            # finally — a cancelled await can never race the cleanup, and
            # an options failure never leaves the file behind either.
            cookie_file: Optional[str] = None
            try:
                if cookies:
                    cookie_file = self._write_cookie_file(cookies)
                opts = self._build_opts(
                    extra_headers=extra_headers, cookie_file=cookie_file)
                if signed:
                    # A signed job never hands its cookies to the public
                    # jar: no cookiefile option, so ydl.cookiejar stays
                    # empty and the private transport below is the only
                    # thing that ever sees them.
                    opts.pop("cookiefile", None)
                with _SingleVideoYoutubeDL(opts) as ydl:
                    if signed:
                        # Signed transport separation: the private
                        # exact-origin jar on an Urllib-only director; a
                        # missing transport fails the download instead of
                        # falling back to an unsafe one.
                        if not _wire_signed_transport(
                                ydl, cookie_file, self.sign_in_origin):
                            self.log("  yt-dlp failed: the private "
                                     "sign-in transport is unavailable")
                            return 1
                    elif cookie_file:
                        # Public jobs keep the existing path unchanged.
                        _apply_exact_host_cookie_policy(ydl.cookiejar)
                    return ydl.download([url])
            finally:
                if cookie_file:
                    try:
                        os.unlink(cookie_file)
                    except Exception:
                        pass

        try:
            ret = await asyncio.to_thread(_run)
            if ret == 0:
                self.log("  yt-dlp: download complete")
                return True
            else:
                self.log("  yt-dlp: download failed (check log above for details)")
                return False
        except Exception as e:
            if _AUTH_REQUIRED_RE.search(str(e) or ""):
                # The raw message may embed the URL and its tokens: keep it
                # out of the log and say only what the user can act on.
                self.auth_required = True
                self.log("  yt-dlp: the site requires sign-in for this video")
            elif cookies or signed:
                # Signed jobs never log raw errors: exception text can
                # carry tokenized URLs. The class name is all the
                # diagnostics — and with an empty export this stays true.
                self.log(f"  yt-dlp failed: {type(e).__name__}")
            else:
                self.log(f"  yt-dlp unexpected error: {e}")
            return False

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _post_hook(self, filepath: str) -> None:
        self.last_filepath = filepath or ""

    @staticmethod
    def _percent_of(d: dict) -> Optional[float]:
        """Percent from the byte counts; else yt-dlp's private text; else None."""
        try:
            done = d.get("downloaded_bytes")
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            if done is not None and total:
                return float(done) / float(total) * 100
        except (TypeError, ValueError, ZeroDivisionError):
            pass
        try:
            return float(str(d.get("_percent_str", "")).strip().rstrip("%"))
        except ValueError:
            return None

    def _progress_hook(self, d: dict) -> None:
        """yt-dlp progress hook — logs at 10 % intervals."""
        status = d.get("status", "")
        if status == "downloading":
            speed = d.get("_speed_str", "?").strip()
            pct = self._percent_of(d)
            if pct is None:
                return
            if self.on_percent is not None:
                if int(pct) != self._last_reported_pct:
                    self._last_reported_pct = int(pct)
                    self.on_percent(pct)
                return
            bucket = int(pct // 10) * 10
            if bucket > self._last_logged_pct:
                self._last_logged_pct = bucket
                self.log(f"    {d.get('_percent_str', f'{pct:.1f}%').strip()} at {speed}")
        elif status == "finished":
            filename = os.path.basename(d.get("filename", "?"))
            self.log(f"    Finished: {filename}")
            self._last_logged_pct = -1
            self._last_reported_pct = -1
        elif status == "error":
            self.log("    yt-dlp reported an error during download")
            self._last_logged_pct = -1
            self._last_reported_pct = -1

    def _build_opts(
        self,
        extra_headers: Optional[Dict] = None,
        cookie_file: Optional[str] = None,
    ) -> dict:
        download_dir = self.config.get("download_dir", "")
        fmt = self.config.get("yt_dlp_format", "bv*+ba/b")
        merge_fmt = self.config.get("yt_dlp_merge_format", "mp4")
        self._last_logged_pct = -1

        # A caller may pre-set an explicit output template/path (e.g. the
        # marker-range downloader names files "Author - Title.mp4"). Otherwise
        # fall back to yt-dlp's page title.
        outtmpl = self.config.get("outtmpl") or (
            os.path.join(download_dir, "%(title)s.%(ext)s")
            if download_dir
            else "%(title)s.%(ext)s"
        )

        opts: dict = {
            "format": fmt,
            "merge_output_format": merge_fmt,
            "outtmpl": outtmpl,
            "progress_hooks": [self._progress_hook],
            # Called with the final path once a file is complete (also when
            # it already existed), so callers can record the real name.
            "post_hooks": [self._post_hook],
            "quiet": True,
            "no_warnings": False,
            # 2 minutes of silence = stall; trigger a retry rather than hanging
            # forever. Generous enough to survive network jitter/slowdowns.
            "socket_timeout": 120,
            # Retry on network errors and stalls.
            "retries": 20,
            "fragment_retries": 50,
            "file_access_retries": 5,
            # Larger chunk size reduces round-trips on high-latency connections.
            "http_chunk_size": 10485760,  # 10 MB
            "concurrent_fragment_downloads": 4,
            # Skip files that already exist (resume support across runs)
            "nooverwrites": True,
            "continuedl": True,
        }

        if extra_headers:
            opts["http_headers"] = extra_headers

        if cookie_file:
            opts["cookiefile"] = cookie_file

        if self.sign_in_origin:
            # A signed job routes every yt-dlp line through the silence
            # logger: raw output — stderr included — can embed tokenized
            # URLs. The fixed diagnostics come from the caller's paths.
            opts["logger"] = _SigninSilenceLogger()

        # Point yt-dlp at the bundled ffmpeg (imageio-ffmpeg) so merging works
        # without a system ffmpeg install. Guarded: only set when it resolves.
        try:
            import bootstrap
            ff = bootstrap.ffmpeg_path()
            if ff and os.path.exists(ff):
                opts["ffmpeg_location"] = ff
        except Exception:
            # No bundled ffmpeg available (e.g. dev without imageio-ffmpeg):
            # fall back to yt-dlp's own PATH lookup.
            pass

        return opts

    @staticmethod
    def _write_cookie_file(cookies: List[dict]) -> str:
        """Write Playwright cookie dicts to a Netscape-format temp file for yt-dlp.

        A failed or partial write never leaves the sensitive file behind.
        """
        f = tempfile.NamedTemporaryFile(
            mode="w", suffix=".txt", delete=False, encoding="utf-8"
        )
        try:
            f.write("# Netscape HTTP Cookie File\n")
            for c in cookies:
                domain = c.get("domain", "")
                include_subdomains = "TRUE" if domain.startswith(".") else "FALSE"
                path = c.get("path", "/")
                secure = "TRUE" if c.get("secure", False) else "FALSE"
                # Playwright marks session cookies with expires -1; the Netscape
                # format spells that 0, and a negative expiry would be nonsense.
                try:
                    expires = int(c.get("expires") or 0)
                except (TypeError, ValueError):
                    expires = 0
                expires = max(expires, 0)
                name = c.get("name", "")
                value = c.get("value", "")
                f.write(
                    f"{domain}\t{include_subdomains}\t{path}\t{secure}"
                    f"\t{expires}\t{name}\t{value}\n"
                )
            f.close()
            return f.name
        except BaseException:
            try:
                f.close()
            except Exception:
                pass
            try:
                os.unlink(f.name)
            except Exception:
                pass
            raise


def _without_query(url: str) -> str:
    """The URL as the log shows it when it may carry tokens: no query part."""
    return urlunsplit(urlsplit(url)._replace(query="", fragment=""))
