# 本地 UI 示例 / Local UI example

Framework API v1 示例，署名 ZiQi_Star。打包时使用本地加载范围，并声明框架 0.1.0 前置。在对局中用 F10 开关窗口。“写入本地提示”按钮会写一条本地日志。切换语言会刷新按钮。框架报告 F10 已被占用时，本示例保留现有绑定并写日志。

Framework API v1 example by ZiQi_Star. Use local load scope and declare Framework 0.1.4 as a dependency when packaging. In a match, F10 toggles the window. The message button writes to the local log. Language changes refresh the captions. If the Framework reports a conflict, the example logs it and preserves existing bindings.

使用 SDK 导出的 Framework API DLL。BepInEx 和 Unity 引用取自受支持的本地开发环境。发行包只包含本示例 DLL 和包声明。

Use the exported Framework API DLL. Resolve BepInEx and Unity references from your supported local development setup. Include only this example DLL and the package declaration when packaging.

~~~powershell
dotnet build LocalUiExample.csproj -c Release "-p:FrameworkApiPath=<SDK>/CE2.Framework.Api.dll" "-p:LoaderCore=<BepInEx core directory>" "-p:GameManaged=<game Managed directory>"
~~~

在适用的 Framework 版本上检查窗口、F10 冲突、语言切换和模块释放。编译结果与游戏运行结果分别记录。

Verify the native window, F10 conflict handling, language switching, and module disposal against the matching Framework build. Record compilation and runtime checks separately.

现役签名与历史示例可编译接口一致。已有示例执行证据来自历史发布，现役这次未重复运行。
