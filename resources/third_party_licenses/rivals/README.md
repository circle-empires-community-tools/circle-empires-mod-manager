# Rivals x86 loader notices

Application developer ZiQi_Star. The Rivals loader uses separately distributed, unmodified official Windows x86 binaries.

| Component | Distributed version | License |
| --- | --- | --- |
| BepInEx and BepInEx.Preloader | 5.4.23.3 | MIT, BepInEx-LICENSE.txt |
| HarmonyX and original Harmony notices | 2.9.0 | MIT, HarmonyX-LICENSE.txt and Harmony-original-LICENSE.txt |
| BepInEx.Harmony and interoperability assemblies | Commit d4cdcb4cdeac14a0b77012165f5f5a9f5032a9fa | MIT, bep.harmony-LICENSE.txt and original Harmony notices |
| Mono.Cecil and associated assemblies | 0.10.4 | MIT, Mono.Cecil-LICENSE.txt |
| MonoMod.RuntimeDetour and MonoMod.Utils | 22.1.29.1 | MIT, MonoMod-LICENSE.txt |
| UnityDoorstop winhttp.dll | 4.4.0 x86 | GNU LGPL 2.1, UnityDoorstop-LICENSE.txt, full corresponding source included |

The BepInEx source projects at the exact release commit declare the dependency versions above. All DLLs in loader-rivals come from its official release, and the native winhttp.dll also matches the official standalone Doorstop x86 release. See provenance.json for exact references and binary SHA-256 digests. No game files, third-party authored Mods or icons are included in this directory or loader-rivals.

## UnityDoorstop corresponding source

UnityDoorstop-v4.4.0-851712bf.zip is the complete official source at commit 851712bfef21c90e01c951e024609e76716d55f9, corresponding to tag v4.4.0. Its SHA-256 is 52aa044997ad419b903dff11a0f0527b62e9091db055a25c71ec9b896cb912cf (107,026 bytes). All 55 Git file blobs were checked against the untruncated repository tree, which has no gitlinks.

To rebuild on Windows, extract the archive to a clean directory and install the C/C++ toolchain supported by xmake, including a Windows SDK. Read the upstream README and build.ps1. Run:

```powershell
.\build.ps1 -Arch x86
```

The upstream build script uses xmake 2.6.1 and may fetch it on first use. The upstream Windows release packaging uses build/windows/x86/release/doorstop.dll under the name winhttp.dll. An independent rebuild can produce different bytes. Ensure the native binary has the PE machine type 0x014c and implements the expected proxy exports.

The manager loads Doorstop through the game's winhttp.dll and supports substituting a compatible user-built x86 library via the RIVALS_DOORSTOP_LIBRARY environment variable. Close the game and select Rivals in the manager. Set RIVALS_DOORSTOP_LIBRARY to the rebuilt DLL's absolute path in the process environment before starting the manager. Its ownership checks continue to apply when changing or restoring a managed bootstrap. Clear the variable to return to the bundled library. CE2 uses its own CE2_DOORSTOP_LIBRARY setting.

The manager imposes no additional restriction on modification, replacement or reverse engineering for debugging changes to this LGPL-covered component. Preserve the full source archive and this notice in every distribution of the bundled native DLL. Make the archive accessible to the recipient as a file, including through the manager's offline license access.

Official upstream references:

- [BepInEx 5.4.23.3](https://github.com/BepInEx/BepInEx/releases/tag/v5.4.23.3)
- [BepInEx exact source tree](https://github.com/BepInEx/BepInEx/tree/0d627cdcf46a732579db6761009749c1e0436327)
- [UnityDoorstop 4.4.0](https://github.com/NeighTools/UnityDoorstop/releases/tag/v4.4.0)
- [UnityDoorstop exact source tree](https://github.com/NeighTools/UnityDoorstop/tree/851712bfef21c90e01c951e024609e76716d55f9)

The packaged bytes and full-source association were verified. Runtime compatibility, the actual game launch and a rebuilt library substitution still require a legitimately installed Rivals test environment.
