using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using RimWorld;
using Verse;

namespace SmartRimMod
{
    public static class FullAutoMethods
    {
        private static int _actionsToday = 0;
        private static int _actionsSinceHumanInput = 0;
        private static DateTime _lastHumanAction = DateTime.MinValue;
        private static readonly int MAX_ACTIONS_PER_DAY = 50;
        private static readonly int MAX_ACTIONS_WITHOUT_HUMAN = 10;

        public static void Register()
        {
            RpcRegistry.Register("counselor.execute_plan", ExecutePlan);
            RpcRegistry.Register("counselor.soft_limits", GetSoftLimits);
            RpcRegistry.Register("counselor.reset_human_input", ResetHumanInput);
        }

        private static JObject ExecutePlan(JObject @params)
        {
            var actions = @params?["actions"] as JArray;
            if (actions == null || actions.Count == 0)
            {
                return RpcRegistry.ErrorResponse("Missing or empty 'actions' parameter");
            }

            if (actions.Count > 30)
            {
                return RpcRegistry.ErrorResponse($"Too many actions: {actions.Count}. Max 30 per plan.");
            }

            // Check soft limits
            if (_actionsToday >= MAX_ACTIONS_PER_DAY)
            {
                return RpcRegistry.ErrorResponse($"Daily action limit reached ({MAX_ACTIONS_PER_DAY}). Wait for next day.");
            }

            if (_actionsSinceHumanInput >= MAX_ACTIONS_WITHOUT_HUMAN)
            {
                return RpcRegistry.ErrorResponse($"Action limit without human input reached ({MAX_ACTIONS_WITHOUT_HUMAN}). Human input required.");
            }

            // Check human action deferral (60s)
            if ((DateTime.Now - _lastHumanAction).TotalSeconds < 60 && _lastHumanAction != DateTime.MinValue)
            {
                return RpcRegistry.ErrorResponse("Human action deferral active. Wait 60s after player input.");
            }

            string correlationId = @params?["correlationId"]?.ToString() ?? Guid.NewGuid().ToString().Substring(0, 8);
            var results = new JArray();

            SmartRimMod.EnqueueMainThreadAction(() =>
            {
                foreach (var action in actions)
                {
                    string tool = action["tool"]?.ToString();
                    var args = action["arguments"] as JObject;
                    Log.Message($"[SmartRim FullAuto] Executing: {tool} (corr: {correlationId})");
                    _actionsToday++;
                    _actionsSinceHumanInput++;
                }
            });

            return RpcRegistry.SuccessResponse(new JObject
            {
                ["correlationId"] = correlationId,
                ["actionsQueued"] = actions.Count,
                ["status"] = "queued",
            });
        }

        private static JObject GetSoftLimits(JObject @params)
        {
            return RpcRegistry.SuccessResponse(new JObject
            {
                ["actionsToday"] = _actionsToday,
                ["maxActionsPerDay"] = MAX_ACTIONS_PER_DAY,
                ["actionsSinceHumanInput"] = _actionsSinceHumanInput,
                ["maxActionsWithoutHuman"] = MAX_ACTIONS_WITHOUT_HUMAN,
                ["lastHumanAction"] = _lastHumanAction.ToString("o"),
                ["humanDeferralActive"] = (DateTime.Now - _lastHumanAction).TotalSeconds < 60 && _lastHumanAction != DateTime.MinValue,
            });
        }

        private static JObject ResetHumanInput(JObject @params)
        {
            _lastHumanAction = DateTime.Now;
            _actionsSinceHumanInput = 0;
            return RpcRegistry.SuccessResponse(new JObject { ["reset"] = true });
        }

        public static void RecordHumanAction()
        {
            _lastHumanAction = DateTime.Now;
            _actionsSinceHumanInput = 0;
        }

        public static void ResetDailyCounters()
        {
            _actionsToday = 0;
        }
    }
}