# 环形帝国：竞争者加载器与许可证

Rivals 使用独立的 Windows x86 加载器目录 resources/loader-rivals，包含 BepInEx 5.4.23.3 和 UnityDoorstop 4.4.0。原版 CE2 保留自己的 x64 加载器目录与版本。两者的 native winhttp.dll 和 BepInEx core 都按目标游戏独立布置。

| 项目 | 已核实的值 |
| --- | --- |
| BepInEx x86 官方 ZIP SHA-256 | 275bc94fa582ba0ddeb5dca1241fd657d5f101563c3a8dd3a4a6c27ca28e2376 |
| Rivals winhttp.dll PE machine | 0x014c |
| Rivals winhttp.dll SHA-256 | 538c6f42a98986dda3c85e7006bd2a6f33bfee46116d146dfa913606c24d2d19 |
| UnityDoorstop 4.4.0 源码 SHA-256 | 52aa044997ad419b903dff11a0f0527b62e9091db055a25c71ec9b896cb912cf |
| UnityDoorstop 源码与 Git 树 | 55 项文件字节逐项匹配，Gitlink 0 项 |

可分发目录仅收录从正式 BepInEx 发行包取得的 13 个原始 DLL 和来源说明。对应的本机 Rivals 附件样例与全部 13 个 DLL 的字节一致。Doorstop x86 二进制与其单独官方发行包也一致。

[加载器来源及二进制清单](../resources/third_party_licenses/rivals/provenance.json)、[完整许可证与重建/替换说明](../resources/third_party_licenses/rivals/README.md)、[UnityDoorstop 对应源码 ZIP](../resources/third_party_licenses/rivals/UnityDoorstop-v4.4.0-851712bf.zip) 随加载器资源一起交付。

Rivals 使用进程环境变量 RIVALS_DOORSTOP_LIBRARY 来选择自行编译的 x86 Doorstop DLL。CE2 原有的 CE2_DOORSTOP_LIBRARY 仍使用 x64 DLL。替换遵循管理器的引导文件归属与完整性核验。详细构建步骤及 LGPL 许可见上述说明。

此次完成静态二进制和源码核验、第三方授权材料归档。Rivals 本机尚无实际合法安装，游戏启动、Mod 加载和替换库实际运行待具备游戏测试环境后核验。
