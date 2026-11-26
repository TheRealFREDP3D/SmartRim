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
                return (JObject)result;
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }
    }
}