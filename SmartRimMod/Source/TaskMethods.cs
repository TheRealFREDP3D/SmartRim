using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using Newtonsoft.Json.Linq;
using Verse;

namespace SmartRimMod
{
    public static class TaskMethods
    {
        private static readonly object _lock = new object();
        private static readonly List<TaskEntry> _plannerTasks = new List<TaskEntry>();
        private static readonly List<TaskEntry> _playerTasks = new List<TaskEntry>();
        private static readonly Dictionary<string, string> _idempotencyKeys = new Dictionary<string, string>(StringComparer.Ordinal);
        private static readonly List<JObject> _taskEvents = new List<JObject>();
        private static long _lastUpdateTick;
        private static long _plannerGeneration;
        private static string _planText = "";
        private static int _maxTasks = 50;
        private static int _maxTaskEvents = 200;

        private static readonly HashSet<string> TerminalStates = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "resolved", "dismissed", "expired", "unrelated"
        };

        private static readonly HashSet<string> AllowedPlayerStates = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "candidate", "active", "verify_pending", "resolved", "unrelated", "dismissed", "expired"
        };

        public class TaskEntry
        {
            public string Id { get; set; } = "";
            public string Title { get; set; } = "";
            public string Category { get; set; } = "other";
            public string Tier { get; set; } = "normal";
            public string Status { get; set; } = "open";
            public string Evidence { get; set; } = "";
            public string Action { get; set; } = "";
            public string Rationale { get; set; } = "";
            public bool Done { get; set; }
            public string Source { get; set; } = "planner";
            // v0.5.0 lifecycle fields (player/counselor tasks)
            public string AdviceId { get; set; } = "";
            public string State { get; set; } = ""; // candidate|active|verify_pending|resolved|unrelated|dismissed|expired
            public int TtlSeconds { get; set; }
            public string ExpiresAt { get; set; } = "";
            public string AcceptedAt { get; set; } = "";
            public string ResolvedAt { get; set; } = "";
            public string Rating { get; set; } = "";
            public string RatingNote { get; set; } = "";
            public bool ReportedToTasklist { get; set; }
            public string CreatedAt { get; set; } = "";
            public string UpdatedAt { get; set; } = "";
        }

        public static void Register()
        {
            RpcRegistry.Register("tasks.push", PushPlannerTasks);
            RpcRegistry.Register("tasks.push_planner", PushPlannerTasks);
            RpcRegistry.Register("tasks.get", GetTasks);
            RpcRegistry.Register("tasks.clear", ClearTasks);
            RpcRegistry.Register("tasks.player.add", PlayerAddTask);
            RpcRegistry.Register("tasks.player.update", PlayerUpdateTask);
            RpcRegistry.Register("tasks.player.list", PlayerListTasks);
            RpcRegistry.Register("tasks.player.accept", PlayerAcceptTask);
            RpcRegistry.Register("tasks.player.reject", PlayerRejectTask);
            RpcRegistry.Register("tasks.player.dismiss", PlayerDismissTask);
            RpcRegistry.Register("tasks.player.rate", PlayerRateTask);
            RpcRegistry.Register("tasks.events.drain", DrainTaskEvents);
        }

        private static JObject PushPlannerTasks(JObject @params)
        {
            try
            {
                JArray? tasksArray = @params?["tasks"] as JArray;
                if (tasksArray == null)
                    return RpcRegistry.ErrorResponse("Missing 'tasks' array parameter");

                string planText = @params?["plan"]?.ToString() ?? "";
                long? generation = TryGetLong(@params, "generation") ?? TryGetLong(@params, "snapshotGeneration") ?? TryGetLong(@params, "snapshot_generation");
                var parsed = ParseTasks(tasksArray, "planner");
                if (parsed.Count > _maxTasks)
                    parsed = parsed.Take(_maxTasks).ToList();

                var result = MainThreadQueue.Run(() =>
                {
                    long tick = SafeGameTick();
                    lock (_lock)
                    {
                        if (generation.HasValue && generation.Value <= _plannerGeneration)
                        {
                            return RpcRegistry.SuccessResponse(new JObject
                            {
                                ["pushed"] = false,
                                ["stale"] = true,
                                ["count"] = _plannerTasks.Count,
                                ["scope"] = "planner",
                                ["generation"] = _plannerGeneration
                            });
                        }

                        // Avoid merged-view ID collisions: planner tasks cannot shadow player tasks.
                        var playerIds = new HashSet<string>(_playerTasks.Select(t => t.Id), StringComparer.Ordinal);
                        if (playerIds.Count > 0)
                            parsed = parsed.Where(t => !playerIds.Contains(t.Id)).ToList();

                        _plannerTasks.Clear();
                        _plannerTasks.AddRange(parsed);
                        _lastUpdateTick = tick;
                        _planText = planText ?? "";
                        if (generation.HasValue)
                            _plannerGeneration = generation.Value;
                        else
                            _plannerGeneration++;
                    }
                    return RpcRegistry.SuccessResponse(new JObject
                    {
                        ["pushed"] = true,
                        ["count"] = parsed.Count,
                        ["scope"] = "planner",
                        ["generation"] = _plannerGeneration
                    });
                }, 10000);
                return result as JObject ?? RpcRegistry.ErrorResponse("Main thread queue returned null");
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }

        private static List<TaskEntry> ParseTasks(JArray tasksArray, string defaultSource)
        {
            var parsed = new List<TaskEntry>();
            foreach (JToken token in tasksArray)
            {
                if (token is not JObject obj) continue;
                var entry = EntryFromJObject(obj, defaultSource);
                if (!string.IsNullOrWhiteSpace(entry.Title))
                    parsed.Add(entry);
            }
            return parsed;
        }

        private static TaskEntry EntryFromJObject(JObject obj, string defaultSource)
        {
            var entry = new TaskEntry
            {
                Id = obj["id"]?.ToString() ?? Guid.NewGuid().ToString("N").Substring(0, 12),
                Title = obj["title"]?.ToString() ?? obj["label"]?.ToString() ?? "",
                Category = obj["category"]?.ToString() ?? "other",
                Tier = obj["tier"]?.ToString() ?? obj["priority"]?.ToString() ?? "normal",
                Status = obj["status"]?.ToString() ?? (obj["done"]?.Value<bool>() == true ? "resolved" : "open"),
                Evidence = obj["evidence"]?.ToString() ?? "",
                Action = obj["action"]?.ToString() ?? "",
                Rationale = obj["rationale"]?.ToString() ?? "",
                Source = obj["source"]?.ToString() ?? defaultSource,
                AdviceId = obj["adviceId"]?.ToString() ?? obj["advice_id"]?.ToString() ?? "",
                State = obj["state"]?.ToString() ?? "",
                TtlSeconds = TryGetInt(obj, "ttlSeconds") ?? TryGetInt(obj, "ttl_seconds") ?? 0,
                ExpiresAt = obj["expiresAt"]?.ToString() ?? obj["expires_at"]?.ToString() ?? "",
                AcceptedAt = obj["acceptedAt"]?.ToString() ?? obj["accepted_at"]?.ToString() ?? "",
                ResolvedAt = obj["resolvedAt"]?.ToString() ?? obj["resolved_at"]?.ToString() ?? "",
                Rating = obj["rating"]?.ToString() ?? "",
                RatingNote = obj["ratingNote"]?.ToString() ?? obj["rating_note"]?.ToString() ?? "",
                ReportedToTasklist = obj["reportedToTasklist"]?.Value<bool?>() ?? obj["reported_to_tasklist"]?.Value<bool?>() ?? false,
                CreatedAt = obj["createdAt"]?.ToString() ?? obj["created_at"]?.ToString() ?? "",
                UpdatedAt = obj["updatedAt"]?.ToString() ?? obj["updated_at"]?.ToString() ?? "",
            };

            if (string.IsNullOrWhiteSpace(entry.State))
            {
                // Player/counselor tasks should become candidates unless explicitly stated.
                if (!IsPlayerSource(entry.Source))
                    entry.State = entry.Status;
            }

            NormalizeTaskState(entry, obj["done"]?.Value<bool>() == true);
            return entry;
        }

        private static void NormalizeTaskState(TaskEntry entry, bool doneHint)
        {
            if (IsTerminal(entry.State))
            {
                entry.Status = entry.State;
                entry.Done = true;
                if (string.IsNullOrWhiteSpace(entry.ResolvedAt))
                    entry.ResolvedAt = DateTime.UtcNow.ToString("o");
                return;
            }

            if (IsTerminal(entry.Status))
            {
                // Terminal status without explicit nonterminal state means terminal task.
                if (string.IsNullOrWhiteSpace(entry.State) || string.Equals(entry.State, "candidate", StringComparison.OrdinalIgnoreCase))
                    entry.State = entry.Status;
                entry.Done = true;
                if (string.IsNullOrWhiteSpace(entry.ResolvedAt))
                    entry.ResolvedAt = DateTime.UtcNow.ToString("o");
                return;
            }

            if (string.IsNullOrWhiteSpace(entry.State))
                entry.State = IsPlayerSource(entry.Source) ? "candidate" : (string.IsNullOrWhiteSpace(entry.Status) ? "open" : entry.Status);

            if (string.IsNullOrWhiteSpace(entry.Status))
                entry.Status = entry.State;

            entry.Done = doneHint && !IsPlayerSource(entry.Source) ? true : IsTerminal(entry.State) || IsTerminal(entry.Status);
            if (entry.Done && string.IsNullOrWhiteSpace(entry.ResolvedAt))
                entry.ResolvedAt = DateTime.UtcNow.ToString("o");
        }

        private static bool IsPlayerSource(string source)
        {
            return string.Equals(source, "player", StringComparison.OrdinalIgnoreCase)
                || string.Equals(source, "counselor", StringComparison.OrdinalIgnoreCase);
        }

        private static bool IsTerminal(string stateOrStatus)
        {
            return !string.IsNullOrWhiteSpace(stateOrStatus) && TerminalStates.Contains(stateOrStatus);
        }

        private static JObject TaskToJObject(TaskEntry t)
        {
            return new JObject
            {
                ["id"] = t.Id,
                ["title"] = t.Title,
                ["category"] = t.Category,
                ["tier"] = t.Tier,
                ["status"] = t.Status,
                ["evidence"] = t.Evidence,
                ["action"] = t.Action,
                ["rationale"] = t.Rationale,
                ["done"] = t.Done,
                ["source"] = t.Source,
                ["adviceId"] = t.AdviceId,
                ["state"] = t.State,
                ["ttlSeconds"] = t.TtlSeconds,
                ["expiresAt"] = t.ExpiresAt,
                ["acceptedAt"] = t.AcceptedAt,
                ["resolvedAt"] = t.ResolvedAt,
                ["rating"] = t.Rating,
                ["ratingNote"] = t.RatingNote,
                ["reportedToTasklist"] = t.ReportedToTasklist,
                ["createdAt"] = t.CreatedAt,
                ["updatedAt"] = t.UpdatedAt,
            };
        }

        private static void ExpirePlayerTasksLocked()
        {
            DateTime now = DateTime.UtcNow;
            foreach (var t in _playerTasks)
            {
                if (t.Done || IsTerminal(t.State) || IsTerminal(t.Status)) continue;
                if (!string.Equals(t.State, "candidate", StringComparison.OrdinalIgnoreCase)) continue;
                if (t.TtlSeconds <= 0 || string.IsNullOrWhiteSpace(t.ExpiresAt)) continue;
                if (DateTime.TryParse(t.ExpiresAt, null, DateTimeStyles.RoundtripKind, out var exp) && exp <= now)
                {
                    string previousState = t.State ?? "";
                    t.State = "expired";
                    t.Status = "expired";
                    t.Done = true;
                    if (string.IsNullOrWhiteSpace(t.ResolvedAt))
                        t.ResolvedAt = now.ToString("o");
                    t.UpdatedAt = now.ToString("o");
                    RecordTaskEventLocked(t, "advice.expired", previousState, actor: "system");
                }
            }
        }

        private static void PrunePlayerTasksLocked()
        {
            // Keep active/candidate work; prune terminal tasks first when over limit.
            if (_playerTasks.Count <= _maxTasks) return;
            var terminal = _playerTasks
                .Where(t => IsTerminal(t.State) || IsTerminal(t.Status) || t.Done)
                .OrderBy(t => t.ResolvedAt ?? t.UpdatedAt ?? t.CreatedAt ?? "")
                .ToList();
            foreach (var t in terminal)
            {
                if (_playerTasks.Count <= _maxTasks) break;
                _playerTasks.Remove(t);
            }
            if (_playerTasks.Count <= _maxTasks) return;
            var ordered = _playerTasks
                .OrderBy(t => t.CreatedAt ?? "")
                .ToList();
            foreach (var t in ordered)
            {
                if (_playerTasks.Count <= _maxTasks) break;
                _playerTasks.Remove(t);
            }
        }

        private static List<TaskEntry> MergedTasksLocked()
        {
            ExpirePlayerTasksLocked();
            // Player/counselor tasks first (active/candidate visibility), then planner.
            var merged = new List<TaskEntry>();
            merged.AddRange(_playerTasks.OrderByDescending(t => t.CreatedAt));
            merged.AddRange(_plannerTasks);
            return merged;
        }

        private static JObject GetTasks(JObject @params)
        {
            lock (_lock)
            {
                var merged = MergedTasksLocked();
                var arr = new JArray(merged.Select(TaskToJObject));
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["tasks"] = arr,
                    ["count"] = merged.Count,
                    ["plannerCount"] = _plannerTasks.Count,
                    ["playerCount"] = _playerTasks.Count,
                    ["plan"] = _planText,
                    ["lastUpdateTick"] = _lastUpdateTick
                });
            }
        }

        private static JObject ClearTasks(JObject @params)
        {
            string scope = @params?["scope"]?.ToString() ?? "all";
            if (scope != "all" && scope != "planner" && scope != "player")
                return RpcRegistry.ErrorResponse("Invalid scope. Must be all, planner, or player");

            lock (_lock)
            {
                if (scope == "planner")
                {
                    _plannerTasks.Clear();
                    _planText = "";
                }
                else if (scope == "player")
                {
                    _playerTasks.Clear();
                }
                else
                {
                    _plannerTasks.Clear();
                    _playerTasks.Clear();
                    _planText = "";
                }

                if (_plannerTasks.Count == 0 && _playerTasks.Count == 0)
                    _lastUpdateTick = 0;
            }
            return RpcRegistry.SuccessResponse(new JObject { ["cleared"] = true, ["scope"] = scope });
        }

        private static JObject PlayerAddTask(JObject @params)
        {
            if (@params == null) return RpcRegistry.ErrorResponse("Missing params");
            JObject obj = (@params["task"] as JObject) ?? @params;
            var entry = EntryFromJObject(obj, "player");
            if (string.IsNullOrWhiteSpace(entry.Title))
                return RpcRegistry.ErrorResponse("Missing task title");

            string? idempotencyKey = @params["idempotencyKey"]?.ToString() ?? @params["idempotency_key"]?.ToString();
            bool explicitId = obj["id"] != null && !string.IsNullOrWhiteSpace(obj["id"]?.ToString());
            if (!explicitId)
            {
                // Avoid duplicate creation on retries without a stable ID.
                entry.Id = string.IsNullOrWhiteSpace(idempotencyKey)
                    ? Guid.NewGuid().ToString("N").Substring(0, 12)
                    : DeterministicId("task", idempotencyKey!);
            }

            if (string.IsNullOrWhiteSpace(entry.CreatedAt))
                entry.CreatedAt = DateTime.UtcNow.ToString("o");
            entry.UpdatedAt = DateTime.UtcNow.ToString("o");
            entry.Source = "player";
            if (string.IsNullOrWhiteSpace(entry.State))
                entry.State = "candidate";
            if (!AllowedPlayerStates.Contains(entry.State))
                return RpcRegistry.ErrorResponse($"Invalid task state: {entry.State}");
            if (entry.TtlSeconds < 0)
                return RpcRegistry.ErrorResponse("ttlSeconds must be >= 0");

            if (IsTerminal(entry.State))
            {
                entry.Status = entry.State;
                entry.Done = true;
                if (string.IsNullOrWhiteSpace(entry.ResolvedAt))
                    entry.ResolvedAt = DateTime.UtcNow.ToString("o");
            }
            else
            {
                entry.Status = entry.State;
                entry.Done = false;
            }

            if (entry.TtlSeconds > 0 && string.IsNullOrWhiteSpace(entry.ExpiresAt))
                entry.ExpiresAt = DateTime.UtcNow.AddSeconds(entry.TtlSeconds).ToString("o");

            var result = MainThreadQueue.Run(() =>
            {
                long tick = SafeGameTick();
                lock (_lock)
                {
                    ExpirePlayerTasksLocked();

                    if (!string.IsNullOrWhiteSpace(idempotencyKey) && _idempotencyKeys.TryGetValue(idempotencyKey!, out var existingId))
                    {
                        var idemTask = _playerTasks.FirstOrDefault(t => t.Id == existingId);
                        if (idemTask != null)
                        {
                            return RpcRegistry.SuccessResponse(new JObject
                            {
                                ["added"] = false,
                                ["idempotent"] = true,
                                ["task"] = TaskToJObject(idemTask)
                            });
                        }
                        _idempotencyKeys.Remove(idempotencyKey!);
                    }

                    if (_playerTasks.Any(t => t.Id == entry.Id) || _plannerTasks.Any(t => t.Id == entry.Id))
                        return RpcRegistry.ErrorResponse($"Task already exists: {entry.Id}");

                    _playerTasks.Add(entry);
                    PrunePlayerTasksLocked();
                    if (!string.IsNullOrWhiteSpace(idempotencyKey))
                    {
                        RememberIdempotencyKey(idempotencyKey!, entry.Id);
                    }
                    RecordTaskEventLocked(entry, "advice.candidate", previousState: null, actor: "counselor");
                    _lastUpdateTick = tick;
                }
                return RpcRegistry.SuccessResponse(new JObject { ["added"] = true, ["task"] = TaskToJObject(entry) });
            }, 10000);
            return result as JObject ?? RpcRegistry.ErrorResponse("Main thread queue returned null");
        }

        private static JObject PlayerUpdateTask(JObject @params)
        {
            string? id = @params?["id"]?.ToString() ?? @params?["taskId"]?.ToString() ?? @params?["task"]?["id"]?.ToString();
            if (string.IsNullOrWhiteSpace(id))
                return RpcRegistry.ErrorResponse("Missing task id");
            JObject patch = (@params?["patch"] as JObject) ?? (@params?["task"] as JObject) ?? @params ?? new JObject();

            if (!TryBuildPatch(patch, out var patchData, out var patchError))
                return RpcRegistry.ErrorResponse(patchError);

            var result = MainThreadQueue.Run(() =>
            {
                long tick = SafeGameTick();
                lock (_lock)
                {
                    ExpirePlayerTasksLocked();
                    var task = _playerTasks.FirstOrDefault(t => t.Id == id);
                    if (task == null)
                        return RpcRegistry.ErrorResponse($"Player task not found: {id}");

                    string previousState = task.State ?? "";
                    ApplyPatch(task, patchData);
                    task.UpdatedAt = DateTime.UtcNow.ToString("o");
                    task.Done = IsTerminal(task.State ?? "") || IsTerminal(task.Status ?? "");
                    if (!string.Equals(previousState, task.State, StringComparison.OrdinalIgnoreCase))
                    {
                        string eventType = task.State switch
                        {
                            "active" => "advice.activated",
                            "dismissed" => "advice.dismissed",
                            "resolved" => "advice.resolved",
                            "expired" => "advice.expired",
                            "verify_pending" => "advice.verify_pending",
                            "unrelated" => "advice.unrelated",
                            "candidate" => "advice.candidate",
                            _ => "advice.state_changed"
                        };
                        RecordTaskEventLocked(task, eventType, previousState, actor: "rpc");
                    }
                    _lastUpdateTick = tick;
                    return RpcRegistry.SuccessResponse(new JObject { ["updated"] = true, ["task"] = TaskToJObject(task) });
                }
            }, 10000);
            return result as JObject ?? RpcRegistry.ErrorResponse("Main thread queue returned null");
        }

        private sealed class PatchData
        {
            public string? Title;
            public string? Category;
            public string? Tier;
            public string? Status;
            public string? Evidence;
            public string? Action;
            public string? Rationale;
            public string? AdviceId;
            public string? Rating;
            public string? RatingNote;
            public int? TtlSeconds;
            public string? ExpiresAt;
            public bool? ReportedToTasklist;
            public string? State;
            public bool HasState;
            public bool HasStatus;
        }

        private static bool TryBuildPatch(JObject patch, out PatchData data, out string error)
        {
            data = new PatchData();
            error = "";

            if (patch["title"] != null) data.Title = patch["title"]?.ToString() ?? "";
            if (patch["category"] != null) data.Category = patch["category"]?.ToString() ?? "other";
            if (patch["tier"] != null) data.Tier = patch["tier"]?.ToString() ?? "normal";
            if (patch["status"] != null) { data.Status = patch["status"]?.ToString() ?? ""; data.HasStatus = true; }
            if (patch["evidence"] != null) data.Evidence = patch["evidence"]?.ToString() ?? "";
            if (patch["action"] != null) data.Action = patch["action"]?.ToString() ?? "";
            if (patch["rationale"] != null) data.Rationale = patch["rationale"]?.ToString() ?? "";
            if (patch["adviceId"] != null || patch["advice_id"] != null) data.AdviceId = patch["adviceId"]?.ToString() ?? patch["advice_id"]?.ToString() ?? "";
            if (patch["rating"] != null) data.Rating = patch["rating"]?.ToString() ?? "";
            if (patch["ratingNote"] != null || patch["rating_note"] != null) data.RatingNote = patch["ratingNote"]?.ToString() ?? patch["rating_note"]?.ToString() ?? "";

            if (patch["ttlSeconds"] != null || patch["ttl_seconds"] != null)
            {
                JToken? ttlToken = patch["ttlSeconds"] ?? patch["ttl_seconds"];
                if (!TryGetIntToken(ttlToken, out var ttl))
                {
                    error = "Invalid ttlSeconds";
                    return false;
                }
                if (ttl < 0)
                {
                    error = "ttlSeconds must be >= 0";
                    return false;
                }
                data.TtlSeconds = ttl;
            }

            if (patch["expiresAt"] != null || patch["expires_at"] != null)
                data.ExpiresAt = patch["expiresAt"]?.ToString() ?? patch["expires_at"]?.ToString() ?? "";

            if (patch["reportedToTasklist"] != null || patch["reported_to_tasklist"] != null)
            {
                JToken? bToken = patch["reportedToTasklist"] ?? patch["reported_to_tasklist"];
                if (!TryGetBoolToken(bToken, out var b))
                {
                    error = "Invalid reportedToTasklist";
                    return false;
                }
                data.ReportedToTasklist = b;
            }

            if (patch["state"] != null)
            {
                data.HasState = true;
                data.State = patch["state"]?.ToString() ?? "";
                if (string.IsNullOrWhiteSpace(data.State) || !AllowedPlayerStates.Contains(data.State))
                {
                    error = $"Invalid task state: {data.State}";
                    return false;
                }
            }

            if (data.HasStatus && !data.HasState && IsTerminal(data.Status ?? "") && !IsTerminal(data.Status ?? ""))
            {
                // no-op, handled below
            }

            return true;
        }

        private static void ApplyPatch(TaskEntry task, PatchData patch)
        {
            if (patch.Title != null) task.Title = patch.Title;
            if (patch.Category != null) task.Category = patch.Category;
            if (patch.Tier != null) task.Tier = patch.Tier;
            if (patch.Evidence != null) task.Evidence = patch.Evidence;
            if (patch.Action != null) task.Action = patch.Action;
            if (patch.Rationale != null) task.Rationale = patch.Rationale;
            if (patch.AdviceId != null) task.AdviceId = patch.AdviceId;
            if (patch.Rating != null) task.Rating = patch.Rating;
            if (patch.RatingNote != null) task.RatingNote = patch.RatingNote;
            if (patch.TtlSeconds.HasValue) task.TtlSeconds = patch.TtlSeconds.Value;
            if (patch.ExpiresAt != null) task.ExpiresAt = patch.ExpiresAt;
            if (patch.ReportedToTasklist.HasValue) task.ReportedToTasklist = patch.ReportedToTasklist.Value;

            if (patch.HasStatus)
            {
                task.Status = patch.Status ?? task.Status;
                // Terminal status without explicit state should move task out of candidate.
                if (!patch.HasState && IsTerminal(task.Status))
                {
                    task.State = task.Status;
                }
            }

            if (patch.HasState)
            {
                string newState = patch.State ?? task.State;
                task.State = newState;
                task.Status = newState;

                if (string.Equals(newState, "active", StringComparison.OrdinalIgnoreCase))
                {
                    if (string.IsNullOrWhiteSpace(task.AcceptedAt))
                        task.AcceptedAt = DateTime.UtcNow.ToString("o");
                    task.Done = false;
                    task.ResolvedAt = "";
                }
                else if (IsTerminal(newState))
                {
                    task.Done = true;
                    if (string.IsNullOrWhiteSpace(task.ResolvedAt))
                        task.ResolvedAt = DateTime.UtcNow.ToString("o");
                }
                else
                {
                    // Nonterminal states (candidate, verify_pending)
                    task.Done = false;
                    task.ResolvedAt = "";
                }
            }
            else if (patch.HasStatus)
            {
                if (IsTerminal(task.Status))
                {
                    task.State = task.Status;
                    task.Done = true;
                    if (string.IsNullOrWhiteSpace(task.ResolvedAt))
                        task.ResolvedAt = DateTime.UtcNow.ToString("o");
                }
                else if (!IsTerminal(task.State))
                {
                    // Keep nonterminal state/status consistent when status is updated.
                    task.State = task.Status;
                    task.Done = false;
                }
            }
        }

        private static JObject PlayerListTasks(JObject @params)
        {
            lock (_lock)
            {
                ExpirePlayerTasksLocked();
                string? state = @params?["state"]?.ToString();
                IEnumerable<TaskEntry> items = _playerTasks;
                if (!string.IsNullOrWhiteSpace(state))
                    items = items.Where(t => string.Equals(t.State, state, StringComparison.OrdinalIgnoreCase));
                var arr = new JArray(items.Select(TaskToJObject));
                return RpcRegistry.SuccessResponse(new JObject { ["tasks"] = arr, ["count"] = arr.Count });
            }
        }

        private static void RecordTaskEventLocked(TaskEntry task, string eventType, string? previousState = null, string? actor = null)
        {
            var evt = new JObject
            {
                ["eventType"] = eventType,
                ["adviceId"] = task.AdviceId ?? "",
                ["taskId"] = task.Id ?? "",
                ["timestamp"] = DateTime.UtcNow.ToString("o"),
                ["state"] = task.State ?? "",
                ["previousState"] = previousState ?? "",
                ["actor"] = actor ?? "",
                ["source"] = task.Source ?? "",
                ["category"] = task.Category ?? "",
                ["tier"] = task.Tier ?? "",
                ["severity"] = "",
                ["title"] = task.Title ?? "",
                ["detail"] = task.Rationale ?? "",
                ["reportedToTasklist"] = task.ReportedToTasklist,
                ["rating"] = task.Rating ?? "",
                ["ratingNote"] = task.RatingNote ?? "",
            };
            _taskEvents.Add(evt);
            if (_taskEvents.Count > _maxTaskEvents)
                _taskEvents.RemoveRange(0, _taskEvents.Count - _maxTaskEvents);
        }

        private static JObject TransitionPlayerTask(string taskId, string newState, string actor, bool? reportedToTasklist = null)
        {
            if (string.IsNullOrWhiteSpace(taskId))
                return RpcRegistry.ErrorResponse("Missing task id");
            if (!AllowedPlayerStates.Contains(newState))
                return RpcRegistry.ErrorResponse($"Invalid task state: {newState}");

            var result = MainThreadQueue.Run(() =>
            {
                long tick = SafeGameTick();
                lock (_lock)
                {
                    ExpirePlayerTasksLocked();
                    var task = _playerTasks.FirstOrDefault(t => t.Id == taskId);
                    if (task == null)
                        return RpcRegistry.ErrorResponse($"Player task not found: {taskId}");

                    string previousState = task.State ?? "";
                    if (string.Equals(previousState, newState, StringComparison.OrdinalIgnoreCase))
                    {
                        return RpcRegistry.SuccessResponse(new JObject
                        {
                            ["updated"] = false,
                            ["idempotent"] = true,
                            ["task"] = TaskToJObject(task)
                        });
                    }

                    var patch = new PatchData { HasState = true, State = newState };
                    if (reportedToTasklist.HasValue)
                    {
                        patch.ReportedToTasklist = reportedToTasklist.Value;
                    }
                    ApplyPatch(task, patch);
                    task.UpdatedAt = DateTime.UtcNow.ToString("o");
                    task.Done = IsTerminal(task.State ?? "") || IsTerminal(task.Status ?? "");

                    string eventType = newState switch
                    {
                        "active" => "advice.activated",
                        "dismissed" => "advice.dismissed",
                        "rejected" => "advice.rejected",
                        "resolved" => "advice.resolved",
                        "expired" => "advice.expired",
                        "verify_pending" => "advice.verify_pending",
                        "unrelated" => "advice.unrelated",
                        _ => "advice.state_changed"
                    };
                    if (newState == "active")
                        task.ReportedToTasklist = true;

                    RecordTaskEventLocked(task, eventType, previousState, actor);
                    _lastUpdateTick = tick;
                    return RpcRegistry.SuccessResponse(new JObject { ["updated"] = true, ["task"] = TaskToJObject(task) });
                }
            }, 10000);
            return result as JObject ?? RpcRegistry.ErrorResponse("Main thread queue returned null");
        }

        private static JObject PlayerAcceptTask(JObject @params)
        {
            string? id = @params?["id"]?.ToString() ?? @params?["taskId"]?.ToString();
            return TransitionPlayerTask(id ?? "", "active", "player", reportedToTasklist: true);
        }

        private static JObject PlayerRejectTask(JObject @params)
        {
            string? id = @params?["id"]?.ToString() ?? @params?["taskId"]?.ToString();
            return TransitionPlayerTask(id ?? "", "dismissed", "player");
        }

        private static JObject PlayerDismissTask(JObject @params)
        {
            string? id = @params?["id"]?.ToString() ?? @params?["taskId"]?.ToString();
            return TransitionPlayerTask(id ?? "", "dismissed", "player");
        }

        private static JObject PlayerRateTask(JObject @params)
        {
            string? id = @params?["id"]?.ToString() ?? @params?["taskId"]?.ToString();
            if (string.IsNullOrWhiteSpace(id))
                return RpcRegistry.ErrorResponse("Missing task id");

            string rating = (@params?["rating"]?.ToString() ?? "").Trim().ToLowerInvariant();
            if (string.IsNullOrWhiteSpace(rating))
                return RpcRegistry.ErrorResponse("Missing rating");

            string newState = rating switch
            {
                "yes" => "resolved",
                "helpful" => "resolved",
                "no" => "unrelated",
                "harmful" => "unrelated",
                "not_sure" => "resolved",
                "neutral" => "resolved",
                "later" => "active", // snooze, not a verdict
                _ => ""
            };
            if (string.IsNullOrWhiteSpace(newState))
                return RpcRegistry.ErrorResponse($"Invalid rating: {rating}");

            string? note = @params?["note"]?.ToString() ?? @params?["ratingNote"]?.ToString();

            var result = MainThreadQueue.Run(() =>
            {
                long tick = SafeGameTick();
                lock (_lock)
                {
                    ExpirePlayerTasksLocked();
                    var task = _playerTasks.FirstOrDefault(t => t.Id == id);
                    if (task == null)
                        return RpcRegistry.ErrorResponse($"Player task not found: {id}");

                    // Terminal tasks are sticky: a repeated rating must not
                    // resurrect a resolved/unrelated/dismissed/expired task.
                    if (IsTerminal(task.State ?? "") || IsTerminal(task.Status ?? ""))
                    {
                        return RpcRegistry.SuccessResponse(new JObject
                        {
                            ["updated"] = false,
                            ["idempotent"] = true,
                            ["task"] = TaskToJObject(task)
                        });
                    }

                    string previousState = task.State ?? "";
                    task.Rating = rating;
                    if (!string.IsNullOrWhiteSpace(note))
                        task.RatingNote = note ?? "";

                    if (rating == "later")
                    {
                        // Snooze: go back to active and suppress re-prompting until
                        // ExpiresAt. The detector treats a future ExpiresAt as "do
                        // not ask again yet" rather than a TTL.
                        int snooze = SmartRimModClass.Settings?.SnoozeSeconds ?? 900;
                        task.State = "active";
                        task.Status = "active";
                        task.Done = false;
                        task.ResolvedAt = "";
                        task.TtlSeconds = snooze;
                        task.ExpiresAt = DateTime.UtcNow.AddSeconds(snooze).ToString("o");
                        task.UpdatedAt = DateTime.UtcNow.ToString("o");
                        RecordTaskEventLocked(task, "advice.snoozed", previousState, "player");
                        _lastUpdateTick = tick;
                        return RpcRegistry.SuccessResponse(new JObject
                        {
                            ["updated"] = true,
                            ["snoozedUntil"] = task.ExpiresAt,
                            ["task"] = TaskToJObject(task)
                        });
                    }

                    var patch = new PatchData { HasState = true, State = newState };
                    if (newState == "resolved" || newState == "unrelated")
                        patch.ReportedToTasklist = false;
                    ApplyPatch(task, patch);
                    task.UpdatedAt = DateTime.UtcNow.ToString("o");
                    task.Done = IsTerminal(task.State ?? "") || IsTerminal(task.Status ?? "");

                    RecordTaskEventLocked(task, "advice.rated", previousState, "player");
                    _lastUpdateTick = tick;
                    return RpcRegistry.SuccessResponse(new JObject { ["updated"] = true, ["task"] = TaskToJObject(task) });
                }
            }, 10000);
            return result as JObject ?? RpcRegistry.ErrorResponse("Main thread queue returned null");
        }

        internal static bool IsAlertTaskActive(string label)
        {
            string id = DeterministicId("alert", (label ?? "").Trim().ToLowerInvariant());
            lock (_lock)
            {
                var t = _playerTasks.FirstOrDefault(x => x.Id == id);
                return t != null && (string.Equals(t.State, "active", StringComparison.OrdinalIgnoreCase)
                                  || string.Equals(t.State, "candidate", StringComparison.OrdinalIgnoreCase)
                                  || string.Equals(t.State, "verify_pending", StringComparison.OrdinalIgnoreCase));
            }
        }

        internal static JObject ActivateAlertTaskRpc(string label, string priority, string? details = null)
        {
            label = (label ?? "").Trim();
            if (string.IsNullOrWhiteSpace(label))
                return RpcRegistry.ErrorResponse("Missing alert label");

            priority = (priority ?? "Medium").Trim();
            string tier = priority.ToLowerInvariant() switch
            {
                "critical" => "urgent",
                "high" => "urgent",
                "medium" => "normal",
                "low" => "low",
                _ => "normal"
            };
            string id = DeterministicId("alert", label.ToLowerInvariant());
            var task = new JObject
            {
                ["id"] = id,
                ["title"] = label.Length > 180 ? label.Substring(0, 180) : label,
                ["category"] = "alert",
                ["tier"] = tier,
                ["status"] = "active",
                ["state"] = "active",
                ["source"] = "player",
                ["evidence"] = details ?? "",
                ["rationale"] = $"Activated from Alerts tab ({priority}).",
                ["reportedToTasklist"] = true,
                ["acceptedAt"] = DateTime.UtcNow.ToString("o"),
            };
            var res = PlayerAddTask(new JObject { ["task"] = task, ["idempotencyKey"] = $"alert:{label.ToLowerInvariant()}" });
            var err = res?["error"]?.ToString() ?? "";
            if (!string.IsNullOrEmpty(err) && err.IndexOf("already exists", StringComparison.OrdinalIgnoreCase) >= 0)
                return TransitionPlayerTask(id, "active", "player", reportedToTasklist: true);
            return res ?? RpcRegistry.ErrorResponse("Internal error: null response");
        }

        private static JObject DrainTaskEvents(JObject @params)
        {
            int max = TryGetInt(@params ?? new JObject(), "max") ?? 100;
            if (max < 1) max = 1;
            if (max > 500) max = 500;
            lock (_lock)
            {
                int take = Math.Min(max, _taskEvents.Count);
                var items = _taskEvents.Take(take).ToList();
                if (take > 0)
                    _taskEvents.RemoveRange(0, take);
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["events"] = new JArray(items),
                    ["count"] = items.Count,
                    ["remaining"] = _taskEvents.Count
                });
            }
        }

        internal static void PlayerAcceptTaskRpc(string taskId)
        {
            TransitionPlayerTask(taskId, "active", "player", reportedToTasklist: true);
        }

        internal static void PlayerRejectTaskRpc(string taskId)
        {
            TransitionPlayerTask(taskId, "dismissed", "player");
        }

        internal static void PlayerDismissTaskRpc(string taskId)
        {
            TransitionPlayerTask(taskId, "dismissed", "player");
        }

        internal static void PlayerRateTaskRpc(string taskId, string rating, string? note = null)
        {
            PlayerRateTask(new JObject
            {
                ["id"] = taskId,
                ["rating"] = rating,
                ["note"] = note ?? ""
            });
        }

        internal static List<TaskEntry> TasksForUi()
        {
            lock (_lock) return MergedTasksLocked();
        }

        internal static string PlanTextForUi()
        {
            lock (_lock) return _planText;
        }

        internal static long LastUpdateTickForUi()
        {
            lock (_lock) return _lastUpdateTick;
        }

        private static long SafeGameTick()
        {
            try { return Find.TickManager?.TicksGame ?? 0; }
            catch { return 0; }
        }

        private static int? TryGetInt(JObject obj, string key)
        {
            if (obj[key] == null) return null;
            return TryGetIntToken(obj[key], out var value) ? value : null;
        }

        private static bool TryGetIntToken(JToken? token, out int value)
        {
            value = 0;
            if (token == null || token.Type == JTokenType.Null) return false;
            if (token.Type == JTokenType.Integer) { value = token.Value<int>(); return true; }
            if (token.Type == JTokenType.String) return int.TryParse(token.ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture, out value);
            try { value = token.Value<int>(); return true; } catch { return false; }
        }

        private static bool TryGetBoolToken(JToken? token, out bool value)
        {
            value = false;
            if (token == null || token.Type == JTokenType.Null) return false;
            if (token.Type == JTokenType.Boolean) { value = token.Value<bool>(); return true; }
            if (token.Type == JTokenType.String) return bool.TryParse(token.ToString(), out value);
            try { value = token.Value<bool>(); return true; } catch { return false; }
        }

        private static long? TryGetLong(JObject? obj, string key)
        {
            if (obj == null || obj[key] == null) return null;
            JToken? token = obj[key];
            if (token == null || token.Type == JTokenType.Null) return null;
            if (token.Type == JTokenType.Integer) return token.Value<long>();
            if (token.Type == JTokenType.String && long.TryParse(token.ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture, out var v)) return v;
            try { return token.Value<long>(); } catch { return null; }
        }

        private static string DeterministicId(string prefix, string key)
        {
            // Stable, simple idempotency-derived id. Not cryptographic.
            unchecked
            {
                ulong hash = 1469598103934665603;
                foreach (char c in key)
                {
                    hash ^= c;
                    hash *= 1099511628211;
                }
                return $"{prefix}-{hash:x16}";
            }
        }

        private static void RememberIdempotencyKey(string key, string taskId)
        {
            if (_idempotencyKeys.Count > 512)
                _idempotencyKeys.Clear();
            _idempotencyKeys[key] = taskId;
        }
    }
}
