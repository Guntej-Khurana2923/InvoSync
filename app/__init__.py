"""Loads settings from a file called .env in the project folder, one NAME=value per line. Settings already in the system win."""
import os, pathlib
_f = pathlib.Path(__file__).parents[1] / ".env"
if _f.exists() and not os.environ.get("IGNORE_ENV_FILE"):
    for _l in _f.read_text(encoding="utf-8-sig").splitlines():
        _k, _s, _v = _l.partition("=")
        if _s and _v.strip() and not _k.strip().startswith("#"): os.environ.setdefault(_k.strip(), _v.strip().strip("\"'"))
