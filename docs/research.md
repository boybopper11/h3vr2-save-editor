# Game facts for the save editor (research spike, 2026-11-23)

This file records the game facts that the save editor depends on, with the evidence for each. It holds **formulas, field names, field offsets and method addresses only**, and no decompiled code bodies. The decompile is RUST's code and stays local.

Anything not confirmed is marked **UNCONFIRMED**, together with what was tried.

## Sources and which build each fact comes from

| Source | What it is | Build |
|---|---|---|
| `dump.cs` | Il2CppDumper output: class layouts, field offsets, method RVAs | `libil2cpp.so` sha256 `d211b0ae…0e4d`, the h3vr2mod extraction from 2026-11-17 (an older build) |
| `all_game.c` | Interim Ghidra decompile of game methods from the same binary. Ghidra VA = dump RVA + 0x100000 | same as `dump.cs` |
| Core data | First UnityFS bundle in `footlong.base.hdog`, read with `cheatmod.gamedata.load_core`. It has 8,377 MonoBehaviours, 845 `ItemDef`s and 628 `ItemSpawnerDef`s | older OBB, about 20261116 |
| Current binary | `lib/arm64-v8a/libil2cpp.so` from the APK pulled off the headset on 2026-11-23 (file dates 2026-11-20). sha256 `5267ebad…e727` | the build the spec calls 20261119E |
| Save sample | Profile 0 backup `2026-11-23_141222`: `Inventory`, `VendOS`, `Flags`, `Experience` | 20261119E |

**Cross-build check.**
- The XP functions match the current binary byte for byte, apart from PC-relative addresses (details under Step 1).
- `ItemSpawner.ShouldItemBeAccessible`, `ItemSpawner.ShouldItemBeVisible` and `VendOS.get_UseResources` match the current binary instruction for instruction once ADRP, branch and load/store immediates are masked. Their new file offsets are 0x4F10804, 0x4F10320 and 0x4EF71A0.
- Because the load/store immediates were masked, that comparison can't detect a changed field offset. The field offsets quoted below come from the older dump.
- The data counts (628 spawner defs and so on) come from the older OBB. Task 4 rebuilds the catalog from whichever OBB it is given.

---

## Step 1: XP → level. FOUND

The player level is derived from XP in code. It isn't stored anywhere.

**Methods** (`Footlong.ExperienceManager`, TypeDefIndex 904; save component `ExperienceManager.ExperienceSaveData`, which keeps `Experience` at 0x28):

| Method | RVA |
|---|---|
| `static int GetCurrentLevel()` | 0x4CB01E0 |
| `static int GetLevelAndRemainder(int experience, out int experienceRemainder)` | 0x4CB0274 |
| `static int GetTotalExperienceForLevel(int level)` | 0x4CB025C |
| `static void AwardExperience(int exp)` | 0x4CAFD5C |
| `static int get_CurrentExperience()` | 0x4CAFCEC |

`GetCurrentLevel()` reads the save component's `Experience` field (+0x28) and passes it to `GetLevelAndRemainder`.

**Formula, from the instructions at those addresses:**

```
TotalExperienceForLevel(L) = 125 * L * (L - 1)     if L >= 2
                           = 0                     if L <= 1

Level(xp) = 1                                          if xp < 1   (remainder 0)
          = floor( float32( (sqrt(float32(xp*4) / 125.0 + 1.0) + 1.0) * 0.5 ) )   otherwise
Remainder(xp) = xp - TotalExperienceForLevel(Level(xp))
```

- The arithmetic is single-precision float, and `xp*4` is an int32 shift, `xp << 2`.
- Every step rounds to float32: the int-to-float conversion, the divide, each add, the square root and the multiply.
- The final conversion is a **floor** (`Mathf.FloorToInt`, compiled as `frintm` then `fcvtms`), not a C-style `(int)` truncation. For the positive values reached here the two agree, but floor is what the code does.
- For `xp < 1` the method returns level 1 with remainder 0; it does not run the formula.
- Reading the formula another way: going from level L to L+1 costs 250·L XP.

**Samples** (computed with the game's float32 path):

| XP | Level | Remainder |
|---|---|---|
| 0 | 1 | 0 |
| 249 | 1 | 249 |
| 250 | 2 | 0 |
| 1500 | 4 | 0 |
| **21382** (owner's save) | **13** | 1882 |
| 22750 | 14 | 0 |
| 100000 | 28 | 5500 |

Level thresholds: L2 = 250, L3 = 750, L4 = 1,500, L5 = 2,500, L10 = 11,250, L13 = 19,500, L14 = 22,750, L20 = 47,500.

**Safe ranges for Task 4:**
- **Set level N** writes `125·N·(N−1)`. That value maps back to exactly N through the game's float32 path for every **N ≤ 740**; the first failure is at N = 741.
- **Reading a level:**
  - For XP below 8,223,999 (level 256 and under), float32 and exact integer arithmetic agree at every level boundary.
  - Above that, float32 can report one level too high at XP = threshold − 1.
  - Use the float32 formula to match the game exactly, or cap at about level 250.
- **XP must stay below 2^29 (536,870,912).** Above that, `xp << 2` overflows int32, the square root gets a negative argument, and the result is garbage. A practical cap of level ≤ 740 (XP ≤ 68,357,500) is well inside this.

**Current-binary check:**
- The 24 bytes of `GetTotalExperienceForLevel` occur once in the current `libil2cpp.so`, at file offset 0x4CE1274.
- The 212 bytes of `GetLevelAndRemainder` follow immediately and are identical except for ADRP/LDR page offsets.
- They include the constant `125.0f` (`mov w8,#0x42fa0000`) and the same `scvtf / fdiv / fadd / fsqrt / fadd / fmul` sequence.

**Side effects of editing XP directly:**
- `AwardExperience` is the normal path. It is what pays out level-up rewards.
  - Each reward is a `LevelUpRewardsSO.LevelUpReward`: `level`, `lootGroup`, `credReward`, `meatReward`, `metalReward` and `mustardReward`.
  - Writing `Experience.json` skips `AwardExperience`, so **no resources or loot are granted** for levels gained by an edit.
- Level also gates spawner unlocks.
  - `ItemSpawner` keeps `_levelUpRewards` (+0xD0), `_lastLevel` (+0xD8) and `_levelUpRewardsItems` (+0x148, a `List<ItemDef>`).
  - `LevelUpRewardsSO.GetTotalItemsForLevel(int level)` exists at RVA 0x4D5DC0C.
  - So raising XP probably unlocks every level-reward item up to the new level in the spawner.
  - **UNCONFIRMED:** this is inferred from names and field types. `UpdateLevelUpRewards` (RVA 0x4ED6060) is badly decompiled in `all_game.c`.
- **UNCONFIRMED: where `LevelUpRewardsSO` lives.** No `LevelUpRewardsSO` class appears among the 8,377 MonoBehaviours of the core bundle. It is probably a scene or prefab asset.
  - What was tried: listing classes in the core bundle by script name.
  - Consequence: there is no reward table for the catalog, and it isn't needed.

---

## Step 2: Spawner unlocks (`VendOS.UploadedItems`). CONFIRMED in code; in-game test pending

**Correction to the spec:**
- `ItemSpawner.VaultAppState` (TypeDefIndex 2173) is **not** the unlock gate. It holds `FileType` (Loadout / Object / Scene) and `FileName`, i.e. the player's saved vault *files*.
- The unlock gate is in `Footlong.VendOS.ItemSpawner.ItemSpawner`:

| Method | RVA |
|---|---|
| `bool ShouldItemBeAccessible(ItemSpawnerDef)` | 0x4ED2724 |
| `bool ShouldItemBeVisible(ItemSpawnerDef)` | 0x4ED2288 |

**Check order in `ShouldItemBeAccessible(def)`** (field offsets are from `dump.cs`):

1. If `ItemSpawner._showEverything` (+0x168) is set → accessible.
2. `vendOS = App.<VendOS>` (+0x68; `App` is ItemSpawner's base class, TypeDefIndex 2097). If `!vendOS.UseResources` → accessible.
   - `VendOS.get_UseResources` (RVA 0x4EB91E0) = `!(InSandboxMode(+0xA9) || InChallengeRangeMode(+0xAA) || InFreeplayMode(+0xAB))`.
   - So in sandbox, challenge-range and freeplay modes, everything is accessible.
3. Else, if `_levelUpRewardsItems` (+0x148) contains `def.Item` → accessible.
   - `ItemDefProperty.<Item>` is at +0x18 and is the owning `ItemDef`.
4. Else, if `_chipItems` (+0x138, `HashSet<ItemDef>`) contains `def.Item` → accessible.
5. Else, if `!vendOS.InHubMode` (+0xAC) → **not** accessible.
6. Else, if `vendOS.SaveData` (+0xF0) `.UploadedItems` (+0x28, `HashSet<ExternalReference>`) contains `def.Item.RefId` → accessible. Otherwise not.
   - `RefId` is the `ReferencableAsset.RefId` field at +0x18 on the `ItemDef`. The method copies 32 bytes from `ItemDef+0x18` into an `ExternalReference` and calls `HashSet.Contains`.
7. Once an item passes, a hidden item (`ItemSpawnerDef._isHidden`, +0x48) stays accessible only if `ShowHiddenItems` (+0x110, the "showhiddenitemsinspawner" setting) is on.
   - Exception: when `_showEverything` is set, step 1 returns before this check, so hidden items are accessible too. `_showEverything` bypasses the hidden check.

`ShouldItemBeVisible` runs the same chain, and it also requires `(_typeFilter (+0x120) & def._itemType (+0x28)) != 0`.

**Writer:** `UploadPanel.<DoUpload>d__12.MoveNext` (RVA 0x4EF0824), from the ChipR app.
- For each `ItemDef` in the chip's item set, it adds `ItemDef.RefId` (+0x18..+0x37) to `vendOS.SaveData.UploadedItems`.
- It then calls `VersionedJsonSaveComponent.SetDirtyAndSave`.
- `ChipR` shows `_mustUploadInHubText`, which agrees with the InHubMode check.

**Entry format:**
- Entries are **ItemDef ref IDs**, not spawner-def IDs.
- They are exactly the `ItemDef`'s `RefId._refId` string, for example `extref://footlong.base/Grenade_M67`.
- All 5 entries in the sample `VendOS.json` resolve to an `ItemDef` in the core data that has an `ItemSpawnerDef`:
  - `Grenade_TechCryo`
  - `Round_50RemingtonBlackPowder_Frangible`
  - `Grenade_M67`
  - `Item/DumpPouch_Large_Camo`
  - `Item/MapR`
- ItemDef ref IDs are **not uniform**:
  - 546 are flat, `extref://footlong.base/<Name>`.
  - 299 have an `Item/` segment, `extref://footlong.base/Item/<Name>`.
  - Always use `RefId._refId` verbatim. Never rebuild it from the name.

**Mapping an `ItemSpawnerDef` to its item:**
- `ItemSpawnerDef : ItemDefProperty`. Its `Item` back-reference is runtime-only and is not serialized.
- In the data, each `ItemDef` has `_propertiesList` (`List<ItemDefProperty>`, PPtrs).
- Every one of the 628 `ItemSpawnerDef`s is in exactly one `ItemDef`'s `_propertiesList`, and none is orphaned. So build the map by iterating ItemDefs and their `_propertiesList` (this is what `GameData.prop_of` does).

**Spawner tree:**
- `ItemSpawnerFolder` has fields `RefId`, `_parent` (an extref, empty for the root), `_name` (display name; Root's is empty) and `_localizedName`.
- The root is `extref://footlong.base/ItemSpawnerFolder/Root`, a constant in `ItemSpawnerFolderProvider`.
- Build the tree from `_parent` links. Don't rely on the ref ID path.
- An `ItemSpawnerDef` lists `_folders[]`, which can be several (12 items have more than one) or **none**.
  - Items with no folder include resource containers, `Module_*`, `MeatChunk_*`, `MustardBlob_*`, `MetalCube` and all `SecCard_*`.
  - Give them a synthetic "(no folder)" node in the editor.

**Consequence for the editor:**
- Adding a **hidden** item (`_isHidden = 1`, e.g. every keycard and `Module_CHIP`) to `UploadedItems` makes it show only when the player has "show hidden items" turned on.
- `UploadedItems` only counts in hub mode (step 5 above). In facility runs, the spawner offers only level-reward items and the items on inserted chips.

**In-game test still pending:**
1. Add one non-hidden ref ID to `UploadedItems`.
2. Push.
3. Check that it appears in the hub VendO spawner.

---

## Step 3: Inventory placement and footprint

**Footprint source:**
- The footprint is `ItemStorableDef.gridSize` (`Vector2Int` at +0x2C; TypeDefIndex 18680), reached through the item's `_propertiesList`.
- 680 of 845 ItemDefs have an `ItemStorableDef`. Only those can go into a grid.
- Other fields on it: `allowPocket`, `pocketSize`, `allowSpawnLock`, `allowHarness` and `forceFaceForwardInGrid`.
- In the save, `rectSize` equals `gridSize` when the item is stored with the identity rotation quaternion `[0,0,0,1]`, and `(gridSize.y, gridSize.x)` when it is rotated 90° in the grid.
  - The `rectSize` swap and the saved `rotation` quaternion are independent: the quaternion is the object's local pose, so neither can be derived from the other. In the sample, `M7Bayonet` (gridSize 2×1) has `rectSize [2,1]` with quaternion `[0.707,0,0.707,0]`, while `Belt_Tac_Veteran` (gridSize 4×2) has `rectSize [2,4]` with `[0,0,0.707,0.707]`.
  - Checked against all 22 top-level items in the sample.
  - Example: belts have gridSize 4×2 but are stored as `rectSize [2,4]`.
  - `Item/SosigBackpack_RifleBagLong` appears as both `[3,8]` and `[8,3]`.

**Save layout:**
- `GridStorage.SavedState` (TypeDefIndex 752) = `{gridSize, items}`.
- `SavedItem` (TypeDefIndex 751) = `{contents: CompoundObjectState, rectMin, rectSize, position: Vector3, rotation: Quaternion}`.
- Quaternions are `[x, y, z, w]`.

**How the game reads it.** `GridStorage.RestoreState` (RVA 0x4C6F244) does the following, in order:
- If `state.gridSize` differs from the grid's own size, it only logs. It does not resize.
- It clears the grid.
- For each saved item, it **skips with a log line** any item where:
  - `rectMin` has a negative component,
  - `rectMin + rectSize` exceeds the grid on either axis, or
  - `CheckOverlap` finds a collision with an item already placed.
- It clamps `rectSize.x` and `rectSize.y` up to at least 1.
- It spawns `contents` through `ObjectSerialization.RestoreObjects` at the grid transform's world position and rotation composed with the saved `position` and `rotation`.
- It calls `Storable.ForceMultiGrabToInventoryPose`, then `StoreInGrid(storable, rectMin, rectSize, isPlayerInput=false, easeIn=true)` (RVA 0x4C6D3E0).
  - `StoreInGrid` builds a `GridStored` for that rect.
  - The saved pose is therefore most likely just the start of an ease-in to the slot.
  - **Verify in-game.**

**How the game writes it.** `GridStorage.SaveState` (RVA 0x4C6EF94):
- `rectMin` and `rectSize` come from the `GridStored`.
- `position` and `rotation` are the stored object transform's **local** position and rotation.

**Cell geometry:**
- `GridStorage.GetStorageRect` (RVA 0x4C6CE14) computes the rect's x-min as `cellSize * (rectPos.x - gridSize.x / 2) + margin / 2`.
- That gives this cell-centre formula, with cellSize = 0.1 m for the player inventory pages:
  ```
  centre.x = 0.1 * (rectMin.x + rectSize.x/2 - gridSize.x/2)
  centre.y = 0.1 * (rectMin.y + rectSize.y/2 - gridSize.y/2)
  ```
- The 0.1 m is inferred from the save, which fits exactly. The `cellSize` field (+0x38) is a prefab value and isn't in the core data.
- Observed in the sample: the stored `position = centre − rotate(rotation, ItemDef._bounds.m_Center)`, with z = 0 − that rotated offset.
  - This is **exact** (error < 1e-4) for every item with the identity rotation quaternion `[0,0,0,1]`, and for every item whose bounds centre is zero. Capsules, small resource containers and dump pouches all match.
  - For rotated items with off-centre bounds, the residual is up to 0.085 m, so the real offset uses something beyond `ItemDef._bounds`, probably prefab or renderer bounds.
  - Given the ease-in above, that residual probably doesn't matter. **UNCONFIRMED until an in-game add.**
- The spec's observations fit: a 1×1 capsule at `[0,0]` → `[-0.55,-0.35,0]` and at `[0,1]` → `[-0.55,-0.25,0]` on the 12×8 page.

**Rotation:**
- Items of the same kind and orientation share a rotation quaternion. Capsules use `[-0.5,0.5,0.5,0.5]` or other 90° variants, and the dump pouches use the identity `[0,0,0,1]`.
- No rule was found that derives the rotation from data. `forceFaceForwardInGrid`, `_viewAxis` and `_spawnUpAxis` are candidates.
- Recommendation for Task 7:
  - Copy the rotation of an existing instance of the same ItemDef in the save if there is one.
  - Otherwise use the identity rotation with `rectSize = gridSize`.
  - **UNCONFIRMED in-game.**

**Keycards are storable:**
- `SecCard_L0` … `SecCard_L7` and `SecCard_WRH` (ref IDs `extref://footlong.base/SecCard_*`, flat) each have `ItemStorableDef.gridSize` 1×1.
- Each also has an `ItemSpawnerDef` with `_isHidden = 1` and **no folders**, plus `ItemLootDef` and `ItemWorkOrderMetadataDef._category = SecCard (4194304)`.
- The in-scene component is `Footlong.SecCard : MonoBehaviour` (TypeDefIndex 539), with `id: SecID`. Locks are the 9 `SecLockDef`s, levels 0–7 and WRH.
- So keycards are in the spawner catalog anyway (as hidden items). The catalog needs no separate source for them.

**Storable items with no spawner entry:**
- 70 storable ItemDefs have no `ItemSpawnerDef`. That's 680 storable minus the 610 that are both storable and spawnable; 18 spawner items, the targets and the Chronograph, are not storable.
  - Gloves: 40 numbered variants plus 5 named ones (`Leather Driving Gloves`, `Shooting Gloves`, `Tactical Gloves`, `Utility Gloves`, `Wireframe Hands`).
  - `Squoin_*` money: 8.
  - `SosigAmmoCell_*`: 5.
  - `SosigClothing_NPC_*`: 4.
  - Others: `AmmoBox`, `StoreBox`, `Test Dump Pouch`, `PressureMineDebris01`–`04`, `Belt_Tactical_Config2`.
- If the catalog should cover every storable item, build it from `ItemDef` + `ItemStorableDef`, not only from spawner defs. Display name comes from `ItemSpawnerDef._itemName` when present, otherwise `ItemDef.m_Name`.

---

## Step 4: Flags

The definitions are `Footlong.Content.FacilityFlagDef` (26 in the core data), each with `_initialValue`, `_minValue` and `_maxValue`. In the save, flags are a `Dictionary<ExternalReference,int>` (`FlagManager.FlagsSaveData.Flags`, +0x28), keyed by the flag ref ID.

**`BaseUpgrade/` flags** (key = `extref://footlong.base/FacilityFlag/BaseUpgrade/<Name>`):

| Flag | init | min | max | Driven by BaseUpgradeDef (levels) | Value per level |
|---|---|---|---|---|---|
| InventoryCapacity | 0 | 0 | 5 | InventoryCapacity (5) | 1, 2, 3, 4, 5 |
| MeatCapacity | 0 | 0 | 10 | MeatCapacity (10), base value 500 | 1000, 1500, 2000, 3000, 4000, 5000, 7500, 10000, 20000, 30000 |
| MetalCapacity | 0 | 0 | 10 | MetalCapacity (10), base value 500 | same as Meat |
| MustardCapacity | 0 | 0 | 10 | MustardCapacity (10), base value 500 | same as Meat |
| ExtractCapacity | 0 | 0 | 10 | ExtractCapacity (10) | 1 … 10 |
| RecyclerEfficiency | 0 | 0 | 7 | RecyclerEfficiency (7), base value 0.10 | 0.12, 0.15, 0.19, 0.24, 0.30, 0.37, 0.50 |
| StoreA | 0 | 0 | 5 | **StoreDiscount** (5), category Allies | 5, 11, 18, 26, 35 (discount %) |
| StoreB | 0 | 0 | 5 | none | none |
| StoreC | 0 | 0 | 5 | none | none |
| HomeCloset | **1** | **1** | 1 | HomeCloset (1), category Home | 1 |
| HomeApartment | 0 | 0 | 1 | none | none |
| ExampleFlag | 0 | 0 | 4 | none | none |

- StoreB, StoreC, HomeApartment and ExampleFlag have no `BaseUpgradeDef` in this data. They are probably unused or in development. The editor should show them as advanced, or not at all.
- **Resource caps:**
  - Meat, metal and mustard capacity at flag level n is `values[n-1]`, or 500 at level 0.
  - The owner's save has MeatCapacity 3 → 2,000, with Meat 1,132.
  - **UNCONFIRMED:** whether the game clamps an over-cap value on load. Task 4 should warn, not block, as the spec says.
- `InventoryCapacity` meaning is **UNCONFIRMED**. The sample save has level 1 and 2 inventory pages, which fits "pages = 1 + level", but that is unverified.

**`LevelUnlock_` flags** (key = `extref://footlong.base/FacilityFlag/LevelUnlock_<Name>`), each with init 0, min 0 and max 1:

| Flag | Referenced by `FacilityLevel` |
|---|---|
| LevelUnlock_Bunker_2_Offices | FLevel_Bunker2_Offices (+ withHallVariation) |
| LevelUnlock_Bunker_3_Warehouses | FLevel_Bunker3_Warehouses |
| LevelUnlock_Bunker_4_Habs | FLevel_Bunker4_Habs |
| LevelUnlock_Bunker_5_Stilts | FLevel_Bunker5_Stilts |

There is no `LevelUnlock` flag for Bunker 1.

**Other flags** (not edited by the planned UI; listed so they are complete):

| Flag | init | min | max |
|---|---|---|---|
| LoadoutUnlock_1_Maintence | 0 | 0 | 1 |
| LoadoutUnlock_2_Sentry | 0 | 0 | 1 |
| FoundMerchant_0_StarterMeat | 1 | 1 | 2 |
| FoundMerchant_1_PocketMeat | 1 | 1 | 2 |
| FoundMerchant_2_FashionMeat | 1 | 1 | 2 |
| FoundMerchant_3_HoardingMeat | 1 | 1 | 2 |
| CannedMeat | 0 | 0 | 2 |
| OldMeat | 0 | 0 | 2 |
| DefaultCosmeticsGranted | 0 | 0 | 1 |
| CheatA | 0 | 0 | 1 |

`CheatA` is cheat-related; see the h3vr2mod research notes. Never set it.

**UNCONFIRMED:** whether `FlagManager` clamps loaded values to min/max. The editor should clamp to `[min, max]` itself.

---

## Item kinds

Every catalog item gets exactly one kind: `capsule`, `keycard`, `ammo`, `magazine`, `firearm`, `container`, `wearable`, `attachment` or `other`.

### Why `_itemType` alone can't be the basis

`ItemSpawnerDef._itemType` is the `[Flags] enum ItemSpawnerDef.ItemType` (TypeDefIndex 18678). Counts are from the core data.

| Value | Name | Count | Folders and contents |
|---|---|---|---|
| 1 | Firearm | 54 | Firearms/Rifle, Pistol, Shotgun |
| 2 | RoundContainer | 43 | RoundContainers/Magazine (38), Speedloader (2), Clip (1) |
| 4 | Round | 136 | Rounds/* |
| 8 | Attachment | 100 | Attachments/* |
| 16 | Explosive | 12 | Explosives/HandGrenade |
| 32 | MeleeWeapon | 24 | MeleeWeapons/* |
| 40 | Attachment\|MeleeWeapon | 11 | bayonets (both Attachments/Bayonet and MeleeWeapons/Bayonet) |
| 64 | Tool | 16 | capsules, MapR, ScanR, dev tools, Chronograph |
| 128 | Misc | 200 | wearables, keycards, resource containers, modules, junk, targets |
| 256 | Module | 0 | never used |
| 512 | SosigWeapon | 32 | Sosig/SosigGun, SosigMeleeWeapon |
| 1023 | All | n/a | filter mask only |

- Capsules, keycards, wearables and resource containers all fall into 64 or 128.
- 217 ItemDefs have no spawner def at all.
- So the rule below uses the ItemDef's **property classes** (the class names of its `_propertiesList` entries).
- It also uses `ItemWorkOrderMetadataDef._category` (`[Flags] ItemWorkOrderCategory`, TypeDefIndex 18694). Relevant bits:
  - Backpack = 4096
  - SecCard = 4194304
  - ResourceContainer = 2097152
  - Powerup = 32768
- Both are available at catalog-build time from `load_core`: `cls[pathID]` gives the full script class name.

### The rule

Let `P` be the set of full class names of the item's `_propertiesList` entries, and `wo` be `ItemWorkOrderMetadataDef._category`, or 0 if absent. Take the **first** rule that matches:

| # | Kind | Rule |
|---|---|---|
| 1 | keycard | `wo & 4194304` (SecCard). Fallback: the last segment of `RefId._refId` starts with `SecCard_` |
| 2 | capsule | `Footlong.Content.ItemPowerupDef` ∈ P |
| 3 | firearm | `Footlong.Content.ItemFirearmDef` ∈ P |
| 4 | magazine | `Footlong.Content.ItemRoundContainerDef` ∈ P (includes clips and speedloaders) |
| 5 | ammo | `Footlong.Content.ItemRoundDef` ∈ P (loose rounds; a stack is several `Objects` in one `contents`) |
| 6 | attachment | `Footlong.Content.ItemAttachmentDef` ∈ P (includes bayonets) |
| 7 | container | `Footlong.Content.ItemResourceContainerDef` ∈ P, **or** `Footlong.Content.ItemLootContainerDef` ∈ P, **or** (`wo & 4096` (Backpack) **and** neither `Footlong.Content.ItemWearableDef` nor `Footlong.Content.ItemSosigWearableDef` ∈ P) |
| 8 | wearable | `Footlong.Content.ItemWearableDef` ∈ P **or** `Footlong.Content.ItemSosigWearableDef` ∈ P |
| 9 | other | anything else |

**Check:** on the core data, no item matches more than one of rules 1–8, so the order only matters for future data.

**Expected counts (test oracle for Task 4, older OBB):**

| Kind | All 845 ItemDefs | 680 storable ItemDefs |
|---|---|---|
| keycard | 9 | 9 |
| capsule | 9 | 9 |
| firearm | 54 | 54 |
| magazine | 43 | 43 |
| ammo | 136 | 136 |
| attachment | 111 | 111 |
| container | 27 | 11 |
| wearable | 142 | 105 |
| other | 314 | 202 |

This table stays as the oracle for the older OBB; the builder's `EXPECTED_KINDS` points at it. See "Deltas in 20261119E" below for the current data.

**What falls where:**
- **container (storable):** `Meat/Metal/MustardContainer_Small/Medium/Large` (9; `ItemResourceContainerDef`) and `DumpPouch_Large_Camo`, `DumpPouch_Small_Camo` (Backpack bit, no wearable def). The 16 `ItemLootContainerDef` items (plastic containers and gun cases) are containers but not storable.
- **wearable (storable):**
  - backpacks (`SosigBackpack_*`)
  - belts (`Belt_*`)
  - chest rigs
  - headwear
  - eyewear
  - gloves
  - outfits
- **other:**
  - grenades (Explosive)
  - melee weapons
  - Sosig weapons and ammo cells
  - junk/loot items, modules and raw resources (`MeatChunk_*`, `MustardBlob_*`, `MetalCube`)
  - targets and ballistic blocks
  - tools (`MapR`, `ScanR`, dev tools)
  - `Squoin_*` money
  - `AmmoBox`

**Caveat for Task 7:** "container" and many "wearable" items carry **component state**.
- In the sample, `DumpPouch_Large_Camo` has `Components` with grid states `grid0` and `grid3`, and backpacks, belts and rigs have their own grids too.
- An add with empty `Components` is plausible for capsules, keycards, rounds and resource containers.
- For anything with internal storage, and for firearms and magazines, it has to be tested in-game.

---

## Open items (all need an in-game test)

1. A non-hidden ref ID added to `VendOS.UploadedItems` shows up in the hub spawner.
2. An inventory item added with only `rectMin`/`rectSize` correct, and an approximate `position`/`rotation`, loads and snaps into its slot.
3. Items with empty `Components` load for each kind.
4. Whether flags and resources above their caps get clamped on load.
5. What `InventoryCapacity` maps to (page count?).

## Deltas in 20261119E (checked 2026-11-23)

The facts above come from the older OBB (about 20261116). Running `tools/build_catalog.py` on the 20261119E `footlong.base.hdog` gives:

- **Core data:** 8,687 MonoBehaviours (was 8,377), 864 `ItemDef`s, 645 spawnable and 697 storable catalog items, 129 `ItemSpawnerFolder`s (128 plus Root).
- **Kind counts** (all ItemDefs | storable): firearm 58 | 58 (+4 | +4), magazine 47 | 47 (+4 | +4), attachment 121 | 121 (+10 | +10), wearable 143 | 104 (+1 | −1). Every other kind is unchanged, and no item matches more than one rule.
  - Added: SCAR-H, SCAR-H CQC, SCAR-L, SCAR-L CQC, 4 SCAR-H magazines, IronSight_SCAR, Item/Reflex_MicroT2, 6 ACOG-mini / AMicro mounts, Scope_1xMicroprism and Scope_3xMicroprism, plus one non-storable wearable.
  - Removed: `Item/Gloves_SausageLeather_Preorder` (storable, not spawnable).
- **Flags (Step 4):** `BaseUpgrade/RecyclerEfficiency` max is now **10** (was 7). `CannedMeat` is now init **1** / min **1** / max 2 (was 0 / 0 / 2).

---

## Catalog contract (Task 4)

The shipped catalog `catalog/<gameVersion>.json` is built by `tools/build_catalog.py` from the core bundle. It holds IDs, names, folder paths, flags, footprints and bounds centres only, never game art.

- **Items.** One entry per `ItemDef` that has an `ItemSpawnerDef` or an `ItemStorableDef`.
  - `id` is `ItemDef.RefId._refId` verbatim. Everything keys on `id`.
  - `name` is `ItemSpawnerDef._itemName`, otherwise the last segment of the item's key. Duplicate names are allowed.
  - `kind` is one of `capsule`, `keycard`, `ammo`, `magazine`, `firearm`, `container`, `wearable`, `attachment`, `other`, by the rule under "Item kinds". The builder prints the per-kind counts and compares them with the table there.
  - `folders` is a list of `ItemSpawnerDef._folders[]` ref-id paths after `ItemSpawnerFolder/`, e.g. `Firearms/Shotgun/BreakActionShotgun`. It can be empty.
  - `hidden` is `ItemSpawnerDef._isHidden`; `spawnable` is "has an `ItemSpawnerDef`"; `storable` is "has an `ItemStorableDef`".
  - `footprint` is `ItemStorableDef.gridSize` as `[w, h]`, or `null`.
  - `boundsCenter` is `ItemDef._bounds.m_Center` as `[x, y, z]`, rounded to 6 decimals, or `null`.
- **Folder tree.** The editor's tree is keyed by ref-id path segments, not `_parent` links. Empty segments (from `a//b` or a trailing `/`) are skipped. An item with several folders appears under each, once per distinct path; an item with none appears under `(No folder)`. The top-level `folderLabels` maps each ref-id path to the folder's display `_name`.
- **Flags.** Only `BaseUpgrade/*` and `LevelUnlock_*` flags, each `{key, group, min, max, initial, label}`. `label` is the humanized `BaseUpgradeDef` name when one drives the flag (mapped through its `_flag`, so `StoreA` is "Store Discount"), otherwise the humanized last key segment with any `LevelUnlock_` prefix stripped ("Bunker 3 Warehouses"). Other flags are left out, and so is the developer placeholder `BaseUpgrade/ExampleFlag`. The loader also accepts the brief's shorter form: `max` may be `null` and `min`/`initial` may be absent; all three then read as `None` ("not known").
- **Saving flags.** `set_flag` writes the value as given, including 0; it never deletes a key.
- **Levels.** `levels.MAX_LEVEL = 250`. `level_for_xp` follows Step 1 exactly (float32 at every step, then floor; `xp < 1` gives level 1; negative XP is an error; XP of 2^29 (`XP_LIMIT`) or more is an error, because the game's `xp << 2` wraps in int32 there). `xp_for_level(L) = 125·L·(L−1)` for `1 ≤ L ≤ 250`.
- **Saving XP.** `set_xp` rejects XP of `XP_LIMIT` or more. `get_level` returns the level for the saved XP, or `None` when a loaded save holds XP outside `0 … XP_LIMIT−1`, so displaying the level never raises.
- Items in a save that the catalog doesn't know are shown by a name fallback and never dropped.
