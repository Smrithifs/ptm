# Progress log

## M0 — Baseline
- Read all existing files; ran `pytest`: 43 passed on Python 3.10, pytest 8.3.5.
- Pinned all dependency versions in requirements.txt after a verified install.
- Added docs/ARCHITECTURE.md (modules, data flow, dependency justifications).
- Environment note: system python3 is 3.10 (not 3.11); code must stay 3.10-compatible.
- Open: pytest 9.x crashes internally on this interpreter; pinned 8.3.5.
