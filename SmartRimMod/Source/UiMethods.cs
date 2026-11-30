using System;
using System.Linq;
using Newtonsoft.Json.Linq;
using RimWorld;
using Verse;

namespace SmartRimMod
{
    public static class UiMethods
    {
        private const int MaxMessageLength = 4000;

        public static void Register()
        {
            RpcRegistry.Register("ui.show_message", ShowMessage);
            RpcRegistry.Register("ui.select_pawn", SelectPawn);
            RpcRegistry.Register("ui.highlight_thing", HighlightThing);
        }

        private static JObject ShowMessage(JObject @params)
        {
            string? message = @params?["message"]?.ToString();
            string type = @params?["type"]?.ToString() ?? "info";
            if (string.IsNullOrWhiteSpace(message))
                return RpcRegistry.ErrorResponse("Missing 'message' parameter");
            if (message.Length > MaxMessageLength || type.Length > 32)
                return RpcRegistry.ErrorResponse("Message or type is too long");

            MainThreadQueue.Enqueue(() =>
            {
                switch (type.ToLowerInvariant())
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
            return RpcRegistry.SuccessResponse(new JObject { ["queued"] = true });
        }

        private static JObject SelectPawn(JObject @params)
        {
            string? pawnName = @params?["pawn"]?.ToString();
            if (string.IsNullOrWhiteSpace(pawnName))
                return RpcRegistry.ErrorResponse("Missing 'pawn' parameter");
            if (pawnName.Length > 256)
                return RpcRegistry.ErrorResponse("Pawn identifier is too long");
            try
            {
                var result = MainThreadQueue.Run(() =>
                {
                    Map? map = Find.CurrentMap;
                    if (map == null) return RpcRegistry.ErrorResponse("No map loaded");
                    Pawn? pawn = map.mapPawns.FreeColonistsSpawned.FirstOrDefault(p =>
                        p.ThingID == pawnName ||
                        p.Name?.ToStringShort == pawnName ||
                        p.LabelShort == pawnName);
                    if (pawn == null || pawn.Destroyed)
                        return RpcRegistry.ErrorResponse($"Pawn not found: {pawnName}");
                    if (Find.CameraDriver == null || Find.Selector == null)
                        return RpcRegistry.ErrorResponse("Camera or selector is unavailable");
                    Find.CameraDriver.JumpToCurrentMapLoc(pawn.Position);
                    Find.Selector.ClearSelection();
                    Find.Selector.Select(pawn, true);
                    return RpcRegistry.SuccessResponse(new JObject
                    {
                        ["selected"] = true,
                        ["pawnId"] = pawn.ThingID
                    });
                }, 10000);
                return (JObject)result;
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
                return RpcRegistry.ErrorResponse("Missing or invalid 'x'/'z' coordinates");
            try
            {
                var result = MainThreadQueue.Run(() =>
                {
                    Map? map = Find.CurrentMap;
                    if (map == null) return RpcRegistry.ErrorResponse("No map loaded");
                    IntVec3 cell = new IntVec3(x, 0, z);
                    if (!cell.InBounds(map))
                        return RpcRegistry.ErrorResponse("Coordinates out of bounds");
                    if (Find.CameraDriver == null)
                        return RpcRegistry.ErrorResponse("Camera driver is unavailable");
                    Find.CameraDriver.JumpToCurrentMapLoc(cell);
                    return RpcRegistry.SuccessResponse(new JObject
                    {
                        ["highlighted"] = true,
                        ["x"] = x,
                        ["z"] = z
                    });
                }, 10000);
                return (JObject)result;
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }
    }
}
