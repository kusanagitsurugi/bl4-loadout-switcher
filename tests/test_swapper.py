"""Tests for gear swap planning, cycle breaking, missing-item skip, and async ticks."""

from __future__ import annotations

import hashlib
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

from loadout_switcher import swapper  # noqa: E402


def _sha(serial: str) -> str:
    return hashlib.sha256(serial.encode("utf-8")).hexdigest()[:16]


class FakeGraphNode:
    def __init__(self, active: bool = False, unlocked: bool = True) -> None:
        self.bIsActivated = active
        self.bIsUnlocked = unlocked
        self.ActivationLevel = 0


class FakeSkillGraph:
    def __init__(self, name: str, nodes: list[FakeGraphNode]) -> None:
        self.ProgressGraphDef = SimpleNamespace(_name=name, GraphType=1)
        self.nodes = nodes
        self.Groups = [object()]

    def Server_ActivateNodeInGroup(self, group: int, index: int, on: bool, level: int) -> None:
        if on:
            for n in self.nodes[:3]:
                if n.bIsUnlocked:
                    n.bIsActivated = False
        self.nodes[index].bIsActivated = bool(on)


class FakeBl4LiveWorld:
    def __init__(
        self,
        backpack_items: list[dict],
        equipped_handles: dict[int, int],
        *,
        bank_items: list[dict] | None = None,
        locked_slots: set[int] | None = None,
        active_weapon_slot: int = 0,
        async_verify_delay_polls: int = 0,
        ult_duration: float = 0.0,
    ) -> None:
        self._ACTIVE = True
        self.backpack = [dict(it) for it in backpack_items]
        self.bank = [dict(it) for it in (bank_items or ())]
        self.equipped = dict(equipped_handles)  # slot_index -> handle
        self.locked = set(locked_slots or ())
        self.active_weapon_slot = active_weapon_slot
        self.async_delay = async_verify_delay_polls
        self.ult_duration = ult_duration
        self.tx_log: list[tuple[str, dict]] = []
        self._pending_commits: list[tuple[int, callable]] = []  # (remaining_polls, commit_fn)

        as_graph = FakeSkillGraph(
            "progress_graph_exo_action_skills",
            [FakeGraphNode(True), FakeGraphNode(False), FakeGraphNode(False)],
        )
        mod_0 = FakeSkillGraph("progress_graph_exo_mods_auto_lock", [FakeGraphNode(True), FakeGraphNode(False)])
        mod_1 = FakeSkillGraph("progress_graph_exo_mods_buster", [FakeGraphNode(True), FakeGraphNode(False)])
        self.pawn = SimpleNamespace(
            GbxProgressionManager=SimpleNamespace(ProgressGraphs=[as_graph, mod_0, mod_1]),
            Class=SimpleNamespace(Name="BPChar_ExoSoldier_C"),
        )
        self.player_state = SimpleNamespace(name="PS_1")
        self.GAME = SimpleNamespace(
            player_state=self.player_state,
            refresh_containers=self._tick_commits,
        )

    def _tick_commits(self) -> None:
        still_pending = []
        for rem, fn in self._pending_commits:
            if rem <= 1:
                fn()
            else:
                still_pending.append((rem - 1, fn))
        self._pending_commits = still_pending

    def _runtime_pawn(self):
        return self.pawn

    def _player_controller(self):
        return SimpleNamespace()

    def _runtime_loadout_capabilities(self) -> dict:
        return {"native_equip_swap": True, "reason": "ok"}

    def _live_inventory_records(self) -> tuple[list[dict], str]:
        occ: dict[tuple[str, str], int] = {}
        recs = []
        for container_name, items in (("BackpackItems", self.backpack), ("BankItems", self.bank)):
            for idx, it in enumerate(items):
                fp = it["serial_sha256"]
                k = (container_name, fp)
                o = occ.get(k, 0)
                occ[k] = o + 1
                recs.append(
                    {
                        "container": container_name,
                        "idx": idx,
                        "handle": it["handle"],
                        "instance_id": it.get("instance_id", it["handle"] * 10),
                        "serial": it["serial"],
                        "serial_sha256": fp,
                        "occurrence": o,
                    }
                )
        return recs, "epoch-test"

    def _runtime_loadout_snapshot(self) -> dict:
        recs, epoch = self._live_inventory_records()
        by_h = {r["handle"]: r for r in recs if r["container"] == "BackpackItems"}
        slots = []
        for idx in range(9):
            h = self.equipped.get(idx)
            rec = by_h.get(h) if h is not None else None
            slots.append(
                {
                    "slot_index": idx,
                    "locked": idx in self.locked,
                    "source_handle": -1 if rec is None else h,
                    "backpack_index": None if rec is None else rec["idx"],
                    "instance_id": None if rec is None else rec["instance_id"],
                    "serial": "" if rec is None else rec["serial"],
                    "serial_sha256": "" if rec is None else rec["serial_sha256"],
                    "occurrence": None if rec is None else rec["occurrence"],
                    "active": idx == self.active_weapon_slot,
                }
            )
        return {
            "ok": True,
            "epoch": epoch,
            "player_state": self.player_state,
            "active_weapon_slot": self.active_weapon_slot,
            "slots": slots,
        }

    def _runtime_native_equip_swap(self, payload: dict) -> dict:
        self.tx_log.append(("native_swap", dict(payload)))
        slot_idx = int(payload["slot_index"])
        target_h = int(payload["target_handle"])
        old_h = self.equipped.get(slot_idx)
        if old_h != payload["expected_old_handle"]:
            return {"ok": False, "submitted": False, "verified": False, "error": "old handle mismatch"}
        if any(h == target_h and s != slot_idx for s, h in self.equipped.items()):
            return {"ok": False, "submitted": False, "verified": False, "error": "target currently equipped elsewhere"}

        def commit():
            self.equipped[slot_idx] = target_h

        if self.async_delay <= 0:
            commit()
            return {"ok": True, "submitted": True, "verified": True, "pending": False}
        self._pending_commits.append((self.async_delay, commit))
        return {"ok": False, "submitted": True, "verified": False, "pending": True}

    def _runtime_action(self, action_name: str, payload: dict) -> dict:
        self.tx_log.append((action_name, dict(payload)))
        slot_idx = int(payload["slot_index"])
        if action_name == "unequip_slot":
            def commit_un():
                self.equipped.pop(slot_idx, None)
            if self.async_delay <= 0:
                commit_un()
            else:
                self._pending_commits.append((self.async_delay, commit_un))
            return {"ok": True}

        if action_name == "equip_empty_slot":
            if slot_idx in self.equipped:
                return {"ok": False, "error": "slot not empty"}
            recs, _ = self._live_inventory_records()
            matches = [
                r
                for r in recs
                if r["container"] == "BackpackItems"
                and r["serial_sha256"] == payload["serial_sha256"]
                and r["occurrence"] == payload["occurrence"]
            ]
            if not matches:
                return {"ok": False, "error": "missing occurrence"}
            target_h = matches[0]["handle"]
            if any(h == target_h for h in self.equipped.values()):
                return {"ok": False, "error": "already equipped elsewhere"}

            def commit_eq():
                self.equipped[slot_idx] = target_h

            if self.async_delay <= 0:
                commit_eq()
            else:
                self._pending_commits.append((self.async_delay, commit_eq))
            return {"ok": True}

        return {"ok": False, "error": "unknown action"}

    def _native_equip_verification(self, slot_idx, target_handle, target_sha, target_iid, epoch, expected_ps):
        ok = self.equipped.get(slot_idx) == target_handle
        return ok, {"ok": ok}


class SwapperTests(unittest.TestCase):
    def setUp(self) -> None:
        swapper.reset_state()
        self._orig_bl4_live = sys.modules.get("bl4_live")
        self._orig_unreal = sys.modules.get("unrealsdk")

    def tearDown(self) -> None:
        swapper.reset_state()
        if self._orig_bl4_live is None:
            sys.modules.pop("bl4_live", None)
        else:
            sys.modules["bl4_live"] = self._orig_bl4_live
        if self._orig_unreal is None:
            sys.modules.pop("unrealsdk", None)
        else:
            sys.modules["unrealsdk"] = self._orig_unreal

    def _bind_live(self, fake: FakeBl4LiveWorld) -> None:
        sys.modules["bl4_live"] = fake
        cdo = SimpleNamespace(
            GetDuration=lambda target=None: fake.ult_duration,
            GetDurationAsPercent=lambda target=None: 0.0,
        )
        sys.modules["unrealsdk"] = SimpleNamespace(
            find_class=lambda name: SimpleNamespace(ClassDefaultObject=cdo)
            if name == "GbxSkillComponentFunctions_ActionSkill"
            else None,
            logging=SimpleNamespace(info=lambda m: None, warning=lambda m: None, error=lambda m: None),
        )

    def _bp_item(self, handle: int, name: str) -> dict:
        ser = f"@UgItem_{name}_{handle}"
        return {"handle": handle, "serial": ser, "serial_sha256": _sha(ser)}

    def test_cycle_breaking_swap_2cycle_and_empty_slots_async(self) -> None:
        items = [self._bp_item(i, f"W{i}") for i in range(1, 10)]
        # Current: slot 0 = item1, slot 1 = item2, slot 2 = empty, slot 3 = item4, slots 4..8 = item5..9
        eq = {0: 1, 1: 2, 3: 4, 4: 5, 5: 6, 6: 7, 7: 8, 8: 9}
        # Extra item 10 in backpack for slot 2; AND swap slot 0 <-> slot 1 + clear slot 3!
        item10 = self._bp_item(10, "W10")
        all_bp = items + [item10]
        fake = FakeBl4LiveWorld(all_bp, eq, async_verify_delay_polls=2)
        self._bind_live(fake)

        preset = {
            "slot": "1",
            "name": "Cycle Test",
            "character_class": "exo_soldier",
            "equipment": {
                "0": {"serial": items[1]["serial"], "serial_sha256": items[1]["serial_sha256"]},  # was in slot 1!
                "1": {"serial": items[0]["serial"], "serial_sha256": items[0]["serial_sha256"]},  # was in slot 0!
                "2": {"serial": item10["serial"], "serial_sha256": item10["serial_sha256"]},     # slot 2 is currently empty!
                "3": None,  # unequip slot 3!
                "4": {"serial": items[4]["serial"], "serial_sha256": items[4]["serial_sha256"]},
                "5": {"serial": items[5]["serial"], "serial_sha256": items[5]["serial_sha256"]},
                "6": {"serial": items[6]["serial"], "serial_sha256": items[6]["serial_sha256"]},
                "7": {"serial": items[7]["serial"], "serial_sha256": items[7]["serial_sha256"]},
                "8": {"serial": items[8]["serial"], "serial_sha256": items[8]["serial_sha256"]},
            },
            "skill": {
                "action_graph": "progress_graph_exo_action_skills",
                "action_skill_index": 1,
                "modifier_graph": "progress_graph_exo_mods_buster",
                "augment_index": 1,
            },
        }

        done_results: list[dict] = []
        orig_mono = swapper.time.monotonic
        fake_clock = [100.0]
        swapper.time.monotonic = lambda: fake_clock[0]
        try:
            res = swapper.apply_preset(preset, slot_id="1", on_complete=done_results.append)
            self.assertTrue(res["ok"])
            self.assertTrue(res["started"])

            # Simulate camera ticks every 0.06s until finished
            for _ in range(40):
                if not swapper.is_busy():
                    break
                fake_clock[0] += 0.06
                swapper.tick()
        finally:
            swapper.time.monotonic = orig_mono

        self.assertFalse(swapper.is_busy())
        self.assertEqual(len(done_results), 1)
        self.assertEqual(fake.equipped[0], 2)
        self.assertEqual(fake.equipped[1], 1)
        self.assertEqual(fake.equipped[2], 10)
        self.assertNotIn(3, fake.equipped)
        self.assertTrue(fake.pawn.GbxProgressionManager.ProgressGraphs[0].nodes[1].bIsActivated)
        self.assertTrue(fake.pawn.GbxProgressionManager.ProgressGraphs[2].nodes[1].bIsActivated)

    def test_missing_and_bank_only_items_skip_only_their_slot_while_others_apply(self) -> None:
        # Equipped currently: 0..8 -> handles 1..9
        eq_items = [self._bp_item(i, f"Cur{i}") for i in range(1, 10)]
        # Backpack has new items for slots 0, 2, 4, 8; slot 1 missing completely; slot 3 ONLY in BankItems!
        new_0 = self._bp_item(100, "New0")
        new_2 = self._bp_item(102, "New2")
        new_4 = self._bp_item(104, "New4")
        new_8 = self._bp_item(108, "New8")
        bank_only_3 = self._bp_item(203, "BankOnly3")
        missing_1 = self._bp_item(999, "Gone1")

        fake = FakeBl4LiveWorld(
            eq_items + [new_0, new_2, new_4, new_8],
            {i: i + 1 for i in range(9)},
            bank_items=[bank_only_3],
        )
        self._bind_live(fake)

        preset_eq = {str(i): {"serial": eq_items[i]["serial"], "serial_sha256": eq_items[i]["serial_sha256"]} for i in range(9)}
        preset_eq["0"] = {"serial": new_0["serial"], "serial_sha256": new_0["serial_sha256"]}
        preset_eq["1"] = {"serial": missing_1["serial"], "serial_sha256": missing_1["serial_sha256"]}
        preset_eq["2"] = {"serial": new_2["serial"], "serial_sha256": new_2["serial_sha256"]}
        preset_eq["3"] = {"serial": bank_only_3["serial"], "serial_sha256": bank_only_3["serial_sha256"]}
        preset_eq["4"] = {"serial": new_4["serial"], "serial_sha256": new_4["serial_sha256"]}
        preset_eq["8"] = {"serial": new_8["serial"], "serial_sha256": new_8["serial_sha256"]}

        results: list[dict] = []
        swapper.apply_preset(
            {"slot": "2", "name": "Missing Test", "character_class": "exo_soldier", "equipment": preset_eq},
            slot_id="2",
            on_complete=results.append,
        )
        self.assertEqual(len(results), 1)
        out = results[0]
        self.assertEqual(sorted(m["slot_index"] for m in out["missing"]), [1, 3])
        self.assertEqual(fake.equipped[0], 100)
        self.assertEqual(fake.equipped[1], 2)  # Old item preserved!
        self.assertEqual(fake.equipped[2], 102)
        self.assertEqual(fake.equipped[3], 4)  # Bank item NOT pulled; old preserved!
        self.assertEqual(fake.equipped[4], 104)
        self.assertEqual(fake.equipped[8], 108)

    def test_ult_active_still_swaps_equipment_but_skips_skills(self) -> None:
        old0 = self._bp_item(1, "Old0")
        new0 = self._bp_item(2, "New0")
        fake = FakeBl4LiveWorld([old0, new0], {0: 1}, ult_duration=8.5)
        self._bind_live(fake)

        results: list[dict] = []
        swapper.apply_preset(
            {
                "slot": "1",
                "name": "Ult Active Test",
                "character_class": "exo_soldier",
                "equipment": {"0": {"serial": new0["serial"], "serial_sha256": new0["serial_sha256"]}},
                "skill": {
                    "action_graph": "progress_graph_exo_action_skills",
                    "action_skill_index": 1,
                    "modifier_graph": "progress_graph_exo_mods_buster",
                    "augment_index": 1,
                },
            },
            slot_id="1",
            on_complete=results.append,
        )
        self.assertEqual(fake.equipped[0], 2)  # Gear DID swap!
        self.assertTrue(results[0]["skill"]["skipped_active"])  # Ult WAS skipped!
        self.assertTrue(fake.pawn.GbxProgressionManager.ProgressGraphs[0].nodes[0].bIsActivated)

    def test_duplicate_identical_serials_reserve_distinct_handles(self) -> None:
        dup_serial = "@UgDupWeapon"
        h10 = {"handle": 10, "serial": dup_serial, "serial_sha256": _sha(dup_serial)}
        h11 = {"handle": 11, "serial": dup_serial, "serial_sha256": _sha(dup_serial)}
        old0 = self._bp_item(1, "Old0")
        fake = FakeBl4LiveWorld([old0, h10, h11], {0: 1, 1: 10})
        self._bind_live(fake)

        results: list[dict] = []
        swapper.apply_preset(
            {
                "slot": "1",
                "name": "Dup Test",
                "character_class": "exo_soldier",
                "equipment": {
                    "0": {"serial": dup_serial, "serial_sha256": _sha(dup_serial)},
                    "1": {"serial": dup_serial, "serial_sha256": _sha(dup_serial)},
                },
            },
            slot_id="1",
            on_complete=results.append,
        )
        self.assertEqual(fake.equipped[1], 10)  # Kept existing copy 10
        self.assertEqual(fake.equipped[0], 11)  # Picked second copy 11 cleanly!

    def test_three_way_cycle_and_timeout_recovery(self) -> None:
        # 3-cycle: slot 0 -> slot 1 -> slot 2 -> slot 0
        w0, w1, w2 = self._bp_item(1, "A"), self._bp_item(2, "B"), self._bp_item(3, "C")
        fake = FakeBl4LiveWorld([w0, w1, w2], {0: 1, 1: 2, 2: 3})
        self._bind_live(fake)

        results: list[dict] = []
        swapper.apply_preset(
            {
                "slot": "1",
                "name": "3Cycle",
                "character_class": "exo_soldier",
                "equipment": {
                    "0": {"serial": w1["serial"], "serial_sha256": w1["serial_sha256"]},
                    "1": {"serial": w2["serial"], "serial_sha256": w2["serial_sha256"]},
                    "2": {"serial": w0["serial"], "serial_sha256": w0["serial_sha256"]},
                },
            },
            slot_id="1",
            on_complete=results.append,
        )
        self.assertEqual((fake.equipped[0], fake.equipped[1], fake.equipped[2]), (2, 3, 1))

        # Now verify timeout on slot 0 still executes slot 1 instead of aborting rest of preset
        swapper.reset_state()
        x0, x1 = self._bp_item(10, "X0"), self._bp_item(11, "X1")
        fake2 = FakeBl4LiveWorld([w0, w1, x0, x1], {0: 1, 1: 2}, async_verify_delay_polls=999)
        orig_swap = fake2._runtime_native_equip_swap
        # Make slot 0 stall pending while slot 1 verifies immediately
        def scripted_swap(payload):
            if payload["slot_index"] == 1:
                fake2.equipped[1] = payload["target_handle"]
                return {"ok": True, "submitted": True, "verified": True}
            return orig_swap(payload)
        fake2._runtime_native_equip_swap = scripted_swap
        self._bind_live(fake2)

        orig_mono = swapper.time.monotonic
        clock = [500.0]
        swapper.time.monotonic = lambda: clock[0]
        res2: list[dict] = []
        try:
            swapper.apply_preset(
                {
                    "slot": "2",
                    "name": "TimeoutTest",
                    "character_class": "exo_soldier",
                    "equipment": {
                        "0": {"serial": x0["serial"], "serial_sha256": x0["serial_sha256"]},
                        "1": {"serial": x1["serial"], "serial_sha256": x1["serial_sha256"]},
                    },
                },
                slot_id="2",
                on_complete=res2.append,
            )
            clock[0] += 3.0  # exceeds STEP_TIMEOUT_SECONDS = 2.5s
            swapper.tick()
        finally:
            swapper.time.monotonic = orig_mono

        self.assertFalse(swapper.is_busy())
        self.assertEqual(len(res2), 1)
        self.assertEqual([f["slot_index"] for f in res2[0]["failed"]], [0])
        self.assertEqual(fake2.equipped[1], 11)  # Slot 1 succeeded even though slot 0 timed out!

    def test_bl4_live_enabled_even_when_active_socket_req_is_none(self) -> None:
        w0 = self._bp_item(1, "A")
        fake = FakeBl4LiveWorld([w0], {0: 1})
        fake._ACTIVE = None
        fake._HOOKED = True
        fake.mod = SimpleNamespace(is_enabled=True)
        self._bind_live(fake)

        captured = swapper.capture_live_loadout()
        self.assertTrue(captured["ok"])


if __name__ == "__main__":
    unittest.main()
