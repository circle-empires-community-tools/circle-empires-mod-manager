using BepInEx;
using ZiQi.CE2.Framework;

[BepInPlugin(Id, "CE2 SDK Local UI Example", Version)]
[BepInDependency("cn.ziqi.ce2.framework", BepInDependency.DependencyFlags.SoftDependency)]
public sealed class LocalUiExample : BaseUnityPlugin, IFrameworkModule
{
    private const string Id = "cn.ziqi.ce2.examples.localui";
    private const string Version = "0.1.0";
    private IUiView view;

    private void Awake()
    {
        if (!FrameworkAccess.IsReady)
        {
            Logger.LogWarning("Framework API v1 unavailable / 基础框架 API v1 不可用");
            return;
        }
        FrameworkAccess.Current.RegisterModule(new ModuleDescriptor(Id, Version), this);
    }

    // Main thread, local presentation only / 主线程，仅本地界面。
    public void Initialize(IModuleContext context)
    {
        // Framework owns the module lifetime. A native scene may destroy its
        // loader wrapper before the module's managed callbacks are finished.
        context.OwnCleanup(CloseView);
        context.Text.Register("message", "Write a local message", "写入本地提示");
        context.Text.Register("close", "Close", "关闭");
        var toggle = new HotkeyBinding
        {
            Id = "toggle-example",
            Key = "F10",
            Context = InputContext.Gameplay,
            Execute = () => Toggle(context)
        };
        if (context.Hotkeys.FindConflicts(toggle).Count == 0)
            context.Hotkeys.Register(toggle);
        else
            context.Log.Write(LogLevel.Warning, "EXAMPLE_HOTKEY_CONFLICT", "F10 already in use / F10 已被占用");
        context.Events.Subscribe<LanguageChangedEvent>(_ => view?.Refresh());
        context.Events.Subscribe<LifecycleEvent>(change =>
        {
            if (change.Kind == LifecycleKind.SceneChanged || change.Kind == LifecycleKind.MatchEnded)
                CloseView();
        });
    }

    private void Toggle(IModuleContext context)
    {
        if (view != null)
        {
            view.Visible = !view.Visible;
            return;
        }
        if (!context.Ui.IsAvailable) return;
        // The module owns this view through the UI service.
        // 界面服务将视图纳入本模块的资源清理。
        view = context.Ui.Create(new UiElement
        {
            Id = "local-example",
            Kind = UiKind.Window,
            Children = new[]
            {
                new UiElement
                {
                    Id = "message",
                    Kind = UiKind.Button,
                    TextKey = "message",
                    Click = () => context.Log.Write(LogLevel.Info, "EXAMPLE_CLICK", "Local UI click / 本地界面点击")
                },
                new UiElement
                {
                    Id = "close",
                    Kind = UiKind.Button,
                    TextKey = "close",
                    Click = () => { if (view != null) view.Visible = false; }
                }
            }
        });
    }

    private void CloseView()
    {
        view?.Dispose();
        view = null;
    }

}
