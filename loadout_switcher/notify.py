"""Safe in-game notifications and SDK logging for loadout_switcher.

Always writes messages via ``unrealsdk.logging`` and opportunistically displays
HUD notifications only after inspecting reflected UFunction property signatures so
signature mismatches never raise UE errors.
"""

from __future__ import annotations

import importlib
import sys
import time
from typing import Any

LOG_PREFIX = "[loadout_switcher]"

_STRING_PROP_CLASSES = frozenset({"StrProperty", "TextProperty", "NameProperty"})
_SCALAR_PROP_CLASSES = frozenset({"FloatProperty", "DoubleProperty", "IntProperty", "ByteProperty"})
_BOOL_PROP_CLASSES = frozenset({"BoolProperty"})

_TOAST_CLEAR_DEADLINE: float = 0.0
_TOAST_PLAYER_STATE: Any = None
_ACTIVE_HUD_BACKEND: str | None = None
_PROBE_CACHE: dict[str, tuple[bool, list[tuple[str, str]]]] = {}


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def _logging_mod():
    mod = sys.modules.get("unrealsdk")
    if mod is not None and hasattr(mod, "logging"):
        return mod.logging
    try:
        return importlib.import_module("unrealsdk.logging")
    except Exception:
        return None


def log_info(message: str) -> None:
    """Write an informational message to the SDK log."""
    text = f"{LOG_PREFIX} {message}"
    logger = _logging_mod()
    if logger is not None and hasattr(logger, "info"):
        _safe(lambda: logger.info(text))
    else:
        print(text)


def log_warning(message: str) -> None:
    """Write a warning message to the SDK log."""
    text = f"{LOG_PREFIX} [WARN] {message}"
    logger = _logging_mod()
    if logger is not None and hasattr(logger, "warning"):
        _safe(lambda: logger.warning(text))
    elif logger is not None and hasattr(logger, "info"):
        _safe(lambda: logger.info(text))
    else:
        print(text)


def log_error(message: str) -> None:
    """Write an error message to the SDK log."""
    text = f"{LOG_PREFIX} [ERR] {message}"
    logger = _logging_mod()
    if logger is not None and hasattr(logger, "error"):
        _safe(lambda: logger.error(text))
    elif logger is not None and hasattr(logger, "warning"):
        _safe(lambda: logger.warning(text))
    else:
        print(text)


def _bl4_live():
    return sys.modules.get("bl4_live")


def _prop_class_name(prop: Any) -> str:
    cls = _safe(lambda: getattr(prop, "Class", None))
    return str(_safe(lambda: getattr(cls, "Name", None), "") or type(prop).__name__)


def inspect_simple_ufunction(obj: Any, func_name: str) -> tuple[bool, list[tuple[str, str]]]:
    """Return ``(is_safe_to_call, [(param_name, prop_class), ...])`` for a UFunction.

    A UFunction is considered safe when it is callable and all non-return
    input parameters have primitive string/scalar/bool types that Python can
    supply without synthesizing engine structs.
    """
    cache_key = f"{type(obj).__name__}:{func_name}"
    if cache_key in _PROBE_CACHE:
        return _PROBE_CACHE[cache_key]

    fn = _safe(lambda: getattr(obj, func_name, None))
    if not callable(fn):
        res = (False, [])
        _PROBE_CACHE[cache_key] = res
        return res

    get_props = _safe(lambda: getattr(fn, "_properties", None))
    if not callable(get_props):
        # Mock or direct Python callable in tests
        res = (True, [])
        _PROBE_CACHE[cache_key] = res
        return res

    props = list(_safe(get_props, ()) or ())
    params: list[tuple[str, str]] = []
    safe = True
    for prop in props:
        pname = str(_safe(lambda p=prop: getattr(p, "Name", ""), "") or "")
        if pname.lower() == "returnvalue":
            continue
        pcls = _prop_class_name(prop)
        if pcls in _STRING_PROP_CLASSES or pcls in _SCALAR_PROP_CLASSES or pcls in _BOOL_PROP_CLASSES:
            params.append((pname, pcls))
        else:
            safe = False
            break

    res = (safe, params)
    _PROBE_CACHE[cache_key] = res
    return res


def _build_kwargs(
    params: list[tuple[str, str]],
    *,
    title: str,
    body: str,
    duration: float,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {}
    str_idx = 0
    combined = f"{title}: {body}" if title and body and title not in body else (body or title)
    for pname, pcls in params:
        low = pname.lower()
        if pcls in _STRING_PROP_CLASSES:
            if "title" in low or "header" in low:
                kwargs[pname] = title or "Loadout Switcher"
            elif "msg" in low or "message" in low or "text" in low or "body" in low or "str" in low:
                kwargs[pname] = body or title if ("title" in str(params).lower()) else combined
            else:
                kwargs[pname] = title if str_idx == 0 and title else combined
            str_idx += 1
        elif pcls in _SCALAR_PROP_CLASSES:
            if "dur" in low or "time" in low:
                kwargs[pname] = float(duration)
            else:
                kwargs[pname] = 0
        elif pcls in _BOOL_PROP_CLASSES:
            kwargs[pname] = False
    return kwargs


def _try_call_ufunc(obj: Any, func_name: str, *, title: str, body: str, duration: float) -> bool:
    if obj is None:
        return False
    safe, params = inspect_simple_ufunction(obj, func_name)
    if not safe:
        return False
    fn = _safe(lambda: getattr(obj, func_name, None))
    if not callable(fn):
        return False
    try:
        if not params:
            fn(f"{title}: {body}" if title and body else (body or title))
            return True
        str_count = sum(1 for _, pcls in params if pcls in _STRING_PROP_CLASSES)
        if str_count == 0 and (title or body):
            return False
        kwargs = _build_kwargs(params, title=title, body=body, duration=duration)
        fn(**kwargs)
        return True
    except Exception:
        return False


def _try_ui_utils(title: str, body: str, duration: float) -> bool:
    ui_mod = sys.modules.get("ui_utils")
    if ui_mod is None:
        return False
    show = getattr(ui_mod, "show_hud_message", None)
    if callable(show):
        try:
            show(title or "Loadout Switcher", body or "", duration)
            return True
        except Exception:
            return False
    return False


def clear_toast_now() -> None:
    """Clear active OakPlayerState prototype toast if one is visible."""
    global _TOAST_CLEAR_DEADLINE, _TOAST_PLAYER_STATE
    ps = _TOAST_PLAYER_STATE
    _TOAST_CLEAR_DEADLINE = 0.0
    _TOAST_PLAYER_STATE = None
    if ps is None:
        return
    clear_fn = _safe(lambda: getattr(ps, "ClearPrototypeToastMessage", None))
    if callable(clear_fn):
        _safe(clear_fn)


def tick() -> None:
    """Poll active HUD toast timeout from the frame tick hook."""
    if _TOAST_CLEAR_DEADLINE > 0.0 and time.monotonic() >= _TOAST_CLEAR_DEADLINE:
        clear_toast_now()


def notify(
    body: str,
    *,
    title: str = "Переключатель лодаутов (Loadout Switcher)",
    level: str = "info",
    duration: float = 4.0,
) -> str | None:
    """Log ``body`` and show an on-screen HUD notification when a safe HUD sink exists.

    Returns the name of the HUD backend used, or ``None`` if log-only.
    """
    global _ACTIVE_HUD_BACKEND, _TOAST_CLEAR_DEADLINE, _TOAST_PLAYER_STATE

    full_text = f"{title} — {body}" if title else body
    if level == "error":
        log_error(full_text)
    elif level == "warning":
        log_warning(full_text)
    else:
        log_info(full_text)

    if _try_ui_utils(title, body, duration):
        _ACTIVE_HUD_BACKEND = "ui_utils.show_hud_message"
        return _ACTIVE_HUD_BACKEND

    live = _bl4_live()
    pc = _safe(lambda: live._player_controller()) if live and hasattr(live, "_player_controller") else None
    ps = _safe(lambda: live.GAME.player_state) if live and hasattr(live, "GAME") else None

    if ps is not None and _try_call_ufunc(ps, "SetPrototypeToastMessage", title=title, body=body, duration=duration):
        _TOAST_PLAYER_STATE = ps
        _TOAST_CLEAR_DEADLINE = time.monotonic() + max(1.0, float(duration))
        _ACTIVE_HUD_BACKEND = "OakPlayerState.SetPrototypeToastMessage"
        return _ACTIVE_HUD_BACKEND

    if pc is not None:
        if level in ("warning", "error") and _try_call_ufunc(
            pc, "DisplayHUDErrorNotification", title=title, body=body, duration=duration
        ):
            _ACTIVE_HUD_BACKEND = "OakPlayerController.DisplayHUDErrorNotification"
            return _ACTIVE_HUD_BACKEND
        if _try_call_ufunc(pc, "ClientMessage", title=title, body=body, duration=duration):
            _ACTIVE_HUD_BACKEND = "PlayerController.ClientMessage"
            return _ACTIVE_HUD_BACKEND

    return None


def diagnostic_status() -> dict[str, Any]:
    """Return HUD notification capability info for ``ls_diag``."""
    return {
        "active_backend": _ACTIVE_HUD_BACKEND,
        "toast_pending": _TOAST_CLEAR_DEADLINE > 0.0,
        "probed_functions": {
            key: {"safe": safe, "params": params}
            for key, (safe, params) in sorted(_PROBE_CACHE.items())
        },
    }
