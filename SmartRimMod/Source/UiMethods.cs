using System;
using System.Linq;
using Newtonsoft.Json.Linq;
using RimWorld;
using Verse;

namespace SmartRimMod
{
    public static class UiMethods
    {
        public static void Register()
        {
            RpcRegistry.Register("ui.show_message", ShowMessage);
            RpcRegistry.Register("ui.select_pawn", SelectPawn);
            RpcRegistry.Register("ui.highlight_thing", HighlightThing);
        }

        private static JObject ShowMessage(JObject @params)
        {
            string message = @params?["message"]?.ToString();
            string title = @params?["title"]?.ToString() ?? "SmartRim";
            string type = @params?["type"]?.ToString() ?? "info";

            if (string.IsNullOrEmpty(message))
            {
                return RpcRegistry.ErrorResponse("Missing 'message' parameter");
            }

            SmartRimMod.EnqueueMainThreadAction(() =>
            {
                switch (type.ToLower())
                {
                    case "warning":
                        Messages.Message(message, MessageTypeDefOf.CautionInput);
                        break;
                    case "error":
                        Messages.Message(message, MessageTypeDefOf.RejectInput);
                        break;
                    default:
                        Messages.Message(message, MessageTypeDefOf.TaskCompletion);
                        break;
                }
            });

            return RpcRegistry.SuccessResponse(new JObject { ["shown"] = true });
        }

        private static JObject SelectPawn(JObject @params)
        {
            string pawnName = @params?["pawn"]?.ToString();
            if (string.IsNullOrEmpty(pawnName))
            {
                return RpcRegistry.ErrorResponse("Missing 'pawn' parameter");
            }

            try
            {
                var result = MainThreadQueue.Run(() =>
                {
                    Map map = Find.CurrentMap;
                    if (map == null) return RpcRegistry.ErrorResponse("No map loaded");

                    var pawn = map.mapPawns.FreeColonistsSpawned
                        .FirstOrDefault(p => p.Name?.ToStringShort == pawnName || p.LabelShort == pawnName);

                    if (pawn == null)
                    {
                        return RpcRegistry.ErrorResponse($"Pawn not found: {pawnName}");
                    }

                    return JToken.FromObject(new { pawn });
                }, 30000);

                var resultObj = (JObject)result;
                if (resultObj["ok"] != null && !(bool)resultObj["ok"])
                {
                    return resultObj;
                }

                var pawn = resultObj["pawn"]?.ToObject<Pawn>();
                if (pawn == null)
                {
                    return RpcRegistry.ErrorResponse("Pawn not found after main thread query");
                }

                SmartRimMod.EnqueueMainThreadAction(() =>
                {
                    Find.CameraDriver.JumpToCurrentMapLoc(pawn.Position);
                    Find.Selector.ClearSelection();
                    Find.Selector.Select(pawn, true);
                });

                return RpcRegistry.SuccessResponse(new JObject { ["selected"] = true });
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }

        private static JObject HighlightThing(JObject @params)
        {
            int x = @params?["x"]?.Value<int>() ?? -1;
            int z = @params?["z"]?.Value<int>() ?? -1;

            if (x < 0 || z < 0)
            {
                return RpcRegistry.ErrorResponse("Missing or invalid 'x'/'z' coordinates");
            }

            try
            {
                var result = MainThreadQueue.Run(() =>
                {
                    Map map = Find.CurrentMap;
                    if (map == null) return RpcRegistry.ErrorResponse("No map loaded");

                    IntVec3 cell = new IntVec3(x, 0, z);
                    if (!cell.InBounds(map))
                    {
                        return RpcRegistry.ErrorResponse("Coordinates out of bounds");
                    }

                    return JToken.FromObject(new { cell });
                }, 30000);

                var resultObj = (JObject)result;
                if (resultObj["ok"] != null && !(bool)resultObj["ok"])
                {
                    return resultObj;
                }

                var cell = resultObj["cell"]?.ToObject<IntVec3>();
                if (!cell.HasValue)
                {
                    return RpcRegistry.ErrorResponse("Cell not found after main thread query");
                }

                SmartRimMod.EnqueueMainThreadAction(() =>
                {
                    Find.CameraDriver.JumpToCurrentMapLoc(cell.Value);
                });

                return RpcRegistry.SuccessResponse(new JObject { ["highlighted"] = true });
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }
    }
}