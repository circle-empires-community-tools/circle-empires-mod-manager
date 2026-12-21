using System;
using System.Collections.Generic;

namespace ZiQi.CE2.Framework
{
    /// <summary>Trusted native actor and apply point. No local-view or wall-clock input.</summary>
    public sealed class SharedExecutionContext
    {
        public SimulationPoint Point { get; }
        public int ActorId { get; }
        public SharedExecutionContext(SimulationPoint point, int actorId) { Point = point; ActorId = actorId; }
    }

    /// <summary>Only a verified synchronized provider may register. Validate must not mutate.
    /// Execute runs on the main simulation thread during the accepted native order.
    /// Inputs must be deterministic; copy any retained payload. Never issue a second native order here.</summary>
    public interface ISharedCommandProvider
    {
        ExtensionDescriptor Descriptor { get; }
        ValidationResult Validate(SharedExecutionContext context, SharedCommand command);
        void Execute(SharedExecutionContext context, SharedCommand command);
    }

    public interface ISynchronizedCommandRegistry
    {
        IDisposable Register(ISharedCommandProvider provider);
        IReadOnlyList<ExtensionDescriptor> List();
    }

    public interface IHealerFollowService
    {
        bool TryRead(EntityHandle healer, out bool enabled);
    }
}
