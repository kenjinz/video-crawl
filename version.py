"""Single source of truth for the application version.

Bumped per release. The CI release workflow (Part D) asserts the pushed git tag
`vX.Y.Z` equals this value, so tag and build never drift. Also read by the
PyInstaller spec to stamp the Windows exe version resource, and by
`app.py --version`.
"""

__version__ = "0.2.0"
