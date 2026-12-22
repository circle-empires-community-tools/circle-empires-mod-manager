# CE2 map session bridge

The manager starts the map bridge only for a managed CE2 launch whose selected Mod IDs include `cn.ziqi.ce2.maps`. It runs independently of Online Services. The per-run directory passed in `--ce2-run` contains `map-bridge.json` with schema 1, game ID `ce2`, a loopback HTTP URL and a fresh 64-digit hexadecimal local token. Clients send that token in a single Bearer authorization header. Official account credentials stay in the manager.

Map API operations use `/maps/v1`. The fixed method/path allowlist and request fields are in `map_bridge.py`, matching the CE2 server map namespace. The bridge forwards anonymous catalog, history and download requests without an account header. Author access is confirmed through the existing account service. The account screen provides explicit activation and session binding. A password or session rotation, sign-out, changed shared account or expiration invalidates the old binding. Binding a current account again is an explicit manager action. The manager also checks the shared DPAPI session during private transfers. Old in-flight results are discarded; if the service has already committed an upload, its original account and exact SHA remain the authoritative result.

Closing the manager, cancelling launch, launch failure or game-session cleanup shuts down the bridge and deletes its descriptor. A running editor can retain already obtained map bytes and local drafts. Production upload requires a service deployment that enables the approved native format and storage budget. The bridge returns the service's recognized map error codes, including its current unavailable-format and unconfigured-budget errors.

Map work and version records retain the service's UTC ISO 8601 `created_at`, `updated_at` and `published_at` strings, including the microseconds and `Z` emitted by MapService. The same projection applies to revision conflicts. The previously accepted bounded numeric timestamps remain supported.

## Required Mod handoff

An Online Services client can offer the map requirement action even when the Maps Mod is absent. The game UI offers this only for an authenticated current map proposal and after the player chooses **Subscribe required Mods (next launch)**.

Using the current Online Agent URL and token:

```http
POST /action
Authorization: Bearer <current Agent token>
Content-Type: application/json
```

```json
{
  "action": "map_required_mods",
  "proposal_sha256": "<64 lowercase hex digits>",
  "map_sha256": "<64 lowercase hex digits>",
  "mods": [
    {
      "id": "cn.ziqi.ce2.maps",
      "version": "1.0.0",
      "package_sha256": "<64 lowercase hex digits>"
    }
  ]
}
```

These are schematic example values; the game must supply the actual authenticated proposal, map and required package identities. The request accepts 1–128 unique stable Mod IDs with exact three-component versions. Maps requires its exact ZIP SHA-256; other entries include it whenever the proposal provides it. Agent accepts a bounded 48 KiB map-action request; its other actions retain their original 8 KiB body limit. A successful 202 response is `{"ok":true,"queued":true}`. This only acknowledges handoff.

The manager resolves the requested exact versions, and any provided SHA, through its configured public catalog. It uses the regular subscription controller and verified package downloader. The selected profiles and loaded assemblies of the game already in progress have their original runtime lock. Profile application waits for the game to finish. Follow the normal subscription behavior for existing selected versions, required dependencies and enabling new members. Select and enable the required versions and restart before rejoining the map room. In the game, the actual loaded provider identity and authenticated proposal readiness remain the final match gates.

The local Agent token is shared with installed game code. The game plugin owns authentication of the proposal and identification of the player's actual click. The manager bounds the handoff to known package identifiers, exact versions and SHA values, and resolves all download sources through its own trusted catalog.
