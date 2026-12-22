# ZiQi’s Territory Expansion

## Install and check versions

Enable ZiQi’s Territory Expansion 0.1.13 and Mod Framework 0.1.5 in the manager. That is enough for solo play. For an expanded multiplayer map, each participating client also needs Online Services 0.1.38 and the same Territory Expansion version. See [Loaded mods](player-loaded-en.md) for the actual versions. Open **Details** on your selected version under Installed Mods for its requirements, supported modes and limits. If Nana’s Big Map is also enabled, disable one of the map mods before starting.

The historical gameplay examples below retain their original verification scope. Territory 0.1.13 has been verified with the above combination on 1.285 in a two-peer 4×6 opening and same-match recovery.

## Set up the map as host

1. Open a supported custom mode and enable Territory Expansion. It starts off on first use. The host edits the settings, and guests can read the host’s summary.
2. Set **Map size** and **Starting territory** separately. Modes with adjustable dimensions offer native sizes and 6×6 through 10×10. Each starting territory can be 2×2 through 10×10. The game adds space for oversized starts. Check **Generated map** before starting. For example, one 2×2 start on a 6×6 selection can produce a 6×7 map. Fixed maps keep their scenario constraints.
3. Choose separate or fused starts for each team. A fused team shares one physical circle, owned by its earliest active player seat. Neutral sizes use a separate maximum of up to 3×3 and default to the native setting. Available start layouts depend on the mode and number of teams.

In same-machine native LAN tests of Full Conquest, a 4×4 base map expanded to 4×6. Each team had a full independent 2×2 start. With the game’s mirror option enabled, both starts were rotationally symmetric and connected by roads. A 6×7 solo Defend the Castle map kept all four corner wave sources and spawned its first wave on the native countdown. See Details for other modes, formations and sizes supported by your version.

## Choose a preset for a fused team

- **Independent.** The shared circle has separate terrain and resource areas for each leader, such as water for Mary and snow for a snow leader.
- **One leader’s preset.** Choose a leader from an active seat on the team to use their terrain and map resource distribution across the shared start. Players retain their own leader, technologies, starting units, buildings and resources in stock.
- **Natural resource multiplier.** Choose 0.5×, 1×, 1.25×, 1.5× or 2×. The default is 1.25×. It scales the leader’s normal starting map resources. Stockpiles and starting units use the native rules. Suggested building sites are optional.

## Build in a shared circle

Shared construction still requires an eligible recipe from your own leader and a valid tile. Each player can build one bank. Gold prospecting workshops use a common allowance based on starting members. Two members share four workshops, including any already placed at the start. Any eligible member can use the remaining allowance. The shared pool and each player’s map-wide allowance are counted separately. Shared building pauses under enemy control and resumes when the original team recaptures the circle.

Active teammates can use the game’s Sell action on unowned berry and blueberry bushes generated at the start inside their fused starting circle. The player who sells a bush receives the wood refund. Bushes planted or generated later on the same tile follow the normal sale permissions.

## Join and start a multiplayer match

Guests can check the generated map and starting territory sizes, their team’s fusion status and its preset. Wait for all participating clients to synchronize the room settings. If a client is incompatible, check the versions actually loaded. To play a native map, the host can turn off Territory Expansion, choose an unlocked map size allowed by the native mode, and start after the guests synchronize and pass the usual multiplayer checks. A same-machine native LAN test returned to the stock 5×5 Defend the Castle map. [Multiplayer and native LAN](player-online-en.md)

**Online lobby seat changes.** Players keep their leaders and teams when they swap seats. The original host retains host permissions, and observers stay in their observer seats. Territory Expansion uses the updated active seat order to assign an owner to each fused circle. See the Details for Online 0.1.28 for the controls.

## Saves, replays and multiplayer recovery

- **Saves.** Native saves retain the starting layout. Cold-load tests restored the starting circles, their owners and the game clock for Full Conquest with independent starts and Imperial Conflict with an AI player. Use the mod versions and configuration associated with the save.
- **Replays.** Replay 0.1.3 reopened a recording of a Full Conquest match with independent starts through its actual library. With the same active territory rules as in the recording, the playback rebuilt the map and starting circle ownership and passed two native consistency checks. Check the versions loaded when the recording was made before playing it.
- **Multiplayer recovery.** Two clients on the same machine using native LAN completed recovery through the game’s actual save transfer. Both recovered the same territory ownership and shared building records. This covers one native LAN recovery scenario. Check the matching release’s test scope for P2P, relay, cross-machine play and other recovery scenarios.
