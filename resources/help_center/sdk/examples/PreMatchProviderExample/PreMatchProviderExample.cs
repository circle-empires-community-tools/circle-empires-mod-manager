using System;
using BepInEx;
using BepInEx.Configuration;
using ZiQi.CE2.Framework;
using ZiQi.CE2.OnlineApi;

// Compile-only example for the candidate contract. / 候选契约编译示例。
[BepInPlugin(Id, "CE2 SDK Pre-Match Provider Example", Version)]
[BepInDependency("cn.ziqi.ce2.framework", BepInDependency.DependencyFlags.HardDependency)]
[BepInDependency("cn.ziqi.ce2.online", BepInDependency.DependencyFlags.HardDependency)]
public sealed class PreMatchProviderExample : BaseUnityPlugin, IFrameworkModule
{
    private const string Id = "cn.ziqi.ce2.examples.prematchprovider";
    private const string Version = "0.1.0";
    private const string Capability = "example.pre-match.intensity";

    private Func<int?> readForGeneration;

    private void Awake()
    {
        if (FrameworkAccess.IsReady)
            FrameworkAccess.Current.RegisterModule(new ModuleDescriptor(Id, Version), this);
    }

    public void Initialize(IModuleContext context)
    {
        context.MainThread.VerifyAccess();
        if (!context.Services.TryGet<IPreMatchRuleRegistry>(out var registry)) return;

        // Online calls Capture on the authoritative host. Guests validate its bytes.
        // Online 由真实房主捕获配置，客机校验房主提供的字节。
        ConfigEntry<bool> enabled = Config.Bind("Opening", "Enabled", false);
        ConfigEntry<int> intensity = Config.Bind("Opening", "Intensity", 2);
        int? staged = null;
        var descriptor = new ExtensionDescriptor
        {
            ProviderId = Id,
            PackageVersion = Version,
            Capability = Capability,
            CapabilityVersion = 1,
            DataVersion = 1,
            Domain = ExecutionDomain.SharedSimulation,
        };
        context.Own(PreMatchRules.Register(registry, descriptor,
            () => enabled.Value,
            _ => Capture(intensity.Value),
            Validate,
            (_, payload) => staged = payload.Span[0],
            () => staged = null,
            new[] { enabled.Definition, intensity.Definition }));

        // Retain the staged value for repeated reads during native rebuilds.
        // 重建期间可反复读取，撤销后自动不可用。
        readForGeneration = () => registry.Phase == PreMatchPhase.Released ? staged : null;
        context.OwnCleanup(() => readForGeneration = null);
    }

    private static byte[] Capture(int value)
    {
        if (value < 1 || value > 3) throw new InvalidOperationException("invalid_host_intensity");
        return new[] { (byte)value };
    }

    private static ValidationResult Validate(PreMatchContext context, ReadOnlyMemory<byte> payload)
    {
        bool valid = context != null && payload.Length == 1 && payload.Span[0] >= 1 && payload.Span[0] <= 3;
        return new ValidationResult(valid, valid ? "" : "invalid_opening_intensity");
    }

    // Stand-in for the consumer of the frozen rule. The example installs no game hooks.
    // 冻结规则的示意读取入口。示例不挂接游戏。
    public bool TryReadReleased(out int intensity)
    {
        int? value = readForGeneration?.Invoke();
        intensity = value.GetValueOrDefault();
        return value.HasValue;
    }
}
