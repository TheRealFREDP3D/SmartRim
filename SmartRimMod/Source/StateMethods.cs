using System;
using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json.Linq;
using RimWorld;
using Verse;
using Verse.AI;

namespace SmartRimMod
{
    public static class StateMethods
    {
        public static void Register()
        {
            RpcRegistry.Register("state.summary", GetSummary);
            RpcRegistry.Register("state.pawns", GetPawns);
        }

        private static JObject GetSummary(JObject @params)
        {
            try
            {
                var result = MainThreadQueue.Run(() =>
                {
                    Map map = Find.CurrentMap;
                    if (map == null)
                    {
                        return RpcRegistry.ErrorResponse("No map loaded");
                    }

                    // Return cached summary if recent (within 500 ticks ~ 10 seconds)
                    long currentTick = Find.TickManager.TicksGame;
                    long lastTick = SmartRimModClass.Settings.GetLastSummaryTick(map);
                    string cachedJson = SmartRimModClass.Settings.GetCachedSummary(map);

                    if (currentTick - lastTick < 500 && !string.IsNullOrEmpty(cachedJson))
                    {
                        return JObject.Parse(cachedJson);
                    }

                    var summary = BuildColonySummary(map);
                    string json = summary.ToString(Newtonsoft.Json.Formatting.None);
                    SmartRimModClass.Settings.SetCachedSummary(map, json);
                    SmartRimModClass.Settings.SetLastSummaryTick(map, currentTick);

                    return summary;
                }, 30000);

                return (JObject)result;
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }

        private static JObject BuildColonySummary(Map map)
        {
            var colonists = map.mapPawns.FreeColonistsSpawned.ToList();
            var downed = colonists.Count(p => p.Downed);
            var dead = colonists.Count(p => p.Dead);

            var food = map.resourceCounter.GetCount(ThingDefOf.MealSimple) +
                       map.resourceCounter.GetCount(ThingDefOf.MealFine) +
                       map.resourceCounter.GetCount(ThingDefOf.Pemmican);

            var medicine = map.resourceCounter.GetCount(ThingDefOf.MedicineIndustrial);

            var threats = map.attackTargetsCache.TargetsHostileToColony.Count;

            var moodAvg = colonists.Count > 0
                ? colonists.Average(p => p.needs?.mood?.CurLevel ?? 0.5f)
                : 0.5f;

            var summary = new JObject
            {
                ["tick"] = Find.TickManager.TicksGame,
                ["date"] = GenDate.DateFullStringAt(Find.TickManager.TicksAbs, Find.WorldGrid.LongLatOf(map.Tile)),
                ["colonists"] = new JObject
                {
                    ["total"] = colonists.Count,
                    ["downed"] = downed,
                    ["dead"] = dead,
                    ["avgMood"] = Math.Round(moodAvg, 2)
                },
                ["resources"] = new JObject
                {
                    ["food"] = food,
                    ["medicine"] = medicine,
                    ["silver"] = map.resourceCounter.GetCount(ThingDefOf.Silver)
                },
                ["threats"] = threats,
                ["biome"] = map.Biome.defName,
                ["tile"] = (int)map.Tile,
                ["storyteller"] = Find.Storyteller?.def?.defName ?? "unknown",
                ["difficulty"] = "unknown"
            };

            return RpcRegistry.SuccessResponse(summary);
        }

        private static JObject GetPawns(JObject @params)
        {
            try
            {
                var result = MainThreadQueue.Run(() =>
                {
                    Map map = Find.CurrentMap;
                    if (map == null) return RpcRegistry.ErrorResponse("No map loaded");

                    var colonists = map.mapPawns.FreeColonistsSpawned.ToList();
                    var pawnsArray = new JArray();

                    foreach (var pawn in colonists)
                    {
                        var pawnObj = new JObject
                        {
                            ["name"] = pawn.Name?.ToStringShort ?? pawn.LabelShort,
                            ["age"] = pawn.ageTracker?.AgeBiologicalYears ?? 0,
                            ["health"] = Math.Round(pawn.health?.summaryHealth.SummaryHealthPercent ?? 1f, 2),
                            ["mood"] = Math.Round(pawn.needs?.mood?.CurLevel ?? 0.5f, 2),
                            ["rest"] = Math.Round(pawn.needs?.rest?.CurLevel ?? 1f, 2),
                            ["hunger"] = Math.Round(pawn.needs?.food?.CurLevel ?? 1f, 2),
                            ["downed"] = pawn.Downed,
                            ["dead"] = pawn.Dead,
                            ["carrying"] = pawn.carryTracker?.CarriedThing?.def?.defName ?? "nothing",
                            ["job"] = pawn.jobs?.curJob?.def?.defName ?? "idle",
                            ["skills"] = new JObject()
                        };

                        if (pawn.skills != null)
                        {
                            foreach (var skill in pawn.skills.skills)
                            {
                                pawnObj["skills"][skill.def.defName] = new JObject
                                {
                                    ["level"] = skill.Level,
                                    ["passion"] = skill.passion.ToString()
                                };
                            }
                        }

                        pawnsArray.Add(pawnObj);
                    }

                    return RpcRegistry.SuccessResponse(new JObject { ["pawns"] = pawnsArray });
                }, 30000);

                return (JObject)result;
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }
    }
}