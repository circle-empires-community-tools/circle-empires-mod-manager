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
