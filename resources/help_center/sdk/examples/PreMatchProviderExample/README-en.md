# Pre-match rule provider compile example

This example demonstrates one host-selected integer. Runtime registration requires a managed launch and a launch lock that verifies the plugin ID, package version, assembly SHA-256, and synchronized scope. The build checks the API signatures. Runtime registration, multiplayer startup, and loading records require separate verification.

The example declares hard runtime dependencies on Framework and Online because it demonstrates a multiplayer-only API. A plugin with offline gameplay should isolate its Online-specific code and enter that path only after checking the loaded version and capability.

`Opening/Enabled` defaults to off and `Opening/Intensity` defaults to 2. When the host enables the rule, `Capture` encodes a value from 1 through 3 in a single byte. Guests and record restoration use the supplied decision. The pure `Validate` callback checks the context, length, and range. The two `ConfigDefinition` entries identify host preferences. A guest may retain different local settings.

`Prepare` stages the validated value. `TryReadReleased` exposes it only in the `Released` phase. Repeated reads preserve the value for native rebuilds, and `Cancel` can clear it repeatedly. A lobby settings UI should call `SettingsChanged()` after an edit and handle rejection. The example adds no lobby controls, game hooks, or map rules.

Set `OnlineApiPath` to `CE2.Online.dll` from the installed or extracted published Online Services 0.1.38 package. Set `FrameworkApiPath` to the SDK's `CE2.Framework.Api.dll` compile reference, then specify the BepInEx `core` and game `Managed` directories. The example previously built offline against opening-r10 and was reviewed against r17. Online Services 0.1.38 retains those public signatures. A separate build and runtime check applies to the current release.

```powershell
dotnet build PreMatchProviderExample.csproj -c Release `
  "-p:FrameworkApiPath=$FrameworkApiPath" "-p:OnlineApiPath=$OnlineApiPath" `
  "-p:LoaderCore=$LoaderCore" "-p:GameManaged=$GameManaged"
```
