"""Build compact RU/EN skill and item catalog for loadout_switcher.

Reads Borderlands4-SaveEditor localization/skill/item databases and bl4-main
category manifests, producing a self-contained UTF-8 ``catalog.json`` used at
runtime inside Borderlands 4 without external tool dependencies.
"""

from __future__ import annotations

import csv
import json
import os
import pathlib
import shutil
import sys
from typing import Any

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[1]
WORKSPACE_ROOT = pathlib.Path(os.environ.get("BL4_WORKSPACE_ROOT", str(PROJECT_ROOT.parent)))
SAVE_EDITOR_DIR = pathlib.Path(
    os.environ.get("BL4_SAVE_EDITOR_DIR", str(WORKSPACE_ROOT / "tools" / "Borderlands4-SaveEditor"))
)
MANIFEST_DIR = pathlib.Path(
    os.environ.get("BL4_MANIFEST_DIR", str(WORKSPACE_ROOT / "tools" / "bl4-main" / "share" / "manifest"))
)

DEST_PATH = PROJECT_ROOT / "loadout_switcher" / "data" / "catalog.json"

CLASS_METADATA: dict[str, dict[str, Any]] = {
    "progress_graph_exo_action_skills": {
        "key": "exo_soldier",
        "char_key": "Rafa",
        "graph": "progress_graph_exo_action_skills",
        "pawn_hints": ["exosoldier", "exo_soldier", "exo", "rafa"],
    },
    "progress_paladin_actionskills": {
        "key": "paladin",
        "char_key": "Amon",
        "graph": "Progress_Paladin_ActionSkills",
        "pawn_hints": ["paladin", "forgeknight", "amon"],
    },
    "progress_darksiren_actionskills": {
        "key": "dark_siren",
        "char_key": "Vex",
        "graph": "Progress_DarkSiren_ActionSkills",
        "pawn_hints": ["darksiren", "dark_siren", "siren", "vex"],
    },
    "progress_graph_grav_action_skills": {
        "key": "gravitar",
        "char_key": "Harlowe",
        "graph": "progress_graph_grav_action_skills",
        "pawn_hints": ["gravitar", "grav", "harlowe"],
    },
    "progress_corpohacker_actionskills": {
        "key": "corpohacker",
        "char_key": "Loveless",
        "graph": "Progress_Corpohacker_ActionSkills",
        "pawn_hints": ["corpohacker", "hacker", "loveless"],
    },
    "progress_robo_action_skills": {
        "key": "robodealer",
        "char_key": "C4SH",
        "graph": "progress_robo_action_skills",
        "pawn_hints": ["robodealer", "robo", "rogue", "c4sh"],
    },
}

_MANUFACTURER_ALIASES = {
    "Tediore": "Tediore",
    "Torgue": "Torgue",
    "Vladof": "Vladof",
    "Jakobs": "Jakobs",
    "Maliwan": "Maliwan",
    "Daedalus": "Daedalus",
    "Order": "Order",
    "Ripper": "Ripper",
    "Hyperion": "Hyperion",
    "Atlas": "Atlas",
    "Borg": "CoV",
    "CoV": "CoV",
    "COV": "CoV",
}

_CATEGORY_TYPE_HINTS = [
    ("Assault Rifle", "Assault Rifle", "Автомат"),
    ("AR", "Assault Rifle", "Автомат"),
    ("SMG", "SMG", "Пистолет-пулемёт"),
    ("Shotgun", "Shotgun", "Дробовик"),
    ("Pistol", "Pistol", "Пистолет"),
    ("Sniper", "Sniper Rifle", "Снайперская винтовка"),
    ("Heavy", "Heavy Weapon", "Тяжёлое оружие"),
    ("Shield", "Shield", "Щит"),
    ("Grenade Gadget", "Grenade", "Граната / Орднанс"),
    ("Grenade", "Grenade", "Граната / Орднанс"),
    ("Repair Kit", "Repkit", "Ремкомплект"),
    ("Repkit", "Repkit", "Ремкомплект"),
    ("Enhancement", "Enhancement", "Улучшение"),
    ("Class Mod", "Class Mod", "Модификатор класса"),
]

_CLASSMOD_CLASS_NAMES = {
    "Exo Soldier": ("Exo-Soldier (Rafa)", "Рафа"),
    "Paladin": ("Forgeknight (Amon)", "Амон"),
    "Dark Siren": ("Siren (Vex)", "Векс"),
    "Gravitar": ("Gravitar (Harlowe)", "Харлоу"),
    "Corpohacker": ("Hacker (Loveless)", "Нелюбовь"),
    "Robodealer": ("Rogue (C4SH)", "Н@л"),
}

_RARITY_RU = {
    "Common": "Обычный",
    "Uncommon": "Необычный",
    "Rare": "Редкий",
    "Epic": "Эпический",
    "Legendary": "Легендарный",
    "Pearl": "Перламутровый",
    "Pearlescent": "Перламутровый",
}


def _read_json(path: pathlib.Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_csv_rows(path: pathlib.Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _clean_title(text: str) -> str:
    return " ".join(str(text or "").split()).strip()


def _extract_classes(skill_layout: dict[str, Any], game_terms: dict[str, Any]) -> dict[str, Any]:
    char_terms = game_terms.get("character", {})
    class_terms = game_terms.get("class", {})
    out: dict[str, Any] = {}

    for layout_key, meta in CLASS_METADATA.items():
        raw_cls = skill_layout["classes"][layout_key]
        char_key = meta["char_key"]
        char_ru = char_terms.get(char_key, {}).get("ru") or char_key
        char_en = char_terms.get(char_key, {}).get("en") or char_key
        cls_ru = class_terms.get(char_key, {}).get("ru") or char_en
        cls_en = class_terms.get(char_key, {}).get("en") or char_en

        action_skills: list[dict[str, Any]] = []
        mod_graphs: dict[str, list[dict[str, Any]]] = {}

        for tree in raw_cls.get("trees", []):
            action = tree.get("action") or {}
            names = action.get("name") or {}
            mod_graph = str(tree.get("modifiers_graph") or "").strip()
            action_skills.append(
                {
                    "index": int(action["index"]),
                    "coord": str(action.get("coord") or f"action_skill_{action['index']}"),
                    "modifier_graph": mod_graph,
                    "en": _clean_title(names.get("en") or names.get("EN") or ""),
                    "ru": _clean_title(names.get("ru") or names.get("RU") or names.get("EN") or ""),
                }
            )
            augments: list[dict[str, Any]] = []
            for seg in tree.get("segments", []):
                for row in seg.get("rows", []):
                    for cell in row:
                        if cell.get("kind") != "augment":
                            continue
                        cell_names = cell.get("name") or {}
                        augments.append(
                            {
                                "index": int(cell["index"]),
                                "coord": str(cell.get("coord") or f"augment_{cell['index']}"),
                                "en": _clean_title(cell_names.get("en") or cell_names.get("EN") or ""),
                                "ru": _clean_title(
                                    cell_names.get("ru") or cell_names.get("RU") or cell_names.get("EN") or ""
                                ),
                            }
                        )
            augments.sort(key=lambda item: item["index"])
            if mod_graph:
                mod_graphs[mod_graph] = augments

        action_skills.sort(key=lambda item: item["index"])
        out[meta["key"]] = {
            "key": meta["key"],
            "character_en": char_en,
            "character_ru": char_ru,
            "class_en": cls_en,
            "class_ru": cls_ru,
            "action_graph": meta["graph"],
            "pawn_hints": meta["pawn_hints"],
            "action_skills": action_skills,
            "modifier_graphs": mod_graphs,
        }
    return out


def _translate_category(name_en: str, manu_terms: dict[str, Any]) -> tuple[str, str]:
    type_en = ""
    type_ru = ""
    for suffix, t_en, t_ru in _CATEGORY_TYPE_HINTS:
        if suffix in name_en:
            type_en, type_ru = t_en, t_ru
            break

    if name_en.startswith("Class Mod "):
        cls_suffix = name_en[len("Class Mod ") :].strip()
        cls_pair = _CLASSMOD_CLASS_NAMES.get(cls_suffix)
        if cls_pair:
            return "Class Mod", f"Модификатор класса ({cls_pair[1]})"
        return "Class Mod", f"Модификатор класса ({cls_suffix})"

    for raw_manu, canonical_manu in _MANUFACTURER_ALIASES.items():
        if name_en.startswith(raw_manu + " "):
            m_ru = ((manu_terms.get(canonical_manu, {}) or {}).get("ru") or canonical_manu).replace('"', "").strip()
            if type_ru:
                return type_en, f"{type_ru} {m_ru}".strip()

    return type_en, type_ru or name_en


def _extract_categories(game_terms: dict[str, Any]) -> dict[str, dict[str, str]]:
    manu_terms = game_terms.get("manufacturer", {})
    out: dict[str, dict[str, str]] = {}
    lines = (MANIFEST_DIR / "category_names.tsv").read_text(encoding="utf-8").splitlines()[1:]
    for line in lines:
        if not line.strip():
            continue
        cid_str, cname = line.split("\t", 1)
        cid = int(cid_str)
        if cid >= 10000:
            continue
        type_en, ru_label = _translate_category(cname.strip(), manu_terms)
        out[str(cid)] = {
            "en": cname.strip(),
            "ru": ru_label,
            "type": type_en,
        }
    return out


def _extract_items_and_parts(
    index: dict[str, Any],
    loot_db: dict[str, Any],
    class_rarity_rows: list[dict[str, str]],
    class_leg_pairs: list[dict[str, str]],
    weapon_part_rows: list[dict[str, str]],
) -> dict[str, Any]:
    part_refs = index.get("part_refs", {})
    inv_name_parts = index.get("inv_name_parts", {})
    enh_strategies = index.get("enhancement_strategies", {})
    shield_names = index.get("shield_names", {})

    loot_ru_by_en: dict[str, str] = {}
    for boss in loot_db.get("bosses", []) if isinstance(loot_db, dict) else []:
        for drop in boss.get("drops", []):
            en = _clean_title(drop.get("en", ""))
            ru_raw = _clean_title(drop.get("ru", ""))
            if en and ru_raw:
                # Strip trailing "(Original)" if loot_db already embeds it
                if ru_raw.endswith(f"({en})"):
                    ru_raw = ru_raw[: -len(f"({en})")].strip()
                loot_ru_by_en[en.casefold()] = ru_raw

    compact_parts: dict[str, dict[str, Any]] = {}
    enh_stat_rows: dict[str, dict[str, str]] = {}
    enh_core_rows: dict[str, str] = {}
    shield_part_tags: dict[str, dict[str, Any]] = {}

    relevant_roles = {
        "inv_comp",
        "barrel",
        "barrel_acc",
        "body",
        "unique",
        "primary_augment",
        "secondary_augment",
        "payload_augment",
        "class_mod_body",
        "core_augment",
    }

    for ref_key, ref in part_refs.items():
        if not isinstance(ref, dict):
            continue
        cat_str, _, part_id = ref_key.partition(":")
        role = str(ref.get("category") or "")

        if cat_str == "247" and role in {"stat_group1", "stat_group2", "stat_group3"}:
            row_name = str(ref.get("naming_row") or "").strip()
            if row_name:
                enh_stat_rows[ref_key] = {"group": role, "row": row_name}
            continue

        if role == "core_augment":
            row_name = str(ref.get("naming_row") or "").strip()
            if row_name:
                enh_core_rows[ref_key] = row_name

        # Shield naming tokens referenced by shield_names
        part_name = str(ref.get("part") or "")
        if role in {"secondary_augment", "primary_augment", "payload", "body"} or ref.get("title_part_list") or ref.get("prefix_part_list") or ref.get("suffix_part_list"):
            p_tags = [str(t) for t in (ref.get("weapon_tags") or [])]
            if any("shield" in str(t).lower() for t in p_tags) or part_name.startswith("part_"):
                pfx_list = []
                ttl_list = []
                sfx_list = []
                for np_key in ref.get("prefix_part_list") or []:
                    np_obj = inv_name_parts.get(str(np_key).lower()) or inv_name_parts.get(str(np_key)) or {}
                    if np_obj.get("en"):
                        pfx_list.append({"en": np_obj["en"], "ru": np_obj.get("ru") or np_obj["en"], "p": float(np_obj.get("priority", 0.0))})
                for np_key in ref.get("title_part_list") or []:
                    np_obj = inv_name_parts.get(str(np_key).lower()) or inv_name_parts.get(str(np_key)) or {}
                    if np_obj.get("en"):
                        ttl_list.append({"en": np_obj["en"], "ru": np_obj.get("ru") or np_obj["en"], "p": float(np_obj.get("priority", 0.0))})
                for np_key in ref.get("suffix_part_list") or []:
                    np_obj = inv_name_parts.get(str(np_key).lower()) or inv_name_parts.get(str(np_key)) or {}
                    if np_obj.get("en"):
                        sfx_list.append({"en": np_obj["en"], "ru": np_obj.get("ru") or np_obj["en"], "p": float(np_obj.get("priority", 0.0))})
                if pfx_list or ttl_list or sfx_list:
                    shield_part_tags[ref_key] = {
                        "prefix": pfx_list,
                        "title": ttl_list,
                        "suffix": sfx_list,
                        "disable_prefixes": str(ref.get("disable_prefixes", "")).casefold() == "true",
                    }

        names = ref.get("name") or {}
        en = _clean_title(names.get("en") or "")
        ru = _clean_title(names.get("ru") or "")
        rarity = str(ref.get("rarity") or "").strip()
        if role not in relevant_roles and not rarity and not en:
            continue
        if not en and not rarity:
            continue
        if en and not ru:
            ru = loot_ru_by_en.get(en.casefold(), en)

        entry: dict[str, Any] = {"role": role}
        if rarity:
            entry["rarity"] = rarity
        if en:
            entry["en"] = en
            entry["ru"] = ru
        if "uni_" in " ".join(str(t).lower() for t in (ref.get("weapon_tags") or [])):
            entry["unique"] = True
        elif str(ref.get("part") or "").startswith("comp_05_legendary_"):
            entry["unique"] = True
        compact_parts[ref_key] = entry

    # Fallback enrichment from all_weapon_part.csv for weapon barrels missing NCS names
    for row in weapon_part_rows:
        cat_id = (row.get("Manufacturer & Weapon Type ID") or "").strip()
        part_id = (row.get("Part ID") or "").strip()
        if not cat_id or not part_id:
            continue
        key = f"{cat_id}:{part_id}"
        if key in compact_parts and compact_parts[key].get("en"):
            continue
        if (row.get("Part Type") or "").strip() != "Barrel":
            continue
        en = _clean_title(row.get("Name") or "")
        if not en:
            continue
        ru = loot_ru_by_en.get(en.casefold(), en)
        compact_parts[key] = {"role": "barrel", "en": en, "ru": ru}

    # Class mod names from Class_rarity_name.csv + Class_legendary_map.csv
    classmod_names: dict[str, dict[str, str]] = {}
    for row in class_rarity_rows:
        cid = (row.get("class_ID") or "").strip()
        code = (row.get("name_code") or "").strip()
        if not cid or not code:
            continue
        en = _clean_title(row.get("name_EN") or "")
        ru = _clean_title(row.get("name_RU") or en)
        if en:
            classmod_names[f"{cid}:{code}"] = {
                "en": en,
                "ru": ru,
                "rarity": (row.get("rarity") or "").strip(),
            }
    classmod_pairs: dict[str, list[list[str]]] = {}
    for row in class_leg_pairs:
        cid = (row.get("class_ID") or "").strip()
        lname = (row.get("L_name_ID") or "").strip()
        icard = (row.get("item_card_ID") or "").strip()
        if cid and lname and icard:
            classmod_pairs.setdefault(cid, []).append([lname, icard])

    # Compact enhancement strategy lookup (only en/ru)
    def _compact_words(table: dict[str, Any]) -> dict[str, Any]:
        singles = {
            k.lower(): {"en": v.get("en", ""), "ru": v.get("ru") or v.get("en", "")}
            for k, v in (table.get("singles") or {}).items()
            if isinstance(v, dict)
        }
        combos = {}
        for combo_k, combo_v in (table.get("combos") or {}).items():
            if isinstance(combo_v, dict):
                combos[combo_k.lower()] = {
                    "en": combo_v.get("en", ""),
                    "ru": combo_v.get("ru") or combo_v.get("en", ""),
                }
        return {
            "priority": [str(x).lower() for x in (table.get("priority") or [])],
            "singles": singles,
            "combos": combos,
        }

    # Compact equipment root title defaults (shields/grenades/repkits)
    root_name_parts: dict[str, dict[str, Any]] = {}
    for family_name, model in ((index.get("equipment_native_models") or {}).get("models") or {}).items():
        if not isinstance(model, dict):
            continue
        for cid_str, root_obj in (model.get("roots") or {}).items():
            if not isinstance(root_obj, dict):
                continue
            cd = root_obj.get("class_data") or {}
            titles: list[dict[str, Any]] = []
            for aspect in cd.get("aspects") or []:
                if isinstance(aspect, dict):
                    for np_key in aspect.get("titlepartlist") or []:
                        np_obj = inv_name_parts.get(str(np_key).lower()) or inv_name_parts.get(str(np_key)) or {}
                        if np_obj.get("en"):
                            titles.append({"en": np_obj["en"], "ru": np_obj.get("ru") or np_obj["en"], "p": float(np_obj.get("priority", 0.0))})
            for np_key in cd.get("titlepartlist") or []:
                np_obj = inv_name_parts.get(str(np_key).lower()) or inv_name_parts.get(str(np_key)) or {}
                if np_obj.get("en"):
                    titles.append({"en": np_obj["en"], "ru": np_obj.get("ru") or np_obj["en"], "p": float(np_obj.get("priority", 0.0))})
            if titles:
                root_name_parts[str(cid_str)] = {"family": str(family_name), "titles": titles}

    return {
        "parts": compact_parts,
        "nonweapon_name_parts": shield_part_tags,
        "root_name_parts": root_name_parts,
        "classmod_names": classmod_names,
        "classmod_pairs": classmod_pairs,
        "enhancements": {
            "stat_rows": enh_stat_rows,
            "core_rows": enh_core_rows,
            "stats": _compact_words(enh_strategies.get("stats") or {}),
            "cores": _compact_words(enh_strategies.get("cores") or {}),
        },
        "rarity_ru": _RARITY_RU,
    }


def build_catalog() -> dict[str, Any]:
    """Compile all skill/class/item localization data into a single dict."""
    skill_layout = _read_json(SAVE_EDITOR_DIR / "core" / "data" / "skill_layout.json")
    game_terms = _read_json(SAVE_EDITOR_DIR / "data" / "i18n" / "game_terms.json")
    item_index = _read_json(SAVE_EDITOR_DIR / "data" / "item" / "item_name_index.json")
    loot_db = _read_json(WORKSPACE_ROOT / "resources" / "data" / "loot_db.json")
    class_rarity_rows = _read_csv_rows(SAVE_EDITOR_DIR / "data" / "class_mods" / "Class_rarity_name.csv")
    class_leg_pairs = _read_csv_rows(SAVE_EDITOR_DIR / "data" / "class_mods" / "Class_legendary_map.csv")
    weapon_part_rows = _read_csv_rows(SAVE_EDITOR_DIR / "data" / "weapon" / "all_weapon_part_EN.csv")

    extracted = _extract_items_and_parts(
        item_index,
        loot_db,
        class_rarity_rows,
        class_leg_pairs,
        weapon_part_rows,
    )

    return {
        "schema_version": 1,
        "classes": _extract_classes(skill_layout, game_terms),
        "categories": _extract_categories(game_terms),
        **extracted,
    }


def main() -> int:
    catalog = build_catalog()
    encoded = json.dumps(catalog, ensure_ascii=False, separators=(",", ":"))
    DEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    DEST_PATH.write_text(encoded, encoding="utf-8")
    print(f"Wrote {DEST_PATH} ({len(encoded):,} bytes)")
    print(
        f"Summary: {len(catalog['classes'])} classes, "
        f"{len(catalog['categories'])} categories, "
        f"{len(catalog['parts'])} parts, "
        f"{len(catalog['classmod_names'])} classmod names"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
