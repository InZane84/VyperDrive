# PC Port — Windows x64 (experimental maintainer review)

**Status:** draft contribution for InZane84's review, not a stable release. Original project name, artwork, credit, license, and Linux entry point are retained. There is no Rust rewrite. The frontend is Python/SDL2/ImGui; cores remain native shared libraries, and the optional Windows launcher is C.

## Base and scope

The Windows desktop test build was developed from VyperDrive 0.5.3, upstream commit `06c6bdb0616d04e5cf3ece5896df4a5f6e1ce897`. This branch contains the cumulative frontend changes, including the initial stability fixes, controller-first UI, Windows launcher/compatibility adaptations, catalog/download features and the later native Switch integration. The original upstream repository was not edited. See [PC_PORT_FILE_MAP.md](PC_PORT_FILE_MAP.md) and GitHub's Files changed view for exact diff locations.

**Distribution boundary:** source only. No game images, proprietary game/console artwork, BIOS files, console firmware, console cryptographic keys, device identifiers, user saves, NAND images, emulator binaries or private configuration/logs are included. The only added PNG is the creator's original MIT-licensed `images/snakebit.png`, copied unchanged into the Python package to make installed-wheel artwork available. All new Python/C source is proposed under the project's MIT license. External emulator cores have their own licenses and must be acquired independently. No claim is made of ownership of a third-party core. Online thumbnail fetching is an explicit optional feature and disabled by default in this review branch, to respect the upstream project's stated policy; no thumbnail images are bundled.

## Reproduce the PC port

Tested on Windows x64, Intel Core i5-12500H, NVIDIA RTX 3050 Ti laptop GPU, 16 GB RAM. Local runtime versions were Python 3.12.16, SDL2 DLL package 2.32.10, PySDL2 0.9.17, imgui-bundle 1.93.101, NumPy 2.5.5 and lz4 4.4.5. OpenGL is the frontend display path. Install an appropriate current GPU driver and Python 3.12 x64 / uv. Standard Python packaging is retained.

From the branch root, PowerShell:

```powershell
uv sync --no-dev --python 3.12
New-Item -ItemType Directory -Force cores,roms | Out-Null
.\.venv\Scripts\python.exe .\windows_entry.py --windowed
```

The entrypoint defaults to a separate `pc-profile` directory and the repository's `roms` and `cores` directories. Set the following environment variables before running it to use other **explicitly chosen** paths:

| Variable | Default / meaning |
| --- | --- |
| VYPERDRIVE_DATA_HOME | `pc-profile` (private settings, saves, caches and logs) |
| VYPERDRIVE_ROM_ROOT | `roms` (read-only catalog; e.g. subfolders nes, gb, gba, ps2, xbox, switch) |
| VYPERDRIVE_CORE_DIR | `cores` (Windows x64 libretro drivers) |
| VYPERDRIVE_SYSTEM_DIR | `pc-profile/.local/share/vyperdrive/system` (user-supplied system assets) |
| VYPERDRIVE_ARTWORK_DIR | `pc-profile/.local/share/vyperdrive/thumbnails` |
| VYPERDRIVE_DLL_PATHS | Optional explicitly selected dependency directories, separated by semicolon |
| VYPERDRIVE_SWITCH_RUNTIME | Optional isolated Suyu runtime root; defaults to `pc-profile/switch-runtime` |

These are generic paths, not the testing computer's drive layout. Import no files from RetroArch or from an existing emulator automatically. Use only your own lawful content and prerequisites. Install compatible Windows x64 cores in `cores`; the user-confirmed core manager can install approved software cores from the official [Libretro Buildbot](https://buildbot.libretro.com/nightly/windows/x86_64/latest/). Hardware and third-party cores are intentionally not blindly downloaded. PSP requires the official [PPSSPP system resources](https://buildbot.libretro.com/assets/system/PPSSPP.zip) in the configured system directory's PPSSPP subfolder. Xbox and Switch use their normal user-supplied system resources. No steps for obtaining or extracting proprietary prerequisites are provided.

Run fullscreen with:

```powershell
.\.venv\Scripts\python.exe .\windows_entry.py
```

Optional launcher build using the MSYS2 UCRT64 MinGW-w64 GCC terminal:

```sh
gcc -O2 -municode -mwindows launcher.c -o VyperDrive-PC.exe
```

The launcher starts the local venv's pythonw.exe and windows_entry.py; it is not a single self-contained executable or an emulator engine. The local Windows test used an equivalent compiled launcher and private runtime; this public wrapper generalizes the paths and has not independently been compiled/run on another Windows host. Console mode may be used without compiling the launcher. For a diagnostic launch, pass `--windowed`, and inspect the private launcher.log. Existing Linux launch behavior remains `uv run vyperdrive`; Linux-wide regression testing is still required.

### Native Nintendo Switch support

An existing native third-party [Suyu libretro core](https://github.com/suyu-emu/suyu-main/releases/tag/v0.1.4) was used, not a renamed executable, external emulator window or a newly authored core. Suyu reports v14.1.0 (347fcf91d9). The upstream Windows x64 core archive SHA-256 matched `8d8d0491557ac1f5fee1159736d1f4a787ecee9965d9a8a65881b501017ebe6a`. The core uses Vulkan internally with a CPU readback path to the frontend; the shared native Vulkan-context bridge on Windows is **not** implemented. Supported file types in the catalog are NSP/XCI/NRO. For lawful existing local content, supply your own lawful console prerequisites within the isolated runtime; no encryption key or system file is supplied here. Loader redirects the Windows AppData environment only for Suyu and restores it on close, routes audio through libretro, defaults fast memory off for the test, and defaults online play off. Normal in-game persistence is Suyu-managed; native save states and reset are unsupported in the core. See [Suyu core documentation](https://github.com/suyu-emu/suyu-main/blob/mk8-recomp/src/libretro_core/README.md).

## Change log / design rationale

### Stability and compatibility
- Atomic SRAM and state writes using a same-directory temporary file, flush, fsync and replace. Failed writes preserve existing data; explicit legacy import uses a non-overwriting hardlink publication. Canonical ROM/core path identities distinguish same-named games, slots and cores; Unicode-safe bounded names. No automatic ambiguous legacy imports. This changes save filenames; migration is an explicit user choice.
- Every ctypes load has explicit ownership and a matching release. Windows FreeLibrary / POSIX dlclose release only this reference, not all handles. Existing fragile-core pin rules remain. Hardware and unknown cores keep the safe replacement process path; four tested software cores may switch in-process with saves flushed first and native memory views invalidated.
- Startup/load errors return to a usable frontend instead of leaving a broken content reference; new content becomes current only after load succeeds. When switching between hardware cores, invalidated textures, GL contexts and audio queues are cleaned up. Process respawn arguments use Windows CRT-compatible quoting, including spaces. Suyu explicitly closes before process replacement.
- Audio buffer behavior is bounded: account for actual obtained SDL format/rate, keep per-frame audio/queue growth in check, clear stale buffers after pause/overflow, report queue/underrun state and close device on teardown. No claim that this solves every timing problem on every core.
- On Windows, core discovery uses .dll; official downloader distinguishes Windows x64 PE from Linux x64 ELF, validates the single requested archive member and makes an atomic replacement. Optional console manager downloads only after user selection and installs only approved mappings without replacing existing DLLs or auto-launching the game.
- Windows-specific rendering policy selects GL for xemu/PPSSPP and software rendering for experimental LRPS2/PCSX2. Guard missing PPSSPP resource files before initialization; avoid claiming unsupported shared Vulkan context. Core-specific renderer options are scoped, not a global forced setting.

### Controller interface
- Hierarchical radial wheel for all ordinary menus; selecting a category opens its own nested wheel, B returns to the previous page with selection preserved, A selects; guide or Start+Back opens the menu, R3 gives a confirm/cancel exit. Existing desktop overlay remains.
- Full-width game carousel with large centered case art, title always shown, a clear missing-art card and animated horizontal selection. Only the game gallery uses this layout. Embedded controller keyboard for search (not the operating system keyboard), caps, delete, search/apply and cancel.
- LT/RT filter between All Games and console categories with hysteresis so held analog triggers do not repeatedly skip. Unicode glyph coverage on Windows includes non-Latin titles; the catalog preserves actual filenames rather than renaming or hiding them.
- Original snake artwork restored to installed package, rendered as a more visible animated idle/menu backdrop. Original image bytes preserved; gallery and keyboard use full canvas. Frame-cost improvement via page-identity comparison instead of rebuilding a tuple of every title every frame; bounded text/texture caches.
- Favorite/recently played views with persistent canonical path identities and bounded 50-entry MRU; L3 favorite toggle; quick save/load from menu, confirmation on overwrite/load. Actual support is determined by the active core.

### Catalog, archives and artwork
- Read-only console-folder library, automatic mapped core choice, title and system tracking. Xbox only recognizes ISO/XISO, including compound XISO.ISO. Compressed duplicates are not treated as playable copies; original files are untouched.
- Single compatible cartridge ZIP extraction is safe and temporary: bounded archive/expanded sizes, entries and ratio; reject encrypted, malformed, multi-content, path traversal, device and symlink cases; check CRC; use original archive path as save identity; clean abandoned unlocked cache sessions. Multi-disc, multi-file arcade and 7z extraction remain unsupported.
- Existing local cover art first. Optional network request for missing visible previews only from allowlisted public Libretro thumbnail hosts, one background worker, bounded queue and cache, rate/backoff, image validation, atomic writes and texture LRU. The contributor's private test initially enabled it; the public review branch defaults it **off** so no requests occur without explicit opt-in. Whether the maintainer wants this feature is a separate design decision. No proprietary cover art is bundled.

## Validation evidence

These results describe the Windows test build at its specific tested revisions, plus cloud unit tests. The public review branch generalizes the launcher paths, defaults optional artwork downloading off, adds documentation/tests and removes trailing whitespace; it is not a new complete Windows regression run. The native core packages are external and not included.

| Test | Observed result |
| --- | --- |
| Initial stability fixes | Earlier isolated unit runs: atomic helpers 4/4, saves 9/9, audio 12/12, identities 24/24, downloader 12/12, successful recovery/shutdown/ownership smoke tests. |
| Software core stress | 100.47 s, 42 segments, 41 game switches in one PID/window, 5,881 rendered frontend frames / 5,040 measured core steps; mean 59.98 FPS, p95 18.76 ms, p99 19.33 ms; zero measured dummy SDL audio queue errors or overflow clears; end private memory 768.09 MiB versus 748.18 MiB initial (not yet leak-free claim); one loaded core per segment, none after exit. |
| Windows hardware | Xbox GL and PSP GL, 600-frame isolated tests each; changing rendered pixels, audio bytes, clean process exit. PSP initially failed without resources; resource guard added. Xbox -> Xbox automated respawn verified with two titles. PS2 600-frame software fallback tested; accelerated GL failed, shared Vulkan unavailable. The Xbox test included a locally patched xemu core from a separate [upstream review](https://github.com/WizzardSK/xemu-libretro/pull/9); this branch does not contain that core or its source. |
| Suyu native Switch | Official hash-verified core loaded 1280x720. 900-frame public homebrew test: 39 distinct hashes and 2,457,600 audio bytes, exit 0. Existing Switch title booted to rendered 3D opening dialogue and continued through 4,800 frontend frames / 1,312 distinct image hashes, 14,384,000 audio bytes over 84.2 s; closed before respawn and switched to homebrew; separate installed catalog test returned to idle menu. Input callback exercised; full game progression and save persistence not exhaustively tested. Frontend presentation cadence is not equivalent to guest FPS; no universal compatibility claims. |
| Catalog/controller | Real 18,057-file catalog, 4 Xbox playable entries after ignoring duplicate archives, foreign-language names preserved, nested menu/back, carousel, search, R3, favorites/recents and safe quick-save exercised. Actual integrated software save/reload and injected write failure passed. |
| ZIP installer and archives | 20-case archive validation and real single-cartridge ZIP load with unique saves and safe rejection; five additional software core candidates directly game-tested; automatic core prompt Cancel/Download/Play verified against actual official artifact. |
| Performance/UI | 201-sample gallery draw benchmark median 1.9 ms -> 0.667 ms, p95 3.193 -> 1.749 ms in the tested library; not a universal FPS claim. Background art worker showed cache persistence and bounded pending requests; read-only original art preference. |
| Included portable tests | 32/32 network-free standard-library tests passed on Python 3.12 in cloud: atomic persistence and failure injection, identity/migration races, ZIP handling, catalog filtering, favorites/recent persistence. All Python source compiled. |

Run the included checks with:

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m unittest discover -s tests/pc_port -v
.\.venv\Scripts\python.exe -m compileall -q src/vyperdrive windows_entry.py tests/pc_port
```

### Known gaps and risks
- Windows zero-copy Vulkan / external memory interoperability is not supported; the existing Linux bridge remains. Suyu's fallback costs GPU synchronization and a frame copy. Native PS2 hardware rendering and N64 validation are pending. Not every automatically mapped/candidate core has game-tested support.
- Same-process switching is a deliberately narrow Windows allowlist. Other cores can require process replacement; visible transitions and per-core persistence should be independently verified. Suyu's homebrew and one commercial opening scene are smoke tests, not complete gameplay certification. No Suyu save states; no claim about multiplayer, DLC, updates or every game. A Windows exception tracer observed handled access violations while the JIT was executing; the tested processes continued to successfully close, but additional crash/leak profiling is still appropriate.
- Earlier software stress showed private-byte growth, so do not claim zero leaks or that all formats are supported. Native core lifecycle and save schema changes should be reviewed independently.
- New upstream work on the PyBoy debugger postdates the Windows test base. Review this diff for overlap and re-test current upstream on Linux and Windows before merge. Monitor audio output on real devices, GPU selection on multi-adapter machines, non-English font alignment, save migration, controller mapping and shutdown on all supported platforms.
- No changes to third-party BIOS/firmware, game contents, primary upstream branch or local RetroArch installation are proposed. No third-party core binaries, uploadable private assets or credentials are present. The PR is a draft for review, not a claim of compatibility or an official release.

## Rollback and suggested upstream review

Keep an unmodified upstream checkout and separate user data directory. Switch branches or reinstall the original Python package to roll back; don't delete the private profile to roll back software. Legacy saves are left intact and new save names are independent. Maintainers may prefer to split this large draft into smaller reviewable groups (platform bootstrap, save/lifecycle fixes, controller UI, catalog and experimental core integrations) before merging. Preserve creator credit and existing project branding.
