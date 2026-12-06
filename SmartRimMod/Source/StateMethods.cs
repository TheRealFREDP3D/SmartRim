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
            RpcRegistry.Register("state.bills", GetBills);
            RpcRegistry.Register("state.stockpiles", GetStockpiles);
            RpcRegistry.Register("state.quests", GetQuests);
            RpcRegistry.Register("state.research", GetResearch);
            RpcRegistry.Register("state.factions", GetFactions);
            NativeStateMethods.Register();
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
                }, 10000);

                return result as JObject ?? RpcRegistry.ErrorResponse("Main thread returned no result");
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
                        var topSkills = new JArray();
                        var skills = new JObject();
                        var pawnObj = new JObject
                        {
                            ["id"] = pawn.ThingID,
                            ["ThingID"] = pawn.ThingID,
                            ["name"] = pawn.Name?.ToStringShort ?? pawn.LabelShort,
                            ["age"] = pawn.ageTracker?.AgeBiologicalYears ?? 0,
                            ["health"] = Math.Round(pawn.health?.summaryHealth.SummaryHealthPercent ?? 1f, 2),
                            ["mood"] = Math.Round(pawn.needs?.mood?.CurLevel ?? 0.5f, 2),
                            ["rest"] = Math.Round(pawn.needs?.rest?.CurLevel ?? 1f, 2),
                            ["hunger"] = Math.Round(pawn.needs?.food?.CurLevel ?? 1f, 2),
                            ["drafted"] = pawn.Drafted,
                            ["bed_id"] = pawn.ownership?.OwnedBed?.ThingID,
                            ["bed"] = pawn.ownership?.OwnedBed?.ThingID,
                            ["weapon"] = pawn.equipment?.Primary?.def?.defName,
                            ["weapon_id"] = pawn.equipment?.Primary?.ThingID,
                            ["x"] = pawn.Position.x,
                            ["z"] = pawn.Position.z,
                            ["downed"] = pawn.Downed,
                            ["dead"] = pawn.Dead,
                            ["carrying"] = pawn.carryTracker?.CarriedThing?.def?.defName ?? "nothing",
                            ["job"] = pawn.jobs?.curJob?.def?.defName ?? "idle",
                            ["skills"] = skills,
                            ["topSkills"] = topSkills
                        };

                        if (pawn.skills != null)
                        {
                            foreach (var skill in pawn.skills.skills)
                            {
                                skills[skill.def.defName] = new JObject
                                {
                                    ["level"] = skill.Level,
                                    ["passion"] = skill.passion.ToString()
                                };
                            }
                            foreach (var skill in pawn.skills.skills
                                         .Where(skill => skill.def != null)
                                         .OrderByDescending(skill => skill.Level)
                                         .ThenByDescending(skill => skill.passion)
                                         .ThenBy(skill => skill.def.defName, StringComparer.Ordinal)
                                         .Take(3))
                            {
                                topSkills.Add($"{skill.def.label} {skill.Level}");
                            }
                        }

                        pawnsArray.Add(pawnObj);
                    }

                    return RpcRegistry.SuccessResponse(new JObject { ["pawns"] = pawnsArray });
                }, 10000);

                return result as JObject ?? RpcRegistry.ErrorResponse("Main thread returned no result");
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }

        private static JObject GetBills(JObject @params)
        {
            try
            {
                var result = MainThreadQueue.Run(() =>
                {
                    Map map = Find.CurrentMap;
                    if (map == null) return RpcRegistry.ErrorResponse("No map loaded");

                    var bills = new JArray();
                    foreach (var thing in map.listerThings.ThingsInGroup(ThingRequestGroup.BuildingArtificial))
                    {
                        if (thing is Building_WorkTable workTable && workTable.BillStack != null)
                        {
                            foreach (var bill in workTable.BillStack.Bills)
                            {
                                bills.Add(new JObject
                                {
                                    ["recipe"] = bill.recipe.defName,
                                    ["suspended"] = bill.suspended,
                                });
                            }
                        }
                    }
                    return RpcRegistry.SuccessResponse(new JObject { ["bills"] = bills });
                }, 10000);

                return result as JObject ?? RpcRegistry.ErrorResponse("Main thread returned no result");
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }

        private static JObject GetStockpiles(JObject @params)
        {
            try
            {
                var result = MainThreadQueue.Run(() =>
                {
                    Map map = Find.CurrentMap;
                    if (map == null) return RpcRegistry.ErrorResponse("No map loaded");

                    var stockpiles = new JArray();
                    foreach (var zone in map.zoneManager.AllZones)
                    {
                        if (zone is Zone_Stockpile stockpile)
                        {
                            var items = new JObject();
                            foreach (var thing in stockpile.GetSlotGroup().HeldThings)
                            {
                                string defName = thing.def.defName;
                                items[defName] = (items[defName]?.Value<int>() ?? 0) + thing.stackCount;
                            }
                            stockpiles.Add(new JObject
                            {
                                ["label"] = stockpile.label,
                                ["cells"] = stockpile.Cells.Count,
                                ["items"] = items
                            });
                        }
                    }
                    return RpcRegistry.SuccessResponse(new JObject { ["stockpiles"] = stockpiles });
                }, 10000);

                return result as JObject ?? RpcRegistry.ErrorResponse("Main thread returned no result");
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }

        private static JObject GetQuests(JObject @params)
        {
            try
            {
                var result = MainThreadQueue.Run(() =>
                {
                    var quests = new JArray();
                    foreach (var quest in Find.QuestManager.QuestsListForReading)
                    {
                        if (quest.State == QuestState.Ongoing)
                        {
                            quests.Add(new JObject
                            {
                                ["name"] = quest.name,
                            });
                        }
                    }
                    return RpcRegistry.SuccessResponse(new JObject { ["quests"] = quests });
                }, 10000);

                return result as JObject ?? RpcRegistry.ErrorResponse("Main thread returned no result");
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }

        private static JObject GetResearch(JObject @params)
        {
            try
            {
                var result = MainThreadQueue.Run(() =>
                {
                    Map? map = Find.CurrentMap;
                    if (map == null) return RpcRegistry.ErrorResponse("No map loaded");

                    ResearchProjectDef? current = Find.ResearchManager.GetProject();
                    var projects = DefDatabase<ResearchProjectDef>.AllDefsListForReading
                        .Where(project => !project.IsFinished && !project.IsHidden)
                        .OrderBy(project => project.defName, StringComparer.Ordinal);
                    var available = projects.Where(project => project.CanStartNow);
                    return RpcRegistry.SuccessResponse(new JObject
                    {
                        ["current"] = current == null ? null : BuildResearchProject(current),
                        ["currentDefName"] = current?.defName,
                        ["progressPercent"] = current == null
                            ? 0
                            : Math.Round(current.ProgressPercent * 100.0, 1),
                        ["available"] = new JArray(available.Select(BuildResearchProject)),
                        ["projects"] = new JArray(projects.Select(BuildResearchProject)),
                    });
                }, 10000);

                return result as JObject ?? RpcRegistry.ErrorResponse("Main thread returned no result");
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }

        private static JObject BuildResearchProject(ResearchProjectDef project)
        {
            return new JObject
            {
                ["defName"] = project.defName,
                ["label"] = project.LabelCap.ToString(),
                ["cost"] = Math.Round(project.CostApparent, 1),
                ["baseCost"] = Math.Round(project.Cost, 1),
                ["progress"] = Math.Round(Find.ResearchManager.GetProgress(project), 2),
                ["progressPercent"] = Math.Round(project.ProgressPercent * 100.0, 1),
                ["canStartNow"] = project.CanStartNow,
                ["prerequisitesCompleted"] = project.PrerequisitesCompleted,
                ["finished"] = project.IsFinished,
                ["techLevel"] = project.techLevel.ToString(),
            };
        }

        private static JObject GetFactions(JObject @params)
        {
            try
            {
                var result = MainThreadQueue.Run(() =>
                {
                    var factions = new JArray();
                    foreach (var faction in Find.FactionManager.AllFactions)
                    {
                        if (!faction.IsPlayer)
                        {
                            factions.Add(new JObject
                            {
                                ["name"] = faction.Name,
                                ["defName"] = faction.def.defName,
                                ["relation"] = faction.PlayerRelationKind.ToString(),
                                ["goodwill"] = faction.GoodwillWith(Faction.OfPlayer),
                                ["hostile"] = faction.HostileTo(Faction.OfPlayer)
                            });
                        }
                    }
                    return RpcRegistry.SuccessResponse(new JObject { ["factions"] = factions });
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