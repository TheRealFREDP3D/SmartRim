using HarmonyLib;
using Verse;

namespace SmartRimMod
{
    [HarmonyPatch(typeof(Root), nameof(Root.Update))]
    public static class Root_Update_Patch
    {
        public static void Postfix()
        {
            try { MainThreadQueue.Drain(200); }
            catch (System.Exception ex) { Log.Error($"[SmartRim] MainThreadQueue.Drain failed: {ex}"); }
        }
    }
}