"""The functions the website calls. Everything goes in and out as JSON
text so the JavaScript side never has to deal with Python objects."""

import json
import traceback

import csvio
from season import Season
from settings import DEFAULTS, merged


def _ok(**kw):
    return json.dumps({"ok": True, **kw})


def _fail(message):
    return json.dumps({"ok": False, "error": message})


def _safe(fn):
    def wrapper(*args):
        try:
            return fn(*args)
        except ValueError as e:
            return _fail(str(e))
        except Exception:
            return _fail("Something went wrong inside the scheduler:\n" + traceback.format_exc())
    return wrapper


@_safe
def default_settings():
    return _ok(settings=DEFAULTS)


@_safe
def parse_file(kind, text, state_json, extra_json="null"):
    state = json.loads(state_json)
    settings = merged(state.get("settings"))
    users = [r["username"] for r in state.get("recruiters", [])]
    extra = json.loads(extra_json)
    if kind == "recruiters":
        res = csvio.parse_recruiters(text, settings)
    elif kind == "preferences":
        res = csvio.parse_preferences(text, users)
    elif kind == "separations":
        res = csvio.parse_separations(text, users)
    elif kind == "availability":
        res = csvio.parse_availability(text, users, int(extra["num_parties"]))
    else:
        raise ValueError(f"Unknown file type {kind}")
    return _ok(**res)


@_safe
def generate(state_json, idx, seed):
    state = json.loads(state_json)
    season = Season(state)
    result = season.generate(int(idx), int(seed))
    state["rounds"][int(idx)]["result"] = result
    return _ok(result=result, summary=season.summarize(int(idx)))


@_safe
def summarize(state_json, idx):
    state = json.loads(state_json)
    return _ok(summary=Season(state).summarize(int(idx)))


def export_xlsx(state_json):
    """Returns raw bytes (the JS side turns them into a download)."""
    from export import build_workbook
    return build_workbook(json.loads(state_json))
