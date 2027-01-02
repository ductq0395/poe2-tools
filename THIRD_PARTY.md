# Third-party code and data

- **PoeRedux** – https://github.com/Gineticus/PoeRedux – MIT License, Copyright (c) 2026 Gineticus.
  `poe2tools/gamepatch.py` ports the Minimap, Color Mods, Atlas Fog and Delirium patches; the waystone mod line list and
  default groups come from `ModLineCatalog.Poe2.g.cs` / `ModColorDefaults.cs` (generated from the PoE 2 game files on 2026-11-18).
- Bundle / GGPK reading and the murmur64a path hash were ported earlier for the PoE 1 app (poe-wealth) from the same project.
- Optional price overlay: RapidFuzz (MIT), installed from PyPI, not bundled. (RapidOCR / ONNX Runtime were used by the old OCR scan, now archived in `archive/ocr/`.)
- **POE2Radar** – https://github.com/Sikaka/POE2Radar – MIT License. `poe2tools/atlas_mem.py` ports its Atlas memory
  reading (GameStates AOB pattern, World panel → Endgame canvas path, Atlas node class detection by grid coordinates,
  node/content/edge field layout from `Poe2Atlas.cs`, `Poe2Offsets.cs`, `AobPatterns.cs`); offsets re-measured on the
  Steam build of 2026-12-31. Read-only, no code copied verbatim.
  `gamemem.py`, `radar.py`, `loot.py` and `mechanics.py` port its entity, terrain, large-map, ground-label, item,
  reward-window, Currency Exchange, Trial of the Sekhemas, Battlefield and Expedition reading, the Sekhemas room
  scoring, the Battlefield placement optimizer (`battlefield.py`) and the Expedition explosive planner (`expedition.py`).
  `poe2tools/data/sekhemas.json` is copied from its `SekhemasData.json` (MIT).
  `landmarks.py` ports its terrain-tile / room-graph landmark reading; `poe2tools/data/radar_targets.json` is
  copied from its `RadarTargets.json` (MIT). `gamemem.item_mods` (used by `craft.py`) uses its item Mods component
  offsets.
- Prices: poe.ninja public API (https://poe.ninja/poe2).
