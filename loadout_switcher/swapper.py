"""Gear swap planner and asynchronous tick state machine for loadout_switcher.

Reuses ``bl4_live`` native inventory & equip-swap primitives
(``_runtime_native_equip_swap``, ``equip_empty_slot``, ``unequip_slot``)
without modifying ``bl4_live``. Missing items skip only their own slot while
all remaining slots and safe skill/augment changes proceed normally.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import sys
import time
from typing import Any

from . import catalog, notify, skills

STEP_TIMEOUT_SECONDS = 2.5
POLL_INTERVAL_SECONDS = 0.05


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def _bl4_live():
    return sys.modules.get("bl4_live")


def _slot_is_empty(slot_row: dict[str, Any] | None) -> bool:
    if not isinstance(slot_row, dict):
        return True
    handle = slot_row.get("source_handle")
    return handle is None or int(handle) < 0


def _match_item(
    record: dict[str, Any] | None,
    target_sha256: str,
    target_serial: str,
) -> bool:
    if not isinstance(record, dict):
        return False
    rec_sha = str(record.get("serial_sha256") or "").strip()
    rec_ser = str(record.get("serial") or "").strip()
    if target_sha256 and rec_sha:
        return rec_sha == target_sha256
    if target_serial and rec_ser:
        return rec_ser == target_serial
    return False


def _is_bl4_live_enabled(live: Any) -> bool:
    if live is None:
        return False
    mod_obj = _safe(lambda: getattr(live, "mod", None))
    if mod_obj is not None and hasattr(mod_obj, "is_enabled"):
        return bool(_safe(lambda: mod_obj.is_enabled, False))
    if hasattr(live, "_HOOKED"):
        return bool(_safe(lambda: live._HOOKED, False))
    return bool(_safe(lambda: getattr(live, "_ACTIVE", False), False))


def capture_live_loadout(pawn: Any = None) -> dict[str, Any]:
    """Read current equipped 9 slots + character class + Action Skill/Augment."""
    live = _bl4_live()
    if live is None:
        return {"ok": False, "error": "Модуль bl4_live не загружен (bl4_live not loaded)"}
    if not _is_bl4_live_enabled(live):
        return {"ok": False, "error": "Модуль bl4_live не активен (bl4_live disabled)"}

    if pawn is None and hasattr(live, "_runtime_pawn"):
        pawn = _safe(lambda: live._runtime_pawn())
    if pawn is None:
        return {"ok": False, "error": "Персонаж не в игре (No active player pawn)"}

    if hasattr(live, "GAME") and hasattr(live.GAME, "refresh_containers"):
        _safe(lambda: live.GAME.refresh_containers())

    snapshot = _safe(lambda: live._runtime_loadout_snapshot())
    if not isinstance(snapshot, dict) or not snapshot.get("ok"):
        err = (snapshot or {}).get("error") if isinstance(snapshot, dict) else "snapshot unavailable"
        return {"ok": False, "error": f"Не удалось прочитать слоты экипировки ({err})"}

    slots_by_idx: dict[int, dict[str, Any] | None] = {idx: None for idx in catalog.SLOT_ORDER}
    for row in snapshot.get("slots") or ():
        idx = row.get("slot_index")
        if idx not in slots_by_idx:
            continue
        serial = str(row.get("serial") or "").strip()
        if not serial:
            slots_by_idx[idx] = None
        else:
            slots_by_idx[idx] = {
                "serial": serial,
                "serial_sha256": str(row.get("serial_sha256") or "").strip(),
            }

    skill_info = skills.read_current_skill_loadout(pawn)
    char_key = skill_info.get("class_key") or skills.detect_character_class(pawn)
    if not char_key:
        return {"ok": False, "error": "Не удалось определить класс персонажа (Character class unknown)"}

    return {
        "ok": True,
        "character_class": char_key,
        "equipment_slots": slots_by_idx,
        "skill": skill_info if skill_info.get("ok") else None,
        "snapshot": snapshot,
    }


def build_swap_plan(
    preset: dict[str, Any],
    snapshot: dict[str, Any],
    inventory_records: list[dict[str, Any]],
) -> dict[str, Any]:
    """Create a cycle-safe ordered transaction plan for slots ``0..8``.

    Searches strictly within ``BackpackItems`` by ``serial_sha256`` / ``serial``.
    Missing or locked items skip only their respective slots.
    """
    desired_eq = preset.get("equipment") or {}
    slots_rows = {int(r["slot_index"]): r for r in (snapshot.get("slots") or ()) if "slot_index" in r}
    active_weapon_slot = snapshot.get("active_weapon_slot")

    backpack = [r for r in inventory_records if isinstance(r, dict) and r.get("container") == "BackpackItems"]

    slot_of_handle: dict[int, int] = {}
    locked_slots: set[int] = set()
    for idx in catalog.SLOT_ORDER:
        row = slots_rows.get(idx)
        if not row:
            continue
        if bool(row.get("locked")):
            locked_slots.add(idx)
        if not _slot_is_empty(row):
            slot_of_handle[int(row["source_handle"])] = idx

    reserved_handles: set[int] = set()
    missing_items: list[dict[str, Any]] = []
    skipped_items: list[dict[str, Any]] = []
    already_ok_slots: list[int] = []

    # Pass 1: reserve handles that stay put (missing from preset, locked, or already matching)
    pending_target_slots: list[int] = []
    for idx in catalog.SLOT_ORDER:
        key = str(idx)
        row = slots_rows.get(idx)
        cur_empty = _slot_is_empty(row)
        cur_handle = None if cur_empty else int(row["source_handle"])

        if key not in desired_eq:
            if cur_handle is not None:
                reserved_handles.add(cur_handle)
            continue

        target = desired_eq.get(key)
        if idx in locked_slots:
            if cur_handle is not None:
                reserved_handles.add(cur_handle)
            target_empty = not (isinstance(target, dict) and target.get("serial"))
            matches_now = (cur_empty and target_empty) or (
                not cur_empty
                and isinstance(target, dict)
                and _match_item(row, str(target.get("serial_sha256") or ""), str(target.get("serial") or ""))
            )
            if not matches_now:
                skipped_items.append({"slot_index": idx, "reason": "Слот заблокирован (Slot locked)"})
            else:
                already_ok_slots.append(idx)
            continue

        if not isinstance(target, dict) or not target.get("serial"):
            if cur_empty:
                already_ok_slots.append(idx)
            else:
                pending_target_slots.append(idx)
            continue

        t_sha = str(target.get("serial_sha256") or "").strip()
        t_ser = str(target.get("serial") or "").strip()
        if not cur_empty and _match_item(row, t_sha, t_ser):
            reserved_handles.add(int(cur_handle))
            already_ok_slots.append(idx)
            continue

        pending_target_slots.append(idx)

    # Pass 2: assign backpack candidates cleanly without double-booking identical items
    intents: dict[int, dict[str, Any]] = {}
    for idx in pending_target_slots:
        row = slots_rows.get(idx)
        cur_empty = _slot_is_empty(row)
        target = desired_eq.get(str(idx))

        if not isinstance(target, dict) or not target.get("serial"):
            intents[idx] = {
                "type": "unequip",
                "slot_index": idx,
                "sha256": str((row or {}).get("serial_sha256") or ""),
                "serial": str((row or {}).get("serial") or ""),
            }
            continue

        t_sha = str(target.get("serial_sha256") or "").strip()
        t_ser = str(target.get("serial") or "").strip()
        label = catalog.format_item_summary(
            t_ser,
            str(target.get("name_ru") or ""),
            str(target.get("name_en") or ""),
            slot_index=idx,
        )

        candidates = [
            rec
            for rec in backpack
            if _match_item(rec, t_sha, t_ser) and rec.get("handle") is not None
        ]
        free_candidates = [
            rec
            for rec in candidates
            if int(rec["handle"]) not in reserved_handles
            and slot_of_handle.get(int(rec["handle"])) not in locked_slots
        ]
        # Prefer copies currently not equipped in another slot so fewest moves happen
        free_candidates.sort(key=lambda r: (int(r["handle"]) in slot_of_handle, int(r.get("idx", 0))))

        if not free_candidates:
            if candidates and any(slot_of_handle.get(int(r["handle"])) in locked_slots for r in candidates):
                skipped_items.append(
                    {"slot_index": idx, "display": label, "reason": "Предмет в заблокированном слоте (In locked slot)"}
                )
            else:
                missing_items.append({"slot_index": idx, "display": label, "serial": t_ser})
            if not cur_empty:
                reserved_handles.add(int(row["source_handle"]))
            continue

        chosen = free_candidates[0]
        chosen_handle = int(chosen["handle"])
        reserved_handles.add(chosen_handle)
        intents[idx] = {
            "type": "equip",
            "slot_index": idx,
            "sha256": t_sha or str(chosen.get("serial_sha256") or ""),
            "serial": t_ser or str(chosen.get("serial") or ""),
            "preferred_handle": chosen_handle,
            "display": label,
            "currently_empty": cur_empty,
        }

    # Pass 3: topological emission with cycle breaking via unequip_slot
    remaining = set(intents.keys())
    sim_slot_of_handle = dict(slot_of_handle)
    sim_slot_handle: dict[int, int | None] = {
        idx: (None if _slot_is_empty(slots_rows.get(idx)) else int(slots_rows[idx]["source_handle"]))
        for idx in catalog.SLOT_ORDER
    }
    sim_slot_sha: dict[int, str] = {
        idx: str((slots_rows.get(idx) or {}).get("serial_sha256") or "")
        for idx in catalog.SLOT_ORDER
    }
    sim_slot_ser: dict[int, str] = {
        idx: str((slots_rows.get(idx) or {}).get("serial") or "")
        for idx in catalog.SLOT_ORDER
    }

    def _deps_met(s_idx: int) -> bool:
        intent = intents[s_idx]
        if intent["type"] == "unequip":
            return True
        holder = sim_slot_of_handle.get(intent["preferred_handle"])
        return holder is None or holder == s_idx

    steps: list[dict[str, Any]] = []
    while remaining:
        ready = [s for s in remaining if _deps_met(s)]
        if ready:
            ready.sort(
                key=lambda s: (
                    0 if intents[s]["type"] == "unequip" else 1,
                    1 if s == active_weapon_slot else 0,
                    s,
                )
            )
            chosen_slot = ready[0]
            remaining.remove(chosen_slot)
            intent = intents[chosen_slot]

            if intent["type"] == "unequip":
                old_h = sim_slot_handle.get(chosen_slot)
                steps.append(
                    {
                        "op": "unequip",
                        "slot_index": chosen_slot,
                        "sha256": sim_slot_sha.get(chosen_slot, intent["sha256"]),
                        "serial": sim_slot_ser.get(chosen_slot, intent["serial"]),
                        "cycle_break": False,
                    }
                )
                if old_h is not None:
                    sim_slot_of_handle.pop(old_h, None)
                sim_slot_handle[chosen_slot] = None
                sim_slot_sha[chosen_slot] = ""
                sim_slot_ser[chosen_slot] = ""
            else:
                old_h = sim_slot_handle.get(chosen_slot)
                op_name = "equip_empty" if old_h is None else "swap"
                steps.append(
                    {
                        "op": op_name,
                        "slot_index": chosen_slot,
                        "sha256": intent["sha256"],
                        "serial": intent["serial"],
                        "preferred_handle": intent["preferred_handle"],
                        "display": intent["display"],
                    }
                )
                if old_h is not None:
                    sim_slot_of_handle.pop(old_h, None)
                sim_slot_of_handle[intent["preferred_handle"]] = chosen_slot
                sim_slot_handle[chosen_slot] = intent["preferred_handle"]
                sim_slot_sha[chosen_slot] = intent["sha256"]
                sim_slot_ser[chosen_slot] = intent["serial"]
        else:
            # Break cycle by unequipping a non-active occupied slot first
            occupied_remaining = [s for s in remaining if sim_slot_handle.get(s) is not None]
            if not occupied_remaining:
                # Defensive guard: shouldn't happen unless stale state; break cleanly
                break
            occupied_remaining.sort(key=lambda s: (1 if s == active_weapon_slot else 0, s))
            breaker = occupied_remaining[0]
            old_h = sim_slot_handle[breaker]
            steps.append(
                {
                    "op": "unequip",
                    "slot_index": breaker,
                    "sha256": sim_slot_sha.get(breaker, ""),
                    "serial": sim_slot_ser.get(breaker, ""),
                    "cycle_break": True,
                }
            )
            if old_h is not None:
                sim_slot_of_handle.pop(old_h, None)
            sim_slot_handle[breaker] = None
            sim_slot_sha[breaker] = ""
            sim_slot_ser[breaker] = ""

    return {
        "steps": steps,
        "missing": missing_items,
        "skipped": skipped_items,
        "already_ok": already_ok_slots,
    }


@dataclass
class _ActiveJob:
    preset: dict[str, Any]
    slot_id: str
    character_key: str
    steps: list[dict[str, Any]]
    missing: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    already_ok: list[int] = field(default_factory=list)
    applied_slots: list[int] = field(default_factory=list)
    failed_slots: list[dict[str, Any]] = field(default_factory=list)
    skill_result: dict[str, Any] | None = None
    on_complete: Any = None
    step_index: int = 0
    awaiting_verify: bool = False
    submitted_at: float = 0.0
    last_poll_at: float = 0.0
    pending_verify: dict[str, Any] = field(default_factory=dict)


_CURRENT_JOB: _ActiveJob | None = None


def is_busy() -> bool:
    """Return ``True`` while an equipment swap sequence is executing."""
    return _CURRENT_JOB is not None


def reset_state() -> None:
    """Abort any in-flight job state (used cleanly on mod unload/tests)."""
    global _CURRENT_JOB
    _CURRENT_JOB = None


def _dispatch_step(job: _ActiveJob) -> None:
    """Submit the next atomic transaction using freshly refreshed handles/epoch."""
    live = _bl4_live()
    while job.step_index < len(job.steps):
        step = job.steps[job.step_index]
        slot_idx = int(step["slot_index"])
        op = step["op"]

        _safe(lambda: live.GAME.refresh_containers())
        snap = _safe(lambda: live._runtime_loadout_snapshot())
        records_res = _safe(lambda: live._live_inventory_records())
        if not isinstance(snap, dict) or not snap.get("ok") or not isinstance(records_res, tuple):
            job.failed_slots.append({"slot_index": slot_idx, "reason": "snapshot unavailable"})
            job.step_index += 1
            continue

        records, inv_epoch = records_res
        epoch = str(snap.get("epoch") or inv_epoch or "")
        expected_ps = snap.get("player_state")
        slots_rows = {int(r["slot_index"]): r for r in (snap.get("slots") or ()) if "slot_index" in r}
        row = slots_rows.get(slot_idx)
        cur_empty = _slot_is_empty(row)
        cur_handle = None if cur_empty else int(row["source_handle"])

        if row and bool(row.get("locked")):
            job.skipped.append({"slot_index": slot_idx, "reason": "Слот заблокирован (Slot locked)"})
            job.step_index += 1
            continue

        if op == "unequip":
            if cur_empty:
                if not step.get("cycle_break"):
                    job.applied_slots.append(slot_idx)
                job.step_index += 1
                continue
            res = _safe(
                lambda: live._runtime_action(
                    "unequip_slot",
                    {
                        "epoch": epoch,
                        "slot_index": slot_idx,
                        "serial_sha256": str((row or {}).get("serial_sha256") or step.get("sha256") or ""),
                    },
                )
            )
            if not isinstance(res, dict) or not res.get("ok"):
                err = (res or {}).get("error") if isinstance(res, dict) else "unequip failed"
                job.failed_slots.append({"slot_index": slot_idx, "reason": str(err)})
                job.step_index += 1
                continue
            # Check synchronous empty state
            _safe(lambda: live.GAME.refresh_containers())
            snap_after = _safe(lambda: live._runtime_loadout_snapshot()) or {}
            rows_after = {int(r["slot_index"]): r for r in (snap_after.get("slots") or ()) if "slot_index" in r}
            if _slot_is_empty(rows_after.get(slot_idx)):
                if not step.get("cycle_break"):
                    job.applied_slots.append(slot_idx)
                job.step_index += 1
                continue
            job.awaiting_verify = True
            job.submitted_at = time.monotonic()
            job.last_poll_at = job.submitted_at
            job.pending_verify = {
                "op": "unequip",
                "slot_index": slot_idx,
                "cycle_break": bool(step.get("cycle_break")),
            }
            return

        # op is equip_empty or swap
        if not cur_empty and _match_item(row, step["sha256"], step["serial"]):
            if slot_idx not in job.applied_slots:
                job.applied_slots.append(slot_idx)
            job.step_index += 1
            continue

        equipped_handles = {
            int(r["source_handle"])
            for r in (snap.get("slots") or ())
            if not _slot_is_empty(r)
        }
        backpack_matches = [
            rec
            for rec in records
            if isinstance(rec, dict)
            and rec.get("container") == "BackpackItems"
            and _match_item(rec, step["sha256"], step["serial"])
            and rec.get("handle") is not None
            and int(rec["handle"]) not in equipped_handles
        ]
        backpack_matches.sort(
            key=lambda rec: (
                0 if int(rec["handle"]) == int(step.get("preferred_handle") or -1) else 1,
                int(rec.get("idx", 0)),
            )
        )

        if not backpack_matches:
            job.missing.append(
                {
                    "slot_index": slot_idx,
                    "display": step.get("display") or catalog.slot_label(slot_idx),
                    "serial": step["serial"],
                }
            )
            job.step_index += 1
            continue

        target_rec = backpack_matches[0]
        target_handle = int(target_rec["handle"])
        target_sha = str(target_rec.get("serial_sha256") or step["sha256"] or "")
        target_iid = target_rec.get("instance_id")
        target_occ = int(target_rec.get("occurrence", 0))
        target_bp_idx = target_rec.get("idx")

        if cur_empty:
            res = _safe(
                lambda: live._runtime_action(
                    "equip_empty_slot",
                    {
                        "epoch": inv_epoch or epoch,
                        "slot_index": slot_idx,
                        "serial_sha256": target_sha,
                        "occurrence": target_occ,
                    },
                )
            )
            submitted_ok = isinstance(res, dict) and bool(res.get("ok"))
            verified_now = False
            err_msg = str((res or {}).get("error") or "equip_empty_slot failed") if isinstance(res, dict) else "equip_empty_slot error"
            if submitted_ok:
                verified_now = _verify_equipped_sync(
                    live, slot_idx, target_handle, target_sha, target_iid, target_bp_idx, step["serial"], epoch, expected_ps
                )
        else:
            res = _safe(
                lambda: live._runtime_native_equip_swap(
                    {
                        "epoch": epoch,
                        "slot_index": slot_idx,
                        "expected_old_handle": cur_handle,
                        "expected_old_serial_sha256": str((row or {}).get("serial_sha256") or ""),
                        "expected_old_instance_id": (row or {}).get("instance_id"),
                        "target_handle": target_handle,
                        "target_serial_sha256": target_sha,
                        "target_instance_id": target_iid,
                    }
                )
            )
            submitted_ok = isinstance(res, dict) and bool(res.get("ok") or res.get("submitted"))
            verified_now = isinstance(res, dict) and bool(res.get("verified"))
            err_msg = str((res or {}).get("error") or "native_equip_swap failed") if isinstance(res, dict) else "native_equip_swap error"

        if not submitted_ok:
            job.failed_slots.append(
                {
                    "slot_index": slot_idx,
                    "display": step.get("display") or catalog.slot_label(slot_idx),
                    "reason": err_msg,
                }
            )
            job.step_index += 1
            continue

        if verified_now:
            if slot_idx not in job.applied_slots:
                job.applied_slots.append(slot_idx)
            job.step_index += 1
            continue

        job.awaiting_verify = True
        job.submitted_at = time.monotonic()
        job.last_poll_at = job.submitted_at
        job.pending_verify = {
            "op": "equip",
            "slot_index": slot_idx,
            "target_handle": target_handle,
            "target_sha256": target_sha,
            "target_serial": step["serial"],
            "target_instance_id": target_iid,
            "target_backpack_index": target_bp_idx,
            "epoch": epoch,
            "expected_player_state": expected_ps,
            "display": step.get("display") or catalog.slot_label(slot_idx),
        }
        return

    _finish_job(job)


def _verify_equipped_sync(
    live: Any,
    slot_idx: int,
    target_handle: int,
    target_sha: str,
    target_iid: Any,
    target_bp_idx: Any,
    target_serial: str,
    epoch: str,
    expected_ps: Any,
) -> bool:
    _safe(lambda: live.GAME.refresh_containers())
    if hasattr(live, "_native_equip_verification"):
        res = _safe(
            lambda: live._native_equip_verification(
                slot_idx, target_handle, target_sha, target_iid, epoch, expected_ps
            )
        )
        if isinstance(res, tuple) and res and bool(res[0]):
            return True
    if hasattr(live, "_native_equip_light_verification"):
        res = _safe(
            lambda: live._native_equip_light_verification(
                slot_idx, target_handle, target_sha, target_iid, target_bp_idx, expected_ps
            )
        )
        if isinstance(res, tuple) and res and bool(res[0]):
            return True
    snap = _safe(lambda: live._runtime_loadout_snapshot()) or {}
    for row in snap.get("slots") or ():
        if row.get("slot_index") == slot_idx and _match_item(row, target_sha, target_serial):
            return True
    return False


def _poll_pending(job: _ActiveJob) -> None:
    now = time.monotonic()
    if now - job.last_poll_at < POLL_INTERVAL_SECONDS:
        return
    job.last_poll_at = now

    live = _bl4_live()
    pv = job.pending_verify
    slot_idx = int(pv["slot_index"])

    verified = False
    if pv["op"] == "unequip":
        _safe(lambda: live.GAME.refresh_containers())
        snap = _safe(lambda: live._runtime_loadout_snapshot()) or {}
        rows = {int(r["slot_index"]): r for r in (snap.get("slots") or ()) if "slot_index" in r}
        verified = _slot_is_empty(rows.get(slot_idx))
    else:
        verified = _verify_equipped_sync(
            live,
            slot_idx,
            int(pv["target_handle"]),
            str(pv["target_sha256"]),
            pv.get("target_instance_id"),
            pv.get("target_backpack_index"),
            str(pv["target_serial"]),
            str(pv["epoch"]),
            pv.get("expected_player_state"),
        )

    if verified:
        job.awaiting_verify = False
        if pv["op"] != "unequip" or not pv.get("cycle_break"):
            if slot_idx not in job.applied_slots:
                job.applied_slots.append(slot_idx)
        job.step_index += 1
        _dispatch_step(job)
        return

    if now - job.submitted_at >= STEP_TIMEOUT_SECONDS:
        job.awaiting_verify = False
        job.failed_slots.append(
            {
                "slot_index": slot_idx,
                "display": pv.get("display") or catalog.slot_label(slot_idx),
                "reason": "Таймаут подтверждения слота (Verification timeout)",
            }
        )
        job.step_index += 1
        _dispatch_step(job)


def _format_completion_message(job: _ActiveJob) -> tuple[str, str]:
    """Build ``(summary_message, log_level)`` combining gear and skill results."""
    name = job.preset.get("name") or f"Пресет {job.slot_id}"
    eq = job.preset.get("equipment") or {}
    total_target_slots = len([k for k in eq if k in {str(i) for i in catalog.SLOT_ORDER}])
    failed_indices = {int(f["slot_index"]) for f in job.failed_slots}
    applied_or_ok = len((set(job.applied_slots) | set(job.already_ok)) - failed_indices)

    parts: list[str] = [f"«{name}»: слоты {applied_or_ok}/{total_target_slots}"]
    level = "info"

    sk = job.skill_result or {}
    if sk.get("skipped_active"):
        parts.append("ульта активна — навык и аугмент не изменены (ult active, skills skipped)")
        level = "warning"
    elif sk.get("warning"):
        parts.append(sk["warning"])
        level = "warning"
    elif sk.get("action_skill_changed") or sk.get("augment_changed"):
        parts.append(f"навык: {sk.get('summary', 'обновлён')}")

    if job.missing:
        names = ", ".join(
            f"{catalog.slot_label(m['slot_index'])}: {m['display']}"
            for m in job.missing[:3]
        )
        extra = f" (+{len(job.missing) - 3})" if len(job.missing) > 3 else ""
        parts.append(f"нет в рюкзаке: {names}{extra}")
        level = "warning"

    if job.skipped:
        names = ", ".join(catalog.slot_label(s["slot_index"]) for s in job.skipped)
        parts.append(f"пропущено: {names}")
        level = "warning"

    if job.failed_slots:
        names = ", ".join(catalog.slot_label(f["slot_index"]) for f in job.failed_slots)
        parts.append(f"ошибка слотов: {names}")
        level = "warning"

    return " | ".join(parts), level


def _finish_job(job: _ActiveJob) -> dict[str, Any]:
    global _CURRENT_JOB
    _CURRENT_JOB = None

    for m in job.missing:
        notify.log_warning(f"Не найдено в рюкзаке (Missing in backpack) — {catalog.slot_label(m['slot_index'])}: {m['display']}")
    for s in job.skipped:
        notify.log_warning(f"Пропущен слот (Skipped slot) {catalog.slot_label(s['slot_index'])}: {s['reason']}")
    for f_entry in job.failed_slots:
        notify.log_warning(f"Ошибка применения слота (Slot apply failed) {catalog.slot_label(f_entry['slot_index'])}: {f_entry['reason']}")

    summary, level = _format_completion_message(job)
    notify.notify(summary, level=level)
    result = {
        "ok": not bool(job.failed_slots),
        "slot_id": job.slot_id,
        "character_key": job.character_key,
        "summary": summary,
        "missing": list(job.missing),
        "skipped": list(job.skipped),
        "failed": list(job.failed_slots),
        "applied": sorted(set(job.applied_slots)),
        "already_ok": sorted(set(job.already_ok)),
        "skill": job.skill_result,
    }
    if callable(job.on_complete):
        _safe(lambda: job.on_complete(result))
    return result


def apply_preset(
    preset: dict[str, Any],
    *,
    slot_id: str | None = None,
    on_complete: Any = None,
) -> dict[str, Any]:
    """Start applying ``preset`` (gear swaps + safe Action Skill & Augment switch)."""
    global _CURRENT_JOB

    if _CURRENT_JOB is not None:
        msg = "Переключение лодаута уже выполняется — подождите (Switch in progress)"
        notify.notify(msg, level="warning")
        return {"ok": False, "busy": True, "error": msg}

    live = _bl4_live()
    if live is None:
        msg = "Модуль bl4_live не загружен (bl4_live not loaded)"
        notify.notify(msg, level="error")
        return {"ok": False, "error": msg}

    if not _is_bl4_live_enabled(live):
        msg = "Модуль bl4_live не активен (bl4_live disabled)"
        notify.notify(msg, level="warning")
        return {"ok": False, "error": msg}

    pawn = _safe(lambda: live._runtime_pawn())
    if pawn is None:
        msg = "Переключение доступно только в игре (Must be in game)"
        notify.notify(msg, level="warning")
        return {"ok": False, "error": msg}

    if hasattr(live, "GAME") and hasattr(live.GAME, "refresh_containers"):
        _safe(lambda: live.GAME.refresh_containers())

    caps = _safe(lambda: live._runtime_loadout_capabilities()) or {}
    if not caps.get("native_equip_swap"):
        reason = caps.get("reason") or "native_equip_swap недоступен (unavailable)"
        msg = f"Невозможно переключить экипировку: {reason}"
        notify.notify(msg, level="warning")
        return {"ok": False, "error": msg}

    snap = _safe(lambda: live._runtime_loadout_snapshot())
    records_res = _safe(lambda: live._live_inventory_records())
    if not isinstance(snap, dict) or not snap.get("ok") or not isinstance(records_res, tuple):
        msg = "Не удалось получить снимок инвентаря (Failed to snapshot inventory)"
        notify.notify(msg, level="error")
        return {"ok": False, "error": msg}

    live_class = skills.detect_character_class(pawn)
    preset_class = str(preset.get("character_class") or "")
    if preset_class and live_class and preset_class != live_class:
        msg = (
            f"Пресет создан для {catalog.format_class_name(preset_class)}, а активен "
            f"{catalog.format_class_name(live_class)}"
        )
        notify.notify(msg, level="warning")
        return {"ok": False, "error": msg}

    # Always switch Action Skill & Augment ONLY when ult is NOT active (equipment still swaps even if ult is active!)
    skill_res = skills.apply_skill_loadout(
        pawn,
        preset.get("skill"),
        expected_class_key=preset_class or live_class,
    )

    records, _ = records_res
    plan = build_swap_plan(preset, snap, records)

    job = _ActiveJob(
        preset=preset,
        slot_id=str(slot_id or preset.get("slot") or "?"),
        character_key=live_class or preset_class,
        steps=plan["steps"],
        missing=plan["missing"],
        skipped=plan["skipped"],
        already_ok=plan["already_ok"],
        skill_result=skill_res,
        on_complete=on_complete,
    )

    if not job.steps:
        return _finish_job(job)

    _CURRENT_JOB = job
    _dispatch_step(job)
    return {
        "ok": True,
        "started": _CURRENT_JOB is not None,
        "steps_planned": len(job.steps),
        "missing": list(job.missing),
        "skill": skill_res,
    }


def tick() -> None:
    """Advance active equipment swap verification and HUD toast timeouts."""
    notify.tick()
    job = _CURRENT_JOB
    if job is None:
        return
    if job.awaiting_verify:
        _poll_pending(job)
    else:
        _dispatch_step(job)
