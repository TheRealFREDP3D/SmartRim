using HarmonyLib;
using RimWorld;
using UnityEngine;
using Verse;

namespace SmartRimMod
{
    public class SmartRimModClass : Mod
    {
        public static SmartRimSettings Settings = null!;

        public SmartRimModClass(ModContentPack content) : base(content)
        {
            Settings = GetSettings<SmartRimSettings>();
            Log.Message("[SmartRim] SmartRimModClass initialized");
            SmartRimMod.ConfigureServer();
        }

        public override string SettingsCategory() => "SmartRim";

        public override void DoSettingsWindowContents(Rect inRect)
        {
            var listing = new Listing_Standard();
            listing.Begin(inRect);

            listing.Label("SmartRim Settings");
            listing.GapLine();

            listing.CheckboxLabeled("Enable HTTP Server (applies after reload)", ref Settings._serverEnabled);

            listing.GapLine();
            listing.Label($"Window Transparency: {Settings.WindowTransparency:P0}");
            Settings.WindowTransparency = listing.Slider(Settings.WindowTransparency, 0f, 1f);

            listing.GapLine();
            listing.Label($"Verify prompt snooze (Later): {Settings.SnoozeSeconds / 60f:0.#} min");
            Settings.SnoozeSeconds = Mathf.RoundToInt(
                listing.Slider(Settings.SnoozeSeconds, 60f, 3600f));

            listing.GapLine();
            listing.Label("Adjust window transparency (0 = opaque, 1 = fully transparent)");
            
            listing.End();
        }
    }

    [HarmonyPatch(typeof(Verse.PlayDataLoader), "ClearAllPlayData")]
    public static class PlayDataLoader_ClearAllPlayData_Patch
    {
        public static void Prefix()
        {
            SmartRimMod.StopServer();
        }
    }

    [HarmonyPatch(typeof(Verse.PlayDataLoader), nameof(Verse.PlayDataLoader.LoadAllPlayData))]
    public static class PlayDataLoader_LoadAllPlayData_Patch
    {
        public static void Postfix()
        {
            // ClearAllPlayData can run on RimWorld's asynchronous reload worker.
            // Restart only after vanilla's queued finalizers have completed, and
            // perform the actual settings/listener work on the main-thread queue.
            LongEventHandler.ExecuteWhenFinished(
                () => MainThreadQueue.Enqueue(SmartRimMod.ConfigureServer));
        }
    }
}