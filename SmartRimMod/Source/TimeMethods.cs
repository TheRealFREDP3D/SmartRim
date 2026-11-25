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
            long ticks = Find.TickManager.TicksGame;
            long ticksAbs = Find.TickManager.TicksAbs;
            Vector2 longLat = Find.WorldGrid.LongLatOf(Find.CurrentMap?.Tile ?? 0);
            float longitude = longLat.x;
            string date = GenDate.DateFullStringAt(ticksAbs, longLat);
            int hour = GenDate.HourOfDay(ticksAbs, longitude);
            int day = GenDate.DayOfYear(ticksAbs, longitude);
            int year = GenDate.Year(ticksAbs, longitude);
            Quadrum quadrum = GenDate.Quadrum(ticksAbs, longitude);

            return RpcRegistry.SuccessResponse(new JObject
            {
                ["tick"] = ticks,
                ["tickAbs"] = ticksAbs,
                ["date"] = date,
                ["hour"] = hour,
                ["day"] = day,
                ["year"] = year,
                ["quadrum"] = quadrum.ToString(),
                ["season"] = GenDate.Season(ticksAbs, longLat).ToString()
            });
        }
    }
}