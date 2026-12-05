using System;
using Newtonsoft.Json.Linq;
using RimWorld;
using Verse;

namespace SmartRimMod
{
    public static class HealthMethods
    {
        public static void Register()
        {
            RpcRegistry.Register("mod.health", GetHealth);
            RpcRegistry.Register("mod.version", GetVersion);
            RpcRegistry.Register("mod.heartbeat", GetHeartbeat);
        }

        private static JObject GetHeartbeat(JObject @params)
        {
            return RpcRegistry.SuccessResponse(new JObject
            {
                ["alive"] = true,
                ["frameCount"] = MainThreadQueue.FrameCount,
                ["timestamp"] = DateTime.UtcNow.ToString("o"),
            });
        }

        private static JObject GetHealth(JObject @params)
        {
            try
            {
                var result = MainThreadQueue.Run(() =>
                {
                    Map map = Find.CurrentMap;
                    string mode = SmartRimModClass.Settings.GetCounselorMode(map);

                    var capabilities = new JArray();
                    foreach (var method in RpcRegistry.GetRegisteredMethods())
                    {
                        capabilities.Add(method);
                    }

                    var health = new JObject
                    {
                        ["version"] = "0.1.0",
                        ["rimworldVersion"] = VersionControl.CurrentVersionString,
                        ["mapLoaded"] = map != null,
                        ["mode"] = mode,
                        ["serverEnabled"] = SmartRimModClass.Settings.ServerEnabled,
                        ["frameCount"] = MainThreadQueue.FrameCount,
                        ["mainThreadAlive"] = MainThreadQueue.MainThreadAlive,
                        ["apiVersion"] = 3,
                        ["capabilities"] = capabilities,
                    };

                    if (map != null)
                    {
                        health["colony"] = new JObject
                        {
                            ["colonists"] = map.mapPawns.FreeColonistsSpawned.Count,
                            ["threats"] = map.attackTargetsCache.TargetsHostileToColony.Count,
                            ["tick"] = Find.TickManager.TicksGame,
                        };
                    }

                    return RpcRegistry.SuccessResponse(health);
                }, 10000);

                return result as JObject ?? RpcRegistry.ErrorResponse("Main thread returned no result");
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }

        private static JObject GetVersion(JObject @params)
        {
            return RpcRegistry.SuccessResponse(new JObject
            {
                ["version"] = "0.1.0",
                ["rimworldVersion"] = VersionControl.CurrentVersionString,
            });
        }
    }
}