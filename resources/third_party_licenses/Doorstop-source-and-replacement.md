# UnityDoorstop 4.5.0 source and replacement instructions

Application developer ZiQi_Star. UnityDoorstop is by NeighTools and its contributors, licensed under GNU LGPL version 2.1. Its full license is included as UnityDoorstop-LICENSE.txt. Original copyright notices remain in the source.

## Exact source and binary

The accompanying UnityDoorstop-v4.5.0-33dab9a67338.zip contains the complete official source at commit 33dab9a6733862eb81869ff08431d9478b28784b, corresponding to tag v4.5.0. Its SHA-256 is a71789ffcb359f6a37c6d2c7bbdd0527231e9db00bf46637693cff88ba7ffb80 (114,921 bytes).

The original Windows release archive is doorstop_win_release_4.5.0.zip, SHA-256 7bb953e8d883c8bde76ced96f6d0e45660ad6e0151880d8ab5856bf4f532b147. Its x64/winhttp.dll is byte-for-byte identical to the manager's loader/winhttp.dll. That DLL's SHA-256 is 8c6cdbc38836dee87e3368f5de1994d7c0ccebf29e4ce7aba3c0981f9375412c. No modifications were made to this library by ZiQi_Star.

The official repository tree at this commit has no git submodules or gitlinks. The archive includes the C source, platform headers, proxy export definitions/templates, xmake.lua, info.lua, build scripts and CI workflow. The extracted Doorstop-build-materials files are convenience copies; the complete archive is authoritative.

[Source repository and exact commit](https://github.com/NeighTools/UnityDoorstop/tree/33dab9a6733862eb81869ff08431d9478b28784b)

[Official Windows release](https://github.com/NeighTools/UnityDoorstop/releases/tag/v4.5.0)

## Rebuild on Windows

1. Extract the source archive to an ASCII path. Install a Windows C/C++ build environment supported by xmake, such as Visual Studio Build Tools with C/C++ tools and the Windows SDK.
2. Read the included upstream README and build.ps1. From the extracted source directory, run PowerShell command .\build.ps1 -Arch x64. The upstream script downloads xmake 2.6.1 on its first run if its local tools/xmake directory is absent. The upstream scripts and CI workflow are provided unchanged.
3. The upstream workflow uses build/windows/x64/release/doorstop.dll and renames it winhttp.dll. Build for the same 64-bit Windows architecture and retain the proxy exports and Doorstop options expected by the game.
4. A compiler/toolchain change or your source changes may produce different bytes. These instructions provide the source and build route; an identical binary rebuild or a modified library's runtime compatibility has not been asserted.

The build scripts refer to the standard compiler, Windows SDK and xmake build tools. No extra third-party source submodule must be fetched for the Doorstop Windows source in this archive.

## Replace the library used by the manager

Doorstop is dynamically loaded from winhttp.dll in the game's directory. The manager prepares this file as part of its loading bootstrap.

The advanced CE2_DOORSTOP_LIBRARY environment variable selects a compatible user-built Doorstop DLL as the source for bootstrap installation. Close the game. Start the manager from a PowerShell session with an absolute ASCII path to your rebuilt DLL, for example:

~~~powershell
$env:CE2_DOORSTOP_LIBRARY = 'D:\CE2Dev\Doorstop\winhttp.dll'
& 'D:\CE2Tools\CircleEmpires2ModManager.exe'
~~~

Use your actual manager filename. Choose the same environment setting for each later manager launch that should use your library. The manager records the selected DLL's installed hash using its normal ownership record. It can transition an intact managed installation to the selected library. PE architecture, exports and behavior of a custom build are the builder's responsibility.

A manually changed game-directory bootstrap that differs from the ownership record is reported as a conflict before replacement. The existing integrity check prevents silently overwriting that change. The supported environment override selects the DLL before managed deployment, so no manual ownership-record edit is required. Clear the environment setting when you want the manager to prepare the bundled original again, provided its recorded installation remains intact.

The manager imposes no additional restriction on modification, replacement or reverse engineering for debugging changes to this LGPL-covered library. Keep its license and corresponding source with redistributions. The rest of the application has its own licensing terms.

## Distribution

The complete source archive accompanies this application in its third_party_licenses/sources resource directory and in the distributable sources directory. Make it available with every release that includes this Doorstop binary, alongside these instructions and the full LGPL text. An offline licenses/export entry should expose the archive as a file that can be extracted. Preserve the source archive and its hash when mirroring the manager.
