"""Action Skill and Augment inspection, safety checks, and switching for OakGame.

Uses ``GbxProgressionManager.ProgressGraphs`` and
``Server_ActivateNodeInGroup`` without spending or resetting passive skill
points. Refuses to alter skills while an Action Skill is currently active.
"""

from __future__ import annotations

import sys
from typing import Any

from . import catalog

_SKILL_STATE_HANDLE_DEFAULT = 102657
_ACTION_SKILL_INDICES: tuple[int, ...] = (0, 1, 2)


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def _bl4_live():
    return sys.modules.get("bl4_live")


def _unrealsdk():
    return sys.modules.get("unrealsdk")


def _graph_name(graph: Any) -> str:
    defn = _safe(lambda: getattr(graph, "ProgressGraphDef", None))
    if defn is None:
        return ""
    return str(_safe(lambda: getattr(defn, "_name", ""), "") or _safe(lambda: getattr(defn, "Name", ""), "") or "")


def _list_progress_graphs(pawn: Any) -> tuple[Any, dict[str, Any]]:
    """Return ``(manager, {lower_graph_name: graph})`` for ``pawn``."""
    if pawn is None:
        return None, {}
    manager = _safe(lambda: getattr(pawn, "GbxProgressionManager", None))
    if manager is None:
        return None, {}
    raw_graphs = _safe(lambda: list(getattr(manager, "ProgressGraphs", None) or ()), []) or []
    by_name: dict[str, Any] = {}
    for graph in raw_graphs:
        name = _graph_name(graph)
        if name:
            by_name[name.strip().casefold()] = graph
    return manager, by_name


def detect_character_class(pawn: Any) -> str | None:
    """Detect canonical character class key (e.g. ``'exo_soldier'``, ``'paladin'``)."""
    if pawn is None:
        return None
    _, by_name = _list_progress_graphs(pawn)
    matched = catalog.resolve_class_by_graph_names(by_name.keys())
    if matched:
        return matched

    cls_obj = _safe(lambda: getattr(pawn, "Class", None))
    cls_name = str(_safe(lambda: getattr(cls_obj, "Name", ""), "") or _safe(lambda: type(pawn).__name__, ""))
    return catalog.resolve_class_by_pawn_name(cls_name)


def _node_state(graph: Any, index: int) -> tuple[bool, bool, bool, int]:
    """Return ``(exists, unlocked, active, activation_level)`` for ``graph.nodes[index]``."""
    nodes = _safe(lambda: list(getattr(graph, "nodes", None) or ()), []) or []
    if index < 0 or index >= len(nodes):
        return False, False, False, 0
    node = nodes[index]
    unlocked = bool(_safe(lambda: getattr(node, "bIsUnlocked", True), True))
    raw_active = bool(_safe(lambda: getattr(node, "bIsActivated", False), False))
    level = int(_safe(lambda: getattr(node, "ActivationLevel", 0), 0) or 0)
    # Locked nodes can retain stale bIsActivated flags from another branch; treat locked as inactive.
    return True, unlocked, (raw_active and unlocked), level


def _set_node_activation(graph: Any, index: int, on: bool, level: int = 0) -> bool:
    groups = len(_safe(lambda: list(getattr(graph, "Groups", None) or ()), []) or []) or 1
    server_fn = _safe(lambda: getattr(graph, "Server_ActivateNodeInGroup", None))
    if not callable(server_fn):
        return False
    for group in range(groups):
        try:
            server_fn(group, index, bool(on), int(level))
        except Exception:
            continue
        _, _, active_now, _ = _node_state(graph, index)
        if active_now == bool(on):
            return True
    return False


def _switch_exclusive_node(
    graph: Any,
    target_index: int,
    candidate_indices: tuple[int, ...],
) -> tuple[bool, bool, str]:
    """Activate ``target_index`` inside an exclusive choice graph node group.

    Returns ``(changed, ok, error_code)``.
    """
    exists, unlocked, currently_active, target_level = _node_state(graph, target_index)
    if not exists:
        return False, False, "missing_node"
    if not unlocked:
        return False, False, "locked"
    if currently_active:
        return False, True, ""

    active_others: list[tuple[int, int]] = []
    for idx in candidate_indices:
        if idx == target_index:
            continue
        ok_idx, unl_idx, act_idx, lvl_idx = _node_state(graph, idx)
        if ok_idx and unl_idx and act_idx:
            active_others.append((idx, lvl_idx))

    # First try activating directly (handles graphs where Server_ActivateNodeInGroup swaps automatically),
    # then fall back to explicitly deactivating unlocked conflicting peers first.
    if _set_node_activation(graph, target_index, True, target_level):
        return True, True, ""

    for other_idx, other_lvl in active_others:
        _set_node_activation(graph, other_idx, False, other_lvl)

    if _set_node_activation(graph, target_index, True, target_level):
        return True, True, ""

    return False, False, "activation_rejected"


def _clear_active_choices(graph: Any, candidate_indices: tuple[int, ...]) -> bool:
    changed = False
    for idx in candidate_indices:
        exists, unlocked, active, lvl = _node_state(graph, idx)
        if exists and unlocked and active:
            if _set_node_activation(graph, idx, False, lvl):
                changed = True
    return changed


def is_action_skill_active(pawn: Any) -> tuple[bool, str]:
    """Check whether any Action Skill (ult) is currently active on ``pawn``.

    Returns ``(True, reason)`` if active, otherwise ``(False, '')``.
    """
    if pawn is None:
        return False, ""

    unreal = _unrealsdk()
    if unreal is not None:
        find_cls = _safe(lambda: getattr(unreal, "find_class", None))
        if callable(find_cls):
            cls_obj = _safe(lambda: find_cls("GbxSkillComponentFunctions_ActionSkill"))
            cdo = _safe(lambda: getattr(cls_obj, "ClassDefaultObject", None)) if cls_obj is not None else None
            if cdo is not None:
                for fn_name in ("GetDuration", "GetDurationAsPercent"):
                    fn = _safe(lambda n=fn_name: getattr(cdo, n, None))
                    if callable(fn):
                        val = _safe(lambda f=fn: f(target=pawn))
                        if val is None:
                            val = _safe(lambda f=fn: f(pawn))
                        if isinstance(val, (int, float)) and float(val) > 1e-4:
                            return True, f"{fn_name}={float(val):.2f}"
                for fn_name in ("IsActionSkillActive", "IsAnyActionSkillActive"):
                    fn = _safe(lambda n=fn_name: getattr(cdo, n, None))
                    if callable(fn):
                        res = _safe(lambda f=fn: f(target=pawn))
                        if res is None:
                            res = _safe(lambda f=fn: f(pawn))
                        if bool(res):
                            return True, fn_name

    live = _bl4_live()
    selected = (
        _safe(lambda: live._runtime_selected_action_skill(pawn))
        if live is not None and hasattr(live, "_runtime_selected_action_skill")
        else None
    )
    if selected is not None:
        script, _pool = selected
        if bool(_safe(lambda: getattr(script, "bIsActive", False), False)):
            return True, "script.bIsActive"
        is_state = _safe(lambda: getattr(script, "IsSkillStateEnabled", None))
        if callable(is_state):
            state_id = int(
                _safe(lambda: getattr(live, "_SKILL_STATE_HANDLE", _SKILL_STATE_HANDLE_DEFAULT), _SKILL_STATE_HANDLE_DEFAULT)
                or _SKILL_STATE_HANDLE_DEFAULT
            )
            try:
                unreal_mod = _safe(lambda: __import__("unrealsdk.unreal", fromlist=["FGameDataHandle"]))
                fhandle_cls = getattr(unreal_mod, "FGameDataHandle", None) if unreal_mod else None
                active_handle = fhandle_cls(state_id, "S_General_Active") if callable(fhandle_cls) else "S_General_Active"
                if bool(_safe(lambda: is_state(active_handle), False)):
                    return True, "S_General_Active"
            except Exception:
                pass

    return False, ""


def read_current_skill_loadout(pawn: Any) -> dict[str, Any]:
    """Read the currently active Action Skill and Augment for ``pawn``."""
    class_key = detect_character_class(pawn)
    if not class_key:
        return {"ok": False, "error": "Не удалось определить класс персонажа (Unknown character class)"}

    cls_info = catalog.get_class_info(class_key) or {}
    action_graph_name = str(cls_info.get("action_graph") or "")
    _, graphs = _list_progress_graphs(pawn)
    action_graph = graphs.get(action_graph_name.casefold())

    action_skill_index: int | None = None
    if action_graph is not None:
        for idx in _ACTION_SKILL_INDICES:
            _, _, active, _ = _node_state(action_graph, idx)
            if active:
                action_skill_index = idx
                break

    as_info = (
        catalog.get_action_skill_info(class_key, action_skill_index)
        if action_skill_index is not None
        else None
    ) or {}
    modifier_graph_name = str(as_info.get("modifier_graph") or "")
    mod_graph = graphs.get(modifier_graph_name.casefold()) if modifier_graph_name else None

    augment_index: int | None = None
    if mod_graph is not None and modifier_graph_name:
        valid_aug_indices = catalog.get_valid_augment_indices(class_key, modifier_graph_name)
        for idx in valid_aug_indices:
            _, _, active, _ = _node_state(mod_graph, idx)
            if active:
                augment_index = idx
                break

    aug_info = (
        catalog.get_augment_info(class_key, modifier_graph_name, augment_index)
        if augment_index is not None and modifier_graph_name
        else None
    ) or {}

    return {
        "ok": True,
        "class_key": class_key,
        "action_graph": action_graph_name,
        "action_skill_index": action_skill_index,
        "action_skill_ru": as_info.get("ru") or "",
        "action_skill_en": as_info.get("en") or "",
        "modifier_graph": modifier_graph_name,
        "augment_index": augment_index,
        "augment_ru": aug_info.get("ru") or "",
        "augment_en": aug_info.get("en") or "",
    }


def apply_skill_loadout(
    pawn: Any,
    skill_spec: dict[str, Any] | None,
    *,
    expected_class_key: str | None = None,
) -> dict[str, Any]:
    """Safely switch Action Skill and Augment when no Action Skill is currently running."""
    if not isinstance(skill_spec, dict) or skill_spec.get("action_skill_index") is None:
        return {
            "ok": True,
            "skipped_active": False,
            "action_skill_changed": False,
            "augment_changed": False,
            "warning": "",
            "summary": "Навыки не заданы в пресете (No skill saved)",
        }

    live_class = detect_character_class(pawn)
    if not live_class:
        return {
            "ok": False,
            "skipped_active": False,
            "action_skill_changed": False,
            "augment_changed": False,
            "warning": "Персонаж не в мире — навыки не применены (Pawn unavailable)",
            "summary": "",
        }

    if expected_class_key and live_class != expected_class_key:
        return {
            "ok": False,
            "skipped_active": False,
            "action_skill_changed": False,
            "augment_changed": False,
            "warning": (
                f"Класс пресета ({catalog.format_class_name(expected_class_key)}) не совпадает с "
                f"текущим ({catalog.format_class_name(live_class)})"
            ),
            "summary": "",
        }

    active_ult, active_reason = is_action_skill_active(pawn)
    if active_ult:
        return {
            "ok": True,
            "skipped_active": True,
            "action_skill_changed": False,
            "augment_changed": False,
            "warning": (
                "Ульта/навык сейчас активен — активный навык и аугмент пропущены "
                f"(Action Skill active: {active_reason})"
            ),
            "summary": "",
        }

    _, graphs = _list_progress_graphs(pawn)
    cls_info = catalog.get_class_info(live_class) or {}
    action_graph_name = str(skill_spec.get("action_graph") or cls_info.get("action_graph") or "")
    action_graph = graphs.get(action_graph_name.casefold())
    if action_graph is None:
        return {
            "ok": False,
            "skipped_active": False,
            "action_skill_changed": False,
            "augment_changed": False,
            "warning": f"Граф навыков не найден: {action_graph_name} (Action graph missing)",
            "summary": "",
        }

    target_as = int(skill_spec["action_skill_index"])
    if target_as not in _ACTION_SKILL_INDICES:
        return {
            "ok": False,
            "skipped_active": False,
            "action_skill_changed": False,
            "augment_changed": False,
            "warning": f"Недопустимый индекс активного навыка: {target_as}",
            "summary": "",
        }

    as_changed, as_ok, as_err = _switch_exclusive_node(action_graph, target_as, _ACTION_SKILL_INDICES)
    as_label = catalog.format_action_skill(live_class, target_as)
    if not as_ok:
        reason_ru = "навык не разблокирован" if as_err == "locked" else "ошибка переключения"
        return {
            "ok": False,
            "skipped_active": False,
            "action_skill_changed": False,
            "augment_changed": False,
            "warning": f"Не удалось выбрать навык {as_label}: {reason_ru} ({as_err})",
            "summary": "",
        }

    # Resolve Modifier Graph and Augment
    as_info = catalog.get_action_skill_info(live_class, target_as) or {}
    mod_graph_name = str(skill_spec.get("modifier_graph") or as_info.get("modifier_graph") or "")
    mod_graph = graphs.get(mod_graph_name.casefold()) if mod_graph_name else None
    aug_idx = skill_spec.get("augment_index")

    aug_changed = False
    warnings: list[str] = []
    aug_label = "Без аугмента (No Augment)"

    if mod_graph is not None and mod_graph_name:
        valid_aug_indices = catalog.get_valid_augment_indices(live_class, mod_graph_name)
        if aug_idx is None:
            aug_changed = _clear_active_choices(mod_graph, valid_aug_indices)
        else:
            target_aug = int(aug_idx)
            aug_label = catalog.format_augment(live_class, mod_graph_name, target_aug)
            if target_aug not in valid_aug_indices:
                warnings.append(f"Неизвестный индекс аугмента #{target_aug} (Invalid augment index)")
            else:
                aug_changed, aug_ok, aug_err = _switch_exclusive_node(
                    mod_graph, target_aug, valid_aug_indices
                )
                if not aug_ok:
                    reason_ru = "аугмент не разблокирован" if aug_err == "locked" else "ошибка переключения"
                    warnings.append(f"Аугмент {aug_label} пропущен: {reason_ru} ({aug_err})")

    return {
        "ok": True,
        "skipped_active": False,
        "action_skill_changed": as_changed,
        "augment_changed": aug_changed,
        "warning": "; ".join(warnings),
        "summary": f"{as_label} + {aug_label}",
    }
