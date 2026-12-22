# Multi-game packages and Rivals development

Canonical ZIP packages retain schema 1. Set the explicit `game_id` inside `ce2mod.json` to the lowercase value `ce2` or `rivals`. Older packages without this field belong to Circle Empires 2. Include `"game_id":"rivals"` in each new canonical Rivals package.

The game, Mod ID and version form the package identity. The same Mod ID may exist in both game catalogs. Other manifest fields, the Thunderstore manifest and plugin layout follow the [package standard](package-en.md).

Compile and deploy Rivals plugins against the x86 BepInEx 5.4.23.3 loader. Obtain Unity and runtime references from your legitimate Rivals installation. Declare the verified game build in `game_build` and the SHA-256 of the original Managed/Assembly-CSharp.dll in `game_sha256`.

Existing mod.json packages are supported as local legacy imports. Public submissions require a canonical package from the actual author. Preserve known composite fingerprints and record unavailable authorship or native version information accurately. Rivals uses native multiplayer; the published CE2 Framework and Online Services contracts apply to CE2.
