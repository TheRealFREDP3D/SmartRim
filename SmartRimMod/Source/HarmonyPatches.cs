using HarmonyLib;
using RimWorld;
using UnityEngine;
using Verse;

namespace SmartRimMod
{
    [HarmonyPatch(typeof(GameInfo), nameof(GameInfo.GameInfoOnGUI))]
    public static class GameInfo_GameInfoOnGUI_Patch
    {
        public static void Prefix()
        {
            Event current = Event.current;
            if (current == null || (!current.isKey && !current.isMouse)) return;
            switch (current.rawType)
            {
                case EventType.KeyDown:
                case EventType.MouseDown:
                case EventType.MouseMove:
                case EventType.MouseDrag:
                case EventType.ScrollWheel:
                    FullAutoMethods.RecordHumanAction();
                    break;
            }
        }
    }

    [HarmonyPatch(typeof(UIRoot), nameof(UIRoot.UIRootOnGUI))]
    public static class UIRoot_UIRootOnGUI_Patch
    {
        public static void Postfix()
        {
            try { MainThreadQueue.Drain(4); }
            catch (System.Exception ex) { Log.Error($"[SmartRim] UI main-thread drain failed: {ex.Message}"); }
        }
    }

    [HarmonyPatch(typeof(Root), nameof(Root.Update))]
    public static class Root_Update_Patch
    {
        public static void Postfix()
        {
            try
            {
                MainThreadQueue.Drain(8);
            }
            catch (System.Exception ex) { Log.Error($"[SmartRim] MainThreadQueue.Drain failed: {ex}"); }
        }
    }
}