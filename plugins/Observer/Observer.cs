using System;
using System.IO;
using System.Linq;
using System.Runtime.CompilerServices;
using BepInEx;
using BepInEx.Bootstrap;
using HarmonyLib;
using Newtonsoft.Json;
using UnityEngine;

[BepInPlugin("cn.ziqi.ce2.observer", "CE2 Runtime Observer", Runtime.Version)]
public sealed class Observer : BaseUnityPlugin
{
    [Serializable] private sealed class Mod
    {
        public string id, version, hash;
        public bool ready;
    }
    [Serializable] private sealed class Receipt { public Mod[] mods; }

    private static string directory;
    private static Observer plugin;
    private static bool reported;

    private void Awake()
    {
        directory = Runtime.Argument("--ce2-run");
        if (directory == null || !File.Exists(Path.Combine(directory, "profile.lock.json"))) return;
        if (Runtime.Argument("--ce2-launch-mode") == "managed")
        {
            try
            {
                RegisterCrashMetadata();
                Logger.LogInfo("CE2_CRASH_METADATA modded=true");
            }
            catch (Exception ex)
            {
                Logger.LogWarning("CE2_CRASH_METADATA registration_failed " + ex.GetType().Name);
            }
        }
        InitializeObserver();
    }

    // Keep API binding failures inside the registration try/catch.
    [MethodImpl(MethodImplOptions.NoInlining)]
    private static void RegisterCrashMetadata()
        => UnityEngine.CrashReportHandler.CrashReportHandler.SetUserMetadata("modded", "true");

    [MethodImpl(MethodImplOptions.NoInlining)]
    private void InitializeObserver()
    {
        plugin = this;
        Runtime.Patch(new Harmony("cn.ziqi.ce2.observer"), typeof(General), "Update", typeof(Observer), nameof(Tick));
    }

    private static void Tick(General __instance)
    {
        if (reported || __instance.manageContent == null || __instance.manageContent.appInitializationDone <= 0) return;
        reported = true;
        try
        {
            var items = Chainloader.PluginInfos.Values.Select(info =>
            {
                var ready = !ReferenceEquals(info.Instance, null);
                var property = info.Instance?.GetType().GetProperty("Ready");
                if (property?.PropertyType == typeof(bool)) ready = (bool)property.GetValue(info.Instance);
                return new Mod { id = info.Metadata.GUID, version = info.Metadata.Version.ToString(),
                    hash = Runtime.Hash(File.ReadAllBytes(info.Location)), ready = ready };
            }).ToArray();
            var target = Path.Combine(directory, "runtime.json");
            File.WriteAllText(target + ".pending", JsonConvert.SerializeObject(new Receipt { mods = items }));
            File.Move(target + ".pending", target);
        }
        catch (Exception ex)
        {
            plugin.Logger.LogWarning("CE2_EVENT load_failed " + ex.GetType().Name);
        }
    }
}
