
# 环形帝国2 Mod 开发与投稿标准

多游戏管理器沿用 schema 1。在 ce2mod.json 的 game_id 字段声明 ce2 或 rivals，字段缺失时按 CE2 旧包处理。Rivals 规范投稿必须显式声明 rivals，按实际原生游戏构建与 Managed/Assembly-CSharp.dll SHA-256 填写目标字段，并使用独立 x86 加载器编译。历史 mod.json ZIP 仅支持本地兼容导入。

包格式版本 **1**。最小示例以 Windows Steam 版《环形帝国2》**1.280** 和管理器内置的 **BepInEx 5.4.23.5** 验证。示例可本地导入，商店和版本提醒由正式管理器提供。本文的按 Mod ID 声明依赖与统一账号流程适用于管理器 **1.3.0**，账号功能需要连接支持统一账号的商店服务。

## 1. 从最小插件开始

准备 .NET 8 或 9 SDK，并在同一个开发目录新建 `MinimalMod.cs` 和 `MinimalMod.csproj`。示例插件启动时写一行日志，用于确认编译、安装和启动链路。将示例作者、包名和 GUID 换成自己的标识。BepInEx 的插件入口、元数据和依赖声明可查阅官方开发文档。 [BepInEx 插件开发文档](https://docs.bepinex.dev/articles/dev_guide/plugin_tutorial/2_plugin_start.html)

```csharp
using BepInEx;

[BepInPlugin("example.ce2.hello", "环2最小插件", "1.0.0")]
public sealed class MinimalMod : BaseUnityPlugin
{
    public bool Ready { get; private set; }

    private void Awake()
    {
        Logger.LogInfo("Hello from Circle Empires 2");
        Ready = true;
    }
}
```

`Ready` 是可选的公开只读布尔属性。提供它时，在初始化成功后再设为 `true`，便于管理器准确显示加载结果。

```xml
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>netstandard2.1</TargetFramework>
  </PropertyGroup>
  <ItemGroup>
    <Reference Include="BepInEx">
      <HintPath>$(BepInExCore)/BepInEx.dll</HintPath>
      <Private>false</Private>
    </Reference>
    <Reference Include="UnityEngine">
      <HintPath>$(GameManaged)/UnityEngine.dll</HintPath>
      <Private>false</Private>
    </Reference>
    <Reference Include="UnityEngine.CoreModule">
      <HintPath>$(GameManaged)/UnityEngine.CoreModule.dll</HintPath>
      <Private>false</Private>
    </Reference>
  </ItemGroup>
</Project>
```

```powershell
$Ce2Managed = 'D:\SteamLibrary\steamapps\common\Circle Empires 2\Circle Empires 2_Data\Managed'
$Ce2BepInEx = 'D:\CE2Dev\BepInEx\core'
dotnet build .\MinimalMod.csproj -c Release "-p:GameManaged=$Ce2Managed" "-p:BepInExCore=$Ce2BepInEx"
```

用实际的游戏 `Managed` 目录和同版本 BepInEx 的 `core` 目录替换上面的示例路径。编译产物是 `bin/Release/netstandard2.1/MinimalMod.dll`。调用游戏 API 或 Harmony 时，按需引用相应游戏程序集或 `0Harmony.dll`，并将其设为 `Private=false`。发布包只包含自己的插件和允许分发的运行依赖，游戏程序集和管理器内置加载器均由玩家环境提供。

## 2. 准备发布包

```text
Example-MinimalMod-1.0.0.zip
├── manifest.json
├── ce2mod.json
├── README.md
├── icon.png
├── plugins/
│   └── MinimalMod.dll
└── config/                    # 可选
    └── Example.MinimalMod.json
```

四个必需文件按上图直接放在 ZIP 根目录，文件名区分大小写。使用 UTF-8 保存 JSON 和 README。发布用图标采用 **256×256 PNG**。管理器检查 `icon.png` 文件名，256×256 是这里采用的图标规格，也是 Thunderstore 的发布要求。 [Thunderstore 包制作说明](https://wiki.thunderstore.io/mods/creating-a-package)

从打包目录直接选中文件和子目录压缩，避免在 ZIP 里再套一层 Mod 名文件夹。例如，先把文件按上述结构放入 `Package`，然后执行以下命令。

```powershell
$Ce2PackageFiles = Get-ChildItem -LiteralPath .\Package | Select-Object -ExpandProperty FullName
Compress-Archive -LiteralPath $Ce2PackageFiles -DestinationPath .\Example-MinimalMod-1.0.0.zip
```

包的压缩体积与文件解压后体积总和各自最多 **128 MiB**，最多 **2,000 个 ZIP 条目**（文件与目录合计）。两份 JSON 清单各自最多 **64 KiB**。子目录中的文件仅放在 `plugins/` 或 `config/`。压缩方式使用 ZIP 的存储或 Deflate，路径使用正斜杠，禁止绝对路径、`..`、Windows 保留名、符号链接和加密 ZIP 条目。按忽略大小写检查重名。

当前扩展名白名单为 `.dll`、`.json`、`.cfg`、`.txt`、`.md`、`.png`、`.pdb`、`.xml`、`.assetbundle`、`.bundle`。启动时，插件及其随包资源会进入本次启动独立的插件子目录，配置文件按相对路径进入本次启动的 BepInEx `config/`。用作者或 Mod 标识为配置命名，避免不同 Mod 写入相同路径。随包资源可从插件 DLL 所在目录查找。

## 3. 填写两份清单

### manifest.json

```json
{
  "name": "MinimalMod",
  "version_number": "1.0.0",
  "description": "一个用于验证编译和加载流程的环2示例插件。",
  "website_url": "",
  "dependencies": [
    "BepInEx-BepInExPack-5.4.2305"
  ]
}
```

| 字段 | 填写规则 |
| --- | --- |
| `name` | 必填。稳定的包名，1–80 个英文字母、数字或下划线。 |
| `version_number` | 必填。三段数字，每段 0–9999。多位数字不得以 0 开头。与 `BepInPlugin` 声明的版本保持一致。 |
| `dependencies` | 必填。字符串数组。每项是精确的 `作者-包名-版本`，单项最多 180 字符。 |
| `description` | 写清功能和适用场景。需要兼容 Thunderstore 发布时，控制在 250 字符内。 |
| `website_url` | 项目主页，可以为空字符串。 |

依赖管理器内置加载器时，使用示例中的精确引用。依赖其他 Mod 时，如实声明所需版本。管理器按依赖关系准备本地可用插件；缺失、版本不符或循环依赖只在使用方显示黄色警告，不阻止下载、更新或启动。同一 Mod ID 只加载用户明确选择的一版，不因旧前置要求自动降级；未启用的联机服务不会被依赖暗中启用。需要 BepInEx 约束初始化顺序时，在插件代码里也用 `BepInDependency` 指向被依赖插件的 GUID。管理器允许继续不代表插件能在缺少前置时正常运行。 [BepInEx 插件依赖文档](https://docs.bepinex.dev/articles/dev_guide/plugin_tutorial/2_plugin_start.html#specifying-metadata-with-attributes)

### ce2mod.json

```json
{
  "schema": 1,
  "id": "example.ce2.hello",
  "author": "Example",
  "title": "环2最小插件",
  "game_build": "1.280",
  "game_sha256": "8845d4bcef475cfd1c346db27ce330a2a28ab035861bed4b7ec8eecba6317f7e",
  "entry": "plugins/MinimalMod.dll",
  "protocol": null,
  "load_scope": "local",
  "sync_config": []
}
```

| 字段 | 填写规则 |
| --- | --- |
| `schema` | 必填，整数 `1`。 |
| `id` | 必填，建议使用自己的反向域名作为 GUID。与 `BepInPlugin` 的第一个参数逐字一致。 |
| `author` | **必填署名**。填写稳定的作者或团队标识。其他 Mod 依赖此包时用这个字段。 |
| `title` | 管理器显示的 Mod 名称，可用中文。 |
| `game_build` | 必填。填写测试过的游戏版本，例如 `"1.280"`。长度 1–40 位，以英文字母或数字开头，之后也可用点、下划线、加号或连字符。 |
| `game_sha256` | 必填，当前目标游戏 `Project.Runtime.dll` 的 SHA-256。填写目标版本实际文件的 64 位十六进制哈希，可用下方命令取得。 |
| `entry` | 必填，包内实际存在的主插件 DLL，位于 `plugins/` 下。路径和大小写与 ZIP 内一致，后缀写成小写 `.dll`。 |
| `protocol` | 可选，自带联机协议时填写其版本，普通 Mod 可填 `null`。 |
| `load_scope` | 可选，仅 `local` 或 `synchronized`。按此版本实际行为填写；分别显示绿色「本地加载」与橙色「联机同步」。 |
| `sync_config` | 可选。列出参与联机一致性比对的包内规则文件，路径必须指向 `config/` 下的实际文件，无额外规则文件时用空数组。 |

### 按 Mod ID 声明依赖

管理器 1.3.0 在 `ce2mod.json` 接受 `dependency_rules` 数组。旧的 `manifest.json.dependencies` 字符串数组仍保留，包括加载器引用。依赖字段可以并存，新字段要由支持该契约的管理器和商店识别。

```json
{
  "dependency_rules": [
    {"id": "example.ce2.provider", "version_range": ">=1.2.0 <2.0.0", "required": true, "when": "always"}
  ]
}
```

最多 256 项。`id` 使用前置 Mod 的真实 GUID，每个 ID 只声明一次。`version_range` 匹配三段数字的包版本。支持精确版本、`=`／`==` 和大小比较、空格或逗号交集、`||` 并集、`^1.2.3`、`~1.2.3`、`1.x`、`1.2.*`、`*` 和 `1.2.3 - 2.0.0`。包版本与接口、联机协议和能力版本分别管理。范围不接受预发布或构建后缀，也不接受省略段的 `1` 或 `1.2`。

`required` 默认 `true`，`when` 默认 `always`，也可设为 `multiplayer`。满足启用规则的必需前置参与加载排序，可选项不自动启用。联机条件由实际联机上下文评估，联机服务始终由用户显式启用。缺少前置、版本不符和循环依赖会提示，启动按用户选择的单一版本进行。插件应检测实际能力，并在前置不足时停用受影响的功能。

支持该契约的包读取器会先校验中央目录预算（最多 4 MiB）再读取文件。存储或 Deflate 的普通单盘 ZIP 最便于兼容。小型单盘 ZIP64 可以使用标准固定尾记录或仅使用 ZIP64 本地头。分卷、带前缀或扩展尾记录的 ZIP64，以及中央目录签名不受支持。

`id` 和 `author` 各允许 1–100 个英文字母、数字、下划线、点或连字符。请在 README 的「作者」一栏同时写上常用昵称，并列出共同作者或素材来源。v1.0.0 起，当前配置档与商店列表均默认显示此署名，详情也可查看完整信息。

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $Ce2Managed 'Project.Runtime.dll')
```

`game_sha256` 填的是游戏 DLL 的哈希。管理器会另外计算发布 ZIP 的哈希。同一个 `id` 与版本组合对应固定内容，改动后应增加版本号再发包。游戏更新后，应按新程序集复测插件，再更新目标版本声明。管理器用黄色感叹号提醒已有新版或目标游戏构建不同，当前选用的版本仍可启动。游戏和插件自身继续执行各自的运行检查。

`load_scope` 与功能标签分开：`local` 表示不要求队友安装同一 Mod，不能只在本机改变锁步模拟；`synchronized` 表示需要全员加载并参与联机一致性比对。分类只属于具体版本，不按名称、作者或功能标签推断。旧包未声明且没有精确版本/ZIP 哈希分类依据时显示「范围待核实」，按同步范围保守比对。批准的精确版本分类可覆盖包声明，不改历史 ZIP。

所有实际加载项仍完整写入启动锁和日志。本地项只在支持范围字段的联机服务版本中不要求双端相同；旧联机插件可能仍比较全部项。任一端为同步范围、缺省或双方范围冲突时仍显示差异警告，不改管理器允许继续下载、更新和启动的规则。仅填写字段不会自动同步模拟状态；多人支持应使用原生同步命令或经验证的协议。

## 4. 作者验收

1. 新 Mod 首次接入，或包格式、入口、依赖、目标构建发生相关变化时，用测试配置档验证导入、依赖解析和加载。通过「添加 → 导入 Mod」选择 ZIP，启动后确认状态为「已加载」。最小示例可在 BepInEx 日志中查看 `Hello from Circle Empires 2`。
2. 更新已有 Mod 时，复用仍适用的导入和加载结论，只验证本次改动涉及的功能。已用固定包完成的验证可直接用于发布。
3. 若本次改动影响联机行为，用同一发布包和规则文件验证房主、客机受影响的路径。按实际结果记录已验证的场景。

启用梓奇联机服务时，房间的一致性检查会对比实际插件 GUID、版本、DLL 哈希、加载顺序、BepInEx 已绑定配置的摘要，以及 `sync_config` 文件的摘要。玩法规则变化要写进双方一致的配置。随包默认配置会在每次启动时重新准备。需要持久化用户设置的插件，应在代码中单独管理其持久化位置。

| 遇到的提示 | 检查内容 |
| --- | --- |
| Mod 包缺少清单或入口 | 打开 ZIP 看根目录，核对四个必需文件和 `entry`。 |
| 黄色感叹号 | 悬停查看是 Mod 有更新，还是目标游戏构建不同。后者可核对游戏版本及 `Project.Runtime.dll` 的 SHA-256。 |
| 同一版本已有不同内容 | 修改包后递增版本号，并同步更新 `BepInPlugin`。 |
| 缺少依赖或版本冲突 | 核对作者、包名、版本的完整依赖引用。 |
| 已导入但未加载 | 核对主 DLL 是否包含 `BepInPlugin`、GUID 和版本是否一致，再检查 BepInEx 日志。 |

## 5. 在 Mod 商店发布

进入「Mod 商店 → 上传 Mod」选择 ZIP，填写资料并选择 **1–5 个受控功能标签**。功能标签用于搜索分类，与 `load_scope` 分开。短简介最多 300 字符，长说明为纯文本、UTF-8 最多 65,536 字节。服务器检查 ZIP 结构、文件校验和及版本，成功后即可通过商店搜索和订阅。作者署名默认显示在商店及当前配置档的 Mod 列表。

- 用自己的作者标识发布。管理器 1.3.0 使用开发者账号发布。旧版管理器为旧署名保存的发布凭证可用于认领；换设备前可从原管理器数据目录备份 `publisher-keys.json`，请勿与 ZIP 一起分发。
- 同一版本内容固定。重复上传完全相同的 ZIP 会复用现有记录，不借重传修改标签或发布时间。同 ID、版本已有不同字节时，服务拒绝覆盖，必须提高版本号后上传。
- 上传表单可逐行指定新版本前置，也可从商店搜索选取；声明使用真实的 `作者-包名-版本`，不是本地化标题。加载器前置保留。管理器只在自己的临时 ZIP 中修改 `manifest.json` 的 `dependencies`，原始 ZIP 和旧公开包不动；最后核对**实际上传 ZIP 的新 SHA-256**、标签和前置，再确认公开上传。依赖改动属于新版本包声明，不是已发布作品的资料编辑。
- 新版本上传时，未明确修改的简介和长说明不覆盖既有作者维护资料。若 ZIP 已发布而展示资料保存失败，管理器明确显示“已发布，资料未保存，可稍后编辑”；不要为资料问题重复修改同版本包。
- 只打包自己有权分发的文件。包里可以包含可执行的 Mod 插件，作者应在 README 写清功能、影响范围和联机要求。商店做格式校验，下载者可以根据署名和作者提供的信息决定是否安装。
- 「Mod 商店 → 开发标准」可打开本说明。


### 统一账号与历史署名

管理器 1.3.0 连接统一账号商店后，按账号角色显示作品和反馈入口。浏览、订阅、下载、启动和普通反馈可以继续在未登录时使用。普通账号按名字免密打开，同名用户共享同一配置空间。首次投稿或认领旧署名时进入开发者设置，使用包内 `author` 的合法 ASCII 署名，设置密码后登录。已有普通账号升级会保留配置并撤销原免密会话。一个开发者账号可关联多个经过认领的历史署名。

选择旧署名后可使用本机原投稿凭证完成认领。缺少凭证时由管理员恢复。认领成功后用开发者账号维护该署名的作品及反馈。已认领署名的旧凭证失去写入权限。管理员代传时保留包内作者和作品归属。旧版管理器和尚未认领的署名仍按商店提供的过渡流程操作。

## 6. 商店资料、订阅与反馈

- 商店搜索覆盖名称、作者、ID、简介、功能标签及中英别名，功能标签可多选，运行范围独立筛选。「刷新」保留查询、筛选、排序和仍存在的选中项，失败保留旧结果；刷新不下载文件或改变配置。名称、作者、版本、范围、发布时间与最后更新表头可切换排序，服务端对全目录排序再分页。
- 发布时间是作品首次公开发布，最后更新是最近一次真实版本发布。旧历史时间不明时显示“—”，不以资料迁移时间补造；仅改展示资料不改变程序版本更新时间。详情按精确 ID、版本和 ZIP 哈希读取商店资料，包括实际前置、标签与说明；离线回退本地 README。前置资料未知时明确显示未知，不能据此宣称无前置。
- 「维护作品资料」使用拥有该署名的开发者账号维护自己的简介、长说明及标签；纯展示资料无需重发 DLL。「作者上下架」独立控制作品可见状态，不能解除管理员限制；同名作者字符串不提供管理权限。身份、版本、实际依赖、运行范围或行为变化应跟随新版本包，而非展示资料 PATCH。
- 「订阅」首次取得文件并持续跟踪新版本及所需前置。默认自动更新，可在订阅设置全局关闭或逐 Mod 关闭。应用候选须等待游戏和房间退出，旧版保留并可从本地库选回。订阅、已安装、配置成员与启用分别表达，新成员不自动启用，用户已停用或从当前组移出的前置不暗中启用或带回。取消一项订阅不误删其他作品所需包。
- 前置缺失、要求/实际版本或目标构建不同仅警示，不阻断下载、更新、明确选择版本或启动。同 ID 一次加载用户选定的一版，不因旧依赖声明暗中降级。作者应在 README 与长说明写清缺前置时的功能限制、单人/联机范围及已实际验证的场景，不能把允许继续当作功能验证。
- 手动反馈可搜索并显式选择接收作者与相关 Mod，提交前核对接收者、说明和图片共享范围。作者仅可读明确发给自己的必要脱敏反馈及授权附件；仅关联作品不增加接收权限，不确定或管理器问题可留空作者，由维护者处理。首页「消息与反馈」显示未读数，作者登录关联该署名的开发者账号查看收件，管理员可查看全部新反馈。自动诊断及历史私有报告不向作者广播。
