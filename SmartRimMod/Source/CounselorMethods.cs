using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using RimWorld;
using Verse;

namespace SmartRimMod
{
    public static class CounselorMethods
    {
        private const int MaxMessageLength = 4000;
        private static readonly object _stateLock = new object();
        private static string _latestAdvice = "";
        private static string _latestAdviceSource = "counselor";
        private static long _latestAdviceTick;
        private static readonly Dictionary<string, string> _feedback = new Dictionary<string, string>();

        public static void Register()
        {
            RpcRegistry.Register("counselor.mode.get", GetMode);
            RpcRegistry.Register("counselor.mode.set", SetMode);
            RpcRegistry.Register("counselor.advice.push", PushAdvice);
            RpcRegistry.Register("counselor.advice.get", GetAdvice);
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
            if (string.IsNullOrWhiteSpace(message))
                return RpcRegistry.ErrorResponse("Missing 'message' parameter");
            if (message.Length > MaxMessageLength || source.Length > 128)
                return RpcRegistry.ErrorResponse("Advice message or source is too long");
            try
            {
                var result = MainThreadQueue.Run(() =>
                {
                    long tick = @params?["tick"]?.Value<long>() ?? Find.TickManager.TicksGame;
                    lock (_stateLock)
                    {
                        _latestAdvice = message;
                        _latestAdviceSource = source;
                        _latestAdviceTick = tick;
                    }
                    Find.WindowStack?.WindowOfType<MainTabWindow_SmartRim>()?.SetAdvice(message);
                    return RpcRegistry.SuccessResponse(new JObject { ["pushed"] = true });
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
                    ["message"] = _latestAdvice,
                    ["source"] = _latestAdviceSource,
                    ["tick"] = _latestAdviceTick
                });
            }
        }

        internal static string LatestAdviceForUi()
        {
            lock (_stateLock) return _latestAdvice;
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
