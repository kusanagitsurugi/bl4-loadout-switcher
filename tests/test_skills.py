"""Tests for OakGame Action Skill & Augment switching and active-ult safety guard."""

from __future__ import annotations

import pathlib
import sys
from types import ModuleType, SimpleNamespace
import unittest

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if "loadout_switcher" not in sys.modules:
    _pkg = ModuleType("loadout_switcher")
    _pkg.__path__ = [str(PROJECT_ROOT / "loadout_switcher")]
    sys.modules["loadout_switcher"] = _pkg

from loadout_switcher import skills  # noqa: E402


class FakeNode:
    def __init__(self, active: bool = False, unlocked: bool = True, level: int = 0) -> None:
        self.bIsActivated = active
        self.bIsUnlocked = unlocked
        self.ActivationLevel = level


class FakeGraph:
    def __init__(
        self,
        name: str,
        nodes: list[FakeNode],
        *,
        groups: int = 2,
        owning_group: int = 0,
        require_manual_deactivate: bool = False,
        exclusive_indices: tuple[int, ...] = (),
    ) -> None:
        self.ProgressGraphDef = SimpleNamespace(_name=name, GraphType=1)
        self.nodes = nodes
        self.Groups = [object() for _ in range(groups)]
        self.owning_group = owning_group
        self.require_manual_deactivate = require_manual_deactivate
        self.exclusive_indices = set(exclusive_indices)
        self.calls: list[tuple[int, int, bool, int]] = []

    def Server_ActivateNodeInGroup(self, group: int, index: int, b_activate: bool, level: int) -> None:
        self.calls.append((group, index, bool(b_activate), int(level)))
        if group != self.owning_group:
            return
        if index < 0 or index >= len(self.nodes):
            return
        target = self.nodes[index]
        if not target.bIsUnlocked:
            return
        if b_activate and self.exclusive_indices and index in self.exclusive_indices:
            others_active = [
                i for i in self.exclusive_indices if i != index and self.nodes[i].bIsActivated and self.nodes[i].bIsUnlocked
            ]
            if others_active:
                if self.require_manual_deactivate:
                    return
                for other in others_active:
                    self.nodes[other].bIsActivated = False
        target.bIsActivated = bool(b_activate)


def _make_exo_pawn(*, active_skill: int = 0, active_aug: int = 1, require_manual_deactivate: bool = False):
    as_nodes = [
        FakeNode(active=(active_skill == 0), unlocked=True),
        FakeNode(active=(active_skill == 1), unlocked=True),
        FakeNode(active=(active_skill == 2), unlocked=True),
        FakeNode(active=True, unlocked=True),  # Trait (must stay untouched)
        FakeNode(active=True, unlocked=True),  # Shared (must stay untouched)
    ]
    mod_auto = [
        FakeNode(active=(active_aug == 0), unlocked=True),
        FakeNode(active=(active_aug == 1), unlocked=True),
        FakeNode(active=(active_aug == 2), unlocked=True),
        FakeNode(active=False, unlocked=False),  # Locked augment 3
        FakeNode(active=True, unlocked=False),   # Stale locked bIsActivated=True bug from engine!
        FakeNode(active=True, unlocked=True),    # Capstone 5 (must stay untouched)
    ]
    mod_buster = [
        FakeNode(active=False, unlocked=True),
        FakeNode(active=True, unlocked=True),
        FakeNode(active=False, unlocked=True),
        FakeNode(active=False, unlocked=True),
        FakeNode(active=False, unlocked=True),
        FakeNode(active=True, unlocked=True),    # Capstone 5 (must stay untouched)
    ]

    as_graph = FakeGraph(
        "progress_graph_exo_action_skills",
        as_nodes,
        groups=2,
        owning_group=1,
        require_manual_deactivate=require_manual_deactivate,
        exclusive_indices=(0, 1, 2),
    )
    mod_auto_graph = FakeGraph(
        "progress_graph_exo_mods_auto_lock",
        mod_auto,
        groups=2,
        owning_group=0,
        require_manual_deactivate=require_manual_deactivate,
        exclusive_indices=(0, 1, 2, 3, 4),
    )
    mod_buster_graph = FakeGraph(
        "progress_graph_exo_mods_buster",
        mod_buster,
        groups=1,
        owning_group=0,
        require_manual_deactivate=require_manual_deactivate,
        exclusive_indices=(0, 1, 2, 3, 4),
    )
    mgr = SimpleNamespace(ProgressGraphs=[as_graph, mod_auto_graph, mod_buster_graph])
    return SimpleNamespace(GbxProgressionManager=mgr, Class=SimpleNamespace(Name="BPChar_ExoSoldier_C"))


class SkillTests(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_unreal = sys.modules.get("unrealsdk")
        self._orig_bl4_live = sys.modules.get("bl4_live")

    def tearDown(self) -> None:
        if self._orig_unreal is None:
            sys.modules.pop("unrealsdk", None)
        else:
            sys.modules["unrealsdk"] = self._orig_unreal
        if self._orig_bl4_live is None:
            sys.modules.pop("bl4_live", None)
        else:
            sys.modules["bl4_live"] = self._orig_bl4_live

    def _install_duration_mock(self, duration: float = 0.0, pct: float = 0.0, active_state: bool = False) -> None:
        cdo = SimpleNamespace(
            GetDuration=lambda target=None: duration,
            GetDurationAsPercent=lambda target=None: pct,
        )
        sys.modules["unrealsdk"] = SimpleNamespace(
            find_class=lambda name: SimpleNamespace(ClassDefaultObject=cdo)
            if name == "GbxSkillComponentFunctions_ActionSkill"
            else None
        )
        script = SimpleNamespace(
            bIsActive=False,
            IsSkillStateEnabled=lambda state: active_state and "S_General_Active" in str(state),
        )
        sys.modules["bl4_live"] = SimpleNamespace(
            _SKILL_STATE_HANDLE=102657,
            _runtime_selected_action_skill=lambda pawn: (script, "pool"),
        )

    def test_reads_live_action_skill_and_ignores_stale_locked_augment(self) -> None:
        self._install_duration_mock()
        pawn = _make_exo_pawn(active_skill=0, active_aug=1)
        readout = skills.read_current_skill_loadout(pawn)
        self.assertTrue(readout["ok"])
        self.assertEqual(readout["class_key"], "exo_soldier")
        self.assertEqual(readout["action_skill_index"], 0)
        self.assertEqual(readout["augment_index"], 1)  # Ignores locked node 4 with stale bIsActivated=True

    def test_blocks_switch_while_action_skill_is_active(self) -> None:
        for duration, pct, state_flag in [(4.2, 0.0, False), (0.0, 0.5, False), (0.0, 0.0, True)]:
            self._install_duration_mock(duration=duration, pct=pct, active_state=state_flag)
            pawn = _make_exo_pawn(active_skill=0, active_aug=1)
            res = skills.apply_skill_loadout(
                pawn,
                {
                    "action_graph": "progress_graph_exo_action_skills",
                    "action_skill_index": 1,
                    "modifier_graph": "progress_graph_exo_mods_buster",
                    "augment_index": 2,
                },
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["skipped_active"])
            self.assertFalse(res["action_skill_changed"])
            self.assertFalse(res["augment_changed"])
            # Action graph untouched!
            self.assertEqual(pawn.GbxProgressionManager.ProgressGraphs[0].calls, [])

    def test_switches_action_skill_and_augment_across_groups_preserving_trait_and_capstone(self) -> None:
        self._install_duration_mock(duration=0.0, pct=0.0, active_state=False)
        pawn = _make_exo_pawn(active_skill=0, active_aug=1, require_manual_deactivate=True)

        res = skills.apply_skill_loadout(
            pawn,
            {
                "action_graph": "progress_graph_exo_action_skills",
                "action_skill_index": 1,
                "modifier_graph": "progress_graph_exo_mods_buster",
                "augment_index": 2,
            },
            expected_class_key="exo_soldier",
        )
        self.assertTrue(res["ok"])
        self.assertFalse(res["skipped_active"])
        self.assertTrue(res["action_skill_changed"])
        self.assertTrue(res["augment_changed"])

        as_graph, _auto, buster_graph = pawn.GbxProgressionManager.ProgressGraphs
        self.assertFalse(as_graph.nodes[0].bIsActivated)
        self.assertTrue(as_graph.nodes[1].bIsActivated)
        # Trait & Shared never altered
        self.assertTrue(as_graph.nodes[3].bIsActivated)
        self.assertTrue(as_graph.nodes[4].bIsActivated)
        # Target augment activated, previous deactivated, capstone intact
        self.assertFalse(buster_graph.nodes[1].bIsActivated)
        self.assertTrue(buster_graph.nodes[2].bIsActivated)
        self.assertTrue(buster_graph.nodes[5].bIsActivated)

    def test_locked_augment_skips_gracefully_after_switching_action_skill(self) -> None:
        self._install_duration_mock()
        pawn = _make_exo_pawn(active_skill=1, active_aug=1)
        res = skills.apply_skill_loadout(
            pawn,
            {
                "action_graph": "progress_graph_exo_action_skills",
                "action_skill_index": 0,
                "modifier_graph": "progress_graph_exo_mods_auto_lock",
                "augment_index": 3,  # Unlocked=False!
            },
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["action_skill_changed"])
        self.assertFalse(res["augment_changed"])
        self.assertIn("не разблокирован", res["warning"])
        self.assertTrue(pawn.GbxProgressionManager.ProgressGraphs[0].nodes[0].bIsActivated)


if __name__ == "__main__":
    unittest.main()
