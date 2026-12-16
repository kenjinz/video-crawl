"""Pure, Qt-free model of per-page, per-video download progress.

Engine progress events are fed to :meth:`ProgressModel.apply`; a widget
renders ``groups``. Event shapes (ids are ``(page, position)`` tuples)::

    {"kind": "page", "page": n, "pages_total": m | None,
     "videos": [{"id": (n, pos), "title": str}], "watched": k}
    {"kind": "video", "id": (n, pos), "state": "active"|"done"|"failed"|"skipped"}
    {"kind": "percent", "id": (n, pos), "percent": float}
"""
from __future__ import annotations

from dataclasses import dataclass

from ui.logic import MODE_RANGE

QUEUED = "queued"
ACTIVE = "active"
DONE = "done"
FAILED = "failed"
SKIPPED = "skipped"

_EVENT_STATES = (ACTIVE, DONE, FAILED, SKIPPED)


@dataclass
class VideoRow:
    id: tuple[int, int]
    title: str
    state: str = QUEUED
    percent: float = 0.0


@dataclass
class PageGroup:
    page: int
    videos: list[VideoRow]
    watched: int = 0
    expanded: bool = True
    user_toggled: bool = False

    def _count(self, state: str) -> int:
        return sum(1 for r in self.videos if r.state == state)

    @property
    def done(self) -> int:
        return self._count(DONE)

    @property
    def failed(self) -> int:
        return self._count(FAILED)

    @property
    def skipped(self) -> int:
        return self._count(SKIPPED)

    @property
    def total(self) -> int:
        return len(self.videos)

    @property
    def finished(self) -> bool:
        return not any(r.state in (QUEUED, ACTIVE) for r in self.videos)


class ProgressModel:
    def __init__(self) -> None:
        self.groups: list[PageGroup] = []
        self._rows: dict[tuple[int, int], tuple[PageGroup, VideoRow]] = {}
        self._pages_total: int | None = None
        self._latest_page: int | None = None

    def reset(self) -> None:
        self.groups = []
        self._rows = {}
        self._pages_total = None
        self._latest_page = None

    @property
    def has_rows(self) -> bool:
        return bool(self._rows)

    def apply(self, event: dict) -> int | None:
        """Apply one event; return the changed page number, or None if ignored."""
        try:
            kind = event.get("kind")
            if kind == "page":
                return self._apply_page(event)
            if kind == "video":
                return self._apply_video(event)
            if kind == "percent":
                return self._apply_percent(event)
        except (AttributeError, KeyError, TypeError, ValueError):
            return None
        return None

    def _apply_page(self, event: dict) -> int | None:
        n = int(event["page"])
        if any(g.page == n for g in self.groups):
            return None
        rows = [VideoRow(id=tuple(v["id"]), title=str(v["title"]))
                for v in event.get("videos") or []]
        group = PageGroup(page=n, videos=rows, watched=int(event.get("watched") or 0))
        self.groups.append(group)
        for row in rows:
            self._rows[row.id] = (group, row)
        self._latest_page = n
        self._pages_total = event.get("pages_total")
        return n

    def _apply_video(self, event: dict) -> int | None:
        state = event["state"]
        found = self._rows.get(tuple(event["id"]))
        if found is None or state not in _EVENT_STATES:
            return None
        group, row = found
        row.state = state
        if state == DONE:
            row.percent = 100.0
        if state == ACTIVE:
            if not group.user_toggled:
                group.expanded = True
        elif not group.user_toggled and group.finished:
            group.expanded = group.failed > 0
        return group.page

    def _apply_percent(self, event: dict) -> int | None:
        found = self._rows.get(tuple(event["id"]))
        if found is None or found[1].state != ACTIVE:
            return None
        found[1].percent = float(event["percent"])
        return found[0].page

    def toggle(self, page: int) -> None:
        for g in self.groups:
            if g.page == page:
                g.expanded = not g.expanded
                g.user_toggled = True
                return

    def finish(self) -> None:
        for group in self.groups:
            for row in group.videos:
                if row.state in (QUEUED, ACTIVE):
                    row.state = SKIPPED

    def header_text(self, group: PageGroup) -> str:
        text = f"Page {group.page}   {group.done}/{group.total}"
        if group.total and group.done == group.total:
            text += " ✓"
        if group.failed:
            text += f" · {group.failed} failed"
        if group.skipped:
            text += f" · {group.skipped} stopped"
        if group.watched:
            text += f" · {group.watched} watched skipped"
        return text

    def status_text(self, kind: str) -> str:
        total = sum(g.total for g in self.groups)
        done = sum(g.done for g in self.groups)
        text = f"{done} of {total} downloaded"
        if kind == MODE_RANGE and self._pages_total is not None \
                and self._latest_page is not None:
            return f"Page {self._latest_page} of {self._pages_total} · {text}"
        return text
