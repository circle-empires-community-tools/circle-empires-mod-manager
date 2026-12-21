using System;
using System.IO;
using System.Security.Cryptography;
using BepInEx;
using ZiQi.CE2.Framework;

[BepInPlugin(Id, "CE2 SDK Replay Example", Version)]
[BepInDependency("cn.ziqi.ce2.framework", BepInDependency.DependencyFlags.HardDependency)]
public sealed class ReplayExample : BaseUnityPlugin, IFrameworkModule
{
    private const string Id = "cn.ziqi.ce2.examples.replay";
    private const string Version = "0.1.0";
    private IUiView view;
    private bool panelVisible;

    private void Awake()
    {
        if (!FrameworkAccess.IsReady)
        {
            Logger.LogWarning("Framework API v1 unavailable / 基础框架 API v1 不可用");
            return;
        }
        try { FrameworkAccess.Current.RegisterModule(new ModuleDescriptor(Id, Version), this); }
        catch (Exception error) { Logger.LogError(error); }
    }

    public void Initialize(IModuleContext context)
    {
        context.Text.Register("panel", "Recorded local panel", "录像中的本地面板");
        context.Text.Register("hide", "Hide", "隐藏");
        context.Extensions.Register(new PanelState(this, context));
        var toggle = new HotkeyBinding
        {
            Id = "toggle-recorded-panel", Key = "F9", Context = InputContext.Global,
            Execute = () => SetVisible(context, !panelVisible)
        };
        if (context.Hotkeys.FindConflicts(toggle).Count == 0) context.Hotkeys.Register(toggle);
        else context.Log.Write(LogLevel.Warning, "REPLAY_EXAMPLE_HOTKEY_CONFLICT", "F9 already in use / F9 已被占用");
        context.Events.Subscribe<LanguageChangedEvent>(_ => view?.Refresh());
        context.Events.Subscribe<ReplayReliabilityEvent>(comparison =>
        {
            if (!comparison.Reliable)
                context.Log.Write(LogLevel.Warning, "REPLAY_EXAMPLE_NATIVE_MISMATCH",
                    "Native comparison failed at game step " + comparison.Point.GameStep);
        });
    }

    private void SetVisible(IModuleContext context, bool visible)
    {
        panelVisible = visible;
        if (visible && view == null && context.Ui.IsAvailable)
        {
            view = context.Ui.Create(new UiElement
            {
                Id = "recorded-panel", Kind = UiKind.Window,
                Children = new[]
                {
                    new UiElement { Id = "title", Kind = UiKind.Label, TextKey = "panel" },
                    new UiElement { Id = "hide", Kind = UiKind.Button, TextKey = "hide", Click = () => SetVisible(context, false) }
                }
            });
        }
        if (view != null) view.Visible = visible;
    }

    // A one-byte local UI preference. This provider only changes its own view.
    // 一字节的本地面板显隐。提供者只更新自己的界面。
    private sealed class PanelState : IExtensionStateProvider
    {
        private const string Capability = "replay-example.panel";
        private readonly ReplayExample owner;
        private readonly IModuleContext context;
        private readonly string assemblyHash;

        internal PanelState(ReplayExample owner, IModuleContext context)
        {
            this.owner = owner;
            this.context = context;
            using (var file = File.OpenRead(typeof(ReplayExample).Assembly.Location))
            using (var sha = SHA256.Create())
                assemblyHash = Hex(sha.ComputeHash(file));
        }

        public ExtensionDescriptor Descriptor => new ExtensionDescriptor
        {
            ProviderId = Id, PackageVersion = Version, AssemblySha256 = assemblyHash,
            Capability = Capability, CapabilityVersion = 1, DataVersion = 1,
            Domain = ExecutionDomain.LocalPresentation
        };

        public ExtensionState Capture(StateContext stateContext)
        {
            var payload = new[] { owner.panelVisible ? (byte)1 : (byte)0 };
            return new ExtensionState(Descriptor, payload, Hash(payload));
        }

        public ValidationResult Validate(StateContext stateContext, ExtensionState state)
        {
            var description = state?.Descriptor;
            if (description == null || description.ProviderId != Id || description.PackageVersion != Version ||
                description.AssemblySha256 != assemblyHash || description.Capability != Capability ||
                description.CapabilityVersion != 1 || description.DataVersion != 1 ||
                description.Domain != ExecutionDomain.LocalPresentation)
                return new ValidationResult(false, "unsupported-panel-state-version");
            var payload = state.Payload;
            if (payload == null || payload.Length != 1 || payload[0] > 1 || Hash(payload) != state.Checksum)
                return new ValidationResult(false, "invalid-panel-state-payload");
            return new ValidationResult(true);
        }

        public void Restore(StateContext stateContext, ExtensionState state)
        {
            var validation = Validate(stateContext, state);
            if (!validation.Valid) throw new InvalidOperationException(validation.Reason);
            owner.SetVisible(context, state.Payload[0] == 1);
            context.Log.Write(LogLevel.Info, "REPLAY_EXAMPLE_PANEL_RESTORED", owner.panelVisible ? "visible" : "hidden");
        }

        private static string Hash(byte[] payload)
        {
            using (var sha = SHA256.Create()) return Hex(sha.ComputeHash(payload));
        }

        private static string Hex(byte[] value) => BitConverter.ToString(value).Replace("-", "").ToLowerInvariant();
    }
}
