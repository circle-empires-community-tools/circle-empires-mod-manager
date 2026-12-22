# Pre-match rule providers

Author ZiQi_Star. The current Online Services 0.1.38 and Mod Framework 0.1.5 packages are published with API v1. Historical opening-r17 checks are recorded in the SDK release association. The service key is `ziqi.online.pre-match` and the service version is `1`. Framework API v1 supplies service discovery.

1. Read the [pre-match rule contract](sdk/contracts/pre-match-en.md) for settings that affect the initial map or opening layout. Capture the real host's settings, validate and stage them against the same native context, then let native generation consume the released rules.
2. Use the [minimal example](sdk/examples/PreMatchProviderExample/README-en.md) to trace the lifecycle without a map-generation patch. Compile offline with the existing BepInEx, Framework API, and published Online references.
3. Tools can read the [capability entry](sdk/capabilities/online-pre-match.json). The service key identifies the registry. Each provider declares its own capability name, capability version, and payload version.

In-match actions still enter native lockstep through the existing shared command service. Capability checks, lobby previews, and persistent extension state each have their own lifecycle. The contract lists the verified save selection, cold replay, and rejection cases. The LAN rejection used the native receiver inside a genuinely connected guest. The published seven-Mod combination was verified on 1.285 with a two-peer Territory opening, native same-match snapshot recovery and four matching native checksums after recovery. Community examples, other providers and records requiring older exact identities retain their own verification scope.
