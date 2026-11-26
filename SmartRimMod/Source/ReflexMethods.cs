using System;
using Newtonsoft.Json.Linq;
using RimWorld;
using Verse;

namespace SmartRimMod
{
    public static class ReflexMethods
    {
        public static void Register()
        {
            RpcRegistry.Register("reflex.alert", PushAlert);
            RpcRegistry.Register("reflex.status", GetStatus);
        }

        private static JObject PushAlert(JObject @params)
        {
            string message = @params?["message"]?.ToString();
            string alertType = @params?["type"]?.ToString() ?? "warning";
            string correlationId = @params?["correlationId"]?.ToString() ?? Guid.NewGuid().ToString().Substring(0, 8);

            if (string.IsNullOrEmpty(message))
            {
                return RpcRegistry.ErrorResponse("Missing 'message' parameter");
            }

            SmartRimMod.EnqueueMainThreadAction(() =>
            {
                switch (alertType.ToLower())
                {
                    case "error":
                        Messages.Message($"[SmartRim Reflex] {message}", MessageTypeDefOf.RejectInput);
                        break;
                    case "warning":
                        Messages.Message($"[SmartRim Reflex] {message}", MessageTypeDefOf.CautionInput);
                        break;
                    default:
                        Messages.Message($"[SmartRim Reflex] {message}", MessageTypeDefOf.TaskCompletion);
                        break;
                }
            });

            return RpcRegistry.SuccessResponse(new JObject
            {
                ["pushed"] = true,
                ["correlationId"] = correlationId,
            });
        }

        private static JObject GetStatus(JObject @params)
        {
            return RpcRegistry.SuccessResponse(new JObject
            {
                ["reflexEnabled"] = false,
                ["killSwitch"] = true,
                ["dryRun"] = true,
                ["fullAutoPlanExecutionEnabled"] = false,
            });
        }
    }
}