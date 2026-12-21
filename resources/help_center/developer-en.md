# Circle Empires 2 developer entry

Maintained by ZiQi_Star. index.json is the versioned machine-readable capability index. published means a released contract; internal is implementation reference, not a stable SDK; unreleased is pending and unavailable to callers today.

Workflow: capability index → check interface version and context → call public interfaces → run relevant tests → package and publish.

Read the [published package contract](package-en.md). Current integration starts with BepInEx plugin initialization, optional Ready and the manager package schema. A public method, decompilation result or internal class does not establish a public SDK. Prefer public contracts, then published integration methods; document genuine gaps before adding implementation. Avoid duplicating input interception, lockstep, recovery or replay.

## Minimal logging plugin

The bundle contains [source](examples/MinimalMod.cs), [build project](examples/MinimalMod.csproj), [package metadata](examples/manifest.json) and [manager metadata](examples/ce2mod.json). From examples run:

```powershell
dotnet build MinimalMod.csproj -c Release "-p:GameManaged=<your matching game Managed directory>" "-p:BepInExCore=<matching loader core directory>"
```

Provide a .NET SDK, your legally obtained game 1.280 and BepInEx 5.4.23.5. This bundle includes no game or loader assemblies. Replace the example author, GUID and package name. Awake writes a Hello log and sets Ready after initialization. Do not assume background work runs on the game thread; do not mark failed initialization as ready. Release your own events, hooks and resources on exit.

This example covers compilation and loading only. Follow the package standard to add required files and your own 256×256 icon, import into a separate test profile, launch and inspect actual loading logs. A successful build does not prove game behavior. It does not expose framework UI, shared Online commands or replay extensions.

## Public SDK

Framework 0.1.0, Online 0.1.15 and Replay 0.1.0 are available in the store. The export includes their public definitions, a compile-time reference, and three examples. See the [public SDK guide](framework-sdk-en.md) for prerequisites and verification.

Online 0.1.27 and Framework 0.1.1 provide the [pre-match rules API](developer-prematch-en.md), with a bilingual contract and a compile example.
