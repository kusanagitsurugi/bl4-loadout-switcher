"""Per-character JSON preset profile storage for loadout_switcher.

Each playable character class stores its presets in an isolated UTF-8 JSON file
under ``profiles/<character_key>.json`` (e.g. ``exo_soldier.json`` for Rafa,
``paladin.json`` for Amon). Original game saves are never modified.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
import pathlib
import re
from typing import Any

from . import catalog

SCHEMA_VERSION = 1
MAX_PRESET_SLOTS = 4
PRESET_SLOT_IDS: tuple[str, ...] = tuple(str(i) for i in range(1, MAX_PRESET_SLOTS + 1))

DEFAULT_PROFILES_DIR = pathlib.Path(__file__).resolve().parent / "profiles"


def normalize_slot(slot: str | int) -> str:
    """Validate and normalize a preset slot index into ``'1'..'8'``."""
    text = str(slot).strip()
    if text not in PRESET_SLOT_IDS:
        raise ValueError(f"Некорректный слот пресета '{slot}' (Invalid preset slot '{slot}', expected 1..{MAX_PRESET_SLOTS})")
    return text


def sanitize_character_key(character_key: str) -> str:
    """Convert a character identifier into a filesystem-safe stem."""
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(character_key or "").strip().lower()).strip("_")
    return cleaned or "unknown"


def profile_path(character_key: str, profiles_dir: pathlib.Path | None = None) -> pathlib.Path:
    """Return path to the character's JSON profile file."""
    base = pathlib.Path(profiles_dir) if profiles_dir is not None else DEFAULT_PROFILES_DIR
    return base / f"{sanitize_character_key(character_key)}.json"


def default_preset_name(slot: str | int) -> str:
    """Return default localized preset label."""
    return f"Пресет {slot}"


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def default_profile(character_key: str) -> dict[str, Any]:
    """Create a fresh empty profile structure for ``character_key``."""
    safe_key = sanitize_character_key(character_key)
    cls_info = catalog.get_class_info(safe_key) or {}
    return {
        "schema_version": SCHEMA_VERSION,
        "character_key": safe_key,
        "character_name_ru": cls_info.get("character_ru") or safe_key,
        "character_name_en": cls_info.get("character_en") or safe_key,
        "active_slot": None,
        "presets": {},
    }


def _normalize_profile(raw: Any, character_key: str) -> dict[str, Any]:
    profile = default_profile(character_key)
    if not isinstance(raw, dict):
        return profile
    active = raw.get("active_slot")
    profile["active_slot"] = str(active) if active is not None and str(active) in PRESET_SLOT_IDS else None
    raw_presets = raw.get("presets")
    if isinstance(raw_presets, dict):
        presets: dict[str, dict[str, Any]] = {}
        for k, v in raw_presets.items():
            key = str(k).strip()
            if key in PRESET_SLOT_IDS and isinstance(v, dict):
                presets[key] = dict(v)
                presets[key]["slot"] = key
                if not presets[key].get("name"):
                    presets[key]["name"] = default_preset_name(key)
        profile["presets"] = presets
    return profile


def load_profile(character_key: str, profiles_dir: pathlib.Path | None = None) -> dict[str, Any]:
    """Load profile from disk with ``.bak`` recovery if primary JSON is corrupted."""
    path = profile_path(character_key, profiles_dir)
    bak_path = path.with_suffix(".json.bak")
    for candidate in (path, bak_path):
        if not candidate.exists():
            continue
        try:
            raw = json.loads(candidate.read_text(encoding="utf-8"))
            return _normalize_profile(raw, character_key)
        except Exception:
            continue
    return default_profile(character_key)


def save_profile(
    character_key: str,
    profile: dict[str, Any],
    profiles_dir: pathlib.Path | None = None,
) -> pathlib.Path:
    """Persist character profile atomically in UTF-8 with ``.bak`` backup."""
    path = profile_path(character_key, profiles_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    normalized = _normalize_profile(profile, character_key)
    encoded = json.dumps(normalized, ensure_ascii=False, indent=2)

    if path.exists():
        bak_path = path.with_suffix(".json.bak")
        try:
            bak_path.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        except Exception:
            pass

    tmp_path = path.with_suffix(f".json.tmp.{os.getpid()}")
    tmp_path.write_text(encoded, encoding="utf-8")
    os.replace(tmp_path, path)
    return path


def get_preset(
    character_key: str,
    slot: str | int,
    profiles_dir: pathlib.Path | None = None,
) -> dict[str, Any] | None:
    """Return stored preset dict for ``slot`` or ``None`` if empty."""
    slot_id = normalize_slot(slot)
    profile = load_profile(character_key, profiles_dir)
    preset = profile["presets"].get(slot_id)
    return dict(preset) if isinstance(preset, dict) else None


def build_preset_payload(
    *,
    slot: str | int,
    character_key: str,
    equipment_slots: dict[int, dict[str, Any] | None],
    skill_snapshot: dict[str, Any] | None = None,
    name: str | None = None,
) -> dict[str, Any]:
    """Assemble normalized preset data dictionary ready to store in profile."""
    slot_id = normalize_slot(slot)
    serialized_eq: dict[str, dict[str, Any] | None] = {}
    for s_idx in catalog.SLOT_ORDER:
        item = equipment_slots.get(s_idx)
        if not item or not item.get("serial"):
            serialized_eq[str(s_idx)] = None
            continue
        serial = str(item["serial"])
        info = catalog.describe_item(serial, slot_index=s_idx)
        serialized_eq[str(s_idx)] = {
            "serial": serial,
            "serial_sha256": str(item.get("serial_sha256") or ""),
            "name_ru": info["name_ru"],
            "name_en": info["name_en"],
            "display": info["display"],
        }

    skill_data: dict[str, Any] | None = None
    if isinstance(skill_snapshot, dict) and skill_snapshot.get("action_skill_index") is not None:
        as_idx = int(skill_snapshot["action_skill_index"])
        mod_graph = str(skill_snapshot.get("modifier_graph") or "")
        aug_idx = skill_snapshot.get("augment_index")
        as_info = catalog.get_action_skill_info(character_key, as_idx) or {}
        aug_info = (
            catalog.get_augment_info(character_key, mod_graph, int(aug_idx))
            if aug_idx is not None and mod_graph
            else None
        ) or {}
        skill_data = {
            "action_graph": str(skill_snapshot.get("action_graph") or ""),
            "action_skill_index": as_idx,
            "action_skill_ru": as_info.get("ru") or skill_snapshot.get("action_skill_ru") or "",
            "action_skill_en": as_info.get("en") or skill_snapshot.get("action_skill_en") or "",
            "modifier_graph": mod_graph or as_info.get("modifier_graph") or "",
            "augment_index": int(aug_idx) if aug_idx is not None else None,
            "augment_ru": aug_info.get("ru") or skill_snapshot.get("augment_ru") or "",
            "augment_en": aug_info.get("en") or skill_snapshot.get("augment_en") or "",
        }

    return {
        "slot": slot_id,
        "name": " ".join(str(name or "").split()).strip() or default_preset_name(slot_id),
        "updated_at": _now_iso(),
        "character_class": sanitize_character_key(character_key),
        "equipment": serialized_eq,
        "skill": skill_data,
    }


def upsert_preset(
    character_key: str,
    slot: str | int,
    preset: dict[str, Any],
    *,
    preserve_existing_name: bool = True,
    make_active: bool = True,
    profiles_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Save or overwrite a preset slot while preserving custom names when desired."""
    slot_id = normalize_slot(slot)
    profile = load_profile(character_key, profiles_dir)
    existing = profile["presets"].get(slot_id)
    stored = dict(preset)
    stored["slot"] = slot_id
    if (
        preserve_existing_name
        and isinstance(existing, dict)
        and existing.get("name")
        and stored.get("name") == default_preset_name(slot_id)
    ):
        stored["name"] = existing["name"]
    stored["updated_at"] = _now_iso()
    profile["presets"][slot_id] = stored
    if make_active:
        profile["active_slot"] = slot_id
    save_profile(character_key, profile, profiles_dir)
    return stored


def rename_preset(
    character_key: str,
    slot: str | int,
    new_name: str,
    profiles_dir: pathlib.Path | None = None,
) -> tuple[bool, str]:
    """Rename an existing preset slot."""
    slot_id = normalize_slot(slot)
    cleaned = " ".join(str(new_name or "").split()).strip()
    if not cleaned:
        return False, "Имя пресета не может быть пустым (Preset name cannot be empty)"
    profile = load_profile(character_key, profiles_dir)
    existing = profile["presets"].get(slot_id)
    if not isinstance(existing, dict):
        return False, f"Слот {slot_id} пуст — сначала сохраните пресет (Slot {slot_id} is empty)"
    existing["name"] = cleaned[:48]
    existing["updated_at"] = _now_iso()
    save_profile(character_key, profile, profiles_dir)
    return True, existing["name"]


def delete_preset(
    character_key: str,
    slot: str | int,
    profiles_dir: pathlib.Path | None = None,
) -> bool:
    """Remove a preset from ``slot`` if present."""
    slot_id = normalize_slot(slot)
    profile = load_profile(character_key, profiles_dir)
    if slot_id not in profile["presets"]:
        return False
    del profile["presets"][slot_id]
    if profile.get("active_slot") == slot_id:
        profile["active_slot"] = None
    save_profile(character_key, profile, profiles_dir)
    return True


def set_active_slot(
    character_key: str,
    slot: str | int | None,
    profiles_dir: pathlib.Path | None = None,
) -> None:
    """Update the last-selected preset slot marker for ``character_key``."""
    profile = load_profile(character_key, profiles_dir)
    profile["active_slot"] = normalize_slot(slot) if slot is not None else None
    save_profile(character_key, profile, profiles_dir)


def list_preset_slots(
    character_key: str,
    profiles_dir: pathlib.Path | None = None,
) -> list[dict[str, Any]]:
    """Return ordered metadata for all preset slots ``1..4``."""
    profile = load_profile(character_key, profiles_dir)
    presets = profile.get("presets") or {}
    active = profile.get("active_slot")
    rows: list[dict[str, Any]] = []
    for slot_id in PRESET_SLOT_IDS:
        preset = presets.get(slot_id)
        rows.append(
            {
                "slot": slot_id,
                "exists": isinstance(preset, dict),
                "active": active == slot_id,
                "name": preset.get("name", default_preset_name(slot_id)) if isinstance(preset, dict) else "",
                "preset": dict(preset) if isinstance(preset, dict) else None,
            }
        )
    return rows


def find_next_populated_slot(
    character_key: str,
    step: int = 1,
    profiles_dir: pathlib.Path | None = None,
) -> str | None:
    """Return the next or previous non-empty preset slot relative to ``active_slot``."""
    profile = load_profile(character_key, profiles_dir)
    presets = profile.get("presets") or {}
    populated = [slot_id for slot_id in PRESET_SLOT_IDS if isinstance(presets.get(slot_id), dict)]
    if not populated:
        return None
    active = profile.get("active_slot")
    if active in populated:
        idx = populated.index(active)
        return populated[(idx + step) % len(populated)]
    return populated[0] if step >= 0 else populated[-1]


def summarize_preset_lines(preset: dict[str, Any] | None) -> list[str]:
    """Build bilingual summary lines describing equipment slots and skill/augment."""
    if not isinstance(preset, dict):
        return ["Пресет пуст (Preset is empty)"]
    char_key = str(preset.get("character_class") or "")
    lines = [
        f"{preset.get('name', 'Пресет')} [{catalog.format_class_name(char_key)}]",
    ]
    eq = preset.get("equipment") or {}
    for s_idx in catalog.SLOT_ORDER:
        label = catalog.slot_label(s_idx)
        item = eq.get(str(s_idx))
        if not item or not item.get("serial"):
            lines.append(f"  {label}: Пусто (Empty)")
        else:
            desc = catalog.format_item_summary(
                str(item.get("serial") or ""),
                str(item.get("name_ru") or ""),
                str(item.get("name_en") or ""),
                slot_index=s_idx,
            )
            lines.append(f"  {label}: {desc}")

    skill = preset.get("skill")
    if isinstance(skill, dict) and skill.get("action_skill_index") is not None:
        as_text = catalog.format_action_skill(char_key, int(skill["action_skill_index"]))
        mod_graph = str(skill.get("modifier_graph") or "")
        aug_idx = skill.get("augment_index")
        aug_text = (
            catalog.format_augment(char_key, mod_graph, int(aug_idx))
            if aug_idx is not None
            else "Без аугмента (No Augment)"
        )
        lines.append(f"  Активный навык (Action Skill): {as_text}")
        lines.append(f"  Аугмент (Augment): {aug_text}")
    else:
        lines.append("  Навыки (Skills): не сохранены (not saved)")
    return lines
