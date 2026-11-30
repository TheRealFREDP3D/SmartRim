using System;
using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json.Linq;
using RimWorld;
using Verse;

namespace SmartRimMod
{
    public static class CounselorMethods
    {
        private const int MaxMessageLength = 4000;
        private const int MaxHistoryEntries = 100;
        private static readonly object _stateLock = new object();
        private static string _latestAdviceId = "";
        private static string _latestAdvice = "";
        private static string _latestAdviceSource = "counselor";
        private static long _latestAdviceTick;
        private static readonly List<AdviceEntry> _adviceHistory = new List<AdviceEntry>();
        private static readonly Dictionary<string, string> _feedback = new Dictionary<string, string>();

        public class AdviceEntry
        {
            public string AdviceId { get; set; } = "";
            public string Message { get; set; } = "";
            public string Source { get; set; } = "counselor";
            public long Tick { get; set; }
            public DateTime Timestamp { get; set; }
        }

        public static void Register()
        {
            RpcRegistry.Register("counselor.mode.get", GetMode);
            RpcRegistry.Register("counselor.mode.set", SetMode);
            RpcRegistry.Register("counselor.advice.push", PushAdvice);
            RpcRegistry.Register("counselor.advice.get", GetAdvice);
            RpcRegistry.Register("counselor.advice.history", GetAdviceHistory);
            RpcRegistry.Register("counselor.feedback", RecordFeedback);
            RpcRegistry.Register("counselor.feedback.get", GetFeedback);
        }

        private static JObject GetMode(JObject @params)
        {
            try
            {
                var result = MainThreadQueue.Run(() =>
                    RpcRegistry.SuccessResponse(new JObject
                    {
                        ["mode"] = SmartRimModClass.Settings.GetCounselorMode(Find.CurrentMap)
                    }), 10000);
                return (JObject)result;
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }

        private static JObject SetMode(JObject @params)
        {
            string? mode = @params?["mode"]?.ToString();
            if (string.IsNullOrEmpty(mode))
                return RpcRegistry.ErrorResponse("Missing 'mode' parameter");
            if (mode != "off" && mode != "counselor" && mode != "full_auto")
                return RpcRegistry.ErrorResponse($"Invalid mode: {mode}. Must be off, counselor, or full_auto");
            try
            {
                var result = MainThreadQueue.Run(() => SetModeOnGameThread(mode), 10000);
                return (JObject)result;
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }

        internal static JObject SetModeOnGameThread(string mode)
        {
            SmartRimModClass.Settings.SetCounselorMode(Find.CurrentMap, mode);
            SmartRimModClass.Settings.Write();
            FullAutoMethods.ResetDailyCounters();
            Log.Message($"[SmartRim] Counselor mode set to: {mode}");
            return RpcRegistry.SuccessResponse(new JObject { ["mode"] = mode });
        }

        private static JObject PushAdvice(JObject @params)
        {
            string? message = @params?["message"]?.ToString();
            string source = @params?["source"]?.ToString() ?? "counselor";
            string adviceId = @params?["adviceId"]?.ToString() ?? @params?["advice_id"]?.ToString() ?? "";
            if (string.IsNullOrWhiteSpace(message))
                return RpcRegistry.ErrorResponse("Missing 'message' parameter");
            if (message.Length > MaxMessageLength || source.Length > 128 || adviceId.Length > 128)
                return RpcRegistry.ErrorResponse("Advice message, source, or adviceId is too long");
            try
            {
                var result = MainThreadQueue.Run(() =>
                {
                    long tick = @params?["tick"]?.Value<long>() ?? Find.TickManager.TicksGame;
                    if (string.IsNullOrWhiteSpace(adviceId))
                        adviceId = $"adv-mod-{tick}-{Guid.NewGuid().ToString("N").Substring(0, 8)}";
                    var entry = new AdviceEntry
                    {
                        AdviceId = adviceId,
                        Message = message,
                        Source = source,
                        Tick = tick,
                        Timestamp = DateTime.Now
                    };
                    lock (_stateLock)
                    {
                        _latestAdviceId = adviceId;
                        _latestAdvice = message;
                        _latestAdviceSource = source;
                        _latestAdviceTick = tick;
                        _adviceHistory.Add(entry);
                        while (_adviceHistory.Count > MaxHistoryEntries)
                            _adviceHistory.RemoveAt(0);
                    }
                    Find.WindowStack?.WindowOfType<MainTabWindow_SmartRim>()?.SetAdvice(message);
                    Find.WindowStack?.WindowOfType<Window_CounselorAdvice>()?.NotifyNewAdvice();
                    return RpcRegistry.SuccessResponse(new JObject { ["pushed"] = true, ["adviceId"] = adviceId });
                }, 10000);
                return (JObject)result;
            }
            catch (Exception ex)
            {
                return RpcRegistry.ErrorResponse($"Main thread error: {ex.Message}");
            }
        }

        private static JObject GetAdvice(JObject @params)
        {
            lock (_stateLock)
            {
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["adviceId"] = _latestAdviceId,
                    ["message"] = _latestAdvice,
                    ["source"] = _latestAdviceSource,
                    ["tick"] = _latestAdviceTick
                });
            }
        }

        private static JObject GetAdviceHistory(JObject @params)
        {
            int limit = @params?["limit"]?.Value<int>() ?? 50;
            limit = Math.Max(1, Math.Min(limit, MaxHistoryEntries));
            lock (_stateLock)
            {
                var items = _adviceHistory
                    .Skip(Math.Max(0, _adviceHistory.Count - limit))
                    .Select(e => new JObject
                    {
                        ["adviceId"] = e.AdviceId,
                        ["message"] = e.Message,
                        ["source"] = e.Source,
                        ["tick"] = e.Tick,
                        ["timestamp"] = e.Timestamp.ToString("o")
                    })
                    .ToArray();
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["entries"] = new JArray(items),
                    ["total"] = _adviceHistory.Count
                });
            }
        }

        internal static string LatestAdviceForUi()
        {
            lock (_stateLock) return _latestAdvice;
        }

        internal static List<AdviceEntry> AdviceHistoryForUi()
        {
            lock (_stateLock) return _adviceHistory.ToList();
        }

        private static JObject RecordFeedback(JObject @params)
        {
            string? adviceId = @params?["adviceId"]?.ToString();
            string? rating = @params?["rating"]?.ToString();
            if (string.IsNullOrWhiteSpace(adviceId) || string.IsNullOrWhiteSpace(rating))
                return RpcRegistry.ErrorResponse("Missing 'adviceId' or 'rating' parameter");
            if (adviceId.Length > 128)
                return RpcRegistry.ErrorResponse("adviceId is too long");
            if (rating != "helpful" && rating != "harmful" && rating != "neutral")
                return RpcRegistry.ErrorResponse($"Invalid rating: {rating}. Must be helpful, harmful, or neutral");
            lock (_stateLock)
                _feedback[adviceId] = rating;
            return RpcRegistry.SuccessResponse(new JObject { ["recorded"] = true });
        }

        private static JObject GetFeedback(JObject @params)
        {
            string? adviceId = @params?["adviceId"]?.ToString();
            if (string.IsNullOrWhiteSpace(adviceId))
                return RpcRegistry.ErrorResponse("Missing 'adviceId' parameter");
            lock (_stateLock)
            {
                _feedback.TryGetValue(adviceId, out string? rating);
                return RpcRegistry.SuccessResponse(new JObject { ["rating"] = rating ?? "none" });
            }
        }
    }
}