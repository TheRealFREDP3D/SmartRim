using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading;
using Newtonsoft.Json.Linq;
using RimWorld;
using UnityEngine;
using Verse;
using Verse.AI;

namespace SmartRimMod
{
    /// <summary>
    /// Gameplay actions: construction, designations, pawn orders, bills, zones,
    /// research, gear, and the read tools the sidecar's recipes and surveys use.
    ///
    /// Every method runs through MainThreadQueue. Handlers return the standard
    /// {ok, result} envelope; the adapter unwraps `result`. Writes are validated
    /// here as well as by the Python capability registry, because a recipe never
    /// gets to decide what "success" means on its own.
    /// </summary>
    public static class GameActionMethods
    {
        public static void Register()
        {
            RpcRegistry.Register("game.build", Build);
            RpcRegistry.Register("game.designate", Designate);
            RpcRegistry.Register("game.assign_building", AssignBuilding);
            RpcRegistry.Register("game.do_thing_action", DoThingAction);
            RpcRegistry.Register("game.draft", Draft);
            RpcRegistry.Register("game.order_pawn", OrderPawn);
            RpcRegistry.Register("game.add_bill", AddBill);
            RpcRegistry.Register("game.list_bills", ListBills);
            RpcRegistry.Register("game.rename_zone", RenameZone);
            RpcRegistry.Register("game.set_stockpile_filter", SetStockpileFilter);
            RpcRegistry.Register("game.set_stockpile_priority", SetStockpilePriority);
            RpcRegistry.Register("game.set_growing_zone", SetGrowingZone);
            RpcRegistry.Register("game.set_work_priority", SetWorkPriority);
            RpcRegistry.Register("game.set_research", SetResearch);
            RpcRegistry.Register("game.manage_gear", ManageGear);
            RpcRegistry.Register("game.inspect_thing", InspectThing);
            RpcRegistry.Register("game.get_area", GetArea);
            RpcRegistry.Register("game.list_unmanaged_items", ListUnmanagedItems);
            RpcRegistry.Register("game.room_graph", RoomGraph);
            RpcRegistry.Register("game.get_resource_readout", GetResourceReadout);
            RpcRegistry.Register("game.list_windows", ListWindows);
            RpcRegistry.Register("game.window_action", WindowAction);
            RpcRegistry.Register("game.screenshot", Screenshot);
            RpcRegistry.Register("game.save_game", SaveGame);
            RpcRegistry.Register("game.read_letter", ReadLetter);
            RpcRegistry.Register("game.wait_for_event", WaitForEvent);
        }

        // ------------------------------------------------------------------
        // plumbing
        // ------------------------------------------------------------------

        private static JObject RunOnMap(Func<Map, JObject> work, int timeoutMs = 20000)
        {
            try
            {
                JToken? result = MainThreadQueue.Run(() =>
                {
                    Map? map = Find.CurrentMap;
                    return map == null
                        ? RpcRegistry.ErrorResponse("No map loaded")
                        : work(map);
                }, timeoutMs);
                return result as JObject ?? RpcRegistry.ErrorResponse("Main thread returned no result");
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }

        private static JObject RunOnMainThread(Func<JObject> work, int timeoutMs = 20000)
        {
            try
            {
                JToken? result = MainThreadQueue.Run(() => work(), timeoutMs);
                return result as JObject ?? RpcRegistry.ErrorResponse("Main thread returned no result");
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }

        private static bool TryInt(JObject p, string name, out int value)
        {
            value = 0;
            JToken? token = p[name];
            if (token == null || token.Type == JTokenType.Null) return false;
            if (token.Type != JTokenType.Integer) return false;
            value = token.Value<int>();
            return true;
        }

        private static int? OptInt(JObject p, string name)
        {
            return TryInt(p, name, out int value) ? value : (int?)null;
        }

        private static bool TryBool(JObject p, string name, out bool value)
        {
            value = false;
            JToken? token = p[name];
            if (token == null || token.Type != JTokenType.Boolean) return false;
            value = token.Value<bool>();
            return true;
        }

        private static IEnumerable<string> StringList(JToken? token)
        {
            if (token == null || token.Type == JTokenType.Null) yield break;
            if (token.Type == JTokenType.Array)
            {
                foreach (JToken item in token)
                {
                    string text = item?.ToString() ?? "";
                    if (!string.IsNullOrWhiteSpace(text)) yield return text.Trim();
                }
                yield break;
            }
            string raw = token.ToString();
            foreach (string part in raw.Split(','))
                if (!string.IsNullOrWhiteSpace(part)) yield return part.Trim();
        }

        private static Thing? FindThing(Map map, string? thingId)
        {
            if (string.IsNullOrWhiteSpace(thingId)) return null;
            string key = thingId!.Trim();
            return map.listerThings.AllThings.FirstOrDefault(t => t.ThingID == key)
                   ?? map.mapPawns.AllPawnsSpawned.FirstOrDefault(p => p.ThingID == key);
        }

        private static Pawn? FindPawn(Map map, string? ident)
        {
            if (string.IsNullOrWhiteSpace(ident)) return null;
            string key = ident!.Trim();
            IEnumerable<Pawn> pawns = map.mapPawns.AllPawnsSpawned;
            return pawns.FirstOrDefault(p => p.ThingID == key)
                   ?? pawns.FirstOrDefault(p => string.Equals(
                       p.Name?.ToStringShort, key, StringComparison.OrdinalIgnoreCase))
                   ?? pawns.FirstOrDefault(p => string.Equals(
                       p.LabelShort, key, StringComparison.OrdinalIgnoreCase));
        }

        private static Zone? FindZone(Map map, int? id)
        {
            if (!id.HasValue) return null;
            return map.zoneManager.AllZones.FirstOrDefault(zone => zone.ID == id.Value);
        }

        private static IEnumerable<IntVec3> Cells(JObject p, Map map)
        {
            int? minX = OptInt(p, "minX");
            int? minZ = OptInt(p, "minZ");
            int? maxX = OptInt(p, "maxX");
            int? maxZ = OptInt(p, "maxZ");
            int? x = OptInt(p, "x");
            int? z = OptInt(p, "z");
            if (minX.HasValue && minZ.HasValue)
            {
                int x0 = Math.Max(0, Math.Min(minX.Value, maxX ?? minX.Value));
                int x1 = Math.Min(map.Size.x - 1, Math.Max(minX.Value, maxX ?? minX.Value));
                int z0 = Math.Max(0, Math.Min(minZ.Value, maxZ ?? minZ.Value));
                int z1 = Math.Min(map.Size.z - 1, Math.Max(minZ.Value, maxZ ?? minZ.Value));
                for (int cx = x0; cx <= x1; cx++)
                    for (int cz = z0; cz <= z1; cz++)
                        yield return new IntVec3(cx, 0, cz);
                yield break;
            }
            if (x.HasValue && z.HasValue && x.Value >= 0 && z.Value >= 0 &&
                x.Value < map.Size.x && z.Value < map.Size.z)
                yield return new IntVec3(x.Value, 0, z.Value);
        }

        // ------------------------------------------------------------------
        // construction and designations
        // ------------------------------------------------------------------

        private static JObject Build(JObject p)
        {
            string defName = p["def"]?.ToString() ?? "";
            if (string.IsNullOrWhiteSpace(defName))
                return RpcRegistry.ErrorResponse("'def' is required");
            ThingDef? def = DefDatabase<ThingDef>.GetNamedSilentFail(defName);
            if (def == null)
                return RpcRegistry.ErrorResponse($"Unknown ThingDef: {defName}");
            if (def.blueprintDef == null)
                return RpcRegistry.ErrorResponse($"{defName} has no build blueprint");

            ThingDef? stuff = null;
            string? stuffName = p["stuff"]?.ToString();
            if (def.MadeFromStuff)
            {
                if (!string.IsNullOrWhiteSpace(stuffName))
                    stuff = DefDatabase<ThingDef>.GetNamedSilentFail(stuffName);
                stuff ??= GenStuff.DefaultStuffFor(def);
                if (stuff == null)
                    return RpcRegistry.ErrorResponse($"No stuff available for {defName}");
            }

            int rotation = OptInt(p, "rot") ?? def.defaultPlacingRot.AsInt;
            Rot4 rot = new Rot4(rotation);
            string fill = (p["fill"]?.ToString() ?? "filled").Trim().ToLowerInvariant();

            return RunOnMap(map =>
            {
                var cells = Cells(p, map).ToList();
                if (cells.Count == 0)
                    return RpcRegistry.ErrorResponse("No target cell supplied (use x/z or minX/minZ/maxX/maxZ)");
                if (fill is "outline" or "hollow" or "perimeter" && cells.Count > 1)
                {
                    int minX = cells.Min(c => c.x), maxX = cells.Max(c => c.x);
                    int minZ = cells.Min(c => c.z), maxZ = cells.Max(c => c.z);
                    cells = cells.Where(c =>
                        c.x == minX || c.x == maxX || c.z == minZ || c.z == maxZ).ToList();
                }

                var placed = new JArray();
                var failed = new JArray();
                int minPlacedX = int.MaxValue, minPlacedZ = int.MaxValue;
                int maxPlacedX = int.MinValue, maxPlacedZ = int.MinValue;
                foreach (IntVec3 cell in cells)
                {
                    AcceptanceReport report = GenConstruct.CanPlaceBlueprintAt(
                        def, cell, rot, map, godMode: false, thingToIgnore: null,
                        thing: null, stuffDef: stuff);
                    if (!report.Accepted)
                    {
                        failed.Add(new JObject
                        {
                            ["x"] = cell.x,
                            ["z"] = cell.z,
                            ["reason"] = report.Reason,
                        });
                        continue;
                    }
                    try
                    {
                        Blueprint_Build blueprint = GenConstruct.PlaceBlueprintForBuild(
                            def, cell, map, rot, Faction.OfPlayer, stuff);
                        placed.Add(new JObject
                        {
                            ["id"] = blueprint.ThingID,
                            ["x"] = cell.x,
                            ["z"] = cell.z,
                        });
                        minPlacedX = Math.Min(minPlacedX, blueprint.Position.x);
                        minPlacedZ = Math.Min(minPlacedZ, blueprint.Position.z);
                        maxPlacedX = Math.Max(maxPlacedX, blueprint.Position.x);
                        maxPlacedZ = Math.Max(maxPlacedZ, blueprint.Position.z);
                    }
                    catch (Exception ex)
                    {
                        failed.Add(new JObject
                        {
                            ["x"] = cell.x,
                            ["z"] = cell.z,
                            ["reason"] = ex.Message,
                        });
                    }
                }

                if (placed.Count == 0)
                {
                    string reason = failed.Count > 0
                        ? failed[0]["reason"]?.ToString() ?? "placement rejected"
                        : "placement rejected";
                    return RpcRegistry.ErrorResponse($"Could not place {defName}: {reason}");
                }

                var footprint = new JObject
                {
                    ["minX"] = minPlacedX,
                    ["minZ"] = minPlacedZ,
                    ["maxX"] = maxPlacedX,
                    ["maxZ"] = maxPlacedZ,
                };
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["ok"] = true,
                    ["def"] = def.defName,
                    ["placed"] = placed,
                    ["failed"] = failed,
                    ["placedCount"] = placed.Count,
                    ["failedCount"] = failed.Count,
                    ["footprint"] = footprint,
                });
            });
        }

        private static JObject Designate(JObject p)
        {
            string name = p["designator"]?.ToString() ?? "";
            if (string.IsNullOrWhiteSpace(name))
                return RpcRegistry.ErrorResponse("'designator' is required");
            string wanted = name.Trim();

            return RunOnMap(map =>
            {
                Designator? designator = AllDesignators()
                    .FirstOrDefault(d => string.Equals(
                        d.GetType().Name, wanted, StringComparison.OrdinalIgnoreCase));
                if (designator == null)
                    return RpcRegistry.ErrorResponse($"Unknown designator: {wanted}");

                var cells = Cells(p, map).ToList();
                if (cells.Count == 0)
                    return RpcRegistry.ErrorResponse("No target cell supplied (use x/z or minX/minZ/maxX/maxZ)");

                try
                {
                    // Zone designators merge into a selected zone. A fresh call is
                    // always a new zone, so drop whatever the player had selected.
                    Find.Selector.ClearSelection();
                    designator.DesignateMultiCell(cells);
                }
                catch (Exception ex)
                {
                    return RpcRegistry.ErrorResponse($"Designate failed: {ex.Message}");
                }

                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["ok"] = true,
                    ["designator"] = designator.GetType().Name,
                    ["cells"] = cells.Count,
                });
            });
        }

        private static IEnumerable<Designator> AllDesignators()
        {
            var seen = new HashSet<Designator>();
            foreach (DesignationCategoryDef category in
                     DefDatabase<DesignationCategoryDef>.AllDefsListForReading)
            {
                foreach (Designator designator in category.ResolvedAllowedDesignators)
                {
                    foreach (Designator leaf in Flatten(designator))
                    {
                        if (seen.Add(leaf)) yield return leaf;
                    }
                }
            }
        }

        private static IEnumerable<Designator> Flatten(Designator designator)
        {
            if (designator is Designator_Dropdown dropdown)
            {
                foreach (Designator element in dropdown.Elements)
                    foreach (Designator leaf in Flatten(element))
                        yield return leaf;
            }
            else
            {
                yield return designator;
            }
        }

        // ------------------------------------------------------------------
        // pawn and thing actions
        // ------------------------------------------------------------------

        private static JObject AssignBuilding(JObject p)
        {
            string? buildingId = p["id"]?.ToString() ?? p["building"]?.ToString();
            string action = (p["action"]?.ToString()
                             ?? (p["pawn"] != null ? "assign" : "list")).Trim().ToLowerInvariant();

            return RunOnMap(map =>
            {
                Thing? thing = FindThing(map, buildingId);
                if (thing == null)
                    return RpcRegistry.ErrorResponse($"Building not found: {buildingId}");
                CompAssignableToPawn? comp = thing.TryGetComp<CompAssignableToPawn>();
                if (comp == null)
                    return RpcRegistry.ErrorResponse($"{thing.def.defName} is not assignable");

                if (action == "list")
                {
                    var assigned = new JArray();
                    foreach (Pawn pawn in comp.AssignedPawnsForReading)
                    {
                        assigned.Add(new JObject
                        {
                            ["id"] = pawn.ThingID,
                            ["name"] = pawn.Name?.ToStringShort ?? pawn.LabelShort,
                        });
                    }
                    var candidates = new JArray();
                    foreach (Pawn pawn in map.mapPawns.FreeColonistsSpawned
                                 .OrderBy(p => p.ThingID, StringComparer.Ordinal))
                    {
                        AcceptanceReport report = comp.CanAssignTo(pawn);
                        if (!report.Accepted) continue;
                        candidates.Add(new JObject
                        {
                            ["id"] = pawn.ThingID,
                            ["name"] = pawn.Name?.ToStringShort ?? pawn.LabelShort,
                            ["hasOtherAssignment"] = pawn.ownership?.OwnedBed != null,
                        });
                    }
                    return RpcRegistry.SuccessResponse(new JObject
                    {
                        ["ok"] = true,
                        ["id"] = thing.ThingID,
                        ["label"] = thing.LabelNoCount,
                        ["assigned"] = assigned,
                        ["candidates"] = candidates,
                    });
                }

                Pawn? target = FindPawn(map, p["pawn"]?.ToString());
                if (target == null)
                    return RpcRegistry.ErrorResponse($"Pawn not found: {p["pawn"]}");

                if (action == "assign")
                {
                    if (!comp.CanAssignTo(target).Accepted)
                        return RpcRegistry.ErrorResponse(
                            $"Cannot assign {target.LabelShort}: {comp.CanAssignTo(target).Reason}");
                    comp.TryAssignPawn(target);
                    return RpcRegistry.SuccessResponse(new JObject
                    {
                        ["ok"] = true,
                        ["id"] = thing.ThingID,
                        ["pawn"] = target.ThingID,
                    });
                }
                if (action == "unassign")
                {
                    comp.TryUnassignPawn(target);
                    return RpcRegistry.SuccessResponse(new JObject
                    {
                        ["ok"] = true,
                        ["id"] = thing.ThingID,
                        ["pawn"] = target.ThingID,
                    });
                }
                return RpcRegistry.ErrorResponse($"Unknown assign action: {action}");
            });
        }

        private static JObject DoThingAction(JObject p)
        {
            string? id = p["id"]?.ToString();
            string label = p["label"]?.ToString() ?? "";

            return RunOnMap(map =>
            {
                Thing? thing = FindThing(map, id);
                if (thing == null)
                    return RpcRegistry.ErrorResponse($"Thing not found: {id}");

                // "Allow"/"Forbid" is the one action recipes rely on, and the
                // gizmo label is translated. Answer it from the comp directly.
                if (label.Equals("Allow", StringComparison.OrdinalIgnoreCase) ||
                    label.Equals("Forbid", StringComparison.OrdinalIgnoreCase))
                {
                    CompForbiddable? forbiddable = thing.TryGetComp<CompForbiddable>();
                    if (forbiddable == null)
                        return RpcRegistry.ErrorResponse($"{thing.def.defName} has no Allow toggle");
                    forbiddable.Forbidden = label.Equals("Forbid", StringComparison.OrdinalIgnoreCase);
                    return RpcRegistry.SuccessResponse(new JObject
                    {
                        ["ok"] = true,
                        ["id"] = thing.ThingID,
                        ["action"] = label,
                        ["forbidden"] = forbiddable.Forbidden,
                    });
                }

                try
                {
                    foreach (Gizmo gizmo in thing.GetGizmos())
                    {
                        if (gizmo is not Command command) continue;
                        string commandLabel = command.Label ?? "";
                        if (!commandLabel.Equals(label, StringComparison.OrdinalIgnoreCase) &&
                            commandLabel.IndexOf(label, StringComparison.OrdinalIgnoreCase) < 0)
                            continue;
                        if (gizmo is Command_Toggle toggle && toggle.toggleAction != null)
                        {
                            toggle.toggleAction();
                            return RpcRegistry.SuccessResponse(new JObject
                            {
                                ["ok"] = true,
                                ["id"] = thing.ThingID,
                                ["action"] = commandLabel,
                                ["kind"] = "toggle",
                            });
                        }
                        if (gizmo is Command_Action actionCommand && actionCommand.action != null)
                        {
                            actionCommand.action();
                            return RpcRegistry.SuccessResponse(new JObject
                            {
                                ["ok"] = true,
                                ["id"] = thing.ThingID,
                                ["action"] = commandLabel,
                                ["kind"] = "action",
                            });
                        }
                    }
                }
                catch (Exception ex)
                {
                    return RpcRegistry.ErrorResponse($"Could not read actions for {thing.def.defName}: {ex.Message}");
                }

                return RpcRegistry.ErrorResponse(
                    $"No action '{label}' on {thing.def.defName} ({thing.ThingID})");
            });
        }

        private static JObject Draft(JObject p)
        {
            string action = (p["action"]?.ToString() ?? "").Trim().ToLowerInvariant();
            bool draft = action == "draft";
            if (!draft && action != "undraft")
                return RpcRegistry.ErrorResponse("'action' must be draft or undraft");
            var idents = StringList(p["ids"] ?? p["id"]).ToList();
            if (idents.Count == 0)
                return RpcRegistry.ErrorResponse("'ids' is required");

            return RunOnMap(map =>
            {
                var affected = new JArray();
                var missing = new JArray();
                foreach (string ident in idents)
                {
                    Pawn? pawn = FindPawn(map, ident);
                    if (pawn?.drafter == null)
                    {
                        missing.Add(ident);
                        continue;
                    }
                    pawn.drafter.Drafted = draft;
                    affected.Add(pawn.ThingID);
                }
                if (affected.Count == 0)
                    return RpcRegistry.ErrorResponse("No matching pawns: " + string.Join(", ", missing));
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["ok"] = true,
                    ["drafted"] = draft,
                    ["affected"] = affected,
                    ["missing"] = missing,
                });
            });
        }

        private static JObject OrderPawn(JObject p)
        {
            string? id = p["id"]?.ToString();
            string? command = p["command"]?.ToString();

            return RunOnMap(map =>
            {
                Pawn? pawn = FindPawn(map, id);
                if (pawn == null)
                    return RpcRegistry.ErrorResponse($"Pawn not found: {id}");

                IntVec3 cell;
                string? targetId = p["targetId"]?.ToString();
                if (!string.IsNullOrWhiteSpace(targetId))
                {
                    Thing? target = FindThing(map, targetId);
                    if (target == null)
                        return RpcRegistry.ErrorResponse($"Target not found: {targetId}");
                    cell = target.Position;
                }
                else if (TryInt(p, "x", out int x) && TryInt(p, "z", out int z))
                {
                    cell = new IntVec3(x, 0, z);
                }
                else
                {
                    return RpcRegistry.ErrorResponse("Supply targetId or x/z");
                }

                List<FloatMenuOption> options;
                try
                {
                    options = FloatMenuMakerMap.GetOptions(
                        new List<Pawn> { pawn }, cell.ToVector3(), out _);
                }
                catch (Exception ex)
                {
                    return RpcRegistry.ErrorResponse($"Could not build pawn options: {ex.Message}");
                }

                if (string.IsNullOrWhiteSpace(command))
                {
                    var listed = new JArray();
                    foreach (FloatMenuOption option in options)
                    {
                        listed.Add(new JObject
                        {
                            ["label"] = option.Label,
                            ["disabled"] = option.Disabled,
                        });
                    }
                    return RpcRegistry.SuccessResponse(new JObject
                    {
                        ["ok"] = true,
                        ["pawn"] = pawn.ThingID,
                        ["x"] = cell.x,
                        ["z"] = cell.z,
                        ["options"] = listed,
                    });
                }

                string wanted = command!.Trim();
                FloatMenuOption? chosen = options.FirstOrDefault(option =>
                    !option.Disabled && option.action != null &&
                    option.Label.IndexOf(wanted, StringComparison.OrdinalIgnoreCase) >= 0);
                if (chosen == null)
                {
                    string available = string.Join("; ", options.Select(o => o.Label));
                    return RpcRegistry.ErrorResponse(
                        $"No enabled option '{wanted}' for {pawn.LabelShort}. Available: {available}");
                }
                try
                {
                    chosen.action();
                }
                catch (Exception ex)
                {
                    return RpcRegistry.ErrorResponse($"Order failed: {ex.Message}");
                }
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["ok"] = true,
                    ["pawn"] = pawn.ThingID,
                    ["command"] = chosen.Label,
                });
            });
        }

        // ------------------------------------------------------------------
        // bills
        // ------------------------------------------------------------------

        private static JObject AddBill(JObject p)
        {
            string? tableId = p["id"]?.ToString();
            string recipeName = p["recipe"]?.ToString() ?? "";
            string repeatMode = (p["repeatMode"]?.ToString() ?? "repeatCount").Trim().ToLowerInvariant();
            int? count = OptInt(p, "count");
            int? targetCount = OptInt(p, "targetCount");

            return RunOnMap(map =>
            {
                Thing? thing = FindThing(map, tableId);
                if (thing is not IBillGiver giver || thing is not Building_WorkTable table)
                    return RpcRegistry.ErrorResponse($"Not a work table: {tableId}");
                RecipeDef? recipe = DefDatabase<RecipeDef>.GetNamedSilentFail(recipeName);
                if (recipe == null)
                    return RpcRegistry.ErrorResponse($"Unknown recipe: {recipeName}");
                if (!recipe.AvailableNow)
                    return RpcRegistry.ErrorResponse($"Recipe is not available yet: {recipeName}");

                var bill = new Bill_Production(recipe);
                switch (repeatMode)
                {
                    case "forever":
                        bill.repeatMode = BillRepeatModeDefOf.Forever;
                        break;
                    case "targetcount":
                    case "target_count":
                        bill.repeatMode = BillRepeatModeDefOf.TargetCount;
                        bill.targetCount = targetCount ?? count ?? 10;
                        break;
                    default:
                        bill.repeatMode = BillRepeatModeDefOf.RepeatCount;
                        bill.repeatCount = count ?? 1;
                        break;
                }
                table.BillStack.AddBill(bill);
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["ok"] = true,
                    ["id"] = bill.GetUniqueLoadID(),
                    ["recipe"] = recipe.defName,
                    ["workTable"] = table.ThingID,
                    ["repeatMode"] = bill.repeatMode?.defName ?? repeatMode,
                });
            });
        }

        private static JObject ListBills(JObject p)
        {
            string? tableId = p["id"]?.ToString();
            return RunOnMap(map =>
            {
                var bills = new JArray();
                foreach (Thing thing in map.listerThings
                             .ThingsInGroup(ThingRequestGroup.BuildingArtificial))
                {
                    if (thing is not Building_WorkTable table || table.BillStack == null)
                        continue;
                    if (!string.IsNullOrWhiteSpace(tableId) && table.ThingID != tableId)
                        continue;
                    foreach (Bill bill in table.BillStack.Bills)
                    {
                        var row = new JObject
                        {
                            ["id"] = bill.GetUniqueLoadID(),
                            ["recipe"] = bill.recipe?.defName ?? "unknown",
                            ["label"] = bill.recipe?.label ?? bill.recipe?.defName ?? "unknown",
                            ["suspended"] = bill.suspended,
                            ["workTableId"] = table.ThingID,
                            ["workTableLabel"] = table.LabelNoCount,
                        };
                        if (bill is Bill_Production production)
                        {
                            row["repeatMode"] = production.repeatMode?.defName;
                            row["repeatCount"] = production.repeatCount;
                            row["targetCount"] = production.targetCount;
                        }
                        bills.Add(row);
                    }
                }
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["ok"] = true,
                    ["bills"] = bills,
                });
            });
        }

        // ------------------------------------------------------------------
        // zones
        // ------------------------------------------------------------------

        private static JObject RenameZone(JObject p)
        {
            int? id = OptInt(p, "id");
            string name = p["name"]?.ToString() ?? "";
            return RunOnMap(map =>
            {
                Zone? zone = FindZone(map, id);
                if (zone == null) return RpcRegistry.ErrorResponse($"Zone not found: {id}");
                zone.label = name;
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["ok"] = true,
                    ["id"] = zone.ID,
                    ["label"] = zone.label,
                });
            });
        }

        private static JObject SetStockpileFilter(JObject p)
        {
            int? id = OptInt(p, "id");
            return RunOnMap(map =>
            {
                if (FindZone(map, id) is not Zone_Stockpile stockpile)
                    return RpcRegistry.ErrorResponse($"Stockpile not found: {id}");
                ThingFilter filter = stockpile.settings.filter;
                bool disallowAll = TryBool(p, "disallowAll", out bool clear) && clear;
                if (disallowAll) filter.SetDisallowAll();

                var applied = new JArray();
                foreach (string name in StringList(p["allow"]))
                {
                    if (ApplyFilter(filter, name, true))
                        applied.Add($"{name}=allowed");
                    else
                        applied.Add($"{name}=unknown");
                }
                foreach (string name in StringList(p["disallow"]))
                {
                    if (ApplyFilter(filter, name, false))
                        applied.Add($"{name}=disallowed");
                    else
                        applied.Add($"{name}=unknown");
                }
                stockpile.Notify_SettingsChanged();
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["ok"] = true,
                    ["id"] = stockpile.ID,
                    ["applied"] = applied,
                    ["priority"] = stockpile.settings.Priority.ToString(),
                });
            });
        }

        private static bool ApplyFilter(ThingFilter filter, string name, bool allow)
        {
            ThingCategoryDef? category = DefDatabase<ThingCategoryDef>.GetNamedSilentFail(name);
            if (category != null)
            {
                filter.SetAllow(category, allow);
                return true;
            }
            ThingDef? thing = DefDatabase<ThingDef>.GetNamedSilentFail(name);
            if (thing != null)
            {
                filter.SetAllow(thing, allow);
                return true;
            }
            SpecialThingFilterDef? special =
                DefDatabase<SpecialThingFilterDef>.GetNamedSilentFail(name);
            if (special != null)
            {
                filter.SetAllow(special, allow);
                return true;
            }
            return false;
        }

        private static JObject SetStockpilePriority(JObject p)
        {
            int? id = OptInt(p, "id");
            string priorityName = p["priority"]?.ToString() ?? "";
            if (!Enum.TryParse(priorityName, ignoreCase: true, out StoragePriority priority))
                return RpcRegistry.ErrorResponse($"Unknown storage priority: {priorityName}");
            return RunOnMap(map =>
            {
                if (FindZone(map, id) is not Zone_Stockpile stockpile)
                    return RpcRegistry.ErrorResponse($"Stockpile not found: {id}");
                stockpile.settings.Priority = priority;
                stockpile.Notify_SettingsChanged();
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["ok"] = true,
                    ["id"] = stockpile.ID,
                    ["priority"] = stockpile.settings.Priority.ToString(),
                });
            });
        }

        private static JObject SetGrowingZone(JObject p)
        {
            int? id = OptInt(p, "id");
            string plantName = p["plant"]?.ToString() ?? "";
            ThingDef? plant = DefDatabase<ThingDef>.GetNamedSilentFail(plantName);
            if (plant == null || plant.plant == null)
                return RpcRegistry.ErrorResponse($"Unknown plant: {plantName}");
            return RunOnMap(map =>
            {
                if (FindZone(map, id) is not Zone_Growing growing)
                    return RpcRegistry.ErrorResponse($"Growing zone not found: {id}");
                growing.SetPlantDefToGrow(plant);
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["ok"] = true,
                    ["id"] = growing.ID,
                    ["plant"] = growing.PlantDefToGrow?.defName,
                });
            });
        }

        // ------------------------------------------------------------------
        // work, research, gear
        // ------------------------------------------------------------------

        private static JObject SetWorkPriority(JObject p)
        {
            string ident = p["name"]?.ToString() ?? p["id"]?.ToString() ?? "";
            string workName = p["workType"]?.ToString() ?? "";
            int? priority = OptInt(p, "priority");
            if (!priority.HasValue)
                return RpcRegistry.ErrorResponse("'priority' is required");
            if (priority.Value < 0 || priority.Value > 4)
                return RpcRegistry.ErrorResponse("'priority' must be 0-4");
            WorkTypeDef? workType = DefDatabase<WorkTypeDef>.AllDefsListForReading
                .FirstOrDefault(w => string.Equals(
                    w.defName, workName, StringComparison.OrdinalIgnoreCase))
                ?? DefDatabase<WorkTypeDef>.AllDefsListForReading
                .FirstOrDefault(w => string.Equals(
                    w.labelShort, workName, StringComparison.OrdinalIgnoreCase));
            if (workType == null)
                return RpcRegistry.ErrorResponse($"Unknown work type: {workName}");

            return RunOnMap(map =>
            {
                Pawn? pawn = FindPawn(map, ident);
                if (pawn?.workSettings == null)
                    return RpcRegistry.ErrorResponse($"Pawn not found or has no work settings: {ident}");
                pawn.workSettings.EnableAndInitializeIfNotAlreadyInitialized();
                pawn.workSettings.SetPriority(workType, priority.Value);
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["ok"] = true,
                    ["pawn"] = pawn.ThingID,
                    ["workType"] = workType.defName,
                    ["priority"] = priority.Value,
                });
            });
        }

        private static JObject SetResearch(JObject p)
        {
            string projectName = p["project"]?.ToString() ?? "";
            ResearchProjectDef? project =
                DefDatabase<ResearchProjectDef>.GetNamedSilentFail(projectName);
            if (project == null)
                return RpcRegistry.ErrorResponse($"Unknown research project: {projectName}");
            return RunOnMainThread(() =>
            {
                if (Find.ResearchManager == null)
                    return RpcRegistry.ErrorResponse("No game loaded");
                Find.ResearchManager.SetCurrentProject(project);
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["ok"] = true,
                    ["project"] = project.defName,
                    ["label"] = project.LabelCap.ToString(),
                });
            });
        }

        private static JObject ManageGear(JObject p)
        {
            string ident = p["name"]?.ToString() ?? p["id"]?.ToString() ?? "";
            string op = (p["op"]?.ToString() ?? "equip").Trim().ToLowerInvariant();
            string item = p["item"]?.ToString() ?? "";

            return RunOnMap(map =>
            {
                Pawn? pawn = FindPawn(map, ident);
                if (pawn == null)
                    return RpcRegistry.ErrorResponse($"Pawn not found: {ident}");
                if (pluginMissing(pawn))
                    return RpcRegistry.ErrorResponse($"{pawn.LabelShort} cannot take orders right now");

                Thing? target = FindThing(map, item)
                               ?? map.listerThings.AllThings.FirstOrDefault(t =>
                                   t.def.defName.Equals(item, StringComparison.OrdinalIgnoreCase) &&
                                   !t.IsInAnyStorage());
                if (target == null)
                    return RpcRegistry.ErrorResponse($"Item not found: {item}");

                JobDef? jobDef = op switch
                {
                    "equip" => JobDefOf.Equip,
                    "wear" => JobDefOf.Wear,
                    _ => null,
                };
                if (jobDef == null)
                    return RpcRegistry.ErrorResponse($"Unknown gear op: {op}");

                var job = JobMaker.MakeJob(jobDef, target);
                if (!pawn.jobs.TryTakeOrderedJob(job, JobTag.Misc))
                    return RpcRegistry.ErrorResponse(
                        $"Could not queue {op} for {pawn.LabelShort}");
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["ok"] = true,
                    ["pawn"] = pawn.ThingID,
                    ["op"] = op,
                    ["item"] = target.ThingID,
                    ["itemDef"] = target.def.defName,
                    ["job"] = job.def.defName,
                });
            });
        }

        private static bool pluginMissing(Pawn pawn)
        {
            return pawn.jobs == null || pawn.Downed || pawn.Dead;
        }

        // ------------------------------------------------------------------
        // reads used by recipes and surveys
        // ------------------------------------------------------------------

        private static JObject InspectThing(JObject p)
        {
            string? id = p["id"]?.ToString();
            return RunOnMap(map =>
            {
                Thing? thing = FindThing(map, id);
                if (thing == null && TryInt(p, "x", out int x) && TryInt(p, "z", out int z))
                {
                    IntVec3 cell = new IntVec3(x, 0, z);
                    if (!cell.InBounds(map))
                        return RpcRegistry.ErrorResponse("Coordinates out of bounds");
                    thing = map.thingGrid.ThingsAt(cell)
                        .OrderByDescending(t => t.def.category == ThingCategory.Building)
                        .FirstOrDefault();
                }
                if (thing == null)
                    return RpcRegistry.SuccessResponse(new JObject { ["found"] = false });

                var row = new JObject
                {
                    ["found"] = true,
                    ["id"] = thing.ThingID,
                    ["def"] = thing.def.entityDefToBuild?.defName ?? thing.def.defName,
                    ["defName"] = thing.def.defName,
                    ["label"] = thing.LabelNoCount,
                    ["category"] = thing.def.category.ToString().ToLowerInvariant(),
                    ["x"] = thing.Position.x,
                    ["z"] = thing.Position.z,
                    ["stackCount"] = thing.stackCount,
                    ["faction"] = thing.Faction?.def.defName ?? "none",
                    ["forbidden"] = thing.TryGetComp<CompForbiddable>()?.Forbidden ?? false,
                };
                if (thing.def.useHitPoints)
                    row["hp"] = Math.Round(thing.HitPoints / (double)thing.MaxHitPoints, 3);
                if (thing is Building building)
                {
                    row["roofed"] = building.Map.roofGrid.Roofed(building.Position);
                    row["temperature"] = Math.Round(building.GetRoom()?.Temperature ?? 0f, 1);
                }
                if (thing is Pawn pawn)
                {
                    row["downed"] = pawn.Downed;
                    row["drafted"] = pawn.Drafted;
                }
                return RpcRegistry.SuccessResponse(row);
            });
        }

        private static JObject GetArea(JObject p)
        {
            string layer = (p["layer"]?.ToString() ?? "terrain").Trim().ToLowerInvariant();
            string render = (p["render"]?.ToString() ?? "summary").Trim().ToLowerInvariant();
            bool wantAscii = render is "ascii" or "grid" or "text";
            bool summary = TryBool(p, "summary", out bool s) && s;
            int scale = Math.Max(1, OptInt(p, "scale") ?? 1);

            return RunOnMap(map =>
            {
                int minX, minZ, maxX, maxZ;
                if (TryInt(p, "minX", out int x0) && TryInt(p, "minZ", out int z0) &&
                    TryInt(p, "maxX", out int x1) && TryInt(p, "maxZ", out int z1))
                {
                    minX = Math.Max(0, Math.Min(x0, x1));
                    maxX = Math.Min(map.Size.x - 1, Math.Max(x0, x1));
                    minZ = Math.Max(0, Math.Min(z0, z1));
                    maxZ = Math.Min(map.Size.z - 1, Math.Max(z0, z1));
                }
                else
                {
                    minX = 0;
                    minZ = 0;
                    maxX = map.Size.x - 1;
                    maxZ = map.Size.z - 1;
                }
                if (minX > maxX || minZ > maxZ)
                    return RpcRegistry.ErrorResponse("Empty area");

                var payload = new JObject
                {
                    ["loaded"] = true,
                    ["layer"] = layer,
                    ["scale"] = scale,
                    ["bounds"] = new JObject
                    {
                        ["minX"] = minX,
                        ["minZ"] = minZ,
                        ["maxX"] = maxX,
                        ["maxZ"] = maxZ,
                    },
                    ["orientation"] = $"Rows top to bottom are z={maxZ} to z={minZ}.",
                };

                if (wantAscii)
                {
                    Dictionary<int, char>? zoneGlyphs = null;
                    Dictionary<char, string>? zoneLegend = null;
                    if (layer == "zones")
                    {
                        // One letter per zone: the sidecar's freezer finder reads
                        // the shape out of this layer and matches the letter back
                        // to a label through the legend, so the glyph has to be
                        // stable for the duration of the render.
                        const string alphabet =
                            "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789";
                        zoneGlyphs = new Dictionary<int, char>();
                        zoneLegend = new Dictionary<char, string>();
                        int index = 0;
                        foreach (Zone zone in map.zoneManager.AllZones.OrderBy(z => z.ID))
                        {
                            if (index >= alphabet.Length) break;
                            char glyph = alphabet[index++];
                            zoneGlyphs[zone.ID] = glyph;
                            string meaning = string.IsNullOrWhiteSpace(zone.label)
                                ? ZoneKindLabel(zone)
                                : zone.label;
                            zoneLegend[glyph] = meaning;
                        }
                        zoneLegend['z'] = "zone";
                    }

                    var rows = new JArray();
                    var used = new HashSet<char>();
                    for (int z = maxZ; z >= minZ; z -= scale)
                    {
                        int width = (maxX - minX) / scale + 1;
                        var chars = new char[width];
                        for (int col = 0; col < width; col++)
                        {
                            int x = minX + col * scale;
                            IntVec3 cell = new IntVec3(x, 0, z);
                            char glyph = layer switch
                            {
                                "zones" => ZoneGlyph(map, cell, zoneGlyphs, zoneLegend),
                                "fertility" => FertilityGlyph(map, cell),
                                _ => TerrainGlyph(map, cell),
                            };
                            chars[col] = glyph;
                            used.Add(glyph);
                        }
                        rows.Add(new string(chars));
                    }
                    var legend = new JObject();
                    foreach (char glyph in used.OrderBy(c => c))
                    {
                        legend[glyph.ToString()] =
                            zoneLegend != null && zoneLegend.TryGetValue(glyph, out string? zoneMeaning)
                                ? zoneMeaning
                                : GlyphMeaning(glyph);
                    }
                    payload["grid"] = rows;
                    payload["ascii"] = string.Join("\n", rows.Values<string>());
                    payload["legend"] = legend;
                }

                if (summary)
                {
                    var terrainCounts = new Dictionary<string, int>(StringComparer.Ordinal);
                    var thingCounts = new Dictionary<string, int>(StringComparer.Ordinal);
                    for (int z = minZ; z <= maxZ; z++)
                    {
                        for (int x = minX; x <= maxX; x++)
                        {
                            IntVec3 cell = new IntVec3(x, 0, z);
                            string terrain = map.terrainGrid.TerrainAt(cell)?.defName ?? "unknown";
                            terrainCounts.TryGetValue(terrain, out int terrainCount);
                            terrainCounts[terrain] = terrainCount + 1;
                            foreach (Thing thing in map.thingGrid.ThingsAt(cell))
                            {
                                string key = thing.def.entityDefToBuild?.defName ?? thing.def.defName;
                                thingCounts.TryGetValue(key, out int count);
                                thingCounts[key] = count + thing.stackCount;
                            }
                        }
                    }
                    var terrainSummary = new JObject();
                    foreach (var entry in terrainCounts.OrderBy(e => e.Key, StringComparer.Ordinal))
                        terrainSummary[entry.Key] = entry.Value;
                    var groups = new JArray();
                    foreach (var entry in thingCounts.OrderBy(e => e.Key, StringComparer.Ordinal))
                    {
                        groups.Add(new JObject
                        {
                            ["def"] = entry.Key,
                            ["label"] = DefDatabase<ThingDef>.GetNamedSilentFail(entry.Key)?.label
                                        ?? entry.Key,
                            ["count"] = entry.Value,
                        });
                    }
                    payload["terrainSummary"] = terrainSummary;
                    payload["thingGroups"] = groups;
                }

                return RpcRegistry.SuccessResponse(payload);
            });
        }

        private static char TerrainGlyph(Map map, IntVec3 cell)
        {
            if (cell.Fogged(map)) return '?';
            TerrainDef terrain = map.terrainGrid.TerrainAt(cell);
            if (terrain != null && terrain.IsWater) return '~';
            Thing? building = map.thingGrid.ThingsAt(cell)
                .FirstOrDefault(t => t.def.building != null &&
                    (t.def.building.isWall || t.def.building.isNaturalRock));
            if (building != null)
                return building.def.building.isNaturalRock ? '%' : '#';
            if (map.thingGrid.ThingsAt(cell).Any(t => t is Plant)) return '*';
            if (terrain != null && terrain.defName.IndexOf("Rock", StringComparison.OrdinalIgnoreCase) >= 0)
                return ',';
            return '.';
        }

        private static char ZoneGlyph(Map map, IntVec3 cell,
                                      Dictionary<int, char>? glyphs,
                                      Dictionary<char, string>? legend)
        {
            if (cell.Fogged(map)) return '?';
            Zone? zone = map.zoneManager.ZoneAt(cell);
            if (zone == null) return '.';
            if (glyphs != null && glyphs.TryGetValue(zone.ID, out char glyph)) return glyph;
            if (legend != null) legend['z'] = "zone";
            return 'z';
        }

        private static string ZoneKindLabel(Zone zone)
        {
            return zone switch
            {
                Zone_Stockpile => "stockpile",
                Zone_Growing => "growing zone",
                _ => "zone",
            };
        }

        private static char FertilityGlyph(Map map, IntVec3 cell)
        {
            if (cell.Fogged(map)) return '?';
            TerrainDef? terrain = map.terrainGrid.TerrainAt(cell);
            if (terrain == null) return '0';
            if (terrain.IsWater) return '~';
            Thing? rock = map.thingGrid.ThingsAt(cell).FirstOrDefault(t =>
                t.def.building != null && t.def.building.isNaturalRock);
            if (rock != null) return '0';
            // Rich soil is 1.4 in 1.6 (1.2 in older versions); plain soil is 1.0.
            // The farm planner treats '=' and '+' as plantable and '-'/'0' as not,
            // so keep the boundary well below rich and above gravel.
            float fertility = terrain.fertility;
            if (fertility >= 1.15f) return '+';
            if (fertility >= 0.9f) return '=';
            if (fertility > 0f) return '-';
            return '0';
        }

        private static string GlyphMeaning(char glyph)
        {
            return glyph switch
            {
                '.' => "open ground",
                '?' => "fogged / unknown",
                '#' => "constructed wall",
                '%' => "natural rock",
                '~' => "water",
                '*' => "plant",
                ',' => "rough stone",
                'z' => "zone",
                '+' => "rich soil",
                '=' => "fertile soil",
                '-' => "poor soil",
                '0' => "rock / not plantable",
                _ => "unknown",
            };
        }

        private static JObject ListUnmanagedItems(JObject p)
        {
            bool forbiddenOnly = TryBool(p, "forbidden", out bool f) && f;
            int limit = Math.Max(1, Math.Min(5000, OptInt(p, "limit") ?? 500));
            return RunOnMap(map =>
            {
                var items = new JArray();
                int matched = 0;
                foreach (Thing thing in map.listerThings.AllThings
                             .OrderBy(t => t.ThingID, StringComparer.Ordinal))
                {
                    if (thing.def.category != ThingCategory.Item) continue;
                    if (thing.IsInAnyStorage()) continue;
                    bool forbidden = thing.TryGetComp<CompForbiddable>()?.Forbidden ?? false;
                    if (forbiddenOnly && !forbidden) continue;
                    matched++;
                    if (items.Count >= limit) continue;
                    items.Add(new JObject
                    {
                        ["id"] = thing.ThingID,
                        ["def"] = thing.def.defName,
                        ["label"] = thing.LabelNoCount,
                        ["x"] = thing.Position.x,
                        ["z"] = thing.Position.z,
                        ["stackCount"] = thing.stackCount,
                        ["forbidden"] = forbidden,
                        ["inStorage"] = false,
                    });
                }
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["ok"] = true,
                    ["items"] = items,
                    ["count"] = matched,
                    ["returned"] = items.Count,
                    ["limit"] = limit,
                    ["truncated"] = matched > items.Count,
                });
            });
        }

        private static JObject RoomGraph(JObject p)
        {
            return RunOnMap(map =>
            {
                var rooms = new Dictionary<int, Room>();
                foreach (Region region in map.regionGrid.AllRegions)
                {
                    Room? room = region.Room;
                    if (room != null) rooms[room.ID] = room;
                }

                var nodes = new JArray();
                var problems = new JArray();
                foreach (Room room in rooms.Values.OrderBy(r => r.ID))
                {
                    bool outdoors = room.UsesOutdoorTemperature;
                    int doorCount = room.Regions
                        .SelectMany(r => r.Neighbors)
                        .Where(n => n.IsDoorway && n.door != null)
                        .Select(n => n.door.ThingID)
                        .Distinct()
                        .Count();
                    bool reachable = outdoors || ReachableFromOutside(room);
                    string role = room.Role?.defName ?? "None";
                    nodes.Add(new JObject
                    {
                        ["id"] = room.ID,
                        ["role"] = outdoors ? "outdoors" : role,
                        ["outdoors"] = outdoors,
                        ["doorCount"] = doorCount,
                        ["cellCount"] = room.CellCount,
                        ["openRoofCount"] = room.OpenRoofCount,
                        ["touchesMapEdge"] = room.TouchesMapEdge,
                        ["temperature"] = Math.Round(room.Temperature, 1),
                        ["reachableFromOutside"] = reachable,
                    });
                    if (!outdoors && doorCount == 0 && !room.TouchesMapEdge)
                        problems.Add($"{role} room {room.ID} has no door.");
                }
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["loaded"] = true,
                    ["nodeCount"] = nodes.Count,
                    ["nodes"] = nodes,
                    ["rooms"] = (JArray)nodes.DeepClone(),
                    ["problems"] = problems,
                });
            });
        }

        private static bool ReachableFromOutside(Room room)
        {
            var visited = new HashSet<Region>();
            var queue = new Queue<Region>();
            foreach (Region region in room.Regions)
            {
                if (visited.Add(region)) queue.Enqueue(region);
            }
            int budget = 2000;
            while (queue.Count > 0 && budget-- > 0)
            {
                Region current = queue.Dequeue();
                foreach (Region neighbor in current.Neighbors)
                {
                    if (neighbor.Room != null && neighbor.Room.UsesOutdoorTemperature)
                        return true;
                    if (visited.Add(neighbor)) queue.Enqueue(neighbor);
                }
            }
            return false;
        }

        private static JObject GetResourceReadout(JObject p)
        {
            return RunOnMap(map =>
            {
                var items = new JArray();
                foreach (var entry in map.resourceCounter.AllCountedAmounts
                             .OrderBy(e => e.Key.defName, StringComparer.Ordinal))
                {
                    items.Add(new JObject
                    {
                        ["defName"] = entry.Key.defName,
                        ["label"] = entry.Key.label,
                        ["count"] = entry.Value,
                    });
                }
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["loaded"] = true,
                    ["categories"] = new JArray(new JObject
                    {
                        ["category"] = "Resources",
                        ["items"] = items,
                    }),
                    ["resources"] = (JArray)items.DeepClone(),
                    ["wealthTotal"] = Math.Round(map.wealthWatcher.WealthTotal, 2),
                });
            });
        }

        // ------------------------------------------------------------------
        // windows, screenshots, saving, letters, waiting
        // ------------------------------------------------------------------

        private static JObject ListWindows(JObject p)
        {
            return RunOnMainThread(() =>
            {
                var windows = new JArray();
                if (Find.WindowStack != null)
                {
                    IList<Window> stack = Find.WindowStack.Windows;
                    for (int index = 0; index < stack.Count; index++)
                    {
                        Window window = stack[index];
                        windows.Add(new JObject
                        {
                            ["index"] = index,
                            ["type"] = window.GetType().Name,
                            ["title"] = window.optionalTitle ?? "",
                            ["closeButtonText"] = window.CloseButtonText,
                        });
                    }
                }
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["ok"] = true,
                    ["windows"] = windows,
                });
            });
        }

        private static JObject WindowAction(JObject p)
        {
            int? index = OptInt(p, "index");
            if (!index.HasValue)
                return RpcRegistry.ErrorResponse("'index' is required");
            bool close = TryBool(p, "close", out bool c) && c;
            return RunOnMainThread(() =>
            {
                IList<Window>? stack = Find.WindowStack?.Windows;
                if (stack == null || index.Value < 0 || index.Value >= stack.Count)
                    return RpcRegistry.ErrorResponse($"Window index out of range: {index.Value}");
                Window window = stack[index.Value];
                if (close) window.Close();
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["ok"] = true,
                    ["index"] = index.Value,
                    ["type"] = window.GetType().Name,
                    ["closed"] = close,
                });
            });
        }

        private static JObject Screenshot(JObject p)
        {
            string directory = GenFilePaths.ScreenshotFolderPath;
            string fileName = $"smartrim-{DateTime.Now:yyyyMMdd-HHmmss-fff}.png";
            string path = Path.Combine(directory, fileName);
            bool includeUi = !TryBool(p, "include_ui", out bool ui) || ui;

            // The UI is not a GameObject in RimWorld 1.6, so the only supported
            // way to hide it is the game's own screenshot mode. It persists until
            // toggled off, which is exactly what we need: stay on through the
            // end-of-frame capture, restore once the file exists.
            bool previousMode = false;
            JObject started = RunOnMainThread(() =>
            {
                try
                {
                    Directory.CreateDirectory(directory);
                    ScreenshotModeHandler? mode = Find.UIRoot?.screenshotMode;
                    previousMode = mode?.Active ?? false;
                    if (mode != null) mode.Active = !includeUi;
                    ScreenCapture.CaptureScreenshot(path);
                }
                catch (Exception ex)
                {
                    return RpcRegistry.ErrorResponse($"Screenshot failed: {ex.Message}");
                }
                return RpcRegistry.SuccessResponse(new JObject { ["ok"] = true, ["path"] = path });
            });
            if (started["ok"]?.Value<bool>() != true)
            {
                RestoreScreenshotMode(previousMode);
                return started;
            }

            // CaptureScreenshot writes at the end of the frame; wait for the file
            // so the sidecar's immediate isfile() check sees it.
            for (int i = 0; i < 100 && !File.Exists(path); i++)
                Thread.Sleep(50);
            RestoreScreenshotMode(previousMode);
            if (!File.Exists(path))
                return RpcRegistry.ErrorResponse($"Screenshot file was not written: {path}");
            return RpcRegistry.SuccessResponse(new JObject
            {
                ["ok"] = true,
                ["path"] = path,
                ["include_ui"] = includeUi,
            });
        }

        private static void RestoreScreenshotMode(bool previousMode)
        {
            try
            {
                RunOnMainThread(() =>
                {
                    ScreenshotModeHandler? mode = Find.UIRoot?.screenshotMode;
                    if (mode != null) mode.Active = previousMode;
                    return RpcRegistry.SuccessResponse();
                }, 5000);
            }
            catch (Exception ex)
            {
                Log.Warning($"[SmartRim] Could not restore screenshot mode: {ex.Message}");
            }
        }

        private static JObject SaveGame(JObject p)
        {
            string name = p["name"]?.ToString() ?? "";
            if (string.IsNullOrWhiteSpace(name))
                name = $"SmartRim_{DateTime.Now:yyyyMMdd_HHmmss}";
            name = string.Concat(name.Where(ch => !Path.GetInvalidFileNameChars().Contains(ch)));
            string finalName = name;
            return RunOnMainThread(() =>
            {
                if (Find.GameInitData == null && Find.CurrentMap == null)
                    return RpcRegistry.ErrorResponse("No game loaded");
                try
                {
                    GameDataSaveLoader.SaveGame(finalName);
                }
                catch (Exception ex)
                {
                    return RpcRegistry.ErrorResponse($"Save failed: {ex.Message}");
                }
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["ok"] = true,
                    ["name"] = finalName,
                });
            }, 60000);
        }

        private static JObject ReadLetter(JObject p)
        {
            string id = p["id"]?.ToString() ?? "";
            return RunOnMainThread(() =>
            {
                var letters = new List<Letter>();
                if (Find.LetterStack != null)
                    letters.AddRange(Find.LetterStack.LettersListForReading);
                if (Find.Archive != null)
                    letters.AddRange(Find.Archive.ArchivablesListForReading.OfType<Letter>());
                Letter? letter = letters.FirstOrDefault(l =>
                    l.GetUniqueLoadID() == id || l.ID.ToString() == id);
                if (letter == null)
                    return RpcRegistry.ErrorResponse($"Letter not found: {id}");
                letter.OpenLetter();
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["ok"] = true,
                    ["id"] = letter.GetUniqueLoadID(),
                    ["label"] = letter.Label.ToString(),
                });
            });
        }

        private static JObject WaitForEvent(JObject p)
        {
            float maxHours = 1f;
            JToken? hoursToken = p["maxGameHours"];
            if (hoursToken != null && hoursToken.Type != JTokenType.Null)
            {
                try { maxHours = hoursToken.Value<float>(); }
                catch { return RpcRegistry.ErrorResponse("'maxGameHours' must be a number"); }
            }
            if (maxHours <= 0f || maxHours > 24f)
                return RpcRegistry.ErrorResponse("'maxGameHours' must be between 0 and 24");
            string pause = (p["pause"]?.ToString() ?? "always").Trim().ToLowerInvariant();
            if (pause is not ("always" or "never" or "major"))
                return RpcRegistry.ErrorResponse("'pause' must be always, never, or major");

            float targetTicks = maxHours * 2500f;
            try
            {
                var start = MainThreadQueue.Run(() =>
                {
                    TickManager ticks = Find.TickManager;
                    if (ticks == null)
                        return (JToken)RpcRegistry.ErrorResponse("No game loaded");
                    var snapshot = new JObject
                    {
                        ["tick"] = ticks.TicksGame,
                        ["letters"] = Find.LetterStack?.LettersListForReading.Count ?? 0,
                    };
                    if (ticks.CurTimeSpeed == TimeSpeed.Paused)
                        ticks.CurTimeSpeed = TimeSpeed.Normal;
                    return snapshot;
                }, 5000) as JObject;
                if (start == null || start["ok"]?.Value<bool>() == false)
                    return start ?? RpcRegistry.ErrorResponse("No game loaded");

                long startTick = start.Value<long>("tick");
                int startLetters = start.Value<int>("letters");
                bool eventSeen = false;
                long currentTick = startTick;
                for (int i = 0; i < 2400; i++)
                {
                    var snapshot = MainThreadQueue.Run(() =>
                    {
                        var row = new JObject
                        {
                            ["tick"] = Find.TickManager.TicksGame,
                            ["letters"] = Find.LetterStack?.LettersListForReading.Count ?? 0,
                        };
                        return (JToken)row;
                    }, 5000, delayFrames: 1) as JObject;
                    if (snapshot != null)
                    {
                        currentTick = snapshot.Value<long>("tick");
                        int letters = snapshot.Value<int>("letters");
                        if (letters > startLetters)
                        {
                            eventSeen = true;
                            break;
                        }
                    }
                    if (currentTick - startTick >= targetTicks) break;
                    Thread.Sleep(100);
                }

                if (pause == "always" || (pause == "major" && eventSeen))
                {
                    MainThreadQueue.Run(() =>
                    {
                        if (Find.TickManager != null)
                            Find.TickManager.CurTimeSpeed = TimeSpeed.Paused;
                        return (JToken)new JObject();
                    }, 5000);
                }
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["ok"] = true,
                    ["tick"] = currentTick,
                    ["elapsedTicks"] = currentTick - startTick,
                    ["elapsedHours"] = Math.Round((currentTick - startTick) / 2500f, 2),
                    ["event"] = eventSeen,
                    ["paused"] = pause == "always" || (pause == "major" && eventSeen),
                });
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Wait failed: {ex.Message}");
            }
        }
    }
}
