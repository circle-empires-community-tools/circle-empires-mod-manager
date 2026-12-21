# Online pre-match rule contract

Author ZiQi_Star. This contract covers the published Online `0.1.37` and Framework `0.1.4`. Its required Framework range is `0.1.2 || 0.1.3 || 0.1.4`. API v1 and all public 0.1.27 signatures are retained.

## Discovery and registration

On the Framework module's main thread, look up the service with `context.Services.TryGet<IPreMatchRuleRegistry>(out var rules)`. The types are in Online's `ZiQi.CE2.OnlineApi` namespace. The observed service key is `ziqi.online.pre-match`, version `1`, in `SharedSimulation`. The decision protocol is also version `1`. The package, service, wire protocol, provider capability, and payload format are versioned independently.

Register before capability negotiation freezes registrations. Keep the returned `IDisposable` and dispose it from the module's main thread. Either call `Register(IPreMatchRuleProvider provider)` or use the callback entry below. A plugin that supports offline play can keep its typed bridge in an optional path and enter it after verifying that Online and the service are available. Test that plugin with Online absent. In a candidate test, using an Online interface as a base type of a Framework-discovered module caused offline type discovery to fail.

```csharp
IDisposable PreMatchRules.Register(
    IPreMatchRuleRegistry registry, ExtensionDescriptor descriptor,
    Func<bool> isEnabled,
    Func<PreMatchContext, byte[]> capture,
    Func<PreMatchContext, ReadOnlyMemory<byte>, ValidationResult> validate,
    Action<PreMatchContext, ReadOnlyMemory<byte>> prepare,
    Action cancel,
    IEnumerable<ConfigDefinition> hostSettings = null)
```

Use a `SharedSimulation` descriptor with a unique capability name and positive `CapabilityVersion` and `DataVersion`. The observed name accepts 1–64 lowercase letters, digits, dots, underscores, or hyphens. The capability version is capped at 65535. A declared provider GUID or package version must agree with the actual BepInEx registration. All callbacks must originate from the same loaded plugin assembly. Online hashes the entry assembly and checks the actual GUID, version, DLL digest, and synchronized scope in the launch lock. A verified package digest comes from that lock. Any explicitly declared digest must match it. External providers need verified synchronized scope. Duplicate capability IDs, excess entries, and registration after the freeze are rejected.

## Host settings and proposals

The actual Online host edits settings before the match. Native administrative privileges and display seats do not grant that authority. After an accepted host edit, call `SettingsChanged()`. It returns `false` from a non-host, after countdown is armed, or once the decision has been released. Supply only the provider's own `ConfigDefinition` keys in `hostSettings`, and include their values in the frozen payload through host `Capture`. Guests use that payload even when their local preferences differ. Only registered host keys from a verified provider are removed from the local preference comparison. Other configuration, assembly, package, and declared rule files remain subject to their checks.

| Member | Responsibility |
| --- | --- |
| `ExtensionDescriptor Descriptor { get; }` | Identifies the capability and its data version. |
| `bool IsEnabled { get; }` | Lets the host decide whether to capture this provider in the proposal. Guests and record loading validate incoming rules against the actual payload. |
| `byte[] Capture(PreMatchContext context)` | Returns independent, deterministic bytes from the actual host's settings and context. Return `null` to select native behavior for this provider. |
| `ValidationResult Validate(PreMatchContext context, ReadOnlyMemory<byte> payload)` | Pure validation of format, bounds, and applicable context. Validation can run repeatedly, including before changing the active saved or replayed rules. |
| `void Prepare(PreMatchContext context, ReadOnlyMemory<byte> payload)` | Stages the data for the candidate. Replacement, cancellation, and restoration can repeat this call. |
| `void Cancel()` | Clears that provider's staged state and tolerates repeated calls and partial preparation. |

`PreMatchContext` provides `HostNetworkId`, `Mode`, `NativeAreaSize`, `NativeCircleSize`, `MissingCircleChance`, `MirrorMap`, `ComputerCount`, `Cooperative`, `Seed`, and ordered `Seats`. Mode and size fields carry the native setting values. Each `PreMatchSeat` includes `NetworkId`, `PlayerId`, `Seat`, `Team`, `Race`, and `Role`. The public roles are `Player`, `Observer`, and `Computer`. The observed native snapshot preserves the connected observer's identity with `Seat == -1`. Online checks real connections for confirmations and carries the computer count separately. Each decision is limited to 16 rules and 8192 bytes of canonical encoding, including context and provider fingerprints. Keep each payload nonempty and well below the total budget.

## Confirmation, countdown, and release

1. Online binds the room, revision, actual host, applied settings, seats, and rules to one decision digest. The host validates and stages it. A guest applies trusted native settings, then validates against its resulting context, stages the data, and confirms that exact decision.
2. The host collects confirmations from the current connected participants, including observers, and verifies the seats before arming the native countdown. Each endpoint reports arrival at the end of countdown. The host rechecks context, seats, and arrival before broadcasting release. An outdated acknowledgement, room, or seat snapshot cannot release the match.
3. At the native generation boundary, read the staged state when `Phase == PreMatchPhase.Released`. Keep it reusable for a native rebuild of the same decision until `Cancel`. Preparation and proposal reads happen while the match is still waiting to start.

`Phase` can be `Idle`, `Waiting`, `Incompatible`, `Countdown`, or `Released`. Before release, use `TryReadProposal(string capability, out PreMatchContext context, out byte[] payload)` for lobby summaries. It supplies a read-only context and a copy of the payload. `Reason` exposes runtime diagnostics. Player-facing UI can localize the relevant outcomes. The actual host can revoke the attempt through `CancelStart()` before release. Cancellation, disconnect, seat changes, and provider removal can discard prepared state. A retired attempt remains gated against late messages. An explicit native choice clears that gate. Restore native-compatible map settings when offering that choice.

A connection awaiting its handshake can remain pending. A peer known to lack the pre-match protocol, or a missing, mismatched, or rejecting provider, prevents the extended start. Turning off the rules, or receiving `null` from all providers, takes the native path and its usual version and start checks. A same-version native LAN room completed countdown and generation without rules. The 0.1.26 mixed-version sample verified waiting, confirmed incompatibility, and clearing staged rules. Disabling Q13 reached the existing spawn-pool version check. A complete mixed-version start remains unverified.

## Saves, recovery, and replay

- Online stores a released decision as a versioned record in native settings. A new recording or save reads the same decision. Fresh offline matches and older records without an opening marker follow their corresponding native paths. Recorded decisions supply restoration input even when current lobby preferences differ.
- **Native save selection.** The game enforces its solo restriction first. Online then checks water routing, the existing Pumpkin spawn-pool policy, and the opening decision without writing state. The r16 invalid and missing-provider cases were rejected before queueing. The published r17 queues the same validated, marked `GameState` for the native deferred load. In the cold menu test, a preparation failure in the next `Net.Update` kept the menu available and left native reconstruction untouched. When preparation succeeded, the native loader rebuilt the world before closing the menu. Both paths preserved the source save. Unmarked records use the native entry point.
- **Native loading.** The valid and repeat decisions each entered the native recovery lifecycle once. Corruption, missing providers, incompatible payloads, validation or preparation failures, and rejection by the prior policy produced no native reconstruction or shared restore callbacks. Failed preparation is cleared and Online attempts to re-prepare the previous valid decision. The tested failure kept the active match intact. The next ordinary solo match carried over no previous opening rule or marker.
- **Replay.** Decode once and check the existing spawn-pool policy and opening record on that decoded object before reset, watching, or generation. A valid cold playback from the lifecycle retest generated a world and applied its recorded decision. Cold rejection produced no reset or generation. Rejected hot switches kept the active replay, map, speed, and seek target. The r15 legacy spawn-pool v2 corruption case showed its policy-specific message. The r16 empty native read kept 4× speed and the prior seek target, which playback subsequently reached.
- **Multiplayer receiver.** Native recovery checks the record digest against the active released decision. A mismatch or missing expected marker prevents application, subject also to the existing water-routing and spawn-pool checks. The r16 guest was connected over native LAN and fed the bad record to its native receiver in-process. It rejected once and applied nothing. Simulation continued and each endpoint had seven comparable checks with no differences. Transfer of the bad record across the network and successful recovery of a valid record remain separate checks.

The pre-match interface supplies the opening decision for generation, restoration, and replay. Once the match enters native lockstep, use `ISharedCommandService` and the corresponding command provider for in-match actions. Use the relevant state-extension contract for state that evolves during the match. Territory layout and permissions remain the provider's responsibility.

## Lobby view and current verification

`IPreMatchLobbyView` is available as `ziqi.online.pre-match.lobby`, version 1, in LocalPresentation. `TryReadHostLobby(out PreMatchContext context, out bool canEdit)` exposes the actual host context and edit permission; `HasAppliedRemoteProposal(PreMatchContext context)` reports the applied remote proposal for that context. Use it in presentation and retain the rule registry phase for generation.

The December 7 release passed real two-peer 1.285 native LAN and Territory starts, matching native checksums, and in-match recovery. Earlier numbered opening-r15/r16/r17 observations are historical evidence. Community example execution in the current release remains a separate check.
