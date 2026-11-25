using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using RimWorld;
using Verse;

namespace SmartRimMod
{
    public static class CounselorMethods
    {
        private static string _latestAdvice = "";
        private static string _latestAdviceSource = "counselor";
        private static long _latestAdviceTick = 0;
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
            Map map = Find.CurrentMap;
            string mode = SmartRimModClass.Settings.GetCounselorMode(map);
            return RpcRegistry.SuccessResponse(new JObject { ["mode"] = mode });
        }

        private static JObject SetMode(JObject @params)
        {
            string mode = @params?["mode"]?.ToString();
            if (string.IsNullOrEmpty(mode))
            {
                return RpcRegistry.ErrorResponse("Missing 'mode' parameter");
            }

            if (mode != "off" && mode != "counselor" && mode != "full_auto")
            {
                return RpcRegistry.ErrorResponse($"Invalid mode: {mode}. Must be off, counselor, or full_auto");
            }

            Map map = Find.CurrentMap;
            SmartRimModClass.Settings.SetCounselorMode(map, mode);

            Log.Message($"[SmartRim] Counselor mode set to: {mode}");
            return RpcRegistry.SuccessResponse(new JObject { ["mode"] = mode });
        }

        private static JObject PushAdvice(JObject @params)
        {
            string message = @params?["message"]?.ToString();
            string source = @params?["source"]?.ToString() ?? "counselor";
            long tick = @params?["tick"]?.Value<long>() ?? Find.TickManager.TicksGame;

            if (string.IsNullOrEmpty(message))
            {
                return RpcRegistry.ErrorResponse("Missing 'message' parameter");
            }

            _latestAdvice = message;
            _latestAdviceSource = source;
            _latestAdviceTick = tick;

            // Update MainTab if open
            SmartRimMod.EnqueueMainThreadAction(() =>
            {
                var window = Find.WindowStack?.WindowOfType<MainTabWindow_SmartRim>();
                window?.SetAdvice(message);
            });

            return RpcRegistry.SuccessResponse(new JObject { ["pushed"] = true });
        }

        private static JObject GetAdvice(JObject @params)
        {
            return RpcRegistry.SuccessResponse(new JObject
            {
                ["message"] = _latestAdvice,
                ["source"] = _latestAdviceSource,
                ["tick"] = _latestAdviceTick,
            });
        }

        private static JObject RecordFeedback(JObject @params)
        {
            string adviceId = @params?["adviceId"]?.ToString();
            string rating = @params?["rating"]?.ToString();

            if (string.IsNullOrEmpty(adviceId) || string.IsNullOrEmpty(rating))
            {
                return RpcRegistry.ErrorResponse("Missing 'adviceId' or 'rating' parameter");
            }

            if (rating != "helpful" && rating != "harmful" && rating != "neutral")
            {
                return RpcRegistry.ErrorResponse($"Invalid rating: {rating}. Must be helpful, harmful, or neutral");
            }

            _feedback[adviceId] = rating;
            Log.Message($"[SmartRim] Feedback recorded: {adviceId} = {rating}");
            return RpcRegistry.SuccessResponse(new JObject { ["recorded"] = true });
        }

        private static JObject GetFeedback(JObject @params)
        {
            string adviceId = @params?["adviceId"]?.ToString();
            if (string.IsNullOrEmpty(adviceId))
            {
                return RpcRegistry.ErrorResponse("Missing 'adviceId' parameter");
            }

            if (_feedback.TryGetValue(adviceId, out string rating))
            {
                return RpcRegistry.SuccessResponse(new JObject { ["rating"] = rating });
            }
            return RpcRegistry.SuccessResponse(new JObject { ["rating"] = "none" });
        }
    }
}