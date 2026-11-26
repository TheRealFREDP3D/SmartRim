using System;
using System.Linq;
using Newtonsoft.Json.Linq;
using RimWorld;
using UnityEngine;
using Verse;

namespace SmartRimMod
{
    public class MainTabWindow_SmartRim : MainTabWindow
    {
        private string _lastAdvice = "";
        private string _connectionStatus = "disconnected";

        public override void PreOpen()
        {
            base.PreOpen();
            RefreshLocalState();
        }

        public override void DoWindowContents(Rect rect)
        {
            var listing = new Listing_Standard();
            listing.Begin(rect);

            listing.Label("SmartRim Counselor");
            listing.GapLine();
            DrawConnectionStatus(listing);
            listing.GapLine();
            DrawModeSelector(listing);
            listing.GapLine();
            DrawColonistSummary(listing);
            listing.GapLine();
            DrawAdviceArea(listing);

            listing.End();
        }

        private void RefreshLocalState()
        {
            _connectionStatus = SmartRimMod.IsRunning ? "connected" : "disconnected";
            _lastAdvice = CounselorMethods.LatestAdviceForUi();
        }

        private void DrawConnectionStatus(Listing_Standard listing)
        {
            RefreshLocalState();
            Rect rect = listing.GetRect(30f);
            string statusText = _connectionStatus == "connected" ? "● Connected" : "○ Disconnected";
            Color statusColor = _connectionStatus == "connected" ? Color.green : Color.red;

            GUI.color = statusColor;
            Widgets.Label(rect, statusText);
            GUI.color = Color.white;

            if (_connectionStatus != "connected" &&
                Widgets.ButtonText(new Rect(rect.xMax - 100f, rect.y, 90f, 30f), "Retry"))
            {
                SmartRimMod.ConfigureServer();
                RefreshLocalState();
            }
        }

        private void DrawModeSelector(Listing_Standard listing)
        {
            listing.Label("Counselor Mode");
            Map? map = Find.CurrentMap;
            if (map == null) return;
            string currentMode = SmartRimModClass.Settings.GetCounselorMode(map);

            Rect rect = listing.GetRect(30f);
            float buttonWidth = (rect.width - 20f) / 3f;
            string[] modes = { "off", "counselor", "full_auto" };
            string[] labels = { "Off", "Counselor", "Full-Auto (advisory)" };

            for (int i = 0; i < 3; i++)
            {
                Rect button = new Rect(rect.x + i * (buttonWidth + 10f), rect.y, buttonWidth, 30f);
                bool active = currentMode == modes[i];
                GUI.color = active ? Color.green : Color.white;
                if (Widgets.ButtonText(button, labels[i]) && !active)
                    SetCounselorMode(modes[i]);
            }
            GUI.color = Color.white;
        }

        private void SetCounselorMode(string mode)
        {
            FullAutoMethods.RecordHumanAction();
            JObject result = CounselorMethods.SetModeOnGameThread(mode);
            if (result["ok"]?.Value<bool>() == true)
                Messages.Message($"SmartRim: Mode changed to {mode}", MessageTypeDefOf.TaskCompletion);
            else
                Messages.Message($"SmartRim: Failed to set mode: {result["error"]}", MessageTypeDefOf.RejectInput);
            RefreshLocalState();
        }

        private void DrawColonistSummary(Listing_Standard listing)
        {
            Map? map = Find.CurrentMap;
            if (map == null) return;
            var colonists = map.mapPawns.FreeColonistsSpawned.ToList();
            if (colonists.Count == 0) return;

            listing.Label($"Colonists: {colonists.Count}");
            float averageMood = colonists.Average(p => p.needs?.mood?.CurLevel ?? 0.5f);
            int downed = colonists.Count(p => p.Downed);
            int sick = colonists.Count(p => p.health?.hediffSet?.hediffs?.Any(h => h.Visible && h.def.isBad) == true);
            Rect rect = listing.GetRect(20f);
            Widgets.Label(rect, $"Avg Mood: {averageMood:P0}  |  Downed: {downed}  |  Sick: {sick}");
        }

        private void DrawAdviceArea(Listing_Standard listing)
        {
            listing.Label("Latest Advice");
            Rect rect = listing.GetRect(150f);
            Widgets.DrawBoxSolid(rect, new Color(0.1f, 0.1f, 0.1f, 0.5f));

            string advice = CounselorMethods.LatestAdviceForUi();
            if (string.IsNullOrEmpty(advice))
                advice = _connectionStatus == "connected"
                    ? "Waiting for counselor advice..."
                    : "Start the HTTP server to receive advice.";

            Text.Font = GameFont.Tiny;
            Widgets.Label(new Rect(rect.x + 5f, rect.y + 5f, rect.width - 10f, rect.height - 10f), advice);
            Text.Font = GameFont.Small;
        }

        internal void SetAdvice(string advice)
        {
            _lastAdvice = advice;
        }
    }
}
