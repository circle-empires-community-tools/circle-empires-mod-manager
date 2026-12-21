using System;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using HarmonyLib;
using UnityEngine;
using UnityEngine.UI;
using TMPro;

#if CE2_FRAMEWORK_RUNTIME
namespace ZiQi.CE2.Framework.Native
{
#endif
internal static class Runtime
{
    internal const string GameHash = "8845d4bcef475cfd1c346db27ce330a2a28ab035861bed4b7ec8eecba6317f7e";
    internal const string Version = "0.1.0";

    internal static string Argument(string name)
    {
        var args = Environment.GetCommandLineArgs();
        var index = Array.IndexOf(args, name);
        if (index >= 0 && index + 1 < args.Length) return args[index + 1];
        var native = CommandLineToArgvW(GetCommandLineW(), out var count);
        if (native == IntPtr.Zero) return null;
        try
        {
            for (int i = 1; i + 1 < count; i++)
            {
                if (Marshal.PtrToStringUni(Marshal.ReadIntPtr(native, i * IntPtr.Size)) == name)
                    return Marshal.PtrToStringUni(Marshal.ReadIntPtr(native, (i + 1) * IntPtr.Size));
            }
            return null;
        }
        finally { LocalFree(native); }
    }

    [DllImport("kernel32.dll")] private static extern IntPtr GetCommandLineW();
    [DllImport("shell32.dll", CharSet = CharSet.Unicode)] private static extern IntPtr CommandLineToArgvW(IntPtr cmd, out int count);
    [DllImport("kernel32.dll")] private static extern IntPtr LocalFree(IntPtr memory);

    internal static string Hash(byte[] bytes)
    {
        using (var digest = SHA256.Create())
            return BitConverter.ToString(digest.ComputeHash(bytes)).Replace("-", "").ToLowerInvariant();
    }

    internal static void VerifyGame()
    {
        if (Hash(File.ReadAllBytes(typeof(General).Assembly.Location)) != GameHash)
            throw new InvalidOperationException("游戏版本与补丁不兼容");
    }

    internal static T Field<T>(object source, string name)
        => (T)AccessTools.Field(source.GetType(), name).GetValue(source);

    internal static MethodInfo Method(Type type, string name)
        => AccessTools.Method(type, name) ?? throw new MissingMethodException(type.FullName, name);

    internal static void Patch(Harmony harmony, Type target, string original, Type hooks, string hook, bool prefix = false)
    {
        var method = new HarmonyMethod(Method(hooks, hook));
        harmony.Patch(Method(target, original), prefix: prefix ? method : null, postfix: prefix ? null : method);
    }

    internal static void FitButtonRow(HorizontalLayoutGroup row, Button[] buttons, float width, params float[] shares)
    {
        row.childControlWidth = true;
        row.childForceExpandWidth = false;
        float available = Mathf.Max(1, width - row.spacing * (buttons.Length - 1));
        for (int i = 0; i < buttons.Length; i++)
        {
            var item = buttons[i];
            var element = item.GetComponent<LayoutElement>() ?? item.gameObject.AddComponent<LayoutElement>();
            element.minWidth = element.preferredWidth = available * shares[i];
            element.flexibleWidth = 0;
            foreach (var caption in item.GetComponentsInChildren<TMP_Text>(true))
            {
                caption.fontSizeMax = caption.fontSize;
                caption.fontSizeMin = Mathf.Min(14, caption.fontSize);
                caption.enableAutoSizing = true;
            }
        }
        LayoutRebuilder.ForceRebuildLayoutImmediate((RectTransform)row.transform);
    }

    internal static Button CopyButton(Button original, Transform parent, string key, string label, Action clicked)
    {
        var copy = UnityEngine.Object.Instantiate(original, parent);
        copy.gameObject.name = key;
        copy.onClick = new Button.ButtonClickedEvent();
        copy.onClick.AddListener(() => clicked());
        foreach (var localized in copy.GetComponentsInChildren<LocalizedText>(true))
            localized.localizeAutomatically = false;
        foreach (var text in copy.GetComponentsInChildren<TMP_Text>(true)) text.text = label;
        copy.gameObject.SetActive(true);
        return copy;
    }
}
#if CE2_FRAMEWORK_RUNTIME
}
#endif
