# Third-party notices — data-channel-only manager

Application developer ZiQi_Star. Original component authors, copyright notices and licenses are retained.

This distribution uses a data-channel-only WebRTC implementation derived from aiortc. PyAV, FFmpeg and their media/codec DLLs are excluded from the intended build. The final executable archive must confirm their absence. Earlier media-dependency research is retained in the project archive and is outside this distributable resource directory.

## Loader

| Component | Distributed version | Terms and provenance |
| --- | --- | --- |
| BepInEx / Preloader | 5.4.23.5 | BepInEx-LICENSE.txt, MIT |
| HarmonyX / 0Harmony.dll | 2.9.0.0 | HarmonyX-LICENSE.txt and Harmony-original-LICENSE.txt, MIT and retained original Harmony attribution |
| Mono.Cecil / Mdb / Pdb / Rocks | 0.10.4.0 | Mono.Cecil-LICENSE.txt, MIT |
| MonoMod RuntimeDetour / Utils | 22.1.29.1 | MonoMod-LICENSE.txt, MIT |
| BepInEx.Harmony / HarmonyXInterop / HarmonyX2Interop | BepInEx 5.4.23.5 dependency set | bep.harmony-LICENSE.txt, original Harmony notices. BepInEx.Harmony-provenance.json records the parent repository's exact submodule commit. |
| UnityDoorstop / winhttp.dll | 4.5.0, Windows x64 | UnityDoorstop-LICENSE.txt, LGPL 2.1; complete corresponding source and build instructions included |

The MIT permission and warranty texts are included unchanged. Preserve all original attribution when redistributing. The loader binary hashes examined are listed in binary_inventory.json.

UnityDoorstop is an unmodified official library. Its DLL matches the official Windows release byte for byte. Doorstop-source-and-replacement.md explains its exact source, build tools and dynamic replacement through CE2_DOORSTOP_LIBRARY. The full source ZIP is under sources/. No source submodule is missing. Keep this archive with every distribution of the DLL and provide it through the offline licenses export entry. The manager imposes no additional restriction on modification, replacement or reverse engineering for debugging modifications to this LGPL-covered library.

## Python runtime, networking and images

The python/ directory contains the original license/NOTICE/author files supplied with the retained dependency distributions. It covers aiohttp, aioice, aiortc, cryptography, pyOpenSSL, CFFI, pylibsrtp, psutil, Pillow, PyInstaller and the collected transitive dependency notices. Retain entire directory contents and existing NOTICE files.

- The data-channel implementation's separate aiortc license and modification notice identify its upstream copyright and the application changes.
- OpenSSL runtime used by cryptography reports OpenSSL 4.0.3. The cryptography wheel's SBOM and Apache/BSD license texts are retained. openssl-LICENSE.txt is the official version-tagged Apache-2.0 text.
- pylibsrtp retains Jeremy Lainé's BSD-3-Clause terms. libsrtp-LICENSE.txt additionally retains Cisco Systems' native library BSD terms.
- Pillow's supplied license includes its incorporated image-library terms.
- CPython-LICENSE.txt preserves the Python runtime terms. tcl-tk/ retains available local Tk license terms.
- PyInstaller COPYING.txt includes its GPL terms and bootloader exception permitting combined application distribution.

The files were collected from installed dependency distributions and official upstreams. Download provenance is in upstream_sources.json; files.sha256 records local contents. Metadata alone is not a claim about actual inclusion. The final build determines the subset of components used.

## Source and build materials

The UnityDoorstop source archive and convenience build material copies are included. Source provenance is fixed by tag, commit and SHA-256. Other included components retain their applicable permissive-license texts and attribution. Preserve any additional applicable vendor notices in the dependency wheels and final runtime.

The external sources directory should accompany the executable through the same distribution channel. Keep the source ZIP accessible as a file; an offline directory export is sufficient to expose the copy embedded in the application.

## Final packaging check

Recursively include this directory. Include user_guide_en.html and Mod包格式_en.md with the Chinese documents. Provide an offline licenses entry that can export the directory, including its sources ZIP. Confirm the final executable contains no av package, FFmpeg libraries or codec DLLs from the earlier media stack. Any changed or newly added native dependency requires its matching notices.

This inventory documents collected materials and the source/replacement route. Verification of the final frozen artifact and the replacement integration is recorded separately by the build owner.
