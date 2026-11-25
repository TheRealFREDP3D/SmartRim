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
        }

        public override string SettingsCategory() => "SmartRim";

        public override void DoSettingsWindowContents(Rect inRect)
        {
            var listing = new Listing_Standard();
            listing.Begin(inRect);

            listing.Label("SmartRim Settings");
            listing.GapLine();

            listing.CheckboxLabeled("Enable HTTP Server (restart required)", ref Settings._serverEnabled);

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
}