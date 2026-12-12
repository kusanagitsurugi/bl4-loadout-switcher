# Loadout Switcher for Borderlands 4

[Русская версия](README.md)

Save up to **4 full build presets** per character and control everything with **`F1`–`F8`**, the console mod menu, or SDK commands.

## Features
- **Full Loadout Presets:** All 9 equipment slots (4 weapons, Shield, Ordnance/Grenade, Repkit, Enhancement, Class Mod) + Action Skill and Augment.
- **Safe Skill Switching:** If your Action Skill (ult) is currently active, all equipment still swaps while Action Skill and Augment changes are safely skipped with a notification. Passive skill points are never reset or spent.
- **Smart Backpack Lookup:** Items are matched strictly inside `BackpackItems` by serial/SHA-256. Missing or locked items skip only their own slot with a notification while all remaining slots are applied. Supports cross-slot swaps (`Weapon 1 <-> Weapon 2`), empty slots, and duplicate serials.
- **Per-Character Profiles:** Presets are saved in `sdk_mods/loadout_switcher/profiles/<character>.json` (separate files for Rafa, Amon, Vex, Harlowe, Loveless, and C4SH). Original game save files are never modified.
- **Bilingual Display (RU + EN):** All item, slot, and skill names are shown in Russian with original English names in parentheses.

## Requirements
1. **Borderlands 4 PythonSDK (`oak2-sdk.zip`)** (`mods_base`, `console_mod_menu`, `keybinds`) — https://github.com/bl-sdk/oak2-mod-manager/releases/tag/v0.3
2. **BL4 Live (`bl4_live`, `v0.10.31+`)** — https://github.com/superexboom/Borderlands4-SaveEditor/releases *(from Borderlands 4 Save Editor by SuperExboom; you do NOT need to run the Save Editor itself — only the `bl4_live` mod folder is required)*

## Installation

### Step 1 — Install the Borderlands 4 PythonSDK
1. Open the official Oak2 Mod Manager SDK release page: https://github.com/bl-sdk/oak2-mod-manager/releases/tag/v0.3
2. Under **Assets**, download **`oak2-sdk.zip`** *(do not download the GitHub source-code archives)*.
3. Locate the Borderlands 4 installation root — the folder that directly contains `Borderlands4.exe` (e.g. `...\SteamLibrary\steamapps\common\Borderlands 4\`).
4. Extract `oak2-sdk.zip` directly into that **game root** and allow Windows to merge `OakGame` and `sdk_mods`. **Do not** extract `oak2-sdk.zip` into `sdk_mods`.
5. Verify these files exist:
   - `Borderlands 4\OakGame\Binaries\Win64\dsound.dll`
   - `Borderlands 4\OakGame\Binaries\Win64\Plugins\unrealsdk.dll`
   - `Borderlands 4\sdk_mods\__main__.py`
   - `Borderlands 4\sdk_mods\mods_base.sdkmod`

### Step 2 — Install BL4 Live (`bl4_live`)
1. Download **`BL4Live-v*.zip`** from https://github.com/superexboom/Borderlands4-SaveEditor/releases and extract it.
2. Copy the `bl4_live` folder into `Borderlands 4\sdk_mods\`.
3. Verify `__init__.py` is directly inside `bl4_live` (keep the folder name exact):
   - Correct: `Borderlands 4\sdk_mods\bl4_live\__init__.py`
   - Incorrect: `Borderlands 4\sdk_mods\BL4Live-v0.10.31\bl4_live\__init__.py` or `Borderlands 4\sdk_mods\bl4_live\bl4_live\__init__.py`

### Step 3 — Install Loadout Switcher
1. Download `loadout_switcher-0.2.0-alpha.zip` and extract the `loadout_switcher` folder into `Borderlands 4\sdk_mods\`.
2. Verify there is no extra nested folder:
   - Correct: `Borderlands 4\sdk_mods\loadout_switcher\__init__.py` *(along with `catalog.py`, `notify.py`, `overlay.py`, `profiles.py`, `skills.py`, `swapper.py`, and `data\catalog.json`)*
   - Incorrect: `Borderlands 4\sdk_mods\loadout_switcher\loadout_switcher\__init__.py`
3. Launch the game — the mod is enabled automatically.

## How to Use

### Quick Start: Saving a Build In-Game

**Method 1 — via console (fastest):**
1. Equip your desired gear (all 9 slots) and select your Action Skill and Augment in-game.
2. Press **`~`** (tilde, left of `1` above `Tab`) to open the SDK console.
3. Run a save command, for example:
   - `ls_save 1` — saves your current build into slot `1` (bound to **`F1`**);
   - `ls_save 1 Bosses` — saves into slot `1` and sets a custom name immediately.
4. Press `Enter`, then press **`~`** again to close the console. Repeat for slots `2`–`4` (`F2`–`F4`).

**Method 2 — via the console mod menu (`console_mod_menu`):**
1. Press **`~`**, type **`mods`**, and press `Enter`.
2. Select **`Переключатель лодаутов (Loadout Switcher)`** by its number.
3. Pick a slot number in **Selected Slot** and press **Save to Selected** (or open **All Preset Slots 1–8** -> your slot -> **Save Current Build Here**).
4. Type **`q`** to exit the `mods` menu and press **`~`** to close the console.

### Hotkeys (Default)
- **`F1` – `F4`** — switch to preset `1`–`4`. If the slot is **empty**, pressing the hotkey automatically saves your current build into it (you can disable **Auto-save Empty Slot** in `mods`).
- **`F5`** — **Save to Current Slot**: saves/overwrites the currently active slot (`1`–`4`) directly during gameplay.
- **`F6`** — **Preset List**: shows a compact list of `F1`–`F4` preset names in-game and prints every preset with its full breakdown (gear, Action Skill, Augment) to the SDK console.
- **`F7`** — **Toggle Corner Badge**: show or hide the active loadout badge on screen.
- **`F8`** — **Rename Current Slot**: starts renaming the current slot (open the **`~`** console right after and type the new name).
- **`F10`** — **Help**: prints all mod hotkeys and console commands to the SDK console (`~`).

*(All keys can be rebound in `mods` -> `Keybinds`.)*

### Console Mod Menu (`console_mod_menu`)
Mod settings are accessed via **`console_mod_menu`**:
1. Open the SDK console with **`~`**.
2. Type **`mods`** and press `Enter`.
3. Select **`Переключатель лодаутов (Loadout Switcher)`** by number:
   - **Slot (1–4):** Pick target slot.
   - **Apply slot N:** Shows slot status/name and applies it.
   - **Save here:** Saves current gear, Action Skill, and Augment to the selected slot.
   - **Rename / Delete / Inspect in log:** Manage the selected slot.
   - **Auto-save Empty Slot:** Toggle saving automatically when pressing `F1`–`F4` on an empty slot.
   - **Active Loadout Badge:** Displays the active preset (`F1 — Name`) in the top-left corner in Borderless/Windowed mode. Position can be adjusted via **Плашка: X / Y** (`overlay_x` / `overlay_y`, default `0, 0`).

### SDK Console Commands
*(Run in the **`~`** console outside the `mods` menu — if `mods` is open, type `q` first.)*
- `ls_save [1..4] [name]` — save current build into a slot.
- `ls_load <1..4>` — load preset from a slot.
- `ls_rename <1..4> <new name>` — rename a preset.
- `ls_delete <1..4>` — delete a preset.
- `ls_list` — list all presets for the active character.
- `ls_diag` — print diagnostics for `bl4_live`, active character, skills, and HUD notifications.
- `rlm loadout_switcher` — reload the mod without restarting the game.

## Credits
- **Loadout Switcher Author:** **kusanagitsurugi** (version `0.2.0-alpha`)
- **pyunrealsdk / mods_base / console_mod_menu / keybinds** — `bl-sdk` (`github.com/bl-sdk`)
- **BL4 Live (`bl4_live`) & Borderlands 4 Save Editor** — **SuperExboom** (used as a runtime dependency for native equip swapping and as the source for skill graphs & item localization data)
- **bl4** (`github.com/monokrome/bl4`, BSD-2-Clause) — **bl4 Contributors** (item category manifest and save/SDK structure research)
