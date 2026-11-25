using System;
using Newtonsoft.Json.Linq;
using RimWorld;
using Verse;

namespace SmartRimMod
{
    public static class CounselorMethods
    {
        public static void Register()
        {
            RpcRegistry.Register("counselor.mode.get", GetMode);
            RpcRegistry.Register("counselor.mode.set", SetMode);
        }

        private static JObject GetMode(JObject @params)
        {
            Map map = Find.CurrentMap;
            string mode = SmartRimModClass.Settings.GetCounselorMode(map);
            return RpcRegistry.SuccessResponse(new JObject { ["mode"] = mode });
        }

        private static JObject SetMode(JObject @params)
        {
            string mode = @params?["mode"]?.ToString();
            if (string.IsNullOrEmpty(mode))
            {
                return RpcRegistry.ErrorResponse("Missing 'mode' parameter");
            }

            if (mode != "off" && mode != "counselor" && mode != "full_auto")
            {
                return RpcRegistry.ErrorResponse($"Invalid mode: {mode}. Must be off, counselor, or full_auto");
            }

            Map map = Find.CurrentMap;
            SmartRimModClass.Settings.SetCounselorMode(map, mode);

            Log.Message($"[SmartRim] Counselor mode set to: {mode}");
            return RpcRegistry.SuccessResponse(new JObject { ["mode"] = mode });
        }
    }
}