using System;
using System.Collections.Generic;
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
        private static long _lastUpdateTick;
        private static string _planText = "";
        private static int _maxTasks = 50;

        private static readonly HashSet<string> TerminalStates = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "resolved", "dismissed", "expired", "unrelated"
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
        }

        private static JObject PushPlannerTasks(JObject @params)
        {
            try
            {
                JArray? tasksArray = @params?["tasks"] as JArray;
                if (tasksArray == null)
                    return RpcRegistry.ErrorResponse("Missing 'tasks' array parameter");

                string planText = @params?["plan"]?.ToString() ?? "";
                var parsed = ParseTasks(tasksArray, "planner");
                if (parsed.Count > _maxTasks)
                    parsed = parsed.Take(_maxTasks).ToList();

                var result = MainThreadQueue.Run(() =>
                {
                    long tick = Find.TickManager?.TicksGame ?? 0;
                    lock (_lock)
                    {
                        _plannerTasks.Clear();
                        _plannerTasks.AddRange(parsed);
                        _lastUpdateTick = tick;
                        _planText = planText ?? "";
                    }
                    return RpcRegistry.SuccessResponse(new JObject
                    {
                        ["pushed"] = true,
                        ["count"] = parsed.Count,
                        ["scope"] = "planner"
                    });
                }, 10000);
                return (JObject)result;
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
                TtlSeconds = obj["ttlSeconds"]?.Value<int?>() ?? obj["ttl_seconds"]?.Value<int?>() ?? 0,
                ExpiresAt = obj["expiresAt"]?.ToString() ?? obj["expires_at"]?.ToString() ?? "",
                AcceptedAt = obj["acceptedAt"]?.ToString() ?? obj["accepted_at"]?.ToString() ?? "",
                ResolvedAt = obj["resolvedAt"]?.ToString() ?? obj["resolved_at"]?.ToString() ?? "",
                Rating = obj["rating"]?.ToString() ?? "",
                ReportedToTasklist = obj["reportedToTasklist"]?.Value<bool?>() ?? obj["reported_to_tasklist"]?.Value<bool?>() ?? false,
                CreatedAt = obj["createdAt"]?.ToString() ?? obj["created_at"]?.ToString() ?? "",
                UpdatedAt = obj["updatedAt"]?.ToString() ?? obj["updated_at"]?.ToString() ?? "",
            };
            if (string.IsNullOrWhiteSpace(entry.State))
                entry.State = entry.Status;
            entry.Done = IsTerminal(entry.State) || IsTerminal(entry.Status) || obj["done"]?.Value<bool>() == true;
            if (entry.Done && string.IsNullOrWhiteSpace(entry.ResolvedAt))
                entry.ResolvedAt = DateTime.UtcNow.ToString("o");
            return entry;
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
                if (IsTerminal(t.State)) continue;
                if (t.State != "candidate") continue;
                if (t.TtlSeconds <= 0 || string.IsNullOrWhiteSpace(t.ExpiresAt)) continue;
                if (DateTime.TryParse(t.ExpiresAt, null, System.Globalization.DateTimeStyles.RoundtripKind, out var exp) && exp <= now)
                {
                    t.State = "expired";
                    t.Status = "expired";
                    t.Done = true;
                    t.ResolvedAt = now.ToString("o");
                    t.UpdatedAt = now.ToString("o");
                }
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
            if (string.IsNullOrWhiteSpace(entry.Id))
                entry.Id = Guid.NewGuid().ToString("N").Substring(0, 12);
            if (string.IsNullOrWhiteSpace(entry.CreatedAt))
                entry.CreatedAt = DateTime.UtcNow.ToString("o");
            entry.UpdatedAt = DateTime.UtcNow.ToString("o");
            if (string.IsNullOrWhiteSpace(entry.Source)) entry.Source = "player";
            if (string.IsNullOrWhiteSpace(entry.State)) entry.State = "candidate";
            if (entry.TtlSeconds > 0 && string.IsNullOrWhiteSpace(entry.ExpiresAt))
                entry.ExpiresAt = DateTime.UtcNow.AddSeconds(entry.TtlSeconds).ToString("o");

            lock (_lock)
            {
                ExpirePlayerTasksLocked();
                var existing = _playerTasks.FirstOrDefault(t => t.Id == entry.Id);
                if (existing != null)
                    return RpcRegistry.ErrorResponse($"Task already exists: {entry.Id}");
                _playerTasks.Add(entry);
                _lastUpdateTick = Find.TickManager?.TicksGame ?? _lastUpdateTick;
            }
            return RpcRegistry.SuccessResponse(new JObject { ["added"] = true, ["task"] = TaskToJObject(entry) });
        }

        private static JObject PlayerUpdateTask(JObject @params)
        {
            string? id = @params?["id"]?.ToString() ?? @params?["taskId"]?.ToString() ?? @params?["task"]?["id"]?.ToString();
            if (string.IsNullOrWhiteSpace(id))
                return RpcRegistry.ErrorResponse("Missing task id");
            JObject patch = (@params?["patch"] as JObject) ?? (@params?["task"] as JObject) ?? @params ?? new JObject();

            lock (_lock)
            {
                ExpirePlayerTasksLocked();
                var task = _playerTasks.FirstOrDefault(t => t.Id == id);
                if (task == null)
                    return RpcRegistry.ErrorResponse($"Player task not found: {id}");

                ApplyPatch(task, patch);
                task.UpdatedAt = DateTime.UtcNow.ToString("o");
                task.Done = IsTerminal(task.State) || IsTerminal(task.Status);
                _lastUpdateTick = Find.TickManager?.TicksGame ?? _lastUpdateTick;
                return RpcRegistry.SuccessResponse(new JObject { ["updated"] = true, ["task"] = TaskToJObject(task) });
            }
        }

        private static void ApplyPatch(TaskEntry task, JObject patch)
        {
            if (patch["title"] != null) task.Title = patch["title"]?.ToString() ?? task.Title;
            if (patch["category"] != null) task.Category = patch["category"]?.ToString() ?? task.Category;
            if (patch["tier"] != null) task.Tier = patch["tier"]?.ToString() ?? task.Tier;
            if (patch["status"] != null) task.Status = patch["status"]?.ToString() ?? task.Status;
            if (patch["evidence"] != null) task.Evidence = patch["evidence"]?.ToString() ?? task.Evidence;
            if (patch["action"] != null) task.Action = patch["action"]?.ToString() ?? task.Action;
            if (patch["rationale"] != null) task.Rationale = patch["rationale"]?.ToString() ?? task.Rationale;
            if (patch["adviceId"] != null || patch["advice_id"] != null) task.AdviceId = patch["adviceId"]?.ToString() ?? patch["advice_id"]?.ToString() ?? task.AdviceId;
            if (patch["rating"] != null) task.Rating = patch["rating"]?.ToString() ?? task.Rating;
            if (patch["ttlSeconds"] != null || patch["ttl_seconds"] != null) task.TtlSeconds = patch["ttlSeconds"]?.Value<int?>() ?? patch["ttl_seconds"]?.Value<int?>() ?? task.TtlSeconds;
            if (patch["expiresAt"] != null || patch["expires_at"] != null) task.ExpiresAt = patch["expiresAt"]?.ToString() ?? patch["expires_at"]?.ToString() ?? task.ExpiresAt;
            if (patch["reportedToTasklist"] != null || patch["reported_to_tasklist"] != null) task.ReportedToTasklist = patch["reportedToTasklist"]?.Value<bool?>() ?? patch["reported_to_tasklist"]?.Value<bool?>() ?? task.ReportedToTasklist;

            string? newState = patch["state"]?.ToString();
            if (!string.IsNullOrWhiteSpace(newState))
            {
                task.State = newState;
                if (newState == "active" && string.IsNullOrWhiteSpace(task.AcceptedAt))
                    task.AcceptedAt = DateTime.UtcNow.ToString("o");
                if (IsTerminal(newState))
                {
                    task.Status = newState;
                    if (string.IsNullOrWhiteSpace(task.ResolvedAt))
                        task.ResolvedAt = DateTime.UtcNow.ToString("o");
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
    }
}
