"""Tests for bilingual skill/item catalog resolution and per-character JSON profiles."""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest

import yaml

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[1]
_DEFAULT_BL4_LIVE = (
    pathlib.Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Steam" / "steamapps" / "common" / "Borderlands 4" / "sdk_mods" / "bl4_live"
)
BL4_LIVE_DIR = pathlib.Path(os.environ.get("BL4_LIVE_DIR", str(_DEFAULT_BL4_LIVE)))
WORK_SAVE_YAML = pathlib.Path(os.environ.get("BL4_TEST_SAVE_YAML", str(PROJECT_ROOT.parent / "work" / "1.yaml")))

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if BL4_LIVE_DIR.exists() and str(BL4_LIVE_DIR) not in sys.path:
    sys.path.insert(0, str(BL4_LIVE_DIR))
if "loadout_switcher" not in sys.modules:
    _pkg = ModuleType("loadout_switcher")
    _pkg.__path__ = [str(PROJECT_ROOT / "loadout_switcher")]
    sys.modules["loadout_switcher"] = _pkg

try:
    import vendor as bl4_vendor  # noqa: E402
except ImportError:
    bl4_vendor = None
from loadout_switcher import catalog, profiles  # noqa: E402


class _AnyYamlLoader(yaml.SafeLoader):
    pass


_AnyYamlLoader.add_multi_constructor(
    "!",
    lambda loader, suffix, node: None,
)


class CatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_bl4_live = sys.modules.get("bl4_live")
        sys.modules["bl4_live"] = SimpleNamespace(vendor=bl4_vendor)

    def tearDown(self) -> None:
        if self._orig_bl4_live is None:
            sys.modules.pop("bl4_live", None)
        else:
            sys.modules["bl4_live"] = self._orig_bl4_live

    def test_all_six_classes_and_augments_bilingual(self) -> None:
        data = catalog.get_catalog()
        classes = data["classes"]
        self.assertEqual(
            set(classes.keys()),
            {"exo_soldier", "paladin", "dark_siren", "gravitar", "corpohacker", "robodealer"},
        )
        self.assertEqual(
            catalog.resolve_class_by_graph_names(["progress_graph_exo_action_skills"]),
            "exo_soldier",
        )
        self.assertEqual(
            catalog.resolve_class_by_graph_names(["Progress_Paladin_ActionSkills"]),
            "paladin",
        )
        self.assertEqual(catalog.resolve_class_by_pawn_name("BPChar_ExoSoldier_C"), "exo_soldier")
        self.assertEqual(catalog.resolve_class_by_pawn_name("BPChar_Paladin_C"), "paladin")

        exo_name = catalog.format_class_name("exo_soldier")
        self.assertIn("Рафа", exo_name)
        self.assertIn("Rafa", exo_name)

        as_text = catalog.format_action_skill("exo_soldier", 0)
        self.assertIn("Пушки мироборца", as_text)
        self.assertIn("Peacebreaker Cannons", as_text)

        aug_text = catalog.format_augment("paladin", "Progress_Paladin_ActionSkill_Modifiers_Scourge", 0)
        self.assertIn("Холодный порыв", aug_text)
        self.assertIn("Blastchill", aug_text)

        # Capstones (5..7 on standard trees) must never appear as valid augment indices for exo/paladin
        exo_augs = catalog.get_valid_augment_indices("exo_soldier", "progress_graph_exo_mods_auto_lock")
        self.assertEqual(exo_augs, (0, 1, 2, 3, 4))

    @unittest.skipUnless(bl4_vendor is not None and WORK_SAVE_YAML.exists(), "Local bl4_live vendor or sample save YAML not present")
    def test_real_save_equipped_9_slots_decode_to_ru_en(self) -> None:
        save = yaml.load(WORK_SAVE_YAML.read_text(encoding="utf-8"), Loader=_AnyYamlLoader)
        eq = save["state"]["inventory"]["equipped_inventory"]["equipped"]

        resolved = {}
        for slot_idx in catalog.SLOT_ORDER:
            entries = eq.get(f"slot_{slot_idx}", [])
            serial = entries[0]["serial"]
            info = catalog.describe_item(serial, slot_index=slot_idx)
            resolved[slot_idx] = info
            self.assertTrue(info["name_ru"], f"Missing RU name on slot {slot_idx}")
            self.assertTrue(info["name_en"], f"Missing EN name on slot {slot_idx}")

        self.assertIn("Hot Slugger", resolved[0]["display"])
        self.assertIn("ГОРЯЧИЙ СЛАГГЕР", resolved[0]["display"])
        self.assertIn("Golden God", resolved[1]["display"])
        self.assertIn("Super Soldier", resolved[4]["display"])
        self.assertIn("Swarm", resolved[5]["display"])
        self.assertIn("Triple Bypass", resolved[6]["display"])
        self.assertIn("Hawkeye", resolved[7]["display"])
        self.assertIn("Dancer", resolved[8]["display"])
        self.assertIn("ТАНЦОР", resolved[8]["display"])


class ProfileStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.profiles_dir = pathlib.Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_per_character_isolation_and_crud(self) -> None:
        rafa_eq = {i: ({"serial": f"@UgRafa{i}", "serial_sha256": f"sha_r_{i}"} if i < 8 else None) for i in range(9)}
        amon_eq = {i: {"serial": f"@UgAmon{i}", "serial_sha256": f"sha_a_{i}"} for i in range(9)}

        rafa_payload = profiles.build_preset_payload(
            slot=1,
            character_key="exo_soldier",
            equipment_slots=rafa_eq,
            skill_snapshot={"action_skill_index": 0, "modifier_graph": "progress_graph_exo_mods_auto_lock", "augment_index": 2},
            name="Фарм боссов",
        )
        amon_payload = profiles.build_preset_payload(
            slot=1,
            character_key="paladin",
            equipment_slots=amon_eq,
            skill_snapshot={"action_skill_index": 1, "modifier_graph": "Progress_Paladin_ActionSkill_Modifiers_Warforge", "augment_index": 0},
            name="Крио билд",
        )

        profiles.upsert_preset("exo_soldier", 1, rafa_payload, profiles_dir=self.profiles_dir)
        profiles.upsert_preset("paladin", 1, amon_payload, profiles_dir=self.profiles_dir)

        self.assertTrue((self.profiles_dir / "exo_soldier.json").exists())
        self.assertTrue((self.profiles_dir / "paladin.json").exists())

        loaded_r = profiles.get_preset("exo_soldier", 1, profiles_dir=self.profiles_dir)
        loaded_a = profiles.get_preset("paladin", 1, profiles_dir=self.profiles_dir)
        self.assertEqual(loaded_r["name"], "Фарм боссов")
        self.assertEqual(loaded_a["name"], "Крио билд")
        self.assertEqual(loaded_r["character_class"], "exo_soldier")
        self.assertEqual(loaded_a["character_class"], "paladin")
        self.assertIsNone(loaded_r["equipment"]["8"])

        # Preserving custom name on overwrite save with default slot name
        overwrite_payload = profiles.build_preset_payload(
            slot=1,
            character_key="exo_soldier",
            equipment_slots=rafa_eq,
            skill_snapshot=None,
        )
        updated = profiles.upsert_preset(
            "exo_soldier",
            1,
            overwrite_payload,
            preserve_existing_name=True,
            profiles_dir=self.profiles_dir,
        )
        self.assertEqual(updated["name"], "Фарм боссов")

        ok, new_name = profiles.rename_preset("exo_soldier", 1, "Рикошет (Ricochet)", profiles_dir=self.profiles_dir)
        self.assertTrue(ok)
        self.assertEqual(new_name, "Рикошет (Ricochet)")
        # Amon remains untouched
        self.assertEqual(profiles.get_preset("paladin", 1, profiles_dir=self.profiles_dir)["name"], "Крио билд")

        # Save slot 3 and test cycling next/prev populated slots
        p3 = profiles.build_preset_payload(slot=3, character_key="exo_soldier", equipment_slots=rafa_eq, name="Слот 3")
        profiles.upsert_preset("exo_soldier", 3, p3, profiles_dir=self.profiles_dir)
        profiles.set_active_slot("exo_soldier", 1, profiles_dir=self.profiles_dir)
        self.assertEqual(profiles.find_next_populated_slot("exo_soldier", 1, profiles_dir=self.profiles_dir), "3")
        self.assertEqual(profiles.find_next_populated_slot("exo_soldier", -1, profiles_dir=self.profiles_dir), "3")

        # Delete slot 1 cleanly
        self.assertTrue(profiles.delete_preset("exo_soldier", 1, profiles_dir=self.profiles_dir))
        self.assertIsNone(profiles.get_preset("exo_soldier", 1, profiles_dir=self.profiles_dir))

    def test_corrupted_json_falls_back_to_bak(self) -> None:
        payload1 = profiles.build_preset_payload(slot=2, character_key="exo_soldier", equipment_slots={}, name="First")
        payload2 = profiles.build_preset_payload(slot=2, character_key="exo_soldier", equipment_slots={}, name="BackupGood")
        profiles.upsert_preset("exo_soldier", 2, payload1, profiles_dir=self.profiles_dir)
        profiles.upsert_preset("exo_soldier", 2, payload2, preserve_existing_name=False, profiles_dir=self.profiles_dir)

        main_path = profiles.profile_path("exo_soldier", self.profiles_dir)
        main_path.write_text("{corrupt json", encoding="utf-8")

        recovered = profiles.get_preset("exo_soldier", 2, profiles_dir=self.profiles_dir)
        # First save created backup of First when BackupGood was written
        self.assertIsNotNone(recovered)
        self.assertEqual(recovered["name"], "First")


if __name__ == "__main__":
    unittest.main()
