# CE2 map session bridge

The manager starts the map bridge only for a managed CE2 launch whose selected Mod IDs include `cn.ziqi.ce2.maps`. It runs independently of Online Services. The per-run directory passed in `--ce2-run` contains `map-bridge.json` with schema 1, game ID `ce2`, a loopback HTTP URL and a fresh 64-digit hexadecimal local token. Clients send that token in a single Bearer authorization header. Official account credentials stay in the manager.

Map API operations use `/maps/v1`. The fixed method/path allowlist and request fields are in `map_bridge.py`, matching the CE2 server map namespace. The bridge forwards anonymous catalog, history and download requests without an account header. Author access is confirmed through the existing account service. The account screen provides explicit activation and session binding. A password or session rotation, sign-out, changed shared account or expiration invalidates the old binding. Binding a current account again is an explicit manager action. The manager also checks the shared DPAPI session during private transfers. Old in-flight results are discarded; if the service has already committed an upload, its original account and exact SHA remain the authoritative result.

An authorized `GET /maps/v1/status` includes `binding_generation`, a 32-character lowercase hexadecimal identifier for that exact bridge account binding. Each successful bind or rebind creates a fresh identifier. An unbound, revoked or expired account has no valid identifier. For fixed maps and random templates, send the identifier from the status that the game used to check the displayed account in a single `X-CE2-Map-Binding-Generation` header on upload, author metadata changes, subscription changes and reports. An absent, invalid, repeated or stale identifier returns HTTP 401 with `{"error":"session_changed"}` before the bridge uses any upstream account credentials. Refresh the displayed account status before retrying. The bridge checks the identifier and captures the same binding under its account lock, then applies the existing identity and cancellation checks throughout the request. The identifier stays on loopback and grants no authority by itself. Public and private reads and `/account/open` keep their existing request contracts. A new game client can use the existing account-status binding flow with an older bridge whose authorized status has no identifier.

The optional status capability `upload_expect_continue: true` is available even when signed out. After checking the actual account status, a client may use HTTP/1.1 `Expect: 100-continue` on the exact fixed or random upload route. The bridge performs its ordinary token, request framing, binding and actual author checks before it emits `100 Continue`. A rejection before that point immediately returns the final JSON error. A client may start sending the body after its own wait timeout. For an otherwise valid upload declaration within the fixed (4 MiB) or random-template (5,600,600 bytes) format ceiling, the bridge flushes the error, half-closes its write side and discards at most the declared body length for at most two seconds. Discarded bytes are never parsed, stored or sent upstream. After `100 Continue`, it streams the original upload under the same captured binding with the existing cancellation rules. The capability and interim exchange are local only. Other routes reject `Expect`, and older callers with no `Expect` header retain their original upload behavior. Older bridges omit the capability; clients omit `Expect` when it is absent. The client must preserve the generation from the account status used for the original operation and must not automatically retry an upload whose result is uncertain.

Closing the manager, cancelling launch, launch failure or game-session cleanup shuts down the bridge and deletes its descriptor. A running editor can retain already obtained map bytes and local drafts. Production upload requires a service deployment that enables the approved native format and storage budget. The bridge returns the service's recognized map error codes, including its current unavailable-format and unconfigured-budget errors.

Map work and version records retain the service's UTC ISO 8601 `created_at`, `updated_at` and `published_at` strings, including the microseconds and `Z` emitted by MapService. The same projection applies to revision conflicts. The previously accepted bounded numeric timestamps remain supported.

When the service uses its fixed native catalog, the private upload receipt may also contain `native_check`. This reports the matching static catalog SHA (when available), outstanding native validation, bounded category counts and the public catalog status of the map's declared requirements. A native conflict on upload returns its fixed `invalid_map_native` reason and indexed document field. These diagnostics belong only to the upload response.

## Random template namespace

The random-template API uses `/maps/v1/random-templates` and the same explicitly allowed work, history, exact version, package, subscription, report, author and upload suffixes. The proxy maps these requests to `/ce2/v1/games/ce2/maps/random-templates` at its configured HTTPS origin. The original `/maps/v1` namespace retains its fixed-map behavior. Public reads remain anonymous and both namespaces share the account binding and account controls at `/maps/v1/status` and `/maps/v1/account/open`.

The local availability query `GET /maps/v1/random-templates/status` checks the anonymous remote directory with a one-record page. Its successful local response has the form:

```json
{"game_id":"ce2","kind":"random_template","format_version":"ce2.random.template.1","available":true}
```

When the random directory is absent, availability is false with `reason:"random_templates_unavailable"`. A missing service configuration or service failure returns false with `reason:"map_service_unavailable"`. Availability confirms only that the directory is accessible.

Random work and version projections must carry CE2, the exact random kind and format, and the outer template ID, version and SHA. Existing fixed identities remain in their own namespace; a matching textual ID and version does not identify content in the other namespace. The game independently verifies the downloaded original bytes and template format. The per-kind upload budget is enforced by the configured server, and both kinds retain the established proxy transport bound.

A successful random upload requires `native_check.checked_document:"embedded_fixed_base"`, with the same bounded report fields and `runtime_validation_required:true`. Native upload conflicts use the original known error fields with a single `base.` prefix, such as `base.objects[0].type_id`. The fixed-upload contract retains its unprefixed error fields and original report.

## Anonymous HTTPS fallback

In a managed CE2 run with the Maps Mod enabled, the manager supplies `--ce2-map-public-trust <run>/map-public-trust.json` when its own configured service has a valid HTTPS origin. The descriptor contains only schema 1, game ID `ce2`, the HTTPS origin and the Base64 DER anchors loaded from the product's explicit public CA file, or an empty array for system trust. It is independent of `map-bridge.json`. Closing the account proxy or the manager during a running game keeps this public descriptor available. Normal game exit and a failed launch transaction remove it. A Steam wait timeout or cancellation preserves the descriptor and launch alias for a delayed start; abandoned older descriptors are reaped later after confirmed process checks. Games without the selected Maps Mod use their existing launch behavior. Without a configured HTTPS service, the anonymous fallback is unavailable.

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
