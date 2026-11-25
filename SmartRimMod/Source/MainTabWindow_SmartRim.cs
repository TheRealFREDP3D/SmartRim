using System;
using System.Collections.Generic;
using System.Linq;
using RimWorld;
using UnityEngine;
using Verse;

namespace SmartRimMod
{
    public class MainTabWindow_SmartRim : MainTabWindow
    {
        private string _lastAdvice = "";
        private string _connectionStatus = "connecting";
        private DateTime _lastStatusCheck = DateTime.MinValue;

        public override void PreOpen()
        {
            base.PreOpen();
            CheckConnectionStatus();
        }

        public override void DoWindowContents(Rect rect)
        {
            var listing = new Listing_Standard();
            listing.Begin(rect);

            // Header
            listing.Label("SmartRim Counselor");
            listing.GapLine();

            // Connection Status
            DrawConnectionStatus(listing);
            listing.GapLine();

            // Mode Selector
            DrawModeSelector(listing);
            listing.GapLine();

            // Colonist Summary
            DrawColonistSummary(listing);
            listing.GapLine();

            // Advice Area
            DrawAdviceArea(listing);

            listing.End();
        }

        private void DrawConnectionStatus(Listing_Standard listing)
        {
            // Check status every 5 seconds
            if ((DateTime.Now - _lastStatusCheck).TotalSeconds > 5)
            {
                CheckConnectionStatus();
            }

            Rect rect = listing.GetRect(30f);
            string statusText = _connectionStatus switch
            {
                "connected" => "● Connected",
                "disconnected" => "○ Disconnected",
                _ => "◐ Connecting..."
            };
            Color statusColor = _connectionStatus switch
            {
                "connected" => Color.green,
                "disconnected" => Color.red,
                _ => Color.yellow
            };

            GUI.color = statusColor;
            Widgets.Label(rect, statusText);
            GUI.color = Color.white;

            if (_connectionStatus != "connected")
            {
                if (Widgets.ButtonText(new Rect(rect.xMax - 100, rect.y, 90, 30), "Retry"))
                {
                    CheckConnectionStatus();
                }
            }
        }

        private void CheckConnectionStatus()
        {
            _lastStatusCheck = DateTime.Now;
            try
            {
                // Check heartbeat (no MainThreadQueue dependency)
                var request = (System.Net.HttpWebRequest)System.Net.WebRequest.Create("http://localhost:8788/");
                request.Method = "POST";
                request.ContentType = "application/json";
                request.Timeout = 2000;
                string json = "{\"jsonrpc\":\"2.0\",\"method\":\"mod.heartbeat\",\"params\":{},\"id\":1}";
                byte[] data = System.Text.Encoding.UTF8.GetBytes(json);
                request.ContentLength = data.Length;
                using (var stream = request.GetRequestStream())
                {
                    stream.Write(data, 0, data.Length);
                }
                using (var response = (System.Net.HttpWebResponse)request.GetResponse())
                {
                    _connectionStatus = response.StatusCode == System.Net.HttpStatusCode.OK ? "connected" : "disconnected";
                }

                // Fetch latest advice if connected
                if (_connectionStatus == "connected")
                {
                    var adviceRequest = (System.Net.HttpWebRequest)System.Net.WebRequest.Create("http://localhost:8788/");
                    adviceRequest.Method = "POST";
                    adviceRequest.ContentType = "application/json";
                    adviceRequest.Timeout = 2000;
                    string adviceJson = "{\"jsonrpc\":\"2.0\",\"method\":\"counselor.advice.get\",\"params\":{},\"id\":2}";
                    byte[] adviceData = System.Text.Encoding.UTF8.GetBytes(adviceJson);
                    adviceRequest.ContentLength = adviceData.Length;
                    using (var stream = adviceRequest.GetRequestStream())
                    {
                        stream.Write(adviceData, 0, adviceData.Length);
                    }
                    using (var response = (System.Net.HttpWebResponse)adviceRequest.GetResponse())
                    using (var reader = new System.IO.StreamReader(response.GetResponseStream()))
                    {
                        string respText = reader.ReadToEnd();
                        // Simple parse: extract message field
                        if (respText.Contains("\"message\""))
                        {
                            int idx = respText.IndexOf("\"message\"");
                            int start = respText.IndexOf("\"", idx + 10) + 1;
                            int end = respText.IndexOf("\"", start);
                            if (start > 0 && end > start)
                            {
                                _lastAdvice = respText.Substring(start, end - start);
                            }
                        }
                    }
                }
            }
            catch
            {
                _connectionStatus = "disconnected";
            }
        }

        private void DrawModeSelector(Listing_Standard listing)
        {
            listing.Label("Counselor Mode");
            Map map = Find.CurrentMap;
            if (map == null) return;

            string currentMode = SmartRimModClass.Settings.GetCounselorMode(map);

            Rect rect = listing.GetRect(30f);
            float buttonWidth = (rect.width - 20f) / 3f;

            string[] modes = { "off", "counselor", "full_auto" };
            string[] labels = { "Off", "Counselor", "Full-Auto" };

            for (int i = 0; i < 3; i++)
            {
                Rect btnRect = new Rect(rect.x + i * (buttonWidth + 10), rect.y, buttonWidth, 30f);
                bool isActive = currentMode == modes[i];
                GUI.color = isActive ? Color.green : Color.white;

                if (Widgets.ButtonText(btnRect, labels[i]))
                {
                    if (!isActive)
                    {
                        SetCounselorMode(modes[i]);
                    }
                }
            }
            GUI.color = Color.white;
        }

        private void SetCounselorMode(string mode)
        {
            try
            {
                var request = (System.Net.HttpWebRequest)System.Net.WebRequest.Create("http://localhost:8788/");
                request.Method = "POST";
                request.ContentType = "application/json";
                request.Timeout = 5000;
                string json = $"{{\"jsonrpc\":\"2.0\",\"method\":\"counselor.mode.set\",\"params\":{{\"mode\":\"{mode}\"}},\"id\":1}}";
                byte[] data = System.Text.Encoding.UTF8.GetBytes(json);
                request.ContentLength = data.Length;
                using (var stream = request.GetRequestStream())
                {
                    stream.Write(data, 0, data.Length);
                }
                using (var response = (System.Net.HttpWebResponse)request.GetResponse())
                {
                    if (response.StatusCode == System.Net.HttpStatusCode.OK)
                    {
                        Messages.Message($"SmartRim: Mode changed to {mode}", MessageTypeDefOf.TaskCompletion);
                    }
                }
            }
            catch (Exception ex)
            {
                Messages.Message($"SmartRim: Failed to set mode: {ex.Message}", MessageTypeDefOf.RejectInput);
            }
        }

        private void DrawColonistSummary(Listing_Standard listing)
        {
            Map map = Find.CurrentMap;
            if (map == null) return;

            var colonists = map.mapPawns.FreeColonistsSpawned.ToList();
            if (colonists.Count == 0) return;

            listing.Label($"Colonists: {colonists.Count}");

            float avgMood = colonists.Average(p => p.needs?.mood?.CurLevel ?? 0.5f);
            int downed = colonists.Count(p => p.Downed);
            int sick = colonists.Count(p => p.health?.hediffSet?.hediffs?.Any(h => h.Visible && h.def.isBad) == true);

            Rect rect = listing.GetRect(20f);
            Widgets.Label(rect, $"Avg Mood: {avgMood:P0}  |  Downed: {downed}  |  Sick: {sick}");
        }

        private void DrawAdviceArea(Listing_Standard listing)
        {
            listing.Label("Latest Advice");

            Rect rect = listing.GetRect(150f);
            Widgets.DrawBoxSolid(rect, new Color(0.1f, 0.1f, 0.1f, 0.5f));

            string adviceText = GetLatestAdvice();
            if (string.IsNullOrEmpty(adviceText))
            {
                adviceText = _connectionStatus == "connected"
                    ? "Waiting for counselor advice..."
                    : "Connect to sidecar to receive advice.";
            }

            Text.Font = GameFont.Tiny;
            Widgets.Label(new Rect(rect.x + 5, rect.y + 5, rect.width - 10, rect.height - 10), adviceText);
            Text.Font = GameFont.Small;
        }

        private string GetLatestAdvice()
        {
            return _lastAdvice;
        }

        internal void SetAdvice(string advice)
        {
            _lastAdvice = advice;
        }
    }
}