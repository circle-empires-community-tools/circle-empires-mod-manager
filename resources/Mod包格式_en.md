# Circle Empires 2 Mod Development and Upload Standard

The multi-game manager retains schema 1. Declare game_id as ce2 or rivals inside ce2mod.json. The omitted field defaults to CE2 for earlier packages. Canonical Rivals submissions explicitly declare rivals, use the verified native build and SHA-256 of Managed/Assembly-CSharp.dll, and compile for the separate x86 loader. Historical mod.json ZIPs are supported as local legacy imports.

Maintained by ZiQi_Star. Package schema **1**. The minimal example targets Windows Steam game **1.280** with **BepInEx 5.4.23.5**. Mod ID dependency rules and the unified account flow in this guide apply to manager **1.3.0**. Account features require a compatible store service. Use a .NET SDK and target netstandard2.1. References to BepInEx, UnityEngine and UnityEngine.CoreModule come from the matching loader and game Managed folders. Set Private=false for these references. Reference HarmonyX and game assemblies when needed.

## Plugin entry

~~~csharp
using BepInEx;

[BepInPlugin("example.ce2.hello", "Hello CE2", "1.0.0")]
public sealed class HelloMod : BaseUnityPlugin
{
    public bool Ready { get; private set; }

    private void Awake()
    {
        Logger.LogInfo("Hello from Circle Empires 2");
        Ready = true;
    }
}
~~~

A public read-only boolean Ready is optional. Set it after successful initialization so the manager can report readiness. Keep the GUID and version consistent with the package metadata. Use BepInDependency for plugin initialization dependencies where required.

## ZIP layout

~~~text
Example-HelloMod-1.0.0.zip
  manifest.json
  ce2mod.json
  README.md
  icon.png
  plugins/HelloMod.dll
  config/Example.HelloMod.json    (optional)
~~~

The four required files are at the ZIP root, with exactly these names and capitalization. Save text as UTF-8. Use a 256×256 PNG icon. Include the author's name, functionality, dependencies, multiplayer requirements and third-party credits in README.

ZIP compressed size and total uncompressed size each have a 128 MiB limit. There may be at most 2,000 entries including directories. Each JSON manifest is at most 64 KiB. Use Stored or Deflate compression. Encrypted ZIPs, symlinks, absolute paths, parent traversal, Windows reserved names, invalid Windows path characters and case-insensitive file collisions are rejected. Entry headers and CRCs are checked.

Files in subdirectories belong under plugins/ or config/. Allowed extensions are .dll, .json, .cfg, .txt, .md, .png, .pdb, .xml, .assetbundle and .bundle.

## manifest.json

~~~json
{
  "name": "HelloMod",
  "version_number": "1.0.0",
  "description": "A minimal Circle Empires 2 plugin.",
  "website_url": "",
  "dependencies": ["BepInEx-BepInExPack-5.4.2305"]
}
~~~

| Field | Requirement |
| --- | --- |
| name | Required. Stable package name, 1–80 ASCII letters, digits or underscores. |
| version_number | Required. Three decimal components, each 0–9999. No leading zero in a multi-digit component. |
| dependencies | Required string array. Each entry is an exact Author-Package-Version reference, up to 180 characters. |
| description | Functional summary. Keep within 250 characters for Thunderstore compatibility. |
| website_url | Project URL, or an empty string. |

The loader reference above is provided by the manager. Declare the actual versions required by other Mods. The manager prepares locally available dependencies and shows yellow warnings on the requiring Mod for missing, mismatched or cyclic dependencies, without blocking download, update or launch. It loads one version per Mod ID, honors the user's explicitly selected version and does not silently downgrade it. Online service is never enabled implicitly. Plugin dependency attributes should also reflect requirements. Allowing launch does not guarantee that a plugin can initialize without its prerequisites.

## ce2mod.json

~~~json
{
  "schema": 1,
  "id": "example.ce2.hello",
  "author": "Example",
  "title": "Hello CE2",
  "game_build": "1.280",
  "game_sha256": "8845d4bcef475cfd1c346db27ce330a2a28ab035861bed4b7ec8eecba6317f7e",
  "entry": "plugins/HelloMod.dll",
  "protocol": null,
  "load_scope": "local",
  "sync_config": []
}
~~~

| Field | Requirement |
| --- | --- |
| schema | Required integer 1. |
| id | Required plugin GUID, identical to BepInPlugin. A reverse-domain style is recommended. |
| author | Required stable author/team identifier used in dependency references. |
| title | Display name, including non-ASCII names if desired. |
| game_build | Required tested game build. 1–40 ASCII characters, starting with a letter/digit, then letters/digits, dots, underscores, plus or minus signs. |
| game_sha256 | Required 64 hexadecimal digits for the target game's Project.Runtime.dll. |
| entry | Required existing file under plugins/, with an exact case-sensitive path and lowercase .dll suffix. |
| protocol | Optional application-specific multiplayer protocol identifier, or null. |
| load_scope | Optional: exactly local or synchronized, describing this version’s behavior. Shown as a green Local load or orange Multiplayer sync badge. |
| sync_config | Optional array of existing package files under config/ that participate in multiplayer comparison. Use [] if unnecessary. |

The id and author fields accept 1–100 ASCII letters, digits, dots, underscores or hyphens. IDs also obey Windows filename restrictions. Display names and descriptions must be valid UTF-8 text. Some author packages carry an additional informational author_display field; author remains the required dependency identity.

Obtain the target hash in PowerShell with Get-FileHash -Algorithm SHA256 -LiteralPath '.../Managed/Project.Runtime.dll'. A different target build/hash produces an advisory warning, and the manager permits launch. Runtime success still depends on the plugin and game APIs.

### Dependencies by Mod ID

Manager 1.3.0 accepts a `dependency_rules` array in `ce2mod.json`. Keep the Thunderstore string array in `manifest.json.dependencies`, including the loader reference. Both declarations can coexist. The new field requires a manager and store that support this contract.

~~~json
{
  "dependency_rules": [
    {"id": "example.ce2.provider", "version_range": ">=1.2.0 <2.0.0", "required": true, "when": "always"}
  ]
}
~~~

Declare at most 256 rules. Use the prerequisite Mod's actual GUID for `id` and declare each ID once. `version_range` matches a three-part numeric package version. It supports exact versions, `=` and `==`, inequality comparisons, intersection with spaces or commas, alternatives with `||`, `^1.2.3`, `~1.2.3`, `1.x`, `1.2.*`, `*` and `1.2.3 - 2.0.0`. Package, interface, protocol and capability versions are separate. Prerelease and build suffixes and abbreviated versions such as `1` and `1.2` are outside this grammar.

`required` defaults to `true`. `when` defaults to `always` and also accepts `multiplayer`. Required prerequisites enter the load order when the profile allows them. Optional ones require an explicit selection. The multiplayer condition is evaluated in the actual multiplayer context. The Online service always requires explicit activation. Missing, incompatible and cyclic prerequisites produce warnings. The manager still starts with the single version selected by the user. Plugins should check available capabilities and disable affected features when prerequisites are missing.

Readers that support this contract check the central directory budget (up to 4 MiB) before reading entries. Ordinary single-disk Stored or Deflate ZIPs provide the broadest compatibility. Small single-disk ZIP64 archives can use a standard fixed end record or only ZIP64 local headers. Split archives, ZIP64 with prefixed bytes or extensible end records, and central-directory signatures are unsupported.

## Loading, profiles and multiplayer

Add → Import Mod imports a ZIP to the library. Add selects Mods for a profile; each profile selects one version per GUID. Older installed versions can be selected. Removing a Mod affects the current profile.

At launch, plugin payloads are prepared in a separate per-Mod plugin directory. Configuration files keep their package-relative paths under BepInEx config/. Use namespaced filenames to avoid conflicts. Package defaults are prepared again for each launch; a plugin that needs persistent settings must manage their persistence.

Load scope is separate from feature tags. local means that peers need not install this Mod; it must not change lockstep simulation on only one client. synchronized means that all peers must load it and it participates in consistency comparison. Classification belongs to a specific version. Old packages without a declaration or an approved exact ID/version/ZIP-hash classification show Scope unverified and are conservatively compared as synchronized. An approved exact classification takes precedence without rewriting historical ZIPs.

All actual loaded Mods remain recorded in the launch lock and logs. Online versions supporting this field exclude local-only differences; older Online versions may still compare all Mods. If either side is synchronized, has no classification, or declares a conflicting scope, a difference is reported. This does not add a manager download, update or launch block. GUIDs, versions, DLL hashes, effective order and synchronized configuration remain comparison inputs. Declaring a scope or protocol does not implement synchronization; use native synchronized commands or a verified protocol for multiplayer behavior.

For a first plugin or changed entry/dependency/format, confirm import, resolution, launch readiness and the feature itself. For later updates, test the changed behavior and reuse applicable existing evidence. Record the actual multiplayer scenarios tested.

## Publishing

Use Mod Store → Upload Mod to select a ZIP and choose **1–5 controlled feature tags**. Tags classify functionality and are separate from load_scope. The summary is limited to 300 characters; the full description is plain text limited to **65,536 UTF-8 bytes**. Structural and integrity validation makes an accepted package available for search and subscription.

Manager 1.3.0 uses the developer account to publish. Credentials saved by older managers can be used to claim legacy author identities. Keep publisher-keys.json private and retain a backup when moving devices. Reserved official identities are protected. An identical ZIP/version can be submitted again without changing tags or release times. Different bytes under the same ID/version are rejected; increase the version number instead of replacing a published package.

The upload form accepts exact Author-Package-Version prerequisites, typed per line or selected through a store search. Use the real package name, not a localized title. The loader prerequisite is retained. Dependency changes are applied only to manifest.json in an owned temporary ZIP, preserving the source ZIP and older published packages. Confirm the **actual final upload SHA-256**, tags and dependency list before public submission. Dependency changes belong to a new package version, not a metadata edit of an existing release.

An upload does not overwrite existing author-maintained summaries or full descriptions unless the author explicitly edits those fields. If publication succeeds but saving metadata fails, the manager reports “Published; metadata was not saved” separately. Edit the metadata later rather than changing the bytes of an already published version.

Distribute only code and assets you have permission to redistribute. Preserve third-party copyright, license and source-availability requirements. Package the plugin's own runtime dependencies where permitted. Game assemblies and the manager's loader are supplied by the local runtime.

### Unified accounts and existing author identities

When connected to a compatible store, manager 1.3.0 shows work and feedback controls according to the account role. Browsing, subscribing, downloading, launching and ordinary feedback remain available while signed out. Ordinary accounts open by name without a password, and the same name shares the same configuration space. The developer setup for first upload or author claim uses the package's valid ASCII `author` identity and a password. Upgrading an ordinary account preserves its configuration and revokes its passwordless sessions. A developer account can link multiple claimed historical author identities.

Select an existing author identity to claim it with the original local publisher credential. Contact the administrator for recovery if the credential is missing. After a successful claim, sign in as the developer to maintain that author's works and feedback. The old credential loses write access to claimed works. An administrator uploading on an author's behalf preserves the package author and work ownership. Older managers and unclaimed author identities follow the transition flow provided by the store.

## Store metadata, subscriptions and feedback

- Search covers names, authors, IDs, summaries, feature tags and Chinese/English aliases. Select multiple feature tags and filter scope separately. Refresh retains the query, filters, order and a surviving selection; failure retains previous results. Refresh itself does not download files or change profiles. Name, Author, Version, Scope, Published and Last updated support header sorting across the full directory before pagination.
- Published is the work's first public release; Last updated is its latest actual program version release. Unknown historical times show “—”; migration does not invent release times. Editing display metadata does not count as a program update. Details reads the exact ID/version/ZIP hash's description, dependencies and tags, with an offline local README fallback. Unknown dependency metadata is explicitly marked unknown and does not establish that no prerequisites are required.
- Edit metadata uses the developer account linked to the author identity to maintain the author's summary, full description and tags without republishing a DLL. Author visibility hides or restores a listing independently and cannot remove administrator restrictions. A matching author name grants no access. Changes to identity, version, actual dependencies, scope or behavior belong in a new package version rather than a display metadata PATCH.
- Subscribe obtains the package and continues tracking new versions and required prerequisites. Auto update is on by default, with global and per-Mod switches in Subscriptions. Candidates wait until the game and room exit before application. Previous versions remain selectable from the local library. Subscription, installed files, profile membership and enabled state are separate; new members stay disabled. Prerequisites explicitly disabled or removed from a profile are not silently enabled or re-added. Cancelling one subscription does not delete packages needed by other works.
- Missing prerequisites, required-versus-actual version differences and target build differences are advisory. Download, update, explicit version selection and launch remain available. Only the user's selected version of an ID is loaded; an old dependency declaration does not silently downgrade it. Document actual limitations without prerequisites, single-player/multiplayer scope and tested scenarios in README and the full description. Permission to continue is not evidence of runtime correctness.
- Manual feedback lets the sender explicitly choose recipient authors and related Mods. Review recipients, text and image sharing before submission. Authors can read only necessary sanitized feedback explicitly addressed to them and authorized attachments. Linking a work alone grants no access; leaving authors empty routes uncertain or manager issues to the maintainer. Messages and feedback on the home screen shows unread counts. Authors sign in to the developer account linked to their author identity to read their inbox; administrators can view all new feedback. Automatic diagnostics and historical private reports are not broadcast to authors.

## Reference documentation

[BepInEx plugin entry and attributes](https://docs.bepinex.dev/articles/dev_guide/plugin_tutorial/2_plugin_start.html)

[Thunderstore package format](https://wiki.thunderstore.io/mods/creating-a-package)
