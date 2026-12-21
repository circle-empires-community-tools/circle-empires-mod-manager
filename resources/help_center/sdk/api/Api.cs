// ZiQi_Star. API v1, UNRELEASED / 未发布. Pure managed contracts; no game/Unity references.
using System;
using System.Collections.Generic;
using System.Runtime.CompilerServices;
[assembly: InternalsVisibleTo("CE2.Framework")]

namespace ZiQi.CE2.Framework
{
    public static class ModuleLifetimeExtensions
    {
        public static IDisposable OwnCleanup(this IModuleContext context, Action cleanup)
        { return context.Own(new CleanupLease(cleanup ?? throw new ArgumentNullException(nameof(cleanup)))); }
        private sealed class CleanupLease : IDisposable
        {
            private Action cleanup;
            internal CleanupLease(Action cleanup) { this.cleanup = cleanup; }
            public void Dispose() { System.Threading.Interlocked.Exchange(ref cleanup, null)?.Invoke(); }
        }
    }
    public static class FrameworkAccess
    {
        public const int ApiVersion = 1;
        public static IFramework Current { get; internal set; }
        public static bool IsReady => Current?.IsReady == true;
    }
    public enum ExecutionDomain { LocalPresentation, SharedSimulation }
    public enum LifecycleKind { SceneChanged, MatchStarted, MatchEnded, BeforeNativeSave, AfterNativeSave, BeforeNativeRestore, AfterNativeRestore }
    public enum LogLevel { Debug, Info, Warning, Error }
    public enum InputContext { Global, Menu, Gameplay, UnitsSelected, ResourcesSelected, Replay }
    public enum InputOrigin { User, Playback, Module }
    public enum ViewingIntentKind { Pan, Zoom, Minimap, Select, BoxSelect }
    public enum StatePurpose { Save, Recovery, ReplayInitial, ReplayCheckpoint }
    public enum CommandStatus { Queued, Applied, Rejected }
    public enum SessionRole { None, Player, Observer }
    public enum EntityChangeKind { Created, Removed, Upgraded, TransportChanged, OwnerChanged, Restored }
    public enum UiKind { Window, Label, Button, Hint, List, UnitPortrait, NumberBadge }

    public sealed class ModuleDescriptor
    {
        public string Id { get; }
        public string PackageVersion { get; }
        public int RequiredApiVersion { get; }
        public ModuleDescriptor(string id, string packageVersion, int requiredApiVersion = 1)
        { Id = id; PackageVersion = packageVersion; RequiredApiVersion = requiredApiVersion; }
    }
    /// <summary>Callbacks are main-thread only. Dispose only your module / 回调仅主线程；只释放本模块。</summary>
    public interface IFrameworkModule { void Initialize(IModuleContext context); }
    public interface IFramework
    {
        bool IsReady { get; }
        int ApiVersion { get; }
        IModuleContext RegisterModule(ModuleDescriptor descriptor, IFrameworkModule module);
    }
    public interface IModuleContext : IDisposable
    {
        ModuleDescriptor Descriptor { get; }
        bool IsDisposed { get; }
        IMainThread MainThread { get; }
        IEventBus Events { get; }
        IConfiguration Config { get; }
        ILocalization Text { get; }
        ISettingsRegistry Settings { get; }
        IUiService Ui { get; }
        IHotkeyService Hotkeys { get; }
        ISelectionService Selection { get; }
        ICameraService Camera { get; }
        IEntityService Entities { get; }
        ILogService Log { get; }
        IServiceRegistry Services { get; }
        IExtensionStateRegistry Extensions { get; }
        INativeRecordingService Recording { get; }
        T Own<T>(T resource) where T : IDisposable;
    }
    public interface IMainThread { bool IsMainThread { get; } void VerifyAccess(); void Post(Action action); }
    /// <summary>Subscriptions belong to the module; payloads must not contain native references / 订阅归模块，不传原生引用。</summary>
    public interface IEventBus { IDisposable Subscribe<T>(Action<T> handler); void Publish<T>(T value); }
    public readonly struct SimulationPoint
    {
        public long Match { get; }
        public int GameStep { get; }
        public int LockStep { get; }
        public SimulationPoint(long match, int gameStep, int lockStep) { Match = match; GameStep = gameStep; LockStep = lockStep; }
    }
    public sealed class LifecycleEvent
    {
        public LifecycleKind Kind { get; }
        public SimulationPoint Point { get; }
        public bool IsMultiplayer { get; }
        public bool IsReplay { get; }
        public LifecycleEvent(LifecycleKind kind, SimulationPoint point, bool isMultiplayer, bool isReplay)
        { Kind = kind; Point = point; IsMultiplayer = isMultiplayer; IsReplay = isReplay; }
    }
    public sealed class FrameEvent
    {
        public SimulationPoint Point { get; }
        public InputSnapshot Input { get; }
        public FrameEvent(SimulationPoint point, InputSnapshot input) { Point = point; Input = input; }
    }
    public sealed class LanguageChangedEvent
    {
        public string Language { get; }
        public LanguageChangedEvent(string language) { Language = language; }
    }
    public interface IConfiguration
    {
        int SchemaVersion { get; }
        string Get(string key, string fallback = "");
        void Set(string key, string value);
        void Migrate(int targetVersion, Action<IDictionary<string, string>, int> migration);
        void Save();
    }
    public interface ILocalization { string Language { get; } void Register(string key, string english, string chinese); string Get(string key); }
    public sealed class SettingDefinition
    {
        public string Key { get; set; }
        public string LabelKey { get; set; }
        public string DescriptionKey { get; set; }
        public string DefaultValue { get; set; }
    }
    public interface ISettingsRegistry { IDisposable Register(SettingDefinition definition); IReadOnlyList<SettingDefinition> List(); }
    public sealed class UiElement
    {
        public string Id { get; set; }
        public UiKind Kind { get; set; }
        public string TextKey { get; set; }
        public string TooltipKey { get; set; }
        public EntityHandle Entity { get; set; }
        public int Number { get; set; }
        public bool Enabled { get; set; } = true;
        public Action Click { get; set; }
        public IReadOnlyList<UiElement> Children { get; set; } = Array.Empty<UiElement>();
    }
    public interface IUiView : IDisposable { bool Visible { get; set; } void Refresh(); }
    /// <summary>Local presentation only; no simulation order API / 仅本地显示，不派发模拟订单。</summary>
    public interface IUiService { bool IsAvailable { get; } IUiView Create(UiElement root); }
    public sealed class InputSnapshot
    {
        public bool TextEntry { get; }
        public bool PointerOverUi { get; }
        public bool MatchActive { get; }
        public bool IsReplay { get; }
        public int SelectedUnits { get; }
        public bool ResourceSelection { get; }
        public InputSnapshot(bool textEntry, bool pointerOverUi, bool matchActive, bool isReplay, int selectedUnits, bool resourceSelection)
        { TextEntry = textEntry; PointerOverUi = pointerOverUi; MatchActive = matchActive; IsReplay = isReplay; SelectedUnits = selectedUnits; ResourceSelection = resourceSelection; }
    }
    public sealed class HotkeyBinding
    {
        public string Id { get; set; }
        public string Key { get; set; }
        public bool Control { get; set; }
        public bool Shift { get; set; }
        public bool Alt { get; set; }
        public InputContext Context { get; set; }
        public Action Execute { get; set; }
    }
    public interface IHotkeyService
    {
        InputSnapshot Current { get; }
        IDisposable Register(HotkeyBinding binding);
        IReadOnlyList<string> FindConflicts(HotkeyBinding binding);
        bool IsContextActive(InputContext context);
    }
    public readonly struct EntityHandle : IEquatable<EntityHandle>
    {
        public long Match { get; }
        public int Id { get; }
        public EntityHandle(long match, int id) { Match = match; Id = id; }
        public bool Equals(EntityHandle other) => Match == other.Match && Id == other.Id;
        public override bool Equals(object value) => value is EntityHandle other && Equals(other);
        public override int GetHashCode() => unchecked(Match.GetHashCode() * 397 ^ Id);
        public override string ToString() => Match + ":" + Id;
    }
    public sealed class EntityInfo
    {
        public EntityHandle Handle { get; }
        public int OwnerId { get; }
        public bool Alive { get; }
        public bool Transported { get; }
        public string NativeKind { get; }
        public EntityInfo(EntityHandle handle, int ownerId, bool alive, bool transported, string nativeKind)
        { Handle = handle; OwnerId = ownerId; Alive = alive; Transported = transported; NativeKind = nativeKind; }
    }
    public sealed class EntityChangedEvent
    {
        public EntityChangeKind Kind { get; }
        public EntityHandle Previous { get; }
        public EntityInfo Current { get; }
        public SimulationPoint Point { get; }
        public EntityChangedEvent(EntityChangeKind kind, EntityHandle previous, EntityInfo current, SimulationPoint point)
        { Kind = kind; Previous = previous; Current = current; Point = point; }
    }
    /// <summary>Match-scoped native ID; upgrade emits old/new mapping, restore resolves new native object / 对局内ID，升级显式映射。</summary>
    public interface IEntityService { bool TryGet(EntityHandle handle, out EntityInfo info); EntityHandle FromId(int nativeId); }
    public sealed class SelectionChangedEvent
    {
        public IReadOnlyList<EntityHandle> Selection { get; }
        public InputOrigin Origin { get; }
        public SimulationPoint Point { get; }
        public SelectionChangedEvent(IReadOnlyList<EntityHandle> selection, InputOrigin origin, SimulationPoint point)
        { Selection = selection; Origin = origin; Point = point; }
    }
    public interface ISelectionService { IReadOnlyList<EntityHandle> Current { get; } bool TrySet(IReadOnlyList<EntityHandle> selection, InputOrigin origin, out string reason); }
    public readonly struct CameraState
    {
        public float X { get; }
        public float Y { get; }
        public float Z { get; }
        public float Zoom { get; }
        public CameraState(float x, float y, float z, float zoom) { X = x; Y = y; Z = z; Zoom = zoom; }
    }
    public sealed class CameraChangedEvent
    {
        public CameraState State { get; }
        public InputOrigin Origin { get; }
        public SimulationPoint Point { get; }
        public CameraChangedEvent(CameraState state, InputOrigin origin, SimulationPoint point) { State = state; Origin = origin; Point = point; }
    }
    /// <summary>A manual view gesture, even when the resulting view is unchanged / 用户主动视角操作。</summary>
    public sealed class UserViewingIntentEvent
    {
        public ViewingIntentKind Kind { get; }
        public SimulationPoint Point { get; }
        public UserViewingIntentEvent(ViewingIntentKind kind, SimulationPoint point) { Kind = kind; Point = point; }
    }
    public interface ICameraService { bool TryGet(out CameraState state); bool TrySet(CameraState state, InputOrigin origin, out string reason); }
    public interface ILogService { void Write(LogLevel level, string code, string message, IReadOnlyDictionary<string, string> fields = null); }
    public sealed class ServiceInfo
    {
        public string ProviderId { get; }
        public string Capability { get; }
        public int CapabilityVersion { get; }
        public ExecutionDomain Domain { get; }
        public ServiceInfo(string providerId, string capability, int capabilityVersion, ExecutionDomain domain)
        { ProviderId = providerId; Capability = capability; CapabilityVersion = capabilityVersion; Domain = domain; }
    }
    public interface IServiceRegistry
    {
        IDisposable Register<T>(T service, string capability, int capabilityVersion, ExecutionDomain domain) where T : class;
        bool TryGet<T>(out T service) where T : class;
        IReadOnlyList<ServiceInfo> List();
    }
    public sealed class ExtensionDescriptor
    {
        public string ProviderId { get; set; }
        public string PackageVersion { get; set; }
        public string PackageSha256 { get; set; }
        public string AssemblySha256 { get; set; }
        public string Capability { get; set; }
        public int CapabilityVersion { get; set; }
        public int DataVersion { get; set; }
        public ExecutionDomain Domain { get; set; }
    }
    public sealed class ExtensionState
    {
        public ExtensionDescriptor Descriptor { get; }
        public byte[] Payload { get; }
        public string Checksum { get; }
        public ExtensionState(ExtensionDescriptor descriptor, byte[] payload, string checksum)
        { Descriptor = descriptor; Payload = payload; Checksum = checksum; }
    }
    public sealed class StateContext
    {
        public StatePurpose Purpose { get; }
        public SimulationPoint Point { get; }
        public bool IsMultiplayer { get; }
        public StateContext(StatePurpose purpose, SimulationPoint point, bool isMultiplayer) { Purpose = purpose; Point = point; IsMultiplayer = isMultiplayer; }
    }
    public sealed class ValidationResult
    {
        public bool Valid { get; }
        public string Reason { get; }
        public ValidationResult(bool valid, string reason = "") { Valid = valid; Reason = reason; }
    }
    /// <summary>Shared implementations register with Online; Framework never applies shared state / 共同状态由Online执行。</summary>
    public interface IExtensionStateProvider
    {
        ExtensionDescriptor Descriptor { get; }
        ExtensionState Capture(StateContext context);
        ValidationResult Validate(StateContext context, ExtensionState state);
        void Restore(StateContext context, ExtensionState state);
    }
    public interface IExtensionStateRegistry
    {
        IDisposable Register(IExtensionStateProvider provider);
        IReadOnlyList<ExtensionDescriptor> List();
        IReadOnlyList<ExtensionState> CaptureLocal(StateContext context);
        ValidationResult RestoreLocal(StateContext context, IReadOnlyList<ExtensionState> states);
    }

    // Online contracts only, no implementation / 仅Online契约，不由本地框架实现。
    public sealed class OnlineSession
    {
        public string SessionId { get; set; }
        public int ProtocolVersion { get; set; }
        public bool IsReady { get; set; }
        public int LocalPlayerId { get; set; }
        public SessionRole LocalRole { get; set; }
        public SimulationPoint Point { get; set; }
        public IReadOnlyList<ServiceInfo> Capabilities { get; set; } = Array.Empty<ServiceInfo>();
    }
    public interface IOnlineSessionService { OnlineSession Current { get; } bool HasCapability(string capability, int minimumVersion); }
    public readonly struct RequestId : IEquatable<RequestId>
    {
        public string Value { get; }
        public RequestId(string value) { Value = value; }
        public bool Equals(RequestId other) => StringComparer.Ordinal.Equals(Value, other.Value);
        public override bool Equals(object value) => value is RequestId id && Equals(id);
        public override int GetHashCode() => Value == null ? 0 : StringComparer.Ordinal.GetHashCode(Value);
        public override string ToString() => Value ?? "";
    }
    public sealed class SharedCommand
    {
        public string Capability { get; set; }
        public int CapabilityVersion { get; set; }
        public string Operation { get; set; }
        public byte[] Payload { get; set; } = Array.Empty<byte>();
    }
    public sealed class CommandResult
    {
        public RequestId RequestId { get; }
        public CommandStatus Status { get; }
        public string Reason { get; }
        public SimulationPoint ActualPoint { get; }
        public CommandResult(RequestId requestId, CommandStatus status, string reason, SimulationPoint actualPoint)
        { RequestId = requestId; Status = status; Reason = reason; ActualPoint = actualPoint; }
    }
    /// <summary>Queued is not Applied. Sender/authority/targets are checked by Online / 排队不等于执行。</summary>
    public interface ISharedCommandService { CommandResult Submit(SharedCommand command); IDisposable Observe(RequestId requestId, Action<CommandResult> callback); }
    public interface IReplayExtensionRegistry { IDisposable Register(IExtensionStateProvider provider); IReadOnlyList<ExtensionDescriptor> List(); }
    public sealed class PresentationSample
    {
        public int PlayerId { get; set; }
        public long Sequence { get; set; }
        public double PresentationSeconds { get; set; }
        /// <summary>Actual native game duration in seconds / 原生游戏时间，单位秒。</summary>
        public double SimulationSeconds { get; set; }
        /// <summary>Observed native visible circles. Null is unavailable; empty is known empty / null 未取得，空集合为已知无可见环。</summary>
        public IReadOnlyList<int> NativeVisibleCircleIds { get; set; }
        public SimulationPoint Point { get; set; }
        public CameraState Camera { get; set; }
        public IReadOnlyList<EntityHandle> Selection { get; set; } = Array.Empty<EntityHandle>();
        public string Marker { get; set; }
    }
    public interface IPresentationTrackService
    {
        bool IsAvailable { get; }
        bool IsComplete { get; }
        IDisposable Observe(int playerId, Action<PresentationSample> observer);
    }
    public sealed class PresentationTrackCompletedEvent
    {
        public SimulationPoint Point { get; }
        public IReadOnlyList<PresentationSample> Samples { get; }
        public bool Complete { get; }
        public PresentationTrackCompletedEvent(SimulationPoint point, IReadOnlyList<PresentationSample> samples, bool complete)
        { Point = point; Samples = samples ?? Array.Empty<PresentationSample>(); Complete = complete; }
    }
    public sealed class RoleInfo
    {
        public int PlayerId { get; set; }
        public int TeamId { get; set; }
        public SessionRole Role { get; set; }
    }
    public interface IObserverRoleService { IReadOnlyList<RoleInfo> Roles { get; } bool CanObserve(int playerId); }
    public sealed class RecordingModRequirement
    {
        public string Id { get; set; }
        public string PackageVersion { get; set; }
        public string PackageSha256 { get; set; }
        public string AssemblySha256 { get; set; }
    }
    public sealed class RecordingRequirements
    {
        public string GameBuild { get; set; }
        public IReadOnlyList<RecordingModRequirement> Mods { get; set; } = Array.Empty<RecordingModRequirement>();
        public IReadOnlyList<ExtensionDescriptor> Extensions { get; set; } = Array.Empty<ExtensionDescriptor>();
        public string RuleConfigHash { get; set; }
        public bool NativeInputComplete { get; set; }
        public bool SharedExtensionsComplete { get; set; }
        public string Reason { get; set; }
    }
    /// <summary>Online-owned MP metadata; no activation/restore controls / Online提供的联机只读元数据。</summary>
    public interface IRecordingRequirementsService { RecordingRequirements Current { get; } }
    public sealed class ReplayReliabilityEvent
    {
        public SimulationPoint Point { get; }
        public bool Reliable { get; }
        public string Reason { get; }
        public ReplayReliabilityEvent(SimulationPoint point, bool reliable, string reason) { Point = point; Reliable = reliable; Reason = reason; }
    }
    public sealed class NativeRecordingStatus
    {
        public bool HasRecording { get; }
        public bool NativeInputComplete { get; }
        public string Reason { get; }
        public NativeRecordingStatus(bool hasRecording, bool nativeInputComplete, string reason)
        { HasRecording = hasRecording; NativeInputComplete = nativeInputComplete; Reason = reason; }
    }
    /// <summary>Passive preservation, never enables recording or network / 被动保留，不启用录制或联网。</summary>
    public interface INativeRecordingService { IDisposable RequestPreservation(); NativeRecordingStatus Current { get; } }
}
