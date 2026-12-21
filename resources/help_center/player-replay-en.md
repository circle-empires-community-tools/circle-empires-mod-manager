# Spectating and replay

Enable Framework 0.1.0 and Replay 0.1.0 in game build 1.280. Single-player recording and playback work locally. Live multiplayer spectating requires compatible Online 0.1.15 and an observer seat assigned by the room. Switching whom you watch changes your view. The room determines your seat and chat permissions.

1. Start a match from its native beginning. Eligible matches save recordings locally by default. A match resumed from a save may lack a replayable starting point.
2. Open **Replays** at the lower left of the main menu. Use **Previous** or **Next** to select a recording, then click **Play selected**. If the recording has configuration metadata, **Export requirements** lists the versions it needs.
3. Use the playback controls to pause, change speed or seek. Seeking backward replays from the native beginning. A comparable native checksum mismatch pauses playback and preserves the difference.
4. Press C by default to toggle operation-view following. Moving the camera or selecting a unit manually exits following while resource and army statistics remain visible. Player views and fog require recorded tracks. Legacy native recordings without operation tracks support free viewing.

Targeted native tests covered single-player autosave, playback from a fresh launch, seeking in both directions and pausing on a checksum mismatch. The multiplayer observer seat, end-of-match track backfill and replay tests used two isolated clients on the same host. Prepare the recorded mod versions and configuration for multiplayer replay.
