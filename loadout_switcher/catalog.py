"""Catalog lookup and Russian/English bilingual formatting for loadout_switcher.

Loads the pre-built ``data/catalog.json`` and provides serial decoding
wrappers, character class identification, Action Skill / Augment formatting,
and item display name resolution in Russian with original English names in
parentheses.
"""

from __future__ import annotations

import importlib
import json
import pathlib
import sys
from typing import Any, Iterable

DATA_PATH = pathlib.Path(__file__).resolve().parent / "data" / "catalog.json"

SLOT_ORDER: tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6, 7, 8)

SLOT_LABELS: dict[int, tuple[str, str]] = {
    0: ("Оружие 1", "Weapon 1"),
    1: ("Оружие 2", "Weapon 2"),
    2: ("Оружие 3", "Weapon 3"),
    3: ("Оружие 4", "Weapon 4"),
    4: ("Щит", "Shield"),
    5: ("Орднанс / Граната", "Ordnance / Grenade"),
    6: ("Ремкомплект", "Repkit"),
    7: ("Улучшение", "Enhancement"),
    8: ("Модификатор класса", "Class Mod"),
}

_WEAPON_TYPES = frozenset(
    {"Pistol", "Shotgun", "SMG", "Assault Rifle", "Sniper Rifle", "Heavy Weapon"}
)
_WEAPON_TITLE_RARITIES = frozenset({"Legendary", "Pearl", "Pearlescent"})

_CATALOG_CACHE: dict[str, Any] | None = None


def bilingual(ru: str, en: str) -> str:
    """Format a localized name as ``RU (EN)`` when distinct, avoiding duplication."""
    ru_clean = " ".join(str(ru or "").split()).strip()
    en_clean = " ".join(str(en or "").split()).strip()
    if ru_clean and en_clean:
        if ru_clean.casefold() == en_clean.casefold():
            return ru_clean
        return f"{ru_clean} ({en_clean})"
    return ru_clean or en_clean


def slot_label(slot_index: int) -> str:
    """Return bilingual slot name for equipment slot ``0..8``."""
    ru, en = SLOT_LABELS.get(slot_index, (f"Слот {slot_index}", f"Slot {slot_index}"))
    return bilingual(ru, en)


def get_catalog() -> dict[str, Any]:
    """Load and cache ``data/catalog.json`` lazily."""
    global _CATALOG_CACHE
    if _CATALOG_CACHE is None:
        if DATA_PATH.exists():
            _CATALOG_CACHE = json.loads(DATA_PATH.read_text(encoding="utf-8"))
        else:
            _CATALOG_CACHE = {
                "schema_version": 1,
                "classes": {},
                "categories": {},
                "parts": {},
                "nonweapon_name_parts": {},
                "root_name_parts": {},
                "classmod_names": {},
                "classmod_pairs": {},
                "enhancements": {},
                "rarity_ru": {},
            }
    return _CATALOG_CACHE


def clear_catalog_cache() -> None:
    """Clear in-memory catalog cache (used in tests or hot reload)."""
    global _CATALOG_CACHE
    _CATALOG_CACHE = None


def _get_vendor_decoder():
    mod = sys.modules.get("bl4_live")
    if mod is not None and hasattr(mod, "vendor") and hasattr(mod.vendor, "decode_serial"):
        return mod.vendor.decode_serial
    try:
        vendor_mod = importlib.import_module("bl4_live.vendor")
        if hasattr(vendor_mod, "decode_serial"):
            return vendor_mod.decode_serial
    except Exception:
        pass
    return None


def decode_serial(serial: str) -> dict[str, Any] | None:
    """Decode an ``@Ug...`` serial using ``bl4_live.vendor.decode_serial`` if available."""
    if not serial or not isinstance(serial, str):
        return None
    decoder = _get_vendor_decoder()
    if decoder is None:
        return None
    try:
        result = decoder(serial)
        return result if isinstance(result, dict) else None
    except Exception:
        return None


def resolve_class_by_graph_names(graph_names: Iterable[str]) -> str | None:
    """Match OakGame ProgressGraphDef names against known playable classes."""
    classes = get_catalog().get("classes", {})
    normalized = {str(name or "").strip().casefold() for name in graph_names if name}
    if not normalized:
        return None

    for class_key, cls in classes.items():
        action_graph = str(cls.get("action_graph") or "").strip().casefold()
        if action_graph and action_graph in normalized:
            return class_key

    for class_key, cls in classes.items():
        for mod_graph in (cls.get("modifier_graphs") or {}).keys():
            if str(mod_graph).strip().casefold() in normalized:
                return class_key
    return None


def resolve_class_by_pawn_name(pawn_class_name: str) -> str | None:
    """Fallback class detection from a Pawn class/asset name string."""
    lower = str(pawn_class_name or "").strip().casefold()
    if not lower:
        return None
    classes = get_catalog().get("classes", {})
    for class_key, cls in classes.items():
        for hint in cls.get("pawn_hints") or ():
            if str(hint).casefold() in lower:
                return class_key
    return None


def get_class_info(class_key: str) -> dict[str, Any] | None:
    """Return class metadata dictionary for ``class_key``."""
    return (get_catalog().get("classes") or {}).get(class_key)


def format_class_name(class_key: str) -> str:
    """Return bilingual character + class name, e.g. ``Рафа — Экзо-солдат (Rafa / Exo-Soldier)``."""
    info = get_class_info(class_key)
    if not info:
        return f"Персонаж {class_key} (Character {class_key})" if class_key else "Неизвестный персонаж (Unknown)"
    char_ru = info.get("character_ru") or class_key
    char_en = info.get("character_en") or class_key
    cls_ru = info.get("class_ru") or ""
    cls_en = info.get("class_en") or ""
    if cls_ru and cls_en:
        return f"{char_ru} — {cls_ru} ({char_en} / {cls_en})"
    return bilingual(char_ru, char_en)


def get_action_skill_info(class_key: str, skill_index: int) -> dict[str, Any] | None:
    """Return Action Skill catalog entry by class key and node index."""
    info = get_class_info(class_key)
    if not info:
        return None
    for entry in info.get("action_skills") or ():
        if int(entry.get("index", -1)) == int(skill_index):
            return entry
    return None


def format_action_skill(class_key: str, skill_index: int | None) -> str:
    """Return bilingual Action Skill name."""
    if skill_index is None:
        return "Не выбран (None)"
    entry = get_action_skill_info(class_key, skill_index)
    if not entry:
        return f"Активный навык #{skill_index} (Action Skill #{skill_index})"
    return bilingual(entry.get("ru", ""), entry.get("en", ""))


def get_valid_augment_indices(class_key: str, modifier_graph: str) -> tuple[int, ...]:
    """Return valid augment node indices for ``modifier_graph``, excluding capstones."""
    info = get_class_info(class_key)
    if not info:
        return ()
    mod_graphs = info.get("modifier_graphs") or {}
    for gname, entries in mod_graphs.items():
        if gname.casefold() == str(modifier_graph or "").strip().casefold():
            return tuple(int(e["index"]) for e in entries)
    return ()


def get_augment_info(class_key: str, modifier_graph: str, augment_index: int) -> dict[str, Any] | None:
    """Return Augment catalog entry by class key, modifier graph name, and node index."""
    info = get_class_info(class_key)
    if not info:
        return None
    mod_graphs = info.get("modifier_graphs") or {}
    for gname, entries in mod_graphs.items():
        if gname.casefold() == str(modifier_graph or "").strip().casefold():
            for entry in entries:
                if int(entry.get("index", -1)) == int(augment_index):
                    return entry
    return None


def format_augment(class_key: str, modifier_graph: str, augment_index: int | None) -> str:
    """Return bilingual Augment name."""
    if augment_index is None:
        return "Не выбран (None)"
    entry = get_augment_info(class_key, modifier_graph, augment_index)
    if not entry:
        return f"Аугмент #{augment_index} (Augment #{augment_index})"
    return bilingual(entry.get("ru", ""), entry.get("en", ""))


def _part_entry(cat: int, part_id: int | str) -> dict[str, Any]:
    return (get_catalog().get("parts") or {}).get(f"{cat}:{part_id}", {})


def _strategy_text(entry: dict[str, Any] | None) -> tuple[str, str]:
    if not isinstance(entry, dict):
        return "", ""
    return str(entry.get("ru") or ""), str(entry.get("en") or "")


def _norm_strategy_key(value: str) -> str:
    return "".join(ch for ch in str(value or "").lower() if ch.isalnum())


def _strategy_words(attrs: list[str], table: dict[str, Any]) -> list[tuple[str, str]]:
    singles = table.get("singles") or {}
    combos = table.get("combos") or {}
    norm_combos: dict[str, Any] = {}
    for k, v in combos.items():
        if "+" in k:
            a, _, b = k.partition("+")
            na, nb = _norm_strategy_key(a), _norm_strategy_key(b)
            norm_combos[f"{na}+{nb}"] = v
            norm_combos[f"{nb}+{na}"] = v
    out: list[tuple[str, str]] = []
    idx = 0
    while idx < len(attrs):
        first = _norm_strategy_key(attrs[idx])
        second = _norm_strategy_key(attrs[idx + 1]) if idx + 1 < len(attrs) else ""
        combo = norm_combos.get(f"{first}+{second}") if first and second else None
        if combo:
            ru, en = _strategy_text(combo)
            if en or ru:
                out.append((ru or en, en or ru))
                idx += 2
                continue
        if first:
            single = singles.get(first)
            ru, en = _strategy_text(single)
            if en or ru:
                out.append((ru or en, en or ru))
        idx += 1
    return out


def _resolve_weapon_name(cat: int, simple_ids: list[int], parts: dict[str, Any]) -> tuple[str, str, str]:
    # 1. Unique barrel_acc upgrade (e.g. Superconducting Plasma Coil)
    for pid in simple_ids:
        ref = parts.get(f"{cat}:{pid}") or {}
        if ref.get("role") == "barrel_acc" and ref.get("unique") and ref.get("en"):
            return str(ref.get("ru") or ref["en"]), str(ref["en"]), str(ref.get("rarity") or "Legendary")

    # 2. Named legendary/pearl inv_comp
    inv_rarity = ""
    for pid in simple_ids:
        ref = parts.get(f"{cat}:{pid}") or {}
        if ref.get("role") == "inv_comp":
            inv_rarity = str(ref.get("rarity") or inv_rarity)
            if ref.get("en") and (ref.get("unique") or ref.get("rarity") in _WEAPON_TITLE_RARITIES):
                return str(ref.get("ru") or ref["en"]), str(ref["en"]), inv_rarity

    # 3. Barrel name (standard Epic/Rare/Uncommon/Common + unique barrel fallback)
    for pid in simple_ids:
        ref = parts.get(f"{cat}:{pid}") or {}
        if ref.get("role") == "barrel" and ref.get("en"):
            return str(ref.get("ru") or ref["en"]), str(ref["en"]), inv_rarity or str(ref.get("rarity") or "")

    return "", "", inv_rarity


def _resolve_classmod_name(cat: int, simple_ids: list[int], catalog: dict[str, Any]) -> tuple[str, str, str]:
    classmod_names = catalog.get("classmod_names") or {}
    pairs = (catalog.get("classmod_pairs") or {}).get(str(cat), ())
    seen = {str(pid) for pid in simple_ids}
    for name_id, card_id in pairs:
        if name_id in seen and card_id in seen:
            entry = classmod_names.get(f"{cat}:{name_id}")
            if entry:
                return entry.get("ru") or entry["en"], entry["en"], entry.get("rarity", "")
    for pid in simple_ids:
        entry = classmod_names.get(f"{cat}:{pid}")
        if entry:
            return entry.get("ru") or entry["en"], entry["en"], entry.get("rarity", "")
        ref = _part_entry(cat, pid)
        if ref.get("role") == "class_mod_body" and ref.get("en"):
            return str(ref.get("ru") or ref["en"]), str(ref["en"]), str(ref.get("rarity") or "")
    return "", "", ""


def _resolve_enhancement_name(
    cat: int,
    simple_ids: list[int],
    stat_ids: list[int],
    catalog: dict[str, Any],
) -> tuple[str, str]:
    enh = catalog.get("enhancements") or {}
    stat_rows = enh.get("stat_rows") or {}
    core_rows = enh.get("core_rows") or {}
    stat_table = enh.get("stats") or {}
    core_table = enh.get("cores") or {}

    attrs_by_group: dict[str, str] = {}
    for sid in stat_ids:
        meta = stat_rows.get(f"247:{sid}")
        if meta:
            attrs_by_group[meta["group"]] = meta["row"]

    priority = {_norm_strategy_key(attr): idx for idx, attr in enumerate(stat_table.get("priority") or ())}
    stat_attrs = sorted(
        (a for a in (attrs_by_group.get(f"stat_group{g}", "") for g in (1, 2, 3)) if a),
        key=lambda a: priority.get(_norm_strategy_key(a), len(priority)),
    )
    core_attrs = [core_rows[f"{cat}:{pid}"] for pid in simple_ids if f"{cat}:{pid}" in core_rows]

    words = _strategy_words(stat_attrs, stat_table)
    if len(core_attrs) <= 2:
        words.extend(_strategy_words(core_attrs, core_table))

    dedup_ru: list[str] = []
    dedup_en: list[str] = []
    for ru_w, en_w in words:
        if ru_w and ru_w not in dedup_ru:
            dedup_ru.append(ru_w)
        if en_w and en_w not in dedup_en:
            dedup_en.append(en_w)
    return " ".join(dedup_ru), " ".join(dedup_en)


def _resolve_nonweapon_name(
    cat: int,
    simple_ids: list[int],
    parts: dict[str, Any],
    catalog: dict[str, Any],
) -> tuple[str, str, str]:
    nw_parts = catalog.get("nonweapon_name_parts") or {}
    root_info = (catalog.get("root_name_parts") or {}).get(str(cat)) or {}
    titles: list[tuple[float, str, str]] = []

    for item in root_info.get("titles") or ():
        titles.append((float(item.get("p", 0.0)), str(item.get("ru") or item["en"]), str(item["en"])))

    for pid in simple_ids:
        nw = nw_parts.get(f"{cat}:{pid}") or {}
        for item in nw.get("title") or ():
            titles.append((float(item.get("p", 0.0)), str(item.get("ru") or item["en"]), str(item["en"])))

    if titles:
        titles.sort(key=lambda t: t[0], reverse=True)
        _, ru_t, en_t = titles[0]
        return ru_t, en_t, ""

    preferred_roles = ("inv_comp", "unique", "primary_augment", "payload_augment", "body")
    for role in preferred_roles:
        for pid in simple_ids:
            ref = parts.get(f"{cat}:{pid}") or {}
            if ref.get("role") == role and ref.get("en"):
                return str(ref.get("ru") or ref["en"]), str(ref["en"]), str(ref.get("rarity") or "")
    return "", "", ""


def describe_item(serial: str, slot_index: int | None = None) -> dict[str, str]:
    """Decode an item serial and resolve RU/EN title, category, level, and formatted display."""
    if not serial:
        label = slot_label(slot_index) if slot_index is not None else "Пустой слот (Empty)"
        return {
            "name_ru": "Пусто",
            "name_en": "Empty",
            "category_ru": "",
            "category_en": "",
            "level": "",
            "display": f"{label}: Пусто (Empty)",
        }

    catalog = get_catalog()
    decoded = decode_serial(serial)
    if not decoded:
        short_ser = f"{serial[:10]}..." if len(serial) > 12 else serial
        return {
            "name_ru": short_ser,
            "name_en": short_ser,
            "category_ru": "",
            "category_en": "",
            "level": "",
            "display": f"Предмет {short_ser} (Item {short_ser})",
        }

    header = decoded.get("header") or []
    cat = int(header[0]) if header else 0
    level = ""
    if len(header) >= 4 and isinstance(header[3], int) and 1 <= header[3] <= 100:
        level = str(header[3])

    cat_info = (catalog.get("categories") or {}).get(str(cat)) or {}
    cat_en = str(cat_info.get("en") or "")
    cat_ru = str(cat_info.get("ru") or cat_en)
    cat_type = str(cat_info.get("type") or "")

    raw_parts = decoded.get("parts") or []
    simple_ids = [int(p["index"]) for p in raw_parts if p.get("sub_type") == "SUBTYPE_NONE" and "index" in p]
    stat_ids: list[int] = []
    for p in raw_parts:
        if p.get("index") == 247:
            if p.get("sub_type") == "SUBTYPE_LIST":
                stat_ids.extend(int(v) for v in (p.get("values") or ()))
            elif p.get("sub_type") == "SUBTYPE_INT" and "value" in p:
                stat_ids.append(int(p["value"]))

    parts_map = catalog.get("parts") or {}
    name_ru = ""
    name_en = ""

    if cat_type in _WEAPON_TYPES:
        name_ru, name_en, _ = _resolve_weapon_name(cat, simple_ids, parts_map)
    elif cat_type == "Class Mod":
        name_ru, name_en, _ = _resolve_classmod_name(cat, simple_ids, catalog)
    elif cat_type == "Enhancement":
        name_ru, name_en = _resolve_enhancement_name(cat, simple_ids, stat_ids, catalog)
    else:
        name_ru, name_en, _ = _resolve_nonweapon_name(cat, simple_ids, parts_map, catalog)
        if not name_en:
            name_ru, name_en, _ = _resolve_weapon_name(cat, simple_ids, parts_map)

    if not name_en and not name_ru:
        name_ru = cat_ru or f"Предмет #{cat}"
        name_en = cat_en or f"Item #{cat}"

    title = bilingual(name_ru, name_en)
    cat_part = f" [{cat_ru}]" if cat_ru and cat_ru.casefold() not in name_ru.casefold() else ""
    lvl_part = f" Ур.{level}" if level else ""
    return {
        "name_ru": name_ru or name_en,
        "name_en": name_en or name_ru,
        "category_ru": cat_ru,
        "category_en": cat_en,
        "level": level,
        "display": f"{title}{cat_part}{lvl_part}".strip(),
    }


def format_item_summary(
    serial: str,
    stored_ru: str = "",
    stored_en: str = "",
    slot_index: int | None = None,
) -> str:
    """Format an item concisely as ``RU (EN)`` using live catalog resolution with stored fallback."""
    if not serial:
        return "Пусто (Empty)"
    info = describe_item(serial, slot_index=slot_index)
    # Prefer stored human name only when catalog decode fell back to serial prefix
    if stored_en and info["name_en"] == (f"{serial[:10]}..." if len(serial) > 12 else serial):
        return bilingual(stored_ru, stored_en)
    return info["display"]
