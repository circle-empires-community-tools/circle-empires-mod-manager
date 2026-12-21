# Framework SDK v1 developer guide

By ZiQi_Star. The Framework, Online and Replay versions below are published. Use this SDK to compile and test in an isolated environment. [SDK files and versions](sdk/README.md)

The [pre-match rules API](developer-prematch-en.md) has a separate compile example and requirements for Online 0.1.37 and Framework 0.1.4.

| Runtime | Mod ID | Published package version | Load scope |
| --- | --- | --- | --- |
| Framework | `cn.ziqi.ce2.framework` | 0.1.4 | Local |
| Online | `cn.ziqi.ce2.online` | 0.1.37 | Synchronized |
| Replay | `cn.ziqi.ce2.replay` | 0.1.10 | Local |

The SDK assembly is `CE2.Framework.Api.dll`. It targets `netstandard2.1` and exposes API version 1 in the `ZiQi.CE2.Framework` namespace. The export includes a compile-only reference assembly built from the same pinned public source without debug symbols. The bundle manifest lists separate SHA-256 digests for this reference assembly and the support assembly used in runtime tests. The game loads the support assembly supplied by the Framework mod. Package versions, API versions, the Online protocol and capability versions are tracked separately. The current packages target game build 1.285. Historical example tests are recorded in the SDK release association. Check the loaded package and assembly versions when installing or updating. [Framework public contract](sdk/contracts/framework.md)

## Build in a clean directory

Extract the export to a separate directory. Use a .NET SDK that supports `netstandard2.1`, a legally installed copy of the game and the matching BepInEx installation. Set these MSBuild properties to paths in your environment:

| Property | Points to |
| --- | --- |
| `FrameworkApiPath` | The exported `CE2.Framework.Api.dll` |
| `LoaderCore` | The core directory containing `BepInEx.dll` |
| `GameManaged` | The game's Managed directory containing `UnityEngine.dll` and `UnityEngine.CoreModule.dll`. The shared provider also uses `Newtonsoft.Json.dll` from this directory. |

Run this command in the example directory. Substitute `SharedProviderExample.csproj` or `ReplayExample.csproj` for the other examples.

```powershell
dotnet build LocalUiExample.csproj -c Release "-p:FrameworkApiPath=$api" "-p:LoaderCore=$loader" "-p:GameManaged=$managed"
```

Set `$api`, `$loader` and `$managed` to the paths described above first. The projects use these assemblies as compile references. When packaging an example as a mod, use its own entry DLL and the standard package declarations and assets. The Framework runtime supplies the API support assembly.

## Module lifetime

In BepInEx `Awake`, check `FrameworkAccess.IsReady` and register an `IFrameworkModule` through `FrameworkAccess.Current.RegisterModule`. Use a descriptor that matches the loaded mod identity and version. Framework calls `Initialize(IModuleContext)` on the main thread. Use `Own` or `OwnCleanup` for resources that belong to the module. Framework holds the module even if the game detaches the BepInEx wrapper during startup. Dispose the module context on the main thread for an intentional unload.

## Three examples

| Example | Targeted verification | Runtime prerequisites and behavior |
| --- | --- | --- |
| [Local UI](sdk/examples/LocalUiExample/README.md) | Compiled. Native verification covered the local hotkey and button callbacks. The code uses `IUiService` and includes language refresh and hotkey conflict handling. | Framework. Press F10 in a match to open the window. Its message button writes to the local log. |
| [Synchronized provider](sdk/examples/SharedProviderExample/README.md) | Compiled and passed an isolated managed smoke test. The native two-peer test verified application of the authenticated sender's command and matching state on both peers. | Framework and compatible Online. Every participating peer uses the same verified synchronized sample. Use the sample package declaration and let the manager generate a launch lock that matches the loaded package. Once the match negotiates the sample capability, press F9 to set your own example mark. |
| [Replay presentation extension](sdk/examples/ReplayExample/README.md) | Compiled. Native verification covered capture and restore of local UI extension state. The example uses `IExtensionStateProvider` to store panel visibility in one byte and validate the version and payload digest. | Framework and Replay. Press F9 to toggle the local panel. Compatible Online supplies multiplayer tracks and shared state capabilities. |

Check the negotiated capability with `IOnlineSessionService.HasCapability` before calling `ISharedCommandService.Submit`. After `Queued`, subscribe with `Observe` for the final result. `Applied` confirms execution at the actual game and lock steps. `Rejected` gives a reason. A synchronized provider registers through Online's `ISynchronizedCommandRegistry` and validates the trusted actor. The replay example registers `LocalPresentation` state through `IModuleContext.Extensions` and restores only its panel. [Replay extension contract](sdk/contracts/replay.md)

All three examples built from a clean directory. The table describes each targeted native check. The two-peer test ran in a same-host isolated environment. [Adapter coverage](pending-en.md)
