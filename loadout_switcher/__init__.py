"""Borderlands 4 Loadout Switcher mod (full equipment + Action Skill + Augment presets).

Built on ``mods_base``, ``keybinds``, and ``console_mod_menu``,
and reuses ``bl4_live`` native inventory & equip-swap primitives without
modifying ``bl4_live`` or original save files.
"""

from __future__ import annotations

import importlib
import sys
import time
from typing import Any

from mods_base import (
    BoolOption,
    ButtonOption,
    CoopSupport,
    EInputEvent,
    Game,
    SliderOption,
    SpinnerOption,
    build_mod,
    capture_next_console_line,
    command,
    hook,
    keybind,
)
from unrealsdk.hooks import Type

_IS_RELOAD = f"{__name__}.overlay" in sys.modules
from . import catalog, notify, overlay, profiles, skills, swapper

if _IS_RELOAD:
    for _sub in (catalog, notify, overlay, profiles, skills, swapper):
        importlib.reload(_sub)

MOD_NAME = "Переключатель лодаутов (Loadout Switcher)"
MOD_AUTHOR = "kusanagitsurugi"
MOD_VERSION = "0.2.0-alpha"

_DEFAULT_KEYS: dict[str, str | None] = {
    "1": "F1",
    "2": "F2",
    "3": "F3",
    "4": "F4",
}

_CHAR_CHECK_INTERVAL = 1.0
_last_char_check_at: float = 0.0
_cached_char_key: str | None = None
_cached_player_state_id: int | None = None


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def _bl4_live():
    return sys.modules.get("bl4_live")


def _active_pawn():
    live = _bl4_live()
    if live is None or not hasattr(live, "_runtime_pawn"):
        return None
    return _safe(lambda: live._runtime_pawn())


def _resolve_active_character_key() -> str | None:
    global _cached_char_key, _cached_player_state_id
    pawn = _active_pawn()
    if pawn is not None:
        detected = skills.detect_character_class(pawn)
        if detected:
            _cached_char_key = detected
            return detected
    return _cached_char_key


def _quit_console_menu_if_open() -> bool:
    """Exit console_mod_menu cleanly before calling capture_next_console_line."""
    cmm_screens = sys.modules.get("console_mod_menu.screens")
    if cmm_screens is None:
        return False
    stack = _safe(lambda: getattr(cmm_screens, "screen_stack", None))
    quit_fn = _safe(lambda: getattr(cmm_screens, "quit_interactive_menu", None))
    if stack and callable(quit_fn):
        _safe(lambda: quit_fn(False))
        return True
    return False


def _save_slot(slot_id: str, custom_name: str | None = None) -> bool:
    slot = profiles.normalize_slot(slot_id)
    captured = swapper.capture_live_loadout()
    if not captured.get("ok"):
        notify.notify(str(captured.get("error") or "Ошибка захвата билда"), level="warning")
        return False

    char_key = str(captured["character_class"])
    existing = profiles.get_preset(char_key, slot)
    chosen_name = custom_name or (existing.get("name") if existing else profiles.default_preset_name(slot))
    payload = profiles.build_preset_payload(
        slot=slot,
        character_key=char_key,
        equipment_slots=captured["equipment_slots"],
        skill_snapshot=captured.get("skill"),
        name=chosen_name,
    )
    saved = profiles.upsert_preset(
        char_key,
        slot,
        payload,
        preserve_existing_name=custom_name is None,
        make_active=True,
    )
    _active_slot_option.value = slot
    _refresh_menu_labels(char_key)
    eq_count = sum(1 for v in saved["equipment"].values() if v and v.get("serial"))
    sk = saved.get("skill") or {}
    as_text = (
        catalog.format_action_skill(char_key, int(sk["action_skill_index"]))
        if sk.get("action_skill_index") is not None
        else "—"
    )
    notify.notify(
        f"Сохранён «{saved['name']}» в слот {slot} [{catalog.format_class_name(char_key)}]: "
        f"{eq_count}/9 слотов, {as_text}"
    )
    return True


def _apply_slot(slot_id: str) -> bool:
    slot = profiles.normalize_slot(slot_id)
    pawn = _active_pawn()
    if pawn is None:
        return False

    char_key = _resolve_active_character_key()
    if not char_key:
        notify.notify("Не удалось определить класс персонажа (Character class unknown)", level="warning")
        return False

    preset = profiles.get_preset(char_key, slot)
    if preset is None:
        notify.notify(
            f"Слот {slot} пуст для {catalog.format_class_name(char_key)} — "
            f"сохраните билд в меню или командой ls_save {slot} (Slot {slot} is empty)",
            level="warning",
        )
        return False

    def _on_done(result: dict[str, Any]) -> None:
        if result.get("applied") or result.get("already_ok") or (result.get("skill") or {}).get("ok"):
            profiles.set_active_slot(char_key, slot)
            _active_slot_option.value = slot
        _refresh_menu_labels(char_key)

    res = swapper.apply_preset(preset, slot_id=slot, on_complete=_on_done)
    return bool(res.get("ok"))


def _rename_slot(slot_id: str, new_name: str) -> bool:
    slot = profiles.normalize_slot(slot_id)
    char_key = _resolve_active_character_key()
    if not char_key:
        notify.notify("Переименование доступно в игре или после выбора персонажа (No active character)", level="warning")
        return False
    ok, msg = profiles.rename_preset(char_key, slot, new_name)
    if not ok:
        notify.notify(msg, level="warning")
        return False
    _refresh_menu_labels(char_key)
    notify.notify(f"Слот {slot} переименован в «{msg}» (Slot {slot} renamed to '{msg}')")
    return True


def _delete_slot(slot_id: str) -> bool:
    slot = profiles.normalize_slot(slot_id)
    char_key = _resolve_active_character_key()
    if not char_key:
        notify.notify("Сначала загрузите персонажа в игру (Must be in game)", level="warning")
        return False
    if not profiles.delete_preset(char_key, slot):
        notify.notify(f"Слот {slot} уже пуст (Slot {slot} is already empty)", level="warning")
        return False
    _refresh_menu_labels(char_key)
    notify.notify(f"Пресет в слоте {slot} удалён (Preset {slot} deleted)")
    return True


def _inspect_slot(slot_id: str) -> None:
    slot = profiles.normalize_slot(slot_id)
    char_key = _resolve_active_character_key()
    if not char_key:
        notify.notify("Персонаж не определён — зайдите в мир (Character not detected)", level="warning")
        return
    preset = profiles.get_preset(char_key, slot)
    lines = profiles.summarize_preset_lines(preset)
    for line in lines:
        notify.log_info(line)
    title = preset.get("name") if preset else f"Слот {slot}"
    notify.notify(f"Состав пресета «{title}» выведен в консоль SDK (Details logged)")


def _begin_console_rename(slot_id: str) -> None:
    slot = profiles.normalize_slot(slot_id)
    char_key = _resolve_active_character_key()
    if not char_key:
        notify.notify("Сначала загрузите персонажа в игру (Must be in game)", level="warning")
        return
    if profiles.get_preset(char_key, slot) is None:
        notify.notify(f"Слот {slot} пуст — сначала сохраните пресет (Slot {slot} is empty)", level="warning")
        return

    _quit_console_menu_if_open()
    msg = (
        f"Переименование слота {slot}: откройте консоль (~ / ё) и введите новое имя "
        f"(или 'cancel' для отмены)"
    )
    notify.notify(msg)

    def _on_line(line: str) -> None:
        cleaned = str(line or "").strip()
        if not cleaned or cleaned.casefold() in {"cancel", "отмена"}:
            notify.notify("Переименование отменено (Rename cancelled)")
            return
        _rename_slot(slot, cleaned)

    capture_next_console_line(_on_line)


def _apply_slot_hotkey(slot_id: str):
    """Create an in-game keybind handler for slot ``slot_id``."""

    def _callback() -> None:
        if _active_pawn() is None:
            return
        if _auto_save_empty_option.value:
            char_key = _resolve_active_character_key()
            if char_key and profiles.get_preset(char_key, slot_id) is None:
                _save_slot(slot_id)
                return
        _apply_slot(slot_id)

    return _callback


def _save_selected_hotkey() -> None:
    if _active_pawn() is None:
        return
    _save_slot(_active_slot_option.value)


def _show_presets_list(*, show_hud: bool = False) -> None:
    """Log every preset slot with its full breakdown and optionally show names on HUD."""
    char_key = _resolve_active_character_key()
    if not char_key:
        msg = "Класс персонажа не определён — войдите в мир (No active character)"
        if show_hud:
            notify.notify(msg, level="warning")
        else:
            notify.log_info(msg)
        return

    rows = profiles.list_preset_slots(char_key)
    notify.log_info(f"=== Пресеты: {catalog.format_class_name(char_key)} -> {profiles.profile_path(char_key)} ===")
    for row in rows:
        mark = "*" if row["active"] else " "
        if row["exists"]:
            lines = profiles.summarize_preset_lines(row["preset"])
            notify.log_info(f"  {mark}[F{row['slot']}] {lines[0]}")
            for detail in lines[1:]:
                notify.log_info(f"    {detail}")
        else:
            notify.log_info(f"  {mark}[F{row['slot']}] Пусто (Empty)")

    if show_hud:
        hud_parts = [
            f"{'*' if r['active'] else ''}F{r['slot']}: {r['name'] if r['exists'] else '—'}"
            for r in rows
        ]
        overlay.flash_badge("\n".join(hud_parts), duration=5.0)
        notify.notify("Пресеты: " + " | ".join(hud_parts))


def _list_presets_hotkey() -> None:
    if _active_pawn() is None:
        return
    _show_presets_list(show_hud=True)


def _toggle_overlay_hotkey() -> None:
    if _active_pawn() is None:
        return
    new_val = not bool(_show_overlay_option.value)
    _show_overlay_option.value = new_val
    _sync_overlay(_resolve_active_character_key(), enabled=new_val)
    state_ru = "включена" if new_val else "скрыта"
    notify.notify(f"Плашка лодаута {state_ru} (Overlay {'on' if new_val else 'off'})")


def _rename_current_hotkey() -> None:
    if _active_pawn() is None:
        return
    _begin_console_rename(_active_slot_option.value)


def _show_hotkeys_hotkey() -> None:
    notify.log_info("=== Справка (Loadout Switcher) ===")
    notify.log_info("Горячие клавиши:")
    for kb in _KEYBINDS:
        key_name = getattr(kb, "key", None) or "(не назначено)"
        label = getattr(kb, "display_name", None) or getattr(kb, "identifier", "")
        notify.log_info(f"  [{key_name}] {label}")
    notify.log_info("Консольные команды (~ / ё):")
    for cmd_obj in _COMMANDS:
        cmd_name = getattr(cmd_obj, "cmd", "")
        parser = getattr(cmd_obj, "parser", None)
        desc = getattr(parser, "description", "") or getattr(cmd_obj, "description", "")
        notify.log_info(f"  {cmd_name} — {desc}")
    overlay.flash_badge("Справка (хоткеи и команды) в консоли (~ / ё)", duration=3.0)
    notify.notify("Справка (хоткеи и команды) в консоли (~ / ё)")


def _make_keybinds():
    binds = []
    for slot_id in profiles.PRESET_SLOT_IDS:
        default_key = _DEFAULT_KEYS[slot_id]
        binds.append(
            keybind(
                f"loadout_slot_{slot_id}",
                default_key,
                _apply_slot_hotkey(slot_id),
                display_name=f"Пресет {slot_id}",
                description=f"Применить (или сохранить, если пуст) пресет #{slot_id}.",
                event_filter=EInputEvent.IE_Pressed,
            )
        )
    binds.append(
        keybind(
            "save_selected_loadout",
            "F5",
            _save_selected_hotkey,
            display_name="Сохранить в текущий слот",
            description="Записать текущий билд в текущий активный/выбранный слот (по умолчанию F5).",
            event_filter=EInputEvent.IE_Pressed,
        )
    )
    binds.append(
        keybind(
            "list_presets",
            "F6",
            _list_presets_hotkey,
            display_name="Список пресетов",
            description="Показать названия пресетов в игре и подробную раскладку каждого слота в консоли (по умолчанию F6).",
            event_filter=EInputEvent.IE_Pressed,
        )
    )
    binds.append(
        keybind(
            "toggle_overlay",
            "F7",
            _toggle_overlay_hotkey,
            display_name="Показать/скрыть плашку",
            description="Включить или выключить плашку активного билда на экране (по умолчанию F7).",
            event_filter=EInputEvent.IE_Pressed,
        )
    )
    binds.append(
        keybind(
            "rename_current_loadout",
            "F8",
            _rename_current_hotkey,
            display_name="Переименовать текущий слот",
            description="Начать переименование текущего слота — затем откройте консоль (~) и введите имя (по умолчанию F8).",
            event_filter=EInputEvent.IE_Pressed,
        )
    )
    binds.append(
        keybind(
            "show_help",
            "F10",
            _show_hotkeys_hotkey,
            display_name="Справка (хоткеи и команды)",
            description="Вывести в консоль SDK все горячие клавиши и консольные команды мода (по умолчанию F10).",
            event_filter=EInputEvent.IE_Pressed,
        )
    )
    return binds


_active_slot_option = SpinnerOption(
    "selected_slot",
    "1",
    list(profiles.PRESET_SLOT_IDS),
    wrap_enabled=True,
    display_name="Слот (1–4)",
    description="Номер слота (1–4) для кнопок ниже, F5 и F8.",
    on_change_while_enabled=lambda _opt, _val: _refresh_menu_labels(_resolve_active_character_key()),
)

_apply_selected_btn = ButtonOption(
    "apply_selected",
    display_name="Применить пресет",
    description="Надеть сохранённый билд из выбранного слота.",
    on_press=lambda _opt: _apply_slot(_active_slot_option.value),
)

_save_selected_btn = ButtonOption(
    "save_selected",
    display_name="Сохранить сюда",
    description="Сохранить текущую экипировку (9 слотов), навык и аугмент в выбранный слот.",
    on_press=lambda _opt: _save_slot(_active_slot_option.value),
)

_auto_save_empty_option = BoolOption(
    "auto_save_empty_slot",
    True,
    display_name="Автосохранение в пустой слот",
    description="При нажатии клавиши пустого слота (F1–F4) сразу сохранить в него текущий билд.",
)

_show_overlay_option = BoolOption(
    "show_overlay",
    True,
    display_name="Плашка текущего билда",
    description="Показывать активный пресет (например: F1 — Основной) в верхнем левом углу или по заданным координатам. Работает в Borderless/Windowed.",
    on_change_anytime=lambda _opt, val: _sync_overlay(_resolve_active_character_key(), enabled=bool(val)),
)

_overlay_x_option = SliderOption(
    "overlay_x",
    0,
    0,
    3840,
    10,
    True,
    display_name="Плашка: X (слева, px)",
    description="Горизонтальный отступ плашки от левого края окна игры (по умолчанию 0 — верхний левый угол).",
    on_change_anytime=lambda _opt, val: _sync_overlay(_resolve_active_character_key(), pos_x=int(val)),
)

_overlay_y_option = SliderOption(
    "overlay_y",
    0,
    0,
    2160,
    10,
    True,
    display_name="Плашка: Y (сверху, px)",
    description="Вертикальный отступ плашки от верхнего края окна игры (по умолчанию 0 — верхний левый угол).",
    on_change_anytime=lambda _opt, val: _sync_overlay(_resolve_active_character_key(), pos_y=int(val)),
)


def _build_options():
    return [
        _active_slot_option,
        _apply_selected_btn,
        _save_selected_btn,
        ButtonOption(
            "rename_selected_console",
            display_name="Переименовать",
            description="Закрывает меню и ждёт новое имя слота в следующей строке консоли (или команда ls_rename).",
            on_press=lambda _opt: _begin_console_rename(_active_slot_option.value),
        ),
        ButtonOption(
            "delete_selected",
            display_name="Удалить",
            description="Очистить выбранный слот.",
            on_press=lambda _opt: _delete_slot(_active_slot_option.value),
        ),
        ButtonOption(
            "inspect_selected",
            display_name="Показать состав в логе",
            description="Вывести список предметов и навыков выбранного слота в консоль.",
            on_press=lambda _opt: _inspect_slot(_active_slot_option.value),
        ),
        _auto_save_empty_option,
        _show_overlay_option,
        _overlay_x_option,
        _overlay_y_option,
    ]


def _slot_key_label(slot_id: str) -> str:
    target_id = f"loadout_slot_{slot_id}"
    for kb in _KEYBINDS:
        if getattr(kb, "identifier", None) == target_id and getattr(kb, "key", None):
            return str(kb.key)
    return f"Слот {slot_id}"


def _sync_overlay(
    char_key: str | None,
    *,
    enabled: bool | None = None,
    pos_x: int | None = None,
    pos_y: int | None = None,
) -> None:
    is_enabled = _show_overlay_option.value if enabled is None else bool(enabled)
    x = int(_overlay_x_option.value if pos_x is None else pos_x)
    y = int(_overlay_y_option.value if pos_y is None else pos_y)
    if not char_key or not is_enabled:
        overlay.update_badge("", enabled=is_enabled, pos_x=x, pos_y=y)
        return
    profile = profiles.load_profile(char_key)
    active = profile.get("active_slot")
    preset = profile.get("presets", {}).get(active) if active else None
    if not isinstance(preset, dict):
        overlay.update_badge("", enabled=is_enabled, pos_x=x, pos_y=y)
        return
    key_prefix = _slot_key_label(str(active))
    name = str(preset.get("name") or f"Пресет {active}")
    overlay.update_badge(f"{key_prefix} — {name}", enabled=is_enabled, pos_x=x, pos_y=y)


def _refresh_menu_labels(char_key: str | None) -> None:
    _sync_overlay(char_key)
    slot_id = _active_slot_option.value
    if not char_key:
        _apply_selected_btn.display_name = f"Применить слот {slot_id}"
        return

    preset = profiles.get_preset(char_key, slot_id)
    if preset is None:
        _apply_selected_btn.display_name = f"Применить слот {slot_id}: (пусто)"
        return
    profile = profiles.load_profile(char_key)
    mark = "* " if profile.get("active_slot") == slot_id else ""
    _apply_selected_btn.display_name = f"Применить слот {slot_id}: {mark}{preset.get('name', slot_id)}"


def _on_camera_tick(*_args: Any, **_kwargs: Any) -> None:
    global _last_char_check_at, _cached_player_state_id, _cached_char_key
    swapper.tick()

    now = time.monotonic()
    if now - _last_char_check_at < _CHAR_CHECK_INTERVAL:
        return
    _last_char_check_at = now

    live = _bl4_live()
    ps = _safe(lambda: live.GAME.player_state) if live is not None and hasattr(live, "GAME") else None
    ps_id = id(ps) if ps is not None else None
    if ps_id != _cached_player_state_id:
        _cached_player_state_id = ps_id
        _cached_char_key = skills.detect_character_class(_active_pawn()) if ps is not None else None
        _refresh_menu_labels(_cached_char_key)


_HOOKS = [
    hook("/Script/Engine.CameraModifier:BlueprintModifyCamera", Type.POST)(_on_camera_tick),
]


def _make_commands():
    @command("ls_load", description="Load preset slot 1..4 (Загрузить пресет 1..4)")
    def _cmd_load(args) -> None:
        try:
            _apply_slot(args.slot)
        except ValueError as exc:
            notify.notify(str(exc), level="warning")

    _cmd_load.add_argument("slot", help="Preset slot 1..4")

    @command("ls_save", description="Save current build to preset slot 1..4 (Сохранить билд)")
    def _cmd_save(args) -> None:
        slot = args.slot or _active_slot_option.value
        name = " ".join(args.name).strip() if getattr(args, "name", None) else None
        try:
            _save_slot(slot, custom_name=name or None)
        except ValueError as exc:
            notify.notify(str(exc), level="warning")

    _cmd_save.add_argument("slot", nargs="?", default=None, help="Preset slot 1..4")
    _cmd_save.add_argument("name", nargs="*", help="Optional custom preset name")

    @command("ls_rename", description="Rename preset slot 1..4 (Переименовать пресет)")
    def _cmd_rename(args) -> None:
        new_name = " ".join(args.name).strip()
        try:
            _rename_slot(args.slot, new_name)
        except ValueError as exc:
            notify.notify(str(exc), level="warning")

    _cmd_rename.add_argument("slot", help="Preset slot 1..4")
    _cmd_rename.add_argument("name", nargs="+", help="New preset name")

    @command("ls_delete", description="Delete preset slot 1..4 (Удалить пресет)")
    def _cmd_delete(args) -> None:
        try:
            _delete_slot(args.slot)
        except ValueError as exc:
            notify.notify(str(exc), level="warning")

    _cmd_delete.add_argument("slot", help="Preset slot 1..4")

    @command("ls_list", description="List saved presets for active character (Список пресетов)")
    def _cmd_list(_args) -> None:
        _show_presets_list(show_hud=False)

    @command("ls_diag", description="Show loadout_switcher and bl4_live diagnostic status")
    def _cmd_diag(_args) -> None:
        live = _bl4_live()
        pawn = _active_pawn()
        char_key = skills.detect_character_class(pawn) if pawn is not None else None
        caps = _safe(lambda: live._runtime_loadout_capabilities(), {}) if live and hasattr(live, "_runtime_loadout_capabilities") else {}
        ult_active, ult_reason = skills.is_action_skill_active(pawn) if pawn is not None else (False, "no pawn")
        cur_skills = skills.read_current_skill_loadout(pawn) if pawn is not None else {}
        bl4_enabled = swapper._is_bl4_live_enabled(live) if live is not None else False
        notify.log_info(f"bl4_live loaded={live is not None} enabled={bl4_enabled}")
        notify.log_info(f"capabilities={caps}")
        notify.log_info(f"character={catalog.format_class_name(char_key or '')} ult_active={ult_active} ({ult_reason})")
        notify.log_info(f"current_skills={cur_skills}")
        notify.log_info(f"hud={notify.diagnostic_status()}")

    return [_cmd_load, _cmd_save, _cmd_rename, _cmd_delete, _cmd_list, _cmd_diag]


def _on_enable() -> None:
    swapper.reset_state()
    notify.clear_toast_now()
    _refresh_menu_labels(_resolve_active_character_key())
    notify.log_info(f"Мод включён (v{MOD_VERSION}) — горячие клавиши F1–F4 готовы")


def _on_disable() -> None:
    swapper.reset_state()
    notify.clear_toast_now()
    overlay.stop()
    notify.log_info("Мод отключён (Disabled)")


_KEYBINDS = _make_keybinds()
_OPTIONS = _build_options()
_COMMANDS = _make_commands()

MOD = build_mod(
    name=MOD_NAME,
    author=MOD_AUTHOR,
    description=(
        "Быстрое переключение полных лодаутов по клавишам F1–F4 и из меню: "
        "все 9 слотов экипировки + активный навык (Action Skill) и аугмент (Augment) "
        "с раздельными профилями персонажей."
    ),
    version=MOD_VERSION,
    supported_games=Game.BL4,
    coop_support=CoopSupport.HostOnly,
    keybinds=_KEYBINDS,
    options=_OPTIONS,
    hooks=_HOOKS,
    commands=_COMMANDS,
    on_enable=_on_enable,
    on_disable=_on_disable,
)

if callable(getattr(MOD, "enable", None)):
    MOD.enable()
