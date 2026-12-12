"""End-to-end integration tests for loadout_switcher with mocked SDK runtime."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import pathlib
import shlex
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _make_fake_sdk_modules():
    captured_lines = []
    quit_calls = []

    mods_base = ModuleType("mods_base")
    mods_base.Game = SimpleNamespace(BL4=object())
    mods_base.CoopSupport = SimpleNamespace(HostOnly=object())
    mods_base.EInputEvent = SimpleNamespace(IE_Pressed=0, IE_Released=1)

    unrealsdk_hooks = ModuleType("unrealsdk.hooks")
    unrealsdk_hooks.Type = SimpleNamespace(PRE=0, POST=1)

    @dataclass
    class _BaseOpt:
        identifier: str
        display_name: str = ""
        description: str = ""
        children: list = field(default_factory=list)
        on_press: object = None
        on_change_while_enabled: object = None
        value: object = None
        choices: list = field(default_factory=list)
        wrap_enabled: bool = False

    def _opt(kind):
        class Opt:
            def __init__(self, identifier, *args, **kwargs):
                self.kind = kind
                self.identifier = identifier
                self.value = args[0] if len(args) > 0 and kind in ("Spinner", "Dropdown", "Bool", "Slider") else None
                self.choices = args[1] if len(args) > 1 and kind in ("Spinner", "Dropdown") else kwargs.get("choices", [])
                self.children = args[0] if len(args) > 0 and kind == "Nested" else kwargs.get("children", [])
                self.display_name = kwargs.get("display_name", identifier)
                self.description = kwargs.get("description", "")
                self.on_press = kwargs.get("on_press")
                self.on_change_while_enabled = kwargs.get("on_change_while_enabled")
                self.on_change_anytime = kwargs.get("on_change_anytime")
                self.wrap_enabled = kwargs.get("wrap_enabled", False)
        return Opt

    mods_base.BoolOption = _opt("Bool")
    mods_base.ButtonOption = _opt("Button")
    mods_base.SpinnerOption = _opt("Spinner")
    mods_base.SliderOption = _opt("Slider")
    mods_base.DropdownOption = _opt("Dropdown")
    mods_base.NestedOption = _opt("Nested")

    def keybind(identifier, key=None, callback=None, **kwargs):
        obj = SimpleNamespace(identifier=identifier, key=key, callback=callback, **kwargs)
        return obj

    def hook(func_path, hook_type=None):
        def deco(fn):
            return SimpleNamespace(func_path=func_path, hook_type=hook_type, callback=fn)
        return deco

    def command(cmd_name, splitter=shlex.split, **kwargs):
        def deco(fn):
            parser = argparse.ArgumentParser(prog=cmd_name, **kwargs)
            return SimpleNamespace(
                cmd=cmd_name,
                callback=fn,
                parser=parser,
                add_argument=parser.add_argument,
            )
        return deco

    registered_mods = []

    def build_mod(**kwargs):
        mod = SimpleNamespace(**kwargs)
        registered_mods.append(mod)
        return mod

    def capture_next_console_line(cb):
        captured_lines.append(("capture", len(quit_calls), cb))

    mods_base.keybind = keybind
    mods_base.hook = hook
    mods_base.command = command
    mods_base.build_mod = build_mod
    mods_base.capture_next_console_line = capture_next_console_line

    cmm_screens = ModuleType("console_mod_menu.screens")
    cmm_screens.screen_stack = [object()]
    cmm_screens.quit_interactive_menu = lambda restart=False: (
        cmm_screens.screen_stack.clear(),
        quit_calls.append(restart),
    )

    log_records = []
    unrealsdk = ModuleType("unrealsdk")
    unrealsdk.logging = SimpleNamespace(
        info=lambda m: log_records.append(("info", m)),
        warning=lambda m: log_records.append(("warn", m)),
        error=lambda m: log_records.append(("err", m)),
    )
    unrealsdk.find_class = lambda name: SimpleNamespace(
        ClassDefaultObject=SimpleNamespace(GetDuration=lambda target=None: 0.0, GetDurationAsPercent=lambda target=None: 0.0)
    )

    return {
        "mods_base": mods_base,
        "console_mod_menu.screens": cmm_screens,
        "unrealsdk": unrealsdk,
        "unrealsdk.hooks": unrealsdk_hooks,
        "_logs": log_records,
        "_captured": captured_lines,
        "_quits": quit_calls,
        "_mods": registered_mods,
    }


class IntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._saved_modules = {
            k: sys.modules.get(k)
            for k in list(sys.modules)
            if k == "loadout_switcher" or k.startswith("loadout_switcher.")
            or k in ("mods_base", "console_mod_menu.screens", "unrealsdk", "unrealsdk.hooks", "bl4_live")
        }
        for k in list(sys.modules):
            if k == "loadout_switcher" or k.startswith("loadout_switcher."):
                sys.modules.pop(k, None)

        self.fakes = _make_fake_sdk_modules()
        sys.modules["mods_base"] = self.fakes["mods_base"]
        sys.modules["console_mod_menu.screens"] = self.fakes["console_mod_menu.screens"]
        sys.modules["unrealsdk"] = self.fakes["unrealsdk"]
        sys.modules["unrealsdk.hooks"] = self.fakes["unrealsdk.hooks"]

        # Fake bl4_live with Rafa & Amon swappable worlds
        self.toast_calls = []
        self.clear_calls = []

        class SafeToastProp:
            def __init__(self, name, pcls):
                self.Name = name
                self.Class = SimpleNamespace(Name=pcls)

        def fake_toast(**kwargs):
            self.toast_calls.append(kwargs)

        fake_toast._properties = lambda: [
            SafeToastProp("Message", "StrProperty"),
            SafeToastProp("ReturnValue", "BoolProperty"),
        ]

        def fake_unsafe_struct(**kwargs):
            raise AssertionError("Complex struct UFunction must never be called!")

        fake_unsafe_struct._properties = lambda: [SafeToastProp("ErrorStruct", "StructProperty")]

        def fake_clear():
            self.clear_calls.append(True)

        self.ps = SimpleNamespace(
            SetPrototypeToastMessage=fake_toast,
            ClearPrototypeToastMessage=fake_clear,
        )
        self.pc = SimpleNamespace(
            DisplayHUDErrorNotification=fake_unsafe_struct,
            ClientMessage=fake_toast,
        )

        def _make_graph(name, active_idx):
            nodes = [SimpleNamespace(bIsActivated=(i == active_idx), bIsUnlocked=True, ActivationLevel=0) for i in range(5)]
            g = SimpleNamespace(ProgressGraphDef=SimpleNamespace(_name=name, GraphType=1), nodes=nodes, Groups=[object()])
            def act(group, idx, on, lvl):
                if on:
                    for i in range(3 if "action" in name.lower() else 5):
                        nodes[i].bIsActivated = False
                nodes[idx].bIsActivated = bool(on)
            g.Server_ActivateNodeInGroup = act
            return g

        self.eq = {0: 1, 1: 2}
        self.bp = [
            {"handle": 1, "serial": "@UgA", "serial_sha256": "shaA"},
            {"handle": 2, "serial": "@UgB", "serial_sha256": "shaB"},
            {"handle": 3, "serial": "@UgC", "serial_sha256": "shaC"},
        ]
        self.pawn = SimpleNamespace(
            GbxProgressionManager=SimpleNamespace(
                ProgressGraphs=[
                    _make_graph("progress_graph_exo_action_skills", 0),
                    _make_graph("progress_graph_exo_mods_auto_lock", 0),
                    _make_graph("progress_graph_exo_mods_buster", 0),
                ]
            ),
            Class=SimpleNamespace(Name="BPChar_ExoSoldier_C"),
        )
        fake_live = SimpleNamespace(
            _ACTIVE=True,
            GAME=SimpleNamespace(player_state=self.ps, refresh_containers=lambda: None),
            _runtime_pawn=lambda: self.pawn,
            _player_controller=lambda: self.pc,
            _runtime_loadout_capabilities=lambda: {"native_equip_swap": True, "reason": "ok"},
            _live_inventory_records=lambda: (
                [{"container": "BackpackItems", "idx": i, "instance_id": it["handle"], "occurrence": 0, **it} for i, it in enumerate(self.bp)],
                "e1",
            ),
            _runtime_loadout_snapshot=lambda: {
                "ok": True,
                "epoch": "e1",
                "player_state": self.ps,
                "active_weapon_slot": 0,
                "slots": [
                    {
                        "slot_index": idx,
                        "locked": False,
                        "source_handle": self.eq.get(idx, -1),
                        "backpack_index": (self.eq[idx] - 1) if idx in self.eq else None,
                        "instance_id": self.eq.get(idx),
                        "serial": next((x["serial"] for x in self.bp if x["handle"] == self.eq.get(idx)), ""),
                        "serial_sha256": next((x["serial_sha256"] for x in self.bp if x["handle"] == self.eq.get(idx)), ""),
                        "occurrence": 0,
                        "active": idx == 0,
                    }
                    for idx in range(9)
                ],
            },
            _runtime_native_equip_swap=lambda p: (
                self.eq.__setitem__(p["slot_index"], p["target_handle"]),
                {"ok": True, "submitted": True, "verified": True},
            )[1],
            _runtime_action=lambda name, p: (
                self.eq.pop(p["slot_index"], None) if name == "unequip_slot" else self.eq.__setitem__(p["slot_index"], next(it["handle"] for it in self.bp if it["serial_sha256"] == p["serial_sha256"])),
                {"ok": True},
            )[1],
            _native_equip_verification=lambda s, h, sha, iid, ep, ps: (self.eq.get(s) == h, {}),
        )
        sys.modules["bl4_live"] = fake_live

        import loadout_switcher
        loadout_switcher.overlay._IS_WINDOWS = False
        self.mod_pkg = loadout_switcher
        self.profiles_mod = loadout_switcher.profiles
        self._orig_profiles_dir = self.profiles_mod.DEFAULT_PROFILES_DIR
        self.profiles_mod.DEFAULT_PROFILES_DIR = pathlib.Path(self._tmp.name)

    def tearDown(self) -> None:
        self.profiles_mod.DEFAULT_PROFILES_DIR = self._orig_profiles_dir
        self._tmp.cleanup()
        for k in list(sys.modules):
            if k == "loadout_switcher" or k.startswith("loadout_switcher."):
                sys.modules.pop(k, None)
        for k, v in self._saved_modules.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v

    def test_mod_menu_hotkeys_console_rename_and_hud_safety(self) -> None:
        mod = self.mod_pkg.MOD
        key_map = {kb.key: kb for kb in mod.keybinds if kb.key}
        self.assertEqual(set(key_map.keys()), {"F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F10"})

        # Enable mod
        mod.on_enable()

        # Save current build into slot 1 via save button
        save_btn = next(opt for opt in mod.options if opt.identifier == "save_selected")
        save_btn.on_press(save_btn)
        self.assertIn("* Пресет 1", self.mod_pkg._apply_selected_btn.display_name)
        self.assertTrue(len(self.toast_calls) >= 1)

        # Rename via interactive console button cleanly quits console_mod_menu BEFORE capturing line
        rename_btn = next(opt for opt in mod.options if opt.identifier == "rename_selected_console")
        rename_btn.on_press(rename_btn)
        self.assertEqual(len(self.fakes["_quits"]), 1)
        kind, quits_before, cb = self.fakes["_captured"][-1]
        self.assertEqual(kind, "capture")
        self.assertEqual(quits_before, 1)
        cb("Снайпер Рафа")
        self.assertIn("Снайпер Рафа", self.mod_pkg._apply_selected_btn.display_name)
        self.assertEqual(self.mod_pkg.overlay._CONTROLLER._text, "F1 — Снайпер Рафа")

        # Swap live item and switch action skill, then press F1 to restore slot 1!
        self.eq[0] = 3
        self.pawn.GbxProgressionManager.ProgressGraphs[0].Server_ActivateNodeInGroup(0, 1, True, 0)
        key_map["F1"].callback()
        self.assertEqual(self.eq[0], 1)
        self.assertTrue(self.pawn.GbxProgressionManager.ProgressGraphs[0].nodes[0].bIsActivated)

        # Pressing F2 on empty slot 2 auto-saves current build, then F2 restores it after change
        self.assertIsNone(self.profiles_mod.get_preset("exo_soldier", "2"))
        key_map["F2"].callback()
        self.assertIsNotNone(self.profiles_mod.get_preset("exo_soldier", "2"))
        self.eq[0] = 3
        key_map["F2"].callback()
        self.assertEqual(self.eq[0], 1)

        # Pressing F5 saves current build directly into current active slot (slot 2!)
        self.eq[0] = 3
        key_map["F5"].callback()
        saved_slot2 = self.profiles_mod.get_preset("exo_soldier", "2")
        self.assertEqual(saved_slot2["equipment"]["0"]["serial"], "@UgC")
        self.assertEqual(self.mod_pkg.overlay._CONTROLLER._text, "F2 — Пресет 2")

        # F6 shows preset names in HUD toast and full breakdown in console logs;
        # F7 toggles overlay; F8 triggers rename capture for current slot (slot 2)
        self.fakes["_logs"].clear()
        key_map["F6"].callback()
        hud_msg = self.toast_calls[-1]["Message"]
        self.assertIn("Пресеты:", hud_msg)
        self.assertIn("F1: Снайпер Рафа", hud_msg)
        self.assertIn("*F2: Пресет 2", hud_msg)
        self.assertNotIn("Оружие 1", hud_msg)
        badge_flash = self.mod_pkg.overlay._CONTROLLER._snapshot()[1]
        self.assertIn("F1: Снайпер Рафа\n*F2: Пресет 2", badge_flash)
        logged_text = "\n".join(msg for _lvl, msg in self.fakes["_logs"])
        self.assertIn("[F1]", logged_text)
        self.assertIn("Оружие 1", logged_text)

        key_map["F7"].callback()
        self.assertFalse(self.mod_pkg.overlay._CONTROLLER._enabled)
        key_map["F7"].callback()
        self.assertTrue(self.mod_pkg.overlay._CONTROLLER._enabled)
        self.assertEqual((self.mod_pkg.overlay._CONTROLLER._pos_x, self.mod_pkg.overlay._CONTROLLER._pos_y), (0, 0))
        x_opt = next(opt for opt in mod.options if opt.identifier == "overlay_x")
        y_opt = next(opt for opt in mod.options if opt.identifier == "overlay_y")
        x_opt.value = 120
        x_opt.on_change_anytime(x_opt, 120)
        y_opt.value = 40
        y_opt.on_change_anytime(y_opt, 40)
        self.assertEqual((self.mod_pkg.overlay._CONTROLLER._pos_x, self.mod_pkg.overlay._CONTROLLER._pos_y), (120, 40))
        key_map["F8"].callback()
        _, _, cb_f8 = self.fakes["_captured"][-1]
        cb_f8("Боссы Рафа")
        self.assertEqual(self.mod_pkg.overlay._CONTROLLER._text, "F2 — Боссы Рафа")

        # When auto_save_empty_slot is disabled, pressing F3 on empty slot 3 does NOT save
        auto_opt = next(opt for opt in mod.options if opt.identifier == "auto_save_empty_slot")
        auto_opt.value = False
        key_map["F3"].callback()
        self.assertIsNone(self.profiles_mod.get_preset("exo_soldier", "3"))

        # Complex struct HUD method was rejected by probe & never called
        diag = self.mod_pkg.notify.diagnostic_status()
        self.assertIn("SimpleNamespace:SetPrototypeToastMessage", diag["probed_functions"])
        self.assertTrue(diag["probed_functions"]["SimpleNamespace:SetPrototypeToastMessage"]["safe"])

        # F10 logs hotkeys + console commands help
        self.fakes["_logs"].clear()
        key_map["F10"].callback()
        help_text = "\n".join(msg for _lvl, msg in self.fakes["_logs"])
        self.assertIn("[F1]", help_text)
        self.assertIn("[F10]", help_text)
        self.assertIn("ls_save", help_text)
        self.assertIn("ls_diag", help_text)

        # Run ls_diag & ls_list commands without error
        cmds = {c.cmd: c for c in mod.commands}
        cmds["ls_list"].callback(cmds["ls_list"].parser.parse_args([]))
        cmds["ls_diag"].callback(cmds["ls_diag"].parser.parse_args([]))


if __name__ == "__main__":
    unittest.main()
