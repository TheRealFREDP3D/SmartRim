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
        private static readonly List<TaskEntry> _tasks = new List<TaskEntry>();
        private static long _lastUpdateTick;
        private static string _planText = "";
        private static int _maxTasks = 50;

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
        }

        public static void Register()
        {
            RpcRegistry.Register("tasks.push", PushTasks);
            RpcRegistry.Register("tasks.get", GetTasks);
            RpcRegistry.Register("tasks.clear", ClearTasks);
        }

        private static JObject PushTasks(JObject @params)
        {
            try
            {
                // Phase 0: planner snapshot replace-all. This overwrites the full task board.
                // Phase 1 must split planner/player storage before player-accepted tasks exist,
                // otherwise planner refresh would erase player tasks.
                JArray? tasksArray = @params?["tasks"] as JArray;
                if (tasksArray == null)
                    return RpcRegistry.ErrorResponse("Missing 'tasks' array parameter");

                string planText = @params?["plan"]?.ToString() ?? "";

                var parsed = new List<TaskEntry>();
                foreach (JToken token in tasksArray)
                {
                    if (token is not JObject obj) continue;
                    var entry = new TaskEntry
                    {
                        Id = obj["id"]?.ToString() ?? Guid.NewGuid().ToString("N").Substring(0, 8),
                        Title = obj["title"]?.ToString() ?? obj["label"]?.ToString() ?? "",
                        Category = obj["category"]?.ToString() ?? "other",
                        Tier = obj["tier"]?.ToString() ?? obj["priority"]?.ToString() ?? "normal",
                        Status = obj["status"]?.ToString() ?? (obj["done"]?.Value<bool>() == true ? "resolved" : "open"),
                        Evidence = obj["evidence"]?.ToString() ?? "",
                        Action = obj["action"]?.ToString() ?? "",
                        Rationale = obj["rationale"]?.ToString() ?? "",
                        Source = obj["source"]?.ToString() ?? "planner",
                    };
                    entry.Done = entry.Status == "resolved" || entry.Status == "expired" || obj["done"]?.Value<bool>() == true;
                    if (!string.IsNullOrWhiteSpace(entry.Title))
                        parsed.Add(entry);
                }

                if (parsed.Count > _maxTasks)
                    parsed = parsed.Take(_maxTasks).ToList();

                var result = MainThreadQueue.Run(() =>
                {
                    long tick = Find.TickManager?.TicksGame ?? 0;
                    lock (_lock)
                    {
                        _tasks.Clear();
                        _tasks.AddRange(parsed);
                        _lastUpdateTick = tick;
                        _planText = planText ?? "";
                    }
                    return RpcRegistry.SuccessResponse(new JObject
                    {
                        ["pushed"] = true,
                        ["count"] = parsed.Count
                    });
                }, 10000);
                return (JObject)result;
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }

        private static JObject GetTasks(JObject @params)
        {
            lock (_lock)
            {
                var arr = new JArray(_tasks.Select(t => new JObject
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
                    ["source"] = t.Source
                }));
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["tasks"] = arr,
                    ["count"] = _tasks.Count,
                    ["plan"] = _planText,
                    ["lastUpdateTick"] = _lastUpdateTick
                });
            }
        }

        private static JObject ClearTasks(JObject @params)
        {
            lock (_lock)
            {
                _tasks.Clear();
                _planText = "";
                _lastUpdateTick = 0;
            }
            return RpcRegistry.SuccessResponse(new JObject { ["cleared"] = true });
        }

        internal static List<TaskEntry> TasksForUi()
        {
            lock (_lock) return _tasks.ToList();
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