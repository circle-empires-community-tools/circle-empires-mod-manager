using System;
using System.Buffers.Binary;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using BepInEx;
using Newtonsoft.Json.Linq;
using ZiQi.CE2.Framework;

[BepInPlugin(Id, "CE2 SDK Shared Provider Example", Version)]
[BepInDependency("cn.ziqi.ce2.framework", BepInDependency.DependencyFlags.SoftDependency)]
[BepInDependency("cn.ziqi.ce2.online", BepInDependency.DependencyFlags.SoftDependency)]
public sealed class SharedProviderExample : BaseUnityPlugin, IFrameworkModule
{
    internal const string Id = "cn.ziqi.ce2.examples.sharedprovider";
    internal const string Version = "0.1.0";

    private void Awake()
    {
        if (!FrameworkAccess.IsReady) return;
        // Framework owns the registration for the process. Unity can detach the
        // bootstrap component before the first native frame.
        try { FrameworkAccess.Current.RegisterModule(new ModuleDescriptor(Id, Version), this); }
        catch (Exception error) { Logger.LogWarning(error.Message); }
    }

    public void Initialize(IModuleContext context)
    {
        context.MainThread.VerifyAccess();
        var identity = VerifiedIdentity();
        if (!context.Services.TryGet<ISynchronizedCommandRegistry>(out var commands) ||
            !context.Services.TryGet<IReplayExtensionRegistry>(out var states))
            throw new InvalidOperationException("Online shared registries unavailable / Online 共同注册服务不可用");

        var provider = new SharedMarks(context.MainThread, identity);
        context.Own(commands.Register(provider));
        context.Own(states.Register(provider));
        var binding = new HotkeyBinding
        {
            Id = "set-own-mark",
            Key = "F9",
            Context = InputContext.Gameplay,
            Execute = () => Submit(context)
        };
        if (context.Hotkeys.FindConflicts(binding).Count == 0) context.Hotkeys.Register(binding);
    }

    private static void Submit(IModuleContext context)
    {
        if (!context.Services.TryGet<IOnlineSessionService>(out var session) ||
            !session.HasCapability(SharedMarks.Capability, 1) ||
            !context.Services.TryGet<ISharedCommandService>(out var commands)) return;
        var player = session.Current;
        if (player.LocalRole != SessionRole.Player) return;

        var payload = new byte[5];
        BinaryPrimitives.WriteInt32LittleEndian(payload, player.LocalPlayerId);
        payload[4] = 1;
        var result = commands.Submit(new SharedCommand
        {
            Capability = SharedMarks.Capability, CapabilityVersion = 1, Operation = "set", Payload = payload
        });
        if (result.Status != CommandStatus.Queued) { Report(context, result); return; }
        // Observe immediately receives the queued result, then the terminal result.
        // Observe 先回报入队，随后回报原生执行或拒绝。
        context.Own(commands.Observe(result.RequestId, next => Report(context, next)));
    }

    private static void Report(IModuleContext context, CommandResult result)
    {
        string detail = result.Status == CommandStatus.Applied
            ? $"GS={result.ActualPoint.GameStep} LS={result.ActualPoint.LockStep}"
            : result.Reason;
        context.Log.Write(LogLevel.Info, "SDK_SHARED_MARK", $"{result.RequestId} {result.Status} {detail}");
    }

    private static ExtensionDescriptor VerifiedIdentity()
    {
        var args = Environment.GetCommandLineArgs();
        int runIndex = Array.IndexOf(args, "--ce2-run");
        if (runIndex < 0 || runIndex + 1 >= args.Length) throw new InvalidOperationException("managed_launch_lock_required");
        var file = new FileInfo(Path.Combine(args[runIndex + 1], "profile.lock.json"));
        if (!file.Exists || file.Length > 2 * 1024 * 1024) throw new InvalidOperationException("profile_lock_unavailable");
        var entries = JObject.Parse(File.ReadAllText(file.FullName))["mods"] as JArray;
        var entry = entries?.OfType<JObject>().SingleOrDefault(row => (string)row["id"] == Id);
        string assemblyHash = SharedMarks.Hash(File.ReadAllBytes(typeof(SharedProviderExample).Assembly.Location));
        if (entry == null || (string)entry["version"] != Version || (string)entry["sha256"] != assemblyHash ||
            (string)entry["load_scope"] != "synchronized") throw new InvalidOperationException("synchronized_lock_identity_mismatch");
        string packageHash = (string)entry["package_sha256"];
        if (packageHash != null && (packageHash.Length != 64 || packageHash.Any(c => !Uri.IsHexDigit(c) || char.IsUpper(c))))
            throw new InvalidOperationException("invalid_package_hash");
        return new ExtensionDescriptor
        {
            ProviderId = Id, PackageVersion = Version, AssemblySha256 = assemblyHash, PackageSha256 = packageHash,
            Capability = SharedMarks.Capability, CapabilityVersion = 1, DataVersion = 1, Domain = ExecutionDomain.SharedSimulation
        };
    }

}

// A deterministic per-player bitset owned by the example. / 示例自有的确定性玩家标记。
internal sealed class SharedMarks : ISharedCommandProvider, IExtensionStateProvider
{
    internal const string Capability = "example.shared-mark";
    private const int PayloadBytes = 128;
    private readonly IMainThread main;
    private byte[] marks = new byte[PayloadBytes];
    private long? match;
    public ExtensionDescriptor Descriptor { get; }

    internal SharedMarks(IMainThread main, ExtensionDescriptor descriptor)
    {
        this.main = main;
        Descriptor = descriptor;
    }

    public ValidationResult Validate(SharedExecutionContext context, SharedCommand command)
    {
        main.VerifyAccess();
        if (context == null || command?.Capability != Capability || command.CapabilityVersion != 1 ||
            command.Operation != "set" || command.Payload?.Length != 5 || command.Payload[4] > 1)
            return new ValidationResult(false, "invalid_mark_payload");
        int target = BinaryPrimitives.ReadInt32LittleEndian(command.Payload);
        return target >= 0 && target < PayloadBytes * 8 && target == context.ActorId
            ? new ValidationResult(true)
            : new ValidationResult(false, "mark_actor_mismatch");
    }

    public void Execute(SharedExecutionContext context, SharedCommand command)
    {
        main.VerifyAccess();
        var result = Validate(context, command);
        if (!result.Valid) throw new InvalidOperationException(result.Reason);
        if (match != context.Point.Match)
        {
            Array.Clear(marks, 0, marks.Length);
            match = context.Point.Match;
        }
        int index = context.ActorId / 8;
        int mask = 1 << (context.ActorId % 8);
        marks[index] = (byte)(command.Payload[4] == 1 ? marks[index] | mask : marks[index] & ~mask);
    }

    public ExtensionState Capture(StateContext context)
    {
        main.VerifyAccess();
        if (context?.IsMultiplayer != true) throw new InvalidOperationException("shared_context_required");
        var payload = match == context.Point.Match ? (byte[])marks.Clone() : new byte[PayloadBytes];
        return new ExtensionState(Descriptor, payload, Hash(payload));
    }

    public ValidationResult Validate(StateContext context, ExtensionState state)
    {
        main.VerifyAccess();
        var d = state?.Descriptor;
        bool valid = context?.IsMultiplayer == true && d != null && d.ProviderId == Descriptor.ProviderId &&
            d.PackageVersion == Descriptor.PackageVersion && d.AssemblySha256 == Descriptor.AssemblySha256 &&
            d.PackageSha256 == Descriptor.PackageSha256 && d.Capability == Capability &&
            d.CapabilityVersion == 1 && d.DataVersion == 1 && d.Domain == ExecutionDomain.SharedSimulation &&
            state.Payload?.Length == PayloadBytes && Hash(state.Payload) == state.Checksum;
        return new ValidationResult(valid, valid ? "" : "invalid_mark_state");
    }

    public void Restore(StateContext context, ExtensionState state)
    {
        main.VerifyAccess();
        var result = Validate(context, state);
        if (!result.Valid) throw new InvalidDataException(result.Reason);
        marks = (byte[])state.Payload.Clone();
        match = context.Point.Match;
    }

    internal static string Hash(byte[] bytes)
    {
        using var sha = SHA256.Create();
        return BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-", "").ToLowerInvariant();
    }
}
