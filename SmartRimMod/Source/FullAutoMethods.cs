using System;
using Newtonsoft.Json.Linq;

namespace SmartRimMod
{
    public static class FullAutoMethods
    {
        private static readonly object _lock = new object();
        private static int _actionsToday;
        private static int _actionsSinceHumanInput;
        private static DateTime _lastHumanAction = DateTime.MinValue;
        private static DateTime _lastResetDate = DateTime.MinValue;
        private const int MaxActionsPerDay = 50;
        private const int MaxActionsWithoutHuman = 10;
        private const int MaxPlanActions = 30;

        public static void Register()
        {
            RpcRegistry.Register("counselor.execute_plan", ExecutePlan);
            RpcRegistry.Register("counselor.soft_limits", GetSoftLimits);
            RpcRegistry.Register("counselor.reset_human_input", ResetHumanInput);
        }

        private static JObject ExecutePlan(JObject @params)
        {
            // Arbitrary LLM-selected tool execution is deliberately disabled
            // until a reviewed allowlist and per-tool argument validator exist.
            return RpcRegistry.ErrorResponse(
                "Full-auto plan execution is disabled: no reviewed action dispatcher is configured");
        }

        internal static bool TryReserve(int count)
        {
            if (count <= 0 || count > MaxPlanActions) return false;
            lock (_lock)
            {
                EnsureDailyReset();
                if (_actionsToday + count > MaxActionsPerDay) return false;
                if (_actionsSinceHumanInput + count > MaxActionsWithoutHuman) return false;
                if (HumanDeferralActive()) return false;
                _actionsToday += count;
                _actionsSinceHumanInput += count;
                return true;
            }
        }

        private static JObject GetSoftLimits(JObject @params)
        {
            lock (_lock)
            {
                EnsureDailyReset();
                return RpcRegistry.SuccessResponse(new JObject
                {
                    ["actionsToday"] = _actionsToday,
                    ["maxActionsPerDay"] = MaxActionsPerDay,
                    ["actionsSinceHumanInput"] = _actionsSinceHumanInput,
                    ["maxActionsWithoutHuman"] = MaxActionsWithoutHuman,
                    ["lastHumanAction"] = _lastHumanAction.ToString("o"),
                    ["humanDeferralActive"] = HumanDeferralActive(),
                    ["planExecutionEnabled"] = false
                });
            }
        }

        private static JObject ResetHumanInput(JObject @params)
        {
            return RpcRegistry.ErrorResponse(
                "Human input is recorded from RimWorld UI events and cannot be reset over HTTP");
        }

        public static void RecordHumanAction()
        {
            lock (_lock)
            {
                _lastHumanAction = DateTime.Now;
                _actionsSinceHumanInput = 0;
            }
        }

        public static void ResetDailyCounters()
        {
            lock (_lock)
            {
                EnsureDailyReset();
                _actionsToday = 0;
            }
        }

        private static void EnsureDailyReset()
        {
            DateTime today = DateTime.Now.Date;
            if (_lastResetDate != today)
            {
                _lastResetDate = today;
                _actionsToday = 0;
            }
        }

        private static bool HumanDeferralActive()
        {
            return _lastHumanAction != DateTime.MinValue &&
                   (DateTime.Now - _lastHumanAction).TotalSeconds < 60;
        }
    }
}
