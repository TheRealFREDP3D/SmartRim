using System;
using Newtonsoft.Json.Linq;
using RimWorld;
using UnityEngine;
using Verse;

namespace SmartRimMod
{
    public static class TimeMethods
    {
        public static void Register()
        {
            RpcRegistry.Register("time.now", GetTime);
            RpcRegistry.Register("time.set_speed", SetSpeed);
        }

        private static JObject GetTime(JObject @params)
        {
            try
            {
                var result = MainThreadQueue.Run(() =>
                {
                    Map? map = Find.CurrentMap;
                    if (map == null) return RpcRegistry.ErrorResponse("No map loaded");
                    long ticks = Find.TickManager.TicksGame;
                    long ticksAbs = Find.TickManager.TicksAbs;
                    Vector2 longLat = Find.WorldGrid.LongLatOf(map.Tile);
                    float longitude = longLat.x;
                    return RpcRegistry.SuccessResponse(new JObject
                    {
                        ["tick"] = ticks,
                        ["tickAbs"] = ticksAbs,
                        ["date"] = GenDate.DateFullStringAt(ticksAbs, longLat),
                        ["hour"] = GenDate.HourOfDay(ticksAbs, longitude),
                        ["day"] = GenDate.DayOfYear(ticksAbs, longitude),
                        ["year"] = GenDate.Year(ticksAbs, longitude),
                        ["quadrum"] = GenDate.Quadrum(ticksAbs, longitude).ToString(),
                        ["season"] = GenDate.Season(ticksAbs, longLat).ToString()
                    });
                }, 10000);
                return result as JObject ?? RpcRegistry.ErrorResponse("Main thread returned no result");
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }

        private static JObject SetSpeed(JObject @params)
        {
            string? action = @params["action"]?.ToString();
            if (string.IsNullOrWhiteSpace(action))
                return RpcRegistry.ErrorResponse("Missing 'action' parameter");
            action = action!.Trim().ToLowerInvariant();
            if (action != "pause" && action != "unpause")
                return RpcRegistry.ErrorResponse("'action' must be 'pause' or 'unpause'");

            try
            {
                var result = MainThreadQueue.Run(() =>
                {
                    Map? map = Find.CurrentMap;
                    TickManager? ticks = Find.TickManager;
                    if (map == null || ticks == null)
                        return RpcRegistry.ErrorResponse("No map loaded");

                    bool shouldPause = action == "pause";
                    if (shouldPause)
                    {
                        if (ticks.CurTimeSpeed != TimeSpeed.Paused) ticks.Pause();
                    }
                    else if (ticks.CurTimeSpeed == TimeSpeed.Paused)
                    {
                        // TogglePaused restores the player's previous speed. Never
                        // assign an arbitrary TimeSpeed through this RPC.
                        ticks.TogglePaused();
                    }

                    bool paused = ticks.CurTimeSpeed == TimeSpeed.Paused;
                    if (paused != shouldPause)
                        return RpcRegistry.ErrorResponse("Game did not accept the pause state");
                    return RpcRegistry.SuccessResponse(new JObject
                    {
                        ["paused"] = paused,
                        ["timeSpeed"] = ticks.CurTimeSpeed.ToString()
                    });
                }, 10000);
                return result as JObject ?? RpcRegistry.ErrorResponse("Main thread returned no result");
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }
    }
}