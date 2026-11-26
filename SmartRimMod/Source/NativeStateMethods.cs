using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using HarmonyLib;
using Newtonsoft.Json.Linq;
using RimWorld;
using Verse;

namespace SmartRimMod
{
    /// <summary>
    /// Read-only colony snapshots backed directly by RimWorld state. Every query
    /// runs through MainThreadQueue and returns only scalar/DTO data.
    /// </summary>
    public static class NativeStateMethods
    {
        private const int DefaultThingLimit = 100;
        private const int MaxThingLimit = 5000;
        private const int DefaultHistoryLimit = 20;
        private const int MaxHistoryLimit = 100;

        // RimWorld 1.6 AlertsReadout has no public active-alert accessor. The
        // field name is verified against Source/RimWorld/AlertsReadout.cs; keep
        // the version-pinned reflection in this one place.
        private static readonly FieldInfo ActiveAlertsField =
            AccessTools.Field(typeof(AlertsReadout), "activeAlerts");

        public static void Register()
        {
            RpcRegistry.Register("state.alerts", GetAlerts);
            RpcRegistry.Register("state.map", GetMap);
            RpcRegistry.Register("state.resources", GetResources);
            RpcRegistry.Register("state.zones", GetZones);
            RpcRegistry.Register("state.things", GetThings);
            RpcRegistry.Register("state.architect", GetArchitect);
            RpcRegistry.Register("state.power", GetPower);
        }

        private static JObject RunMapQuery(Func<Map, JObject> query)
        {
            try
            {
                var result = MainThreadQueue.Run(() =>
                {
                    Map? map = Find.CurrentMap;
                    return map == null
                        ? RpcRegistry.ErrorResponse("No map loaded")
                        : query(map);
                }, 10000);
                return result as JObject ?? RpcRegistry.ErrorResponse("Main thread returned no result");
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }

        private static bool TryGetInt(JObject parameters, string name, out int value, out string? error)
        {
            value = 0;
            error = null;
            JToken? token = parameters?[name];
            if (token == null) return false;
            if (token.Type != JTokenType.Integer || !int.TryParse(token.ToString(), out value))
            {
                error = $"'{name}' must be an integer";
                return true;
            }
            return true;
        }

        private static bool TryGetOptionalInt(JObject parameters, string name, out int? value, out string? error)
        {
            value = null;
            if (!TryGetInt(parameters, name, out int parsed, out error)) return false;
            value = parsed;
            return true;
        }

        private static bool TryGetBool(JObject parameters, string name, bool defaultValue,
            out bool value, out string? error)
        {
            value = defaultValue;
            error = null;
            JToken? token = parameters?[name];
            if (token == null) return false;
            if (token.Type != JTokenType.Boolean)
            {
                error = $"'{name}' must be a boolean";
                return true;
            }
            value = token.Value<bool>();
            return true;
        }

        private static bool TryGetLimit(JObject parameters, int defaultValue, int maximum,
            out int limit, out string? error)
        {
            limit = defaultValue;
            TryGetOptionalInt(parameters, "limit", out int? parsed, out error);
            if (error != null) return false;
            if (parsed.HasValue)
            {
                if (parsed.Value < 1 || parsed.Value > maximum)
                    error = $"'limit' must be between 1 and {maximum}";
                else
                    limit = parsed.Value;
            }
            return error == null;
        }

        private static JObject GetAlerts(JObject @params)
        {
            if (!TryGetLimit(@params, DefaultHistoryLimit, MaxHistoryLimit,
                    out int limit, out string? error))
                return RpcRegistry.ErrorResponse(error!);

            return RunMapQuery(map =>
            {
                var activeLetters = Find.LetterStack?.LettersListForReading ?? new List<Letter>();
                var archived = Find.Archive?.ArchivablesListForReading ?? new List<IArchivable>();

                var recentLetters = archived.OfType<Letter>()
                    .OrderByDescending(letter => letter.arrivalTick)
                    .ThenByDescending(letter => letter.ID)
                    .Take(limit);
                var recentMessages = archived.OfType<Message>()
                    .OrderByDescending(message => message.startingTick)
                    .ThenByDescending(message => message.GetUniqueLoadID(), StringComparer.Ordinal)
                    .Take(limit);

                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["loaded"] = true,
                    ["tick"] = Find.TickManager.TicksGame,
                    ["activeAlerts"] = BuildActiveAlerts(),
                    ["activeLetters"] = BuildLetters(activeLetters
                        .OrderByDescending(letter => letter.arrivalTick)
                        .ThenByDescending(letter => letter.ID)),
                    ["recentLetters"] = BuildLetters(recentLetters),
                    ["recentMessages"] = BuildMessages(recentMessages),
                });
            });
        }

        private static JArray BuildActiveAlerts()
        {
            var result = new JArray();
            AlertsReadout? readout = Find.Alerts;
            if (readout == null) return result;
            if (ActiveAlertsField == null)
                throw new InvalidOperationException("RimWorld AlertsReadout.activeAlerts is unavailable");

            var active = ActiveAlertsField.GetValue(readout) as List<Alert>;
            if (active == null)
                throw new InvalidOperationException("RimWorld AlertsReadout.activeAlerts could not be read");

            foreach (var alert in active.Where(alert => alert.Active)
                         .OrderByDescending(alert => alert.Priority)
                         .ThenBy(alert => alert.GetType().Name, StringComparer.Ordinal)
                         .ThenBy(alert => alert.Label, StringComparer.Ordinal))
            {
                result.Add(new JObject
                {
                    ["type"] = alert.GetType().Name,
                    ["label"] = alert.Label,
                    ["priority"] = alert.Priority.ToString(),
                    ["explanation"] = alert.GetExplanation().Resolve(),
                });
            }
            return result;
        }

        private static JArray BuildLetters(IEnumerable<Letter> letters)
        {
            var result = new JArray();
            foreach (var letter in letters)
            {
                result.Add(new JObject
                {
                    ["id"] = letter.GetUniqueLoadID(),
                    ["defName"] = letter.def?.defName ?? "unknown",
                    ["label"] = letter.Label.ToString(),
                    ["text"] = ((IArchivable)letter).ArchivedTooltip ?? string.Empty,
                    ["tick"] = letter.arrivalTick,
                });
            }
            return result;
        }

        private static JArray BuildMessages(IEnumerable<Message> messages)
        {
            var result = new JArray();
            foreach (var message in messages)
            {
                result.Add(new JObject
                {
                    ["id"] = message.GetUniqueLoadID(),
                    ["defName"] = message.def?.defName ?? "unknown",
                    ["text"] = message.text ?? string.Empty,
                    ["tick"] = message.startingTick,
                });
            }
            return result;
        }

        private static JObject GetMap(JObject @params)
        {
            return RunMapQuery(map => RpcRegistry.SuccessResponse(new JObject
            {
                ["loaded"] = true,
                ["name"] = map.info.parent?.Label.ToString() ?? "Unknown map",
                ["biome"] = map.Biome?.defName ?? "unknown",
                ["biomeLabel"] = map.Biome?.label ?? "unknown",
                ["sizeX"] = map.Size.x,
                ["sizeZ"] = map.Size.z,
                ["size"] = new JArray(map.Size.x, map.Size.z),
                ["tile"] = (int)map.Tile,
                ["mapIndex"] = map.Index,
                ["isPocketMap"] = map.IsPocketMap,
            }));
        }

        private static JObject GetResources(JObject @params)
        {
            return RunMapQuery(map =>
            {
                var resources = new JArray();
                foreach (var entry in map.resourceCounter.AllCountedAmounts
                             .OrderBy(entry => entry.Key.defName, StringComparer.Ordinal))
                {
                    resources.Add(new JObject
                    {
                        ["defName"] = entry.Key.defName,
                        ["label"] = entry.Key.label,
                        ["count"] = entry.Value,
                    });
                }
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["loaded"] = true,
                    ["resources"] = resources,
                    ["wealthTotal"] = Math.Round(map.wealthWatcher.WealthTotal, 2),
                });
            });
        }

        private static JObject GetZones(JObject @params)
        {
            return RunMapQuery(map =>
            {
                var zones = new JArray();
                foreach (var zone in map.zoneManager.AllZones.OrderBy(zone => zone.ID))
                {
                    // Zone.Position uses the mutable, shuffled Cells list. Use
                    // the public cell list to return a deterministic anchor.
                    IntVec3 anchor = zone.cells.Count == 0
                        ? new IntVec3(-1, 0, -1)
                        : zone.cells.OrderBy(cell => cell.x).ThenBy(cell => cell.z).First();
                    string kind = zone is Zone_Stockpile ? "stockpile"
                        : zone is Zone_Growing ? "growing" : "other";
                    var row = new JObject
                    {
                        ["id"] = zone.ID,
                        ["kind"] = kind,
                        ["type"] = zone.GetType().Name,
                        ["label"] = zone.label,
                        ["x"] = anchor.x,
                        ["z"] = anchor.z,
                        ["cells"] = zone.CellCount,
                        ["cellCount"] = zone.CellCount,
                        ["hidden"] = zone.Hidden,
                    };

                    if (zone is Zone_Stockpile stockpile)
                    {
                        row["priority"] = stockpile.settings.Priority.ToString();
                        row["fullPercent"] = zone.CellCount == 0
                            ? 0
                            : Math.Round(100.0 * zone.HeldThingsCount / zone.CellCount, 1);
                        var counts = new Dictionary<string, int>(StringComparer.Ordinal);
                        var slotGroup = stockpile.GetSlotGroup();
                        if (slotGroup != null)
                        {
                            foreach (var thing in slotGroup.HeldThings)
                            {
                                string defName = thing.def.defName;
                                counts.TryGetValue(defName, out int count);
                                counts[defName] = count + thing.stackCount;
                            }
                        }
                        var items = new JObject();
                        foreach (var item in counts.OrderBy(item => item.Key, StringComparer.Ordinal))
                            items[item.Key] = item.Value;
                        row["items"] = items;
                    }
                    else if (zone is Zone_Growing growing)
                    {
                        string? plant = growing.PlantDefToGrow?.defName;
                        row["plant"] = plant;
                        row["plantDefToGrow"] = plant;
                        row["allowSow"] = growing.allowSow;
                        row["allowCut"] = growing.allowCut;
                    }

                    zones.Add(row);
                }
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["loaded"] = true,
                    ["zones"] = zones,
                });
            });
        }

        private static JObject GetThings(JObject @params)
        {
            string? category = @params["category"]?.ToString();
            if (!string.IsNullOrWhiteSpace(category)) category = category!.Trim().ToLowerInvariant();
            var validCategories = new HashSet<string>(Enum.GetNames(typeof(ThingCategory))
                .Select(name => name.ToLowerInvariant())
                .Concat(new[] { "all", "blueprint", "frame", "construction" }),
                StringComparer.Ordinal);
            if (!string.IsNullOrEmpty(category) && !validCategories.Contains(category!))
                return RpcRegistry.ErrorResponse("Unknown thing category: " + category);

            string? defName = @params["defName"]?.ToString() ??
                              @params["def_name"]?.ToString() ??
                              @params["def"]?.ToString();
            string? label = @params["label"]?.ToString();
            string? faction = @params["faction"]?.ToString();
            if (defName != null && defName.Length > 128)
                return RpcRegistry.ErrorResponse("'defName' is too long");
            if (label != null && label.Length > 256)
                return RpcRegistry.ErrorResponse("'label' is too long");
            if (faction != null && faction.Length > 128)
                return RpcRegistry.ErrorResponse("'faction' is too long");
            if (!TryGetLimit(@params, DefaultThingLimit, MaxThingLimit,
                    out int limit, out string? error))
                return RpcRegistry.ErrorResponse(error!);
            TryGetBool(@params, "summary", false, out bool summary, out error);
            if (error != null) return RpcRegistry.ErrorResponse(error);

            bool hasNearX = TryGetOptionalInt(@params, "nearX", out int? nearX, out error);
            if (error != null) return RpcRegistry.ErrorResponse(error);
            bool hasNearZ = TryGetOptionalInt(@params, "nearZ", out int? nearZ, out error);
            if (error != null) return RpcRegistry.ErrorResponse(error);
            if (hasNearX != hasNearZ)
                return RpcRegistry.ErrorResponse("'nearX' and 'nearZ' must be supplied together");
            TryGetOptionalInt(@params, "radius", out int? radius, out error);
            if (error != null) return RpcRegistry.ErrorResponse(error);
            if (radius.HasValue && radius.Value < 0)
                return RpcRegistry.ErrorResponse("'radius' must be non-negative");

            return RunMapQuery(map =>
            {
                if (nearX.HasValue && (nearX.Value < 0 || nearX.Value >= map.Size.x ||
                                       nearZ!.Value < 0 || nearZ.Value >= map.Size.z))
                    return RpcRegistry.ErrorResponse("Near coordinates out of bounds");

                var matched = map.listerThings.AllThings.Where(thing =>
                    MatchesCategory(thing, category) &&
                    MatchesDef(thing, defName) &&
                    MatchesLabel(thing, label) &&
                    MatchesFaction(thing, faction) &&
                    MatchesRadius(thing, nearX, nearZ, radius));
                int matchedCount = matched.Count();
                var ordered = nearX.HasValue
                    ? matched.OrderBy(thing => DistanceSquared(thing.Position.x, thing.Position.z,
                                  nearX.Value, nearZ!.Value))
                        .ThenBy(thing => thing.ThingID, StringComparer.Ordinal)
                    : matched.OrderBy(thing => thing.ThingID, StringComparer.Ordinal);
                if (summary)
                {
                    var grouped = matched
                        .GroupBy(thing => (Def: ThingDefName(thing), Category: ThingCategoryName(thing)))
                        .OrderBy(group => group.Key.Def, StringComparer.Ordinal)
                        .ThenBy(group => group.Key.Category, StringComparer.Ordinal)
                        .ToList();
                    var groups = new JArray();
                    foreach (var group in grouped.Take(limit))
                    {
                        Thing first = group.First();
                        groups.Add(new JObject
                        {
                            ["def"] = group.Key.Def,
                            ["defName"] = group.Key.Def,
                            ["label"] = ThingLabel(first),
                            ["category"] = group.Key.Category,
                            ["count"] = group.Sum(thing => thing.stackCount),
                        });
                    }
                    return RpcRegistry.SuccessResponse(new JObject
                    {
                        ["loaded"] = true,
                        ["summary"] = true,
                        ["groups"] = groups,
                        ["count"] = matchedCount,
                        ["groupCount"] = grouped.Count,
                        ["returned"] = groups.Count,
                        ["limit"] = limit,
                        ["truncated"] = grouped.Count > limit,
                    });
                }

                var things = new JArray();
                foreach (var thing in ordered.Take(limit))
                {
                    var pawn = thing as Pawn;
                    things.Add(new JObject
                    {
                        ["id"] = thing.ThingID,
                        ["def"] = ThingDefName(thing),
                        ["defName"] = ThingDefName(thing),
                        ["thingDefName"] = thing.def.defName,
                        ["label"] = ThingLabel(thing),
                        ["category"] = ThingCategoryName(thing),
                        ["x"] = thing.Position.x,
                        ["z"] = thing.Position.z,
                        ["mapIndex"] = map.Index,
                        ["stackCount"] = thing.stackCount,
                        ["faction"] = thing.Faction?.def.defName ?? "none",
                        ["hostile"] = thing.Faction != null && Faction.OfPlayer != null &&
                                      thing.Faction.HostileTo(Faction.OfPlayer),
                        ["drafted"] = pawn?.Drafted ?? false,
                        ["downed"] = pawn?.Downed ?? false,
                        ["dead"] = pawn?.Dead ?? false,
                    });
                }
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["loaded"] = true,
                    ["summary"] = false,
                    ["things"] = things,
                    ["count"] = matchedCount,
                    ["returned"] = things.Count,
                    ["limit"] = limit,
                    ["truncated"] = matchedCount > limit,
                });
            });
        }

        private static bool MatchesCategory(Thing thing, string? category)
        {
            return string.IsNullOrEmpty(category) || category == "all" ||
                   category == ThingCategoryName(thing) ||
                   (category == "construction" && (thing is Blueprint || thing is Frame));
        }

        private static bool MatchesDef(Thing thing, string? defName)
        {
            return string.IsNullOrEmpty(defName) ||
                   string.Equals(ThingDefName(thing), defName, StringComparison.OrdinalIgnoreCase) ||
                   string.Equals(thing.def.defName, defName, StringComparison.OrdinalIgnoreCase);
        }

        private static bool MatchesLabel(Thing thing, string? label)
        {
            return string.IsNullOrEmpty(label) ||
                   ThingLabel(thing).IndexOf(label, StringComparison.OrdinalIgnoreCase) >= 0;
        }

        private static bool MatchesFaction(Thing thing, string? faction)
        {
            if (string.IsNullOrEmpty(faction)) return true;
            if (faction!.Equals("player", StringComparison.OrdinalIgnoreCase))
                return thing.Faction == Faction.OfPlayer;
            if (faction.Equals("nonplayer", StringComparison.OrdinalIgnoreCase))
                return thing.Faction != Faction.OfPlayer;
            if (faction.Equals("hostile", StringComparison.OrdinalIgnoreCase))
                return thing.Faction != null && Faction.OfPlayer != null &&
                       thing.Faction.HostileTo(Faction.OfPlayer);
            return string.Equals(thing.Faction?.def.defName, faction, StringComparison.OrdinalIgnoreCase);
        }

        private static bool MatchesRadius(Thing thing, int? nearX, int? nearZ, int? radius)
        {
            return !radius.HasValue || !nearX.HasValue ||
                   DistanceSquared(thing.Position.x, thing.Position.z, nearX.Value, nearZ!.Value)
                   <= (long)radius.Value * radius.Value;
        }

        private static long DistanceSquared(int x1, int z1, int x2, int z2)
        {
            long dx = (long)x1 - x2;
            long dz = (long)z1 - z2;
            return dx * dx + dz * dz;
        }

        private static string ThingCategoryName(Thing thing)
        {
            if (thing is Blueprint) return "blueprint";
            if (thing is Frame) return "frame";
            return thing.def.category.ToString().ToLowerInvariant();
        }

        private static string ThingDefName(Thing thing)
        {
            return thing.def.entityDefToBuild?.defName ?? thing.def.defName;
        }

        private static string ThingLabel(Thing thing)
        {
            return thing.LabelNoCount ?? thing.def.label;
        }

        private static JObject GetArchitect(JObject @params)
        {
            string? category = @params["category"]?.ToString();
            if (!string.IsNullOrWhiteSpace(category)) category = category!.Trim();
            if (category != null && category.Length > 128)
                return RpcRegistry.ErrorResponse("'category' is too long");

            return RunMapQuery(map =>
            {
                var definitions = DefDatabase<DesignationCategoryDef>.AllDefsListForReading
                    .OrderByDescending(definition => definition.order)
                    .ThenBy(definition => definition.defName, StringComparer.Ordinal)
                    .ToList();
                DesignationCategoryDef? selected = null;
                if (!string.IsNullOrEmpty(category))
                {
                    selected = definitions.FirstOrDefault(definition =>
                        definition.defName.Equals(category, StringComparison.OrdinalIgnoreCase));
                    if (selected == null)
                        return RpcRegistry.ErrorResponse("Unknown architect category: " + category);
                }

                var categories = new JArray();
                foreach (var definition in definitions)
                {
                    categories.Add(new JObject
                    {
                        ["defName"] = definition.defName,
                        ["label"] = definition.LabelCap.ToString(),
                        ["order"] = definition.order,
                        ["visible"] = definition.Visible,
                    });
                }

                var designators = new JArray();
                var seen = new HashSet<string>(StringComparer.Ordinal);
                var selectedDefinitions = selected == null
                    ? definitions
                    : new List<DesignationCategoryDef> { selected };
                foreach (var definition in selectedDefinitions)
                {
                    if (!definition.Visible) continue;
                    foreach (var designator in definition.ResolvedAllowedDesignators)
                        AddDesignator(designators, seen, definition.defName, designator);
                }

                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["loaded"] = true,
                    ["category"] = selected?.defName,
                    ["categories"] = categories,
                    ["designators"] = designators,
                });
            });
        }

        private static void AddDesignator(JArray output, HashSet<string> seen,
            string category, Designator designator)
        {
            if (!designator.Visible) return;
            if (designator is Designator_Dropdown dropdown)
            {
                foreach (var element in dropdown.Elements)
                    AddDesignator(output, seen, category, element);
                return;
            }

            var placing = designator as Designator_Place;
            BuildableDef? buildDef = placing?.PlacingDef;
            string label = designator.LabelCap;
            string key = $"{designator.GetType().Name}|{buildDef?.defName}|{label}";
            if (!seen.Add(key)) return;
            output.Add(new JObject
            {
                ["type"] = designator.GetType().Name,
                ["label"] = label,
                ["description"] = designator.Desc,
                ["category"] = category,
                ["buildDef"] = buildDef?.defName,
                ["buildDefLabel"] = buildDef?.label,
                ["disabled"] = designator.Disabled,
                ["order"] = designator.Order,
            });
        }

        private static JObject GetPower(JObject @params)
        {
            return RunMapQuery(map =>
            {
                var values = map.powerNetManager.AllNetsListForReading.Select(net =>
                {
                    float requested = net.powerComps.Where(comp => comp.PowerOutput < 0f)
                        .Sum(comp => -comp.PowerOutput);
                    float consumed = net.powerComps
                        .Where(comp => comp.PowerOn && comp.PowerOutput < 0f)
                        .Sum(comp => -comp.PowerOutput);
                    float produced = net.powerComps
                        .Where(comp => comp.PowerOn && comp.PowerOutput > 0f)
                        .Sum(comp => comp.PowerOutput);
                    IntVec3 anchor = GridAnchor(net);
                    return new
                    {
                        Net = net,
                        Anchor = anchor,
                        Requested = requested,
                        Consumed = consumed,
                        Produced = produced,
                        Current = net.CurrentEnergyGainRate() / CompPower.WattsToWattDaysPerTick,
                        Stored = net.CurrentStoredEnergy(),
                    };
                }).OrderBy(value => value.Anchor.x)
                    .ThenBy(value => value.Anchor.z)
                    .ThenBy(value => value.Net.transmitters
                        .Select(comp => comp.parent.ThingID)
                        .OrderBy(id => id, StringComparer.Ordinal)
                        .FirstOrDefault(), StringComparer.Ordinal)
                    .ToList();

                var grids = new JArray();
                for (int index = 0; index < values.Count; index++)
                {
                    var value = values[index];
                    PowerNet net = value.Net;
                    int consumers = net.powerComps.Count(comp => comp.PowerOutput < 0f);
                    grids.Add(new JObject
                    {
                        ["id"] = index + 1,
                        ["x"] = value.Anchor.x,
                        ["z"] = value.Anchor.z,
                        ["hasPowerSource"] = net.hasPowerSource,
                        ["activePowerSource"] = net.HasActivePowerSource,
                        ["current"] = Math.Round(value.Current, 2),
                        ["requested"] = Math.Round(value.Requested, 2),
                        ["consumed"] = Math.Round(value.Consumed, 2),
                        ["produced"] = Math.Round(value.Produced, 2),
                        ["storedEnergy"] = Math.Round(value.Stored, 2),
                        ["transmitterCount"] = net.transmitters.Count,
                        ["connectorCount"] = net.connectors.Count,
                        ["batteryCount"] = net.batteryComps.Count,
                        ["consumerCount"] = consumers,
                        ["poweredConsumers"] = net.powerComps
                            .Count(comp => comp.PowerOn && comp.PowerOutput < 0f),
                        ["unpoweredConsumers"] = net.powerComps
                            .Count(comp => !comp.PowerOn && comp.PowerOutput < 0f),
                    });
                }

                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["loaded"] = true,
                    ["grids"] = grids,
                    ["nets"] = (JArray)grids.DeepClone(),
                    ["current"] = Math.Round(values.Sum(value => value.Current), 2),
                    ["requested"] = Math.Round(values.Sum(value => value.Requested), 2),
                    ["consumed"] = Math.Round(values.Sum(value => value.Consumed), 2),
                    ["produced"] = Math.Round(values.Sum(value => value.Produced), 2),
                    ["storedEnergy"] = Math.Round(values.Sum(value => value.Stored), 2),
                });
            });
        }

        private static IntVec3 GridAnchor(PowerNet net)
        {
            IntVec3? anchor = net.transmitters.Concat(net.connectors)
                .Select(comp => comp.parent.Position)
                .OrderBy(position => position.x)
                .ThenBy(position => position.z)
                .Select(position => (IntVec3?)position)
                .FirstOrDefault();
            return anchor ?? new IntVec3(-1, 0, -1);
        }
    }
}
