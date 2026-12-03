using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Newtonsoft.Json.Linq;
using RimWorld;
using UnityEngine;
using Verse;
using Verse.AI;

namespace SmartRimMod
{
    public class MainTabWindow_SmartRim : MainTabWindow
    {
        private enum Tab { Overview, Colonists, Alerts, Resources, Research, Defense, History, Tasks }

        private Tab _currentTab = Tab.Overview;
        private string _lastAdvice = "";
        private string _connectionStatus = "disconnected";
        private Vector2 _scrollPosition = Vector2.zero;
        private Vector2 _tabScrollPosition = Vector2.zero;
        private long _lastDataRefreshTick = 0;
        private JObject _cachedSummary = null;
        private JObject _cachedPawns = null;
        private JObject _cachedAlerts = null;
        private JObject _cachedResources = null;
        private JObject _cachedResearch = null;
        private JObject _cachedPower = null;

        // Shared 1x1 white texture for colored rects
        private static Texture2D _whiteTexture;
        private static Texture2D WhiteTexture
        {
            get
            {
                if (_whiteTexture == null)
                {
                    _whiteTexture = new Texture2D(1, 1);
                    _whiteTexture.SetPixel(0, 0, Color.white);
                    _whiteTexture.Apply();
                }
                return _whiteTexture;
            }
        }

        // Window transparency (0 = opaque, 1 = fully transparent)
        private float WindowTransparency => SmartRimModClass.Settings?.WindowTransparency ?? 0.5f;

        // Window size (MainTabWindow uses fixed size, but we can set initial via constructor if needed)
        // Note: MainTabWindow doesn't support resizeable by default

        public MainTabWindow_SmartRim()
        {
            resizeable = true;
            draggable = true;
            doCloseX = true;
            preventCameraMotion = false;
            Log.Message("[SmartRim] MainTabWindow_SmartRim constructor called");
        }

        public override void PreOpen()
        {
            Log.Message("[SmartRim] MainTabWindow_SmartRim.PreOpen() called");
            base.PreOpen();
            RefreshLocalState();
        }

        public override void DoWindowContents(Rect rect)
        {
            // Draw transparent background first
            DrawTransparentBackground(rect);

            const float headerHeight = 30f;
            const float gapHeight = 6f;
            const float tabsHeight = 48f; // 32f button + 16f for horizontal scrollbar

            Rect headerRect = new Rect(rect.x, rect.y, rect.width, headerHeight);
            DrawHeader(headerRect);

            // Scrollable tabs
            Rect tabsRect = new Rect(rect.x, rect.y + headerHeight + gapHeight, rect.width, tabsHeight);
            DrawScrollableTabs(tabsRect);

            float contentY = rect.y + headerHeight + gapHeight + tabsHeight + gapHeight;
            float contentHeight = rect.height - (contentY - rect.y) - 10f;
            if (contentHeight < 50f) contentHeight = 50f;
            Rect contentRect = new Rect(rect.x, contentY, rect.width, contentHeight);

            DrawTabContent(contentRect);
        }

        private void DrawTransparentBackground(Rect rect)
        {
            // Draw semi-transparent background
            Color bgColor = new Color(0.08f, 0.08f, 0.1f, 1f - WindowTransparency);
            GUI.color = bgColor;
            GUI.DrawTexture(rect, WhiteTexture);
            GUI.color = Color.white;

            // Draw border
            Color borderColor = new Color(0.2f, 0.2f, 0.25f, 1f - WindowTransparency * 0.5f);
            GUI.color = borderColor;
            Widgets.DrawBox(rect, 1, WhiteTexture);
            GUI.color = Color.white;
        }

        private void DrawHeader(Rect rect)
        {
            try
            {
                RefreshLocalState();
                float modeWidth = Mathf.Min(rect.width * 0.35f, 320f);
                float adviceBtnWidth = 110f;
                float gap = 6f;
                float leftWidth = rect.width - modeWidth - adviceBtnWidth - gap * 2f;
                if (leftWidth < 150f) leftWidth = 150f;

                Rect leftRect = new Rect(rect.x, rect.y, leftWidth, rect.height);
                string statusText = _connectionStatus == "connected" ? "● Connected" : "○ Disconnected";
                Color statusColor = _connectionStatus == "connected" ? Color.green : Color.red;
                GUI.color = statusColor;
                Text.Font = GameFont.Medium;
                Widgets.Label(leftRect, $"SmartRim  {statusText}");
                GUI.color = Color.white;
                Text.Font = GameFont.Small;

                float tasksBtnWidth = 92f;
                Rect adviceBtnRect = new Rect(rect.x + leftWidth + gap, rect.y + 2f, adviceBtnWidth, 24f);
                GUI.color = new Color(0.2f, 0.5f, 0.7f, 0.9f);
                if (Widgets.ButtonText(adviceBtnRect, "Advice Log"))
                    Window_CounselorAdvice.ToggleWindow();
                GUI.color = Color.white;

                Rect tasksBtnRect = new Rect(rect.x + leftWidth + adviceBtnWidth + gap * 2f, rect.y + 2f, tasksBtnWidth, 24f);
                GUI.color = new Color(0.75f, 0.45f, 0.1f, 0.9f);
                if (Widgets.ButtonText(tasksBtnRect, "Task Alerts"))
                    Window_CounselorTasks.ToggleWindow();
                GUI.color = Color.white;

                Rect rightRect = new Rect(rect.x + leftWidth + adviceBtnWidth + tasksBtnWidth + gap * 3f, rect.y, rect.width - leftWidth - adviceBtnWidth - tasksBtnWidth - gap * 3f, rect.height);
                DrawCompactModeSelector(rightRect);
            }
            catch (Exception ex)
            {
                Log.Error($"[SmartRim] DrawHeader error: {ex.Message}\n{ex.StackTrace}");
            }
        }

        private void DrawCompactModeSelector(Rect rect)
        {
            Map? map = Find.CurrentMap;
            if (map == null) return;
            string currentMode = SmartRimModClass.Settings.GetCounselorMode(map);
            string[] modes = { "off", "counselor", "full_auto" };
            string[] labels = { "Off", "Counselor", "Full-Auto" };
            float buttonWidth = (rect.width - 10f) / 3f;

            for (int i = 0; i < 3; i++)
            {
                Rect button = new Rect(rect.x + i * (buttonWidth + 5f), rect.y, buttonWidth, 24f);
                bool active = currentMode == modes[i];
                GUI.color = active ? new Color(0.2f, 0.6f, 0.2f, 0.9f) : new Color(0.3f, 0.3f, 0.3f, 0.9f);
                if (Widgets.ButtonText(button, labels[i]) && !active)
                    SetCounselorMode(modes[i]);
            }
            GUI.color = Color.white;
        }

        private void DrawScrollableTabs(Rect rect)
        {
            try
            {
                Tab[] tabs = (Tab[])Enum.GetValues(typeof(Tab));
                string[] tabLabels = { "Overview", "Colonists", "Alerts", "Resources", "Research", "Defense", "History", "Tasks" };
                
                // Calculate total width needed for all tabs
                float minTabWidth = 100f;
                float maxTabWidth = 160f;
                float buttonHeight = 32f;
                float tabWidth = Mathf.Clamp(rect.width / tabs.Length, minTabWidth, maxTabWidth);
                float totalTabsWidth = tabs.Length * tabWidth + (tabs.Length - 1) * 4f;

                // If tabs don't fit, use scroll view (leave 16f for horizontal scrollbar)
                if (totalTabsWidth > rect.width)
                {
                    Rect viewRect = new Rect(0f, 0f, totalTabsWidth, buttonHeight);
                    Widgets.BeginScrollView(rect, ref _tabScrollPosition, viewRect);
                    
                    for (int i = 0; i < tabs.Length; i++)
                    {
                        Rect tabRect = new Rect(i * (tabWidth + 4f), 0f, tabWidth, buttonHeight);
                        bool active = _currentTab == tabs[i];
                        GUI.color = active ? new Color(0.25f, 0.5f, 0.25f, 0.9f) : new Color(0.2f, 0.2f, 0.2f, 0.9f);
                        if (Widgets.ButtonText(tabRect, tabLabels[i]) && !active)
                            _currentTab = tabs[i];
                    }
                    GUI.color = Color.white;
                    Widgets.EndScrollView();
                }
                else
                {
                    // All tabs fit, draw normally
                    float startX = rect.x + (rect.width - totalTabsWidth) * 0.5f;
                    for (int i = 0; i < tabs.Length; i++)
                    {
                        Rect tabRect = new Rect(startX + i * (tabWidth + 4f), rect.y, tabWidth, buttonHeight);
                        bool active = _currentTab == tabs[i];
                        GUI.color = active ? new Color(0.25f, 0.5f, 0.25f, 0.9f) : new Color(0.2f, 0.2f, 0.2f, 0.9f);
                        if (Widgets.ButtonText(tabRect, tabLabels[i]) && !active)
                            _currentTab = tabs[i];
                    }
                    GUI.color = Color.white;
                }
                Log.Message("[SmartRim] DrawScrollableTabs completed");
            }
            catch (Exception ex)
            {
                Log.Error($"[SmartRim] DrawScrollableTabs error: {ex.Message}\n{ex.StackTrace}");
            }
        }

        private void DrawTabContent(Rect rect)
        {
            try
            {
                Log.Message($"[SmartRim] DrawTabContent rect: {rect}, currentTab: {_currentTab}");
                
                // Content background
                Color contentBg = new Color(0.1f, 0.1f, 0.12f, 0.9f);
                GUI.color = contentBg;
                GUI.DrawTexture(rect, WhiteTexture);
                GUI.color = Color.white;

                Rect inner = rect.ContractedBy(6f);
                switch (_currentTab)
                {
                    case Tab.Overview: DrawOverview(inner); break;
                    case Tab.Colonists: DrawColonists(inner); break;
                    case Tab.Alerts: DrawAlerts(inner); break;
                    case Tab.Resources: DrawResources(inner); break;
                    case Tab.Research: DrawResearch(inner); break;
                    case Tab.Defense: DrawDefense(inner); break;
                    case Tab.History: DrawHistory(inner); break;
                    case Tab.Tasks: DrawTasks(inner); break;
                }
                Log.Message("[SmartRim] DrawTabContent completed");
            }
            catch (Exception ex)
            {
                Log.Error($"[SmartRim] DrawTabContent error: {ex.Message}\n{ex.StackTrace}");
            }
        }

        private void DrawOverview(Rect rect)
        {
            try
            {
                EnsureSummary();
                float y = rect.y;

                if (_cachedSummary != null)
                {
                    var colonists = _cachedSummary["colonists"] as JObject;
                    var resources = _cachedSummary["resources"] as JObject;

                    // Title
                    Text.Font = GameFont.Medium;
                    Rect titleRect = new Rect(rect.x, y, rect.width, 30f);
                    Widgets.Label(titleRect, "Colony Overview");
                    y += 34f;

                    // Metrics row
                    Text.Font = GameFont.Small;
                    float boxWidth = (rect.width - 20f) / 6f;
                    float boxHeight = 44f;
                    DrawMetricBox(new Rect(rect.x, y, boxWidth, boxHeight), "Colonists", colonists?["total"]?.ToString() ?? "?", GetResourceColor((int?)colonists?["total"], 1, 3));
                    DrawMetricBox(new Rect(rect.x + boxWidth + 4f, y, boxWidth, boxHeight), "Downed", colonists?["downed"]?.ToString() ?? "0", colonists?["downed"]?.ToString() == "0" ? Color.green : Color.red);
                    DrawMetricBox(new Rect(rect.x + (boxWidth + 4f) * 2, y, boxWidth, boxHeight), "Avg Mood", colonists?["avgMood"] != null ? $"{(float)colonists["avgMood"]:P0}" : "?", GetMoodColor((float?)colonists?["avgMood"]));
                    DrawMetricBox(new Rect(rect.x + (boxWidth + 4f) * 3, y, boxWidth, boxHeight), "Food", resources?["food"]?.ToString() ?? "?", GetResourceColor((int?)resources?["food"], 20, 50));
                    DrawMetricBox(new Rect(rect.x + (boxWidth + 4f) * 4, y, boxWidth, boxHeight), "Medicine", resources?["medicine"]?.ToString() ?? "?", GetResourceColor((int?)resources?["medicine"], 5, 15));
                    DrawMetricBox(new Rect(rect.x + (boxWidth + 4f) * 5, y, boxWidth, boxHeight), "Silver", resources?["silver"]?.ToString() ?? "?", Color.white);
                    y += boxHeight + 8f;

                    // Threats & biome
                    int threats = _cachedSummary["threats"]?.Value<int>() ?? 0;
                    string biome = _cachedSummary["biome"]?.ToString() ?? "?";
                    string storyteller = _cachedSummary["storyteller"]?.ToString() ?? "?";
                    Rect infoRect = new Rect(rect.x, y, rect.width, 22f);
                    Widgets.Label(infoRect, $"Threats: {threats}  |  Biome: {biome}  |  Storyteller: {storyteller}");
                    y += 26f;

                    // Latest advice
                    Rect labelRect = new Rect(rect.x, y, rect.width, 22f);
                    Widgets.Label(labelRect, "Latest Advice");
                    y += 24f;

                    float adviceHeight = Mathf.Max(90f, rect.height - (y - rect.y) - 4f);
                    Rect adviceRect = new Rect(rect.x, y, rect.width, adviceHeight);
                    DrawRectFast(adviceRect, new Color(0.1f, 0.1f, 0.1f, 0.5f));
                    string advice = _lastAdvice;
                    if (string.IsNullOrEmpty(advice))
                        advice = _connectionStatus == "connected" ? "Waiting for counselor advice..." : "Start the sidecar to receive advice.";
                    advice = advice.Replace(" | ", "\n• ").Trim();
                    if (!advice.StartsWith("• ") && advice.Contains("\n• "))
                        advice = "• " + advice;
                    Text.Font = GameFont.Small;
                    Widgets.Label(new Rect(adviceRect.x + 8f, adviceRect.y + 8f, adviceRect.width - 16f, adviceRect.height - 16f), advice);
                    Text.Font = GameFont.Small;
                }
                else
                {
                    Rect loadRect = new Rect(rect.x, y, rect.width, 22f);
                    Widgets.Label(loadRect, "Loading colony data...");
                }
            }
            catch (Exception ex)
            {
                Log.Error($"[SmartRim] DrawOverview error: {ex.Message}\n{ex.StackTrace}");
            }
        }

        private void DrawColonists(Rect rect)
        {
            try
            {
                EnsurePawns();

                if (_cachedPawns != null && _cachedPawns["pawns"] is JArray pawnsArray)
                {
                    // Title
                    Text.Font = GameFont.Medium;
                    Rect titleRect = new Rect(rect.x, rect.y, rect.width, 30f);
                    Widgets.Label(titleRect, $"Colonists ({pawnsArray.Count})");
                    float y = rect.y + 34f;

                    // Scrollable area
                    float contentHeight = pawnsArray.Count * 110f;
                    Rect viewRect = new Rect(0f, 0f, rect.width - 16f, contentHeight);
                    Rect scrollRect = new Rect(rect.x, y, rect.width, rect.height - y + rect.y);

                    Widgets.BeginScrollView(scrollRect, ref _scrollPosition, viewRect);
                    float py = 0f;

                    foreach (JObject pawn in pawnsArray)
                    {
                        Rect pawnRect = new Rect(0f, py, rect.width - 16f, 100f);
                        DrawPawnCard(pawnRect, pawn);
                        py += 104f;
                    }
                    Widgets.EndScrollView();
                }
                else
                {
                    Rect loadRect = new Rect(rect.x, rect.y, rect.width, 22f);
                    Widgets.Label(loadRect, "Loading pawn data...");
                }
            }
            catch (Exception ex)
            {
                Log.Error($"[SmartRim] DrawColonists error: {ex.Message}\n{ex.StackTrace}");
            }
        }

        private void DrawPawnCard(Rect rect, JObject pawn)
        {
            try
            {
                DrawRectFast(rect, new Color(0.12f, 0.12f, 0.15f));
                GUI.color = new Color(0.25f, 0.25f, 0.3f, 0.9f);
                Widgets.DrawBox(rect, 1, WhiteTexture);
                GUI.color = Color.white;

                float x = rect.x + 5f;
                float y = rect.y + 5f;
                float colWidth = (rect.width - 20f) / 3f;

                string name = pawn["name"]?.ToString() ?? pawn["ThingID"]?.ToString() ?? "Unknown";
                bool downed = pawn["downed"]?.Value<bool>() == true;
                bool drafted = pawn["drafted"]?.Value<bool>() == true;
                string job = pawn["job"]?.ToString() ?? "idle";
                float health = pawn["health"]?.Value<float>() ?? 1f;
                float mood = pawn["mood"]?.Value<float>() ?? 0.5f;
                float rest = pawn["rest"]?.Value<float>() ?? 1f;
                float hunger = pawn["hunger"]?.Value<float>() ?? 1f;

                GUI.color = downed ? Color.red : (drafted ? Color.yellow : Color.white);
                Text.Font = GameFont.Small;
                Widgets.Label(new Rect(x, y, colWidth * 2, 22f), $"{name}  {(downed ? "DOWNED" : drafted ? "DRAFTED" : "")}");
                GUI.color = Color.white;

                y += 24f;

                DrawNeedBar(new Rect(x, y, colWidth, 16f), "Health", health, Color.red);
                DrawNeedBar(new Rect(x + colWidth + 4f, y, colWidth, 16f), "Mood", mood, GetMoodColor(mood));
                DrawNeedBar(new Rect(x + (colWidth + 4f) * 2, y, colWidth, 16f), "Rest", rest, Color.blue);

                y += 20f;
                DrawNeedBar(new Rect(x, y, colWidth, 16f), "Hunger", hunger, Color.green);
                if (pawn["topSkills"] is JArray topSkills && topSkills.Count > 0)
                {
                    string skills = string.Join(", ", topSkills.Select(s => s.ToString()));
                    Widgets.Label(new Rect(x + colWidth + 4f, y, colWidth * 2, 16f), $"Skills: {skills}");
                }

                y += 20f;
                Text.Font = GameFont.Tiny;
                Widgets.Label(new Rect(x, y, rect.width - 10f, 16f), $"Job: {job}  |  Pos: ({pawn["x"]}, {pawn["z"]})  |  Age: {pawn["age"]}");
                Text.Font = GameFont.Small;
            }
            catch (Exception ex)
            {
                Log.Error($"[SmartRim] DrawPawnCard error: {ex.Message}\n{ex.StackTrace}");
            }
        }

        private void DrawNeedBar(Rect rect, string label, float value, Color color)
        {
            DrawRectFast(rect, new Color(0.1f, 0.1f, 0.1f));
            Rect fillRect = rect.ContractedBy(2f);
            fillRect.width = Mathf.Max(0, fillRect.width * value);
            GUI.color = color;
            DrawRectFast(fillRect, color);
            GUI.color = Color.white;
            Text.Anchor = TextAnchor.MiddleCenter;
            Widgets.Label(rect, $"{label}: {value:P0}");
            Text.Anchor = TextAnchor.UpperLeft;
        }

        private void DrawAlerts(Rect rect)
        {
            try
            {
                EnsureAlerts();

                if (_cachedAlerts != null && _cachedAlerts["activeAlerts"] is JArray alertsArray)
                {
                    Text.Font = GameFont.Medium;
                    Rect titleRect = new Rect(rect.x, rect.y, rect.width, 30f);
                    Widgets.Label(titleRect, $"Active Alerts ({alertsArray.Count})");
                    float y = rect.y + 34f;

                    float contentHeight = alertsArray.Count * 34f;
                    Rect viewRect = new Rect(0f, 0f, rect.width - 16f, contentHeight);
                    Rect scrollRect = new Rect(rect.x, y, rect.width, rect.height - y + rect.y);

                    Widgets.BeginScrollView(scrollRect, ref _scrollPosition, viewRect);
                    float py = 0f;

                    foreach (JObject alert in alertsArray)
                    {
                        Rect alertRect = new Rect(0f, py, rect.width - 16f, 30f);
                        DrawAlertRow(alertRect, alert);
                        py += 32f;
                    }
                    Widgets.EndScrollView();
                }
                else
                {
                    Rect loadRect = new Rect(rect.x, rect.y, rect.width, 22f);
                    Widgets.Label(loadRect, "Loading alerts...");
                }
            }
            catch (Exception ex)
            {
                Log.Error($"[SmartRim] DrawAlerts error: {ex.Message}\n{ex.StackTrace}");
            }
        }

        private void DrawAlertRow(Rect rect, JObject alert)
        {
            string label = alert["label"]?.ToString() ?? "Unknown";
            string priority = alert["priority"]?.ToString() ?? "Low";

            Color typeColor = priority switch
            {
                "High" => Color.red,
                "Critical" => new Color(1f, 0.3f, 0.3f),
                "Medium" => Color.yellow,
                "Low" => new Color(0.7f, 0.7f, 1f),
                _ => Color.white
            };

            DrawRectFast(rect, new Color(0.12f, 0.12f, 0.15f));
            DrawRectOutline(rect, typeColor * 0.5f);

            bool isActive = TaskMethods.IsAlertTaskActive(label);
            float btnW = 78f;
            Rect btnRect = new Rect(rect.xMax - btnW - 4f, rect.y + 3f, btnW, rect.height - 6f);
            Rect textRect = new Rect(rect.x + 4f, rect.y + 2f, rect.width - btnW - 12f, rect.height - 4f);

            GUI.color = typeColor;
            Text.Font = GameFont.Small;
            Widgets.Label(textRect, $"{label} [{priority}]");

            if (isActive)
            {
                GUI.color = new Color(0.25f, 0.6f, 0.25f, 0.9f);
                Widgets.ButtonText(btnRect, "Active");
            }
            else
            {
                GUI.color = new Color(0.8f, 0.45f, 0.15f, 0.95f);
                if (Widgets.ButtonText(btnRect, "Activate"))
                {
                    TaskMethods.ActivateAlertTaskRpc(label, priority);
                }
            }
            GUI.color = Color.white;
            Text.Font = GameFont.Small;
        }

        private void DrawResources(Rect rect)
        {
            try
            {
                EnsureResources();

                if (_cachedResources != null && _cachedResources["resources"] is JArray resourcesArray)
                {
                    Text.Font = GameFont.Medium;
                    Rect titleRect = new Rect(rect.x, rect.y, rect.width, 30f);
                    Widgets.Label(titleRect, "Resources");
                    float y = rect.y + 34f;

                    var important = new HashSet<string> { "steel", "plasteel", "wood", "component", "advanced component", "gold", "silver", "uranium", "neutroamine",
                        "medicine", "herbal medicine", "glitterworld medicine",
                        "cloth", "devilstrand", "hyperweave", "synthread",
                        "rice", "corn", "potatoes", "berries", "hay",
                        "packaged survival meal", "simple meal", "fine meal", "lavish meal", "pemmican", "kibble", "nutrient paste meal",
                        "thrumbofur", "megaspider leather", "heavy fur", "lightleather", "plainleather", "patchleather" };

                    var filtered = resourcesArray.Where(r =>
                    {
                        string lbl = (r["label"]?.ToString() ?? "").ToLower();
                        int count = r["count"]?.Value<int>() ?? 0;
                        return count > 0 && (important.Contains(lbl) || count > 100);
                    }).OrderByDescending(r => important.Contains((r["label"]?.ToString() ?? "").ToLower()) ? 0 : 1)
                      .ThenByDescending(r => r["count"]?.Value<int>() ?? 0)
                      .Take(25).ToList();

                    float contentHeight = filtered.Count * 24f;
                    Rect viewRect = new Rect(0f, 0f, rect.width - 16f, contentHeight);
                    Rect scrollRect = new Rect(rect.x, y, rect.width, rect.height - y + rect.y);

                    Widgets.BeginScrollView(scrollRect, ref _scrollPosition, viewRect);
                    float py = 0f;

                    foreach (JObject res in filtered)
                    {
                        Rect resRect = new Rect(0f, py, rect.width - 16f, 22f);
                        DrawResourceRow(resRect, res);
                        py += 24f;
                    }
                    Widgets.EndScrollView();
                }
                else
                {
                    Rect loadRect = new Rect(rect.x, rect.y, rect.width, 22f);
                    Widgets.Label(loadRect, "Loading resources...");
                }
            }
            catch (Exception ex)
            {
                Log.Error($"[SmartRim] DrawResources error: {ex.Message}\n{ex.StackTrace}");
            }
        }

        private void DrawResourceRow(Rect rect, JObject res)
        {
            string label = res["label"]?.ToString() ?? "Unknown";
            int count = res["count"]?.Value<int>() ?? 0;

            Color rowColor = label.ToLower() switch
            {
                var l when l.Contains("medicine") => new Color(0.2f, 0.6f, 1f),
                var l when l.Contains("meal") || l.Contains("pemmican") || l.Contains("kibble") || l.Contains("paste") => new Color(0.2f, 0.8f, 0.3f),
                var l when l.Contains("steel") || l.Contains("plasteel") || l.Contains("component") => new Color(0.7f, 0.7f, 0.8f),
                var l when l.Contains("gold") || l.Contains("silver") || l.Contains("uranium") => new Color(1f, 0.8f, 0.2f),
                var l when l.Contains("cloth") || l.Contains("devilstrand") || l.Contains("hyperweave") || l.Contains("synthread") || l.Contains("leather") || l.Contains("fur") => new Color(0.8f, 0.5f, 0.9f),
                var l when l.Contains("rice") || l.Contains("corn") || l.Contains("potato") || l.Contains("berry") || l.Contains("hay") => new Color(0.4f, 0.8f, 0.4f),
                _ => new Color(0.6f, 0.6f, 0.6f)
            };

            DrawRectFast(rect, new Color(0.1f, 0.1f, 0.12f));
            Rect nameRect = new Rect(rect.x + 5f, rect.y, rect.width - 60f, rect.height);
            Rect countRect = new Rect(rect.xMax - 55f, rect.y, 50f, rect.height);
            Widgets.Label(nameRect, label);
            GUI.color = rowColor;
            Widgets.Label(countRect, count.ToString("N0"));
            GUI.color = Color.white;
        }

        private void DrawResearch(Rect rect)
        {
            try
            {
                EnsureResearch();

                if (_cachedResearch != null)
                {
                    var current = _cachedResearch["current"] as JObject;
                    var available = _cachedResearch["available"] as JArray;

                    Text.Font = GameFont.Medium;
                    Rect titleRect = new Rect(rect.x, rect.y, rect.width, 30f);
                    Widgets.Label(titleRect, "Research");
                    float y = rect.y + 34f;

                    if (current != null)
                    {
                        string label = current["label"]?.ToString() ?? current["defName"]?.ToString() ?? "?";
                        float progress = current["progressPercent"]?.Value<float>() ?? 0f;
                        bool canStart = current["canStartNow"]?.Value<bool>() ?? false;
                        float cost = current["cost"]?.Value<float>() ?? 0f;
                        string techLevel = current["techLevel"]?.ToString() ?? "";

                        Text.Font = GameFont.Small;
                        Rect labelRect = new Rect(rect.x, y, rect.width, 22f);
                        Widgets.Label(labelRect, $"Current: {label} ({techLevel})");
                        y += 24f;

                        Rect barRect = new Rect(rect.x, y, rect.width, 20f);
                        DrawRectFast(barRect, new Color(0.1f, 0.1f, 0.1f));
                        Rect fillRect = barRect.ContractedBy(2f);
                        fillRect.width = Mathf.Max(0, fillRect.width * (progress / 100f));
                        GUI.color = new Color(0.2f, 0.5f, 0.9f);
                        DrawRectFast(fillRect, new Color(0.2f, 0.5f, 0.9f));
                        GUI.color = Color.white;
                        Text.Anchor = TextAnchor.MiddleCenter;
                        Widgets.Label(barRect, $"{progress:F1}%  /  {cost:N0} pts");
                        Text.Anchor = TextAnchor.UpperLeft;
                        y += 28f;
                    }
                    else
                    {
                        Text.Font = GameFont.Small;
                        Rect labelRect = new Rect(rect.x, y, rect.width, 22f);
                        Widgets.Label(labelRect, "No active research project");
                        y += 30f;
                    }

                    Text.Font = GameFont.Small;
                    Rect availLabel = new Rect(rect.x, y, rect.width, 22f);
                    Widgets.Label(availLabel, $"Available Projects ({(available?.Count ?? 0)})");
                    y += 24f;

                    if (available != null)
                    {
                        float contentHeight = available.Count * 28f;
                        Rect viewRect = new Rect(0f, 0f, rect.width - 16f, contentHeight);
                        Rect scrollRect = new Rect(rect.x, y, rect.width, rect.height - y + rect.y);

                        Widgets.BeginScrollView(scrollRect, ref _scrollPosition, viewRect);
                        float py = 0f;

                        foreach (JObject proj in available)
                        {
                            Rect projRect = new Rect(0f, py, rect.width - 16f, 24f);
                            DrawResearchProjectRow(projRect, proj);
                            py += 26f;
                        }
                        Widgets.EndScrollView();
                    }
                }
                else
                {
                    Rect loadRect = new Rect(rect.x, rect.y, rect.width, 22f);
                    Widgets.Label(loadRect, "Loading research...");
                }
            }
            catch (Exception ex)
            {
                Log.Error($"[SmartRim] DrawResearch error: {ex.Message}\n{ex.StackTrace}");
            }
        }

        private void DrawResearchProjectRow(Rect rect, JObject proj)
        {
            string label = proj["label"]?.ToString() ?? proj["defName"]?.ToString() ?? "?";
            float progress = proj["progressPercent"]?.Value<float>() ?? 0f;
            float cost = proj["cost"]?.Value<float>() ?? 0f;
            bool canStart = proj["canStartNow"]?.Value<bool>() ?? false;
            bool finished = proj["finished"]?.Value<bool>() ?? false;
            string techLevel = proj["techLevel"]?.ToString() ?? "";

            DrawRectFast(rect, new Color(0.12f, 0.12f, 0.15f));
            if (finished) DrawRectOutline(rect, Color.green);

            Rect nameRect = new Rect(rect.x + 5f, rect.y, rect.width - 120f, rect.height);
            Rect progRect = new Rect(rect.xMax - 115f, rect.y + 2f, 110f, rect.height - 4f);

            GUI.color = canStart ? Color.white : Color.gray;
            Widgets.Label(nameRect, $"{label} ({techLevel})");
            GUI.color = Color.white;

            DrawRectFast(progRect, new Color(0.1f, 0.1f, 0.1f));
            Rect fillRect = progRect.ContractedBy(1f);
            fillRect.width = Mathf.Max(0, fillRect.width * (progress / 100f));
            GUI.color = canStart ? new Color(0.2f, 0.5f, 0.9f) : new Color(0.3f, 0.3f, 0.3f);
            DrawRectFast(fillRect, canStart ? new Color(0.2f, 0.5f, 0.9f) : new Color(0.3f, 0.3f, 0.3f));
            GUI.color = Color.white;
            Text.Anchor = TextAnchor.MiddleCenter;
            Widgets.Label(progRect, $"{progress:F1}%");
            Text.Anchor = TextAnchor.UpperLeft;
        }

        private void DrawDefense(Rect rect)
        {
            try
            {
                EnsureSummary();
                EnsurePower();

                Text.Font = GameFont.Medium;
                Rect titleRect = new Rect(rect.x, rect.y, rect.width, 30f);
                Widgets.Label(titleRect, "Defense & Power");
                float y = rect.y + 34f;

                int threats = _cachedSummary?["threats"]?.Value<int>() ?? 0;
                Text.Font = GameFont.Small;
                Rect threatRect = new Rect(rect.x, y, rect.width, 22f);
                Widgets.Label(threatRect, $"Hostile Threats: {threats}");
                y += 26f;

                if (_cachedPower != null)
                {
                    float stored = _cachedPower["storedEnergy"]?.Value<float>() ?? 0f;
                    float produced = _cachedPower["produced"]?.Value<float>() ?? 0f;
                    float consumed = _cachedPower["consumed"]?.Value<float>() ?? 0f;
                    float current = _cachedPower["current"]?.Value<float>() ?? 0f;
                    int batteries = 0;
                    if (_cachedPower["grids"] is JArray grids)
                    {
                        foreach (JObject grid in grids)
                            batteries += grid["batteryCount"]?.Value<int>() ?? 0;
                    }

                    float pct = Mathf.Clamp01(stored / 10000f);
                    Rect powerRect = new Rect(rect.x, y, rect.width, 22f);
                    Widgets.Label(powerRect, $"Power: {stored:N0} Wd stored  |  Net: {current:+0;-0;0} Wd/tick  |  Gen: {produced:N0} W  |  Load: {consumed:N0} W  |  Batteries: {batteries}");
                    y += 26f;

                    Rect barRect = new Rect(rect.x, y, rect.width, 16f);
                    DrawRectFast(barRect, new Color(0.1f, 0.1f, 0.1f));
                    Rect fillRect = barRect.ContractedBy(2f);
                    fillRect.width = Mathf.Max(0, fillRect.width * pct);
                    GUI.color = pct > 0.2f ? new Color(0.2f, 0.7f, 0.3f) : Color.red;
                    DrawRectFast(fillRect, pct > 0.2f ? new Color(0.2f, 0.7f, 0.3f) : Color.red);
                    GUI.color = Color.white;
                    y += 24f;
                }

                Text.Font = GameFont.Small;
                Rect defLabel = new Rect(rect.x, y, rect.width, 22f);
                Widgets.Label(defLabel, "Defense Structures:");
                y += 22f;
                Rect defNote = new Rect(rect.x, y, rect.width, 22f);
                Widgets.Label(defNote, "  (Detail data available via state.things / state.map queries)");
            }
            catch (Exception ex)
            {
                Log.Error($"[SmartRim] DrawDefense error: {ex.Message}\n{ex.StackTrace}");
            }
        }

        private void DrawHistory(Rect rect)
        {
            try
            {
                Text.Font = GameFont.Medium;
                Rect titleRect = new Rect(rect.x, rect.y, rect.width - 160f, 30f);
                Widgets.Label(titleRect, "Advice History");

                GUI.color = new Color(0.2f, 0.5f, 0.7f, 0.9f);
                Rect openBtn = new Rect(rect.xMax - 150f, rect.y, 150f, 28f);
                if (Widgets.ButtonText(openBtn, "Open Advice Window"))
                    Window_CounselorAdvice.OpenWindow();
                GUI.color = Color.white;

                float y = rect.y + 34f;

                var history = CounselorMethods.AdviceHistoryForUi();
                if (history.Count == 0)
                {
                    Text.Font = GameFont.Small;
                    GUI.color = Color.gray;
                    Widgets.Label(new Rect(rect.x, y, rect.width, 40f),
                        "No advice recorded yet. Connect sidecar to receive advice.\nThe independent Advice Window shows a continuous live feed.");
                    GUI.color = Color.white;
                    Text.Font = GameFont.Small;
                    return;
                }

                Text.Font = GameFont.Tiny;
                GUI.color = Color.gray;
                Widgets.Label(new Rect(rect.x, y, rect.width, 18f),
                    $"Showing last {Math.Min(history.Count, 20)} of {history.Count} entries. Open the Advice Window for the continuous feed.");
                GUI.color = Color.white;
                y += 22f;

                var recent = history.Skip(Math.Max(0, history.Count - 20)).ToList();
                float contentHeight = 0f;
                Text.Font = GameFont.Tiny;
                for (int i = 0; i < recent.Count; i++)
                    contentHeight += Mathf.Max(36f, Text.CalcHeight(recent[i].Message ?? "", rect.width - 30f) + 22f) + 4f;
                Text.Font = GameFont.Small;

                Rect outRect = new Rect(rect.x, y, rect.width, rect.height - (y - rect.y));
                Rect viewRect = new Rect(0f, 0f, rect.width - 16f, contentHeight);
                Widgets.BeginScrollView(outRect, ref _scrollPosition, viewRect);

                float curY = 0f;
                for (int i = recent.Count - 1; i >= 0; i--) // newest first
                {
                    var entry = recent[i];
                    Text.Font = GameFont.Tiny;
                    float msgH = Text.CalcHeight(entry.Message ?? "", viewRect.width - 14f);
                    float rowH = Mathf.Max(36f, msgH + 22f);
                    Rect row = new Rect(0f, curY, viewRect.width, rowH);
                    DrawRectFast(row, new Color(0.11f, 0.11f, 0.14f, 0.8f));
                    GUI.color = Color.gray;
                    Widgets.Label(new Rect(4f, curY + 2f, viewRect.width - 8f, 16f),
                        $"{entry.Timestamp:HH:mm:ss}  tick {entry.Tick}  [{entry.Source}]");
                    GUI.color = Color.white;
                    Widgets.Label(new Rect(4f, curY + 18f, viewRect.width - 8f, msgH), entry.Message ?? "");
                    curY += rowH + 4f;
                }

                Widgets.EndScrollView();
                GUI.color = Color.white;
                Text.Font = GameFont.Small;
            }
            catch (Exception ex)
            {
                Log.Error($"[SmartRim] DrawHistory error: {ex.Message}\n{ex.StackTrace}");
            }
        }

        private void DrawTasks(Rect rect)
        {
            try
            {
                var tasks = TaskMethods.TasksForUi();
                string planText = TaskMethods.PlanTextForUi();
                long lastTick = TaskMethods.LastUpdateTickForUi();

                Text.Font = GameFont.Medium;
                Rect titleRect = new Rect(rect.x, rect.y, rect.width, 30f);
                int open = tasks.Count(t => !t.Done);
                int done = tasks.Count(t => t.Done);
                Widgets.Label(titleRect, $"Task Board ({open} open, {done} done)");
                float y = rect.y + 34f;

                // Plan text summary
                if (!string.IsNullOrWhiteSpace(planText))
                {
                    Text.Font = GameFont.Tiny;
                    float planHeight = Mathf.Min(48f, Text.CalcHeight(planText, rect.width - 10f) + 8f);
                    Rect planRect = new Rect(rect.x, y, rect.width, planHeight);
                    DrawRectFast(planRect, new Color(0.12f, 0.16f, 0.12f, 0.6f));
                    Widgets.Label(new Rect(planRect.x + 5f, planRect.y + 4f, planRect.width - 10f, planRect.height - 8f), planText);
                    y += planHeight + 6f;
                }

                Text.Font = GameFont.Tiny;
                GUI.color = Color.gray;
                string tickInfo = lastTick > 0 ? $"Last update tick: {lastTick}" : "No task updates received yet";
                Widgets.Label(new Rect(rect.x, y, rect.width, 18f), tickInfo);
                GUI.color = Color.white;
                y += 20f;

                if (tasks.Count == 0)
                {
                    Text.Font = GameFont.Small;
                    GUI.color = Color.gray;
                    Widgets.Label(new Rect(rect.x, y, rect.width, 40f),
                        "No tasks on the board.\nStart the monitor with TASK_BOARD=1 or use mod_monitor to push tasks.");
                    GUI.color = Color.white;
                    Text.Font = GameFont.Small;
                    return;
                }

                // Scrollable task list
                float rowHeight = 52f;
                float contentHeight = tasks.Count * (rowHeight + 4f);
                Rect outRect = new Rect(rect.x, y, rect.width, rect.height - (y - rect.y));
                Rect viewRect = new Rect(0f, 0f, rect.width - 16f, contentHeight);

                Widgets.BeginScrollView(outRect, ref _scrollPosition, viewRect);
                float curY = 0f;
                for (int i = 0; i < tasks.Count; i++)
                {
                    DrawTaskRow(new Rect(0f, curY, viewRect.width, rowHeight), tasks[i]);
                    curY += rowHeight + 4f;
                }
                Widgets.EndScrollView();

                Text.Font = GameFont.Small;
                GUI.color = Color.white;
            }
            catch (Exception ex)
            {
                Log.Error($"[SmartRim] DrawTasks error: {ex.Message}\n{ex.StackTrace}");
            }
        }

        private void DrawTaskRow(Rect rect, TaskMethods.TaskEntry task)
        {
            bool isActive = string.Equals(task.State, "active", StringComparison.OrdinalIgnoreCase);
            bool isCandidate = string.Equals(task.State, "candidate", StringComparison.OrdinalIgnoreCase);
            Color bg = task.Done ? new Color(0.10f, 0.14f, 0.10f, 0.8f)
                : isActive ? new Color(0.28f, 0.10f, 0.10f, 0.85f)
                : isCandidate ? new Color(0.28f, 0.24f, 0.08f, 0.85f)
                : new Color(0.13f, 0.13f, 0.16f, 0.85f);
            DrawRectFast(rect, bg);

            Color tierColor = isActive ? new Color(1f, 0.25f, 0.25f)
                : isCandidate ? new Color(1f, 0.85f, 0.2f)
                : GetTierColor(task.Tier);
            Rect accent = new Rect(rect.x, rect.y, 4f, rect.height);
            DrawRectFast(accent, tierColor);

            float x = rect.x + 10f;
            float w = rect.width - 14f;

            // Title + status
            Text.Font = GameFont.Small;
            GUI.color = task.Done ? Color.gray : Color.white;
            string statusMark = task.Done ? "[done]"
                : isActive ? "[RED]"
                : isCandidate ? "[YELLOW]"
                : $"[{task.Tier}]";
            string title = $"{statusMark} {task.Title}";
            Widgets.Label(new Rect(x, rect.y + 4f, w - 170f, 22f), title);

            if (isCandidate || isActive)
            {
                float btnW = 72f;
                float right = rect.xMax - 8f;
                if (isCandidate)
                {
                    Rect rejectRect = new Rect(right - btnW, rect.y + 4f, btnW, 22f);
                    right -= btnW + 4f;
                    Rect acceptRect = new Rect(right - btnW, rect.y + 4f, btnW, 22f);
                    GUI.color = new Color(0.8f, 0.25f, 0.25f, 0.95f);
                    if (Widgets.ButtonText(rejectRect, "Reject")) TaskMethods.PlayerRejectTaskRpc(task.Id);
                    GUI.color = new Color(0.25f, 0.7f, 0.35f, 0.95f);
                    if (Widgets.ButtonText(acceptRect, "Accept")) TaskMethods.PlayerAcceptTaskRpc(task.Id);
                }
                else if (isActive)
                {
                    Rect dismissRect = new Rect(right - btnW, rect.y + 4f, btnW, 22f);
                    GUI.color = new Color(0.45f, 0.45f, 0.45f, 0.95f);
                    if (Widgets.ButtonText(dismissRect, "Dismiss")) TaskMethods.PlayerDismissTaskRpc(task.Id);
                }
                GUI.color = Color.white;
            }

            // Meta line
            Text.Font = GameFont.Tiny;
            GUI.color = Color.gray;
            string meta = $"{task.Category}";
            if (!string.IsNullOrWhiteSpace(task.State)) meta += $"  |  state: {task.State}";
            if (!string.IsNullOrWhiteSpace(task.Action)) meta += $"  |  action: {task.Action}";
            if (!string.IsNullOrWhiteSpace(task.Source)) meta += $"  |  {task.Source}";
            if (!string.IsNullOrWhiteSpace(task.Evidence))
            {
                string ev = task.Evidence.Length > 80 ? task.Evidence.Substring(0, 77) + "..." : task.Evidence;
                meta += $"  |  {ev}";
            }
            Widgets.Label(new Rect(x, rect.y + 26f, w, 20f), meta);

            GUI.color = Color.white;
            Text.Font = GameFont.Small;
        }

        private static Color GetTierColor(string tier)
        {
            string t = (tier ?? "normal").ToLowerInvariant();
            if (t == "urgent" || t == "critical" || t == "high") return new Color(1f, 0.35f, 0.35f);
            if (t == "medium" || t == "normal") return new Color(1f, 0.8f, 0.3f);
            if (t == "low") return new Color(0.5f, 0.8f, 1f);
            if (t == "resolved" || t == "done") return new Color(0.4f, 0.8f, 0.4f);
            return new Color(0.7f, 0.7f, 0.7f);
        }

        private void DrawMetricBox(Rect rect, string label, string value, Color valueColor)
        {
            DrawRectFast(rect, new Color(0.12f, 0.12f, 0.15f));
            DrawRectOutline(rect, new Color(0.25f, 0.25f, 0.3f));

            Rect labelRect = new Rect(rect.x + 4f, rect.y + 4f, rect.width - 8f, 16f);
            Text.Font = GameFont.Tiny;
            GUI.color = new Color(0.85f, 0.85f, 0.85f);
            Widgets.Label(labelRect, label);

            Rect valueRect = new Rect(rect.x + 4f, rect.y + 22f, rect.width - 8f, Mathf.Max(18f, rect.height - 26f));
            GUI.color = valueColor;
            Text.Font = GameFont.Small;
            Text.Anchor = TextAnchor.MiddleCenter;
            Widgets.Label(valueRect, value);
            Text.Anchor = TextAnchor.UpperLeft;
            GUI.color = Color.white;
        }

        private Color GetMoodColor(float? mood)
        {
            if (!mood.HasValue) return Color.white;
            if (mood < 0.2f) return Color.red;
            if (mood < 0.35f) return Color.yellow;
            if (mood < 0.5f) return new Color(1f, 0.6f, 0f);
            return Color.green;
        }

        private Color GetResourceColor(int? count, int warning, int good)
        {
            if (!count.HasValue) return Color.white;
            if (count < warning) return Color.red;
            if (count < good) return Color.yellow;
            return Color.green;
        }

        private void RefreshLocalState()
        {
            _connectionStatus = SmartRimMod.IsRunning ? "connected" : "disconnected";
            _lastAdvice = CounselorMethods.LatestAdviceForUi();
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

        // Data fetching helpers - direct game state access (running on main thread)
        private void EnsureSummary()
        {
            long currentTick = Find.TickManager.TicksGame;
            if (_cachedSummary != null && currentTick - _lastDataRefreshTick < 500)
                return;

            try
            {
                Map map = Find.CurrentMap;
                if (map != null)
                    _cachedSummary = BuildColonySummary(map);
            }
            catch (Exception ex)
            {
                Log.Error($"[SmartRim] EnsureSummary error: {ex.Message}\n{ex.StackTrace}");
            }
            _lastDataRefreshTick = currentTick;
        }

        private JObject BuildColonySummary(Map map)
        {
            var colonists = map.mapPawns.FreeColonistsSpawned.ToList();
            var downed = colonists.Count(p => p.Downed);
            var dead = colonists.Count(p => p.Dead);

            var food = map.resourceCounter.GetCount(ThingDefOf.MealSimple) +
                       map.resourceCounter.GetCount(ThingDefOf.MealFine) +
                       map.resourceCounter.GetCount(ThingDefOf.Pemmican);

            var medicine = map.resourceCounter.GetCount(ThingDefOf.MedicineIndustrial);

            var threats = map.attackTargetsCache.TargetsHostileToColony.Count;

            var moodAvg = colonists.Count > 0
                ? colonists.Average(p => p.needs?.mood?.CurLevel ?? 0.5f)
                : 0.5f;

            return new JObject
            {
                ["tick"] = Find.TickManager.TicksGame,
                ["date"] = GenDate.DateFullStringAt(Find.TickManager.TicksAbs, Find.WorldGrid.LongLatOf(map.Tile)),
                ["colonists"] = new JObject
                {
                    ["total"] = colonists.Count,
                    ["downed"] = downed,
                    ["dead"] = dead,
                    ["avgMood"] = Math.Round(moodAvg, 2)
                },
                ["resources"] = new JObject
                {
                    ["food"] = food,
                    ["medicine"] = medicine,
                    ["silver"] = map.resourceCounter.GetCount(ThingDefOf.Silver)
                },
                ["threats"] = threats,
                ["biome"] = map.Biome.defName,
                ["tile"] = (int)map.Tile,
                ["storyteller"] = Find.Storyteller?.def?.defName ?? "unknown",
                ["difficulty"] = "unknown"
            };
        }

        private void EnsurePawns()
        {
            long currentTick = Find.TickManager.TicksGame;
            if (_cachedPawns != null && currentTick - _lastDataRefreshTick < 500)
                return;

            try
            {
                Map map = Find.CurrentMap;
                if (map != null)
                    _cachedPawns = BuildPawnsData(map);
            }
            catch (Exception ex)
            {
                Log.Error($"[SmartRim] EnsurePawns error: {ex.Message}\n{ex.StackTrace}");
            }
        }

        private JObject BuildPawnsData(Map map)
        {
            var colonists = map.mapPawns.FreeColonistsSpawned.ToList();
            var pawnsArray = new JArray();

            foreach (var pawn in colonists)
            {
                var topSkills = new JArray();
                var skills = new JObject();
                var pawnObj = new JObject
                {
                    ["id"] = pawn.ThingID,
                    ["ThingID"] = pawn.ThingID,
                    ["name"] = pawn.Name?.ToStringShort ?? pawn.LabelShort,
                    ["age"] = pawn.ageTracker?.AgeBiologicalYears ?? 0,
                    ["health"] = Math.Round(pawn.health?.summaryHealth.SummaryHealthPercent ?? 1f, 2),
                    ["mood"] = Math.Round(pawn.needs?.mood?.CurLevel ?? 0.5f, 2),
                    ["rest"] = Math.Round(pawn.needs?.rest?.CurLevel ?? 1f, 2),
                    ["hunger"] = Math.Round(pawn.needs?.food?.CurLevel ?? 1f, 2),
                    ["drafted"] = pawn.Drafted,
                    ["x"] = pawn.Position.x,
                    ["z"] = pawn.Position.z,
                    ["downed"] = pawn.Downed,
                    ["dead"] = pawn.Dead,
                    ["carrying"] = pawn.carryTracker?.CarriedThing?.def?.defName ?? "nothing",
                    ["job"] = pawn.jobs?.curJob?.def?.defName ?? "idle",
                    ["skills"] = skills,
                    ["topSkills"] = topSkills
                };

                if (pawn.skills != null)
                {
                    foreach (var skill in pawn.skills.skills)
                    {
                        skills[skill.def.defName] = new JObject
                        {
                            ["level"] = skill.Level,
                            ["passion"] = skill.passion.ToString()
                        };
                    }
                    foreach (var skill in pawn.skills.skills
                                 .Where(skill => skill.def != null)
                                 .OrderByDescending(skill => skill.Level)
                                 .ThenByDescending(skill => skill.passion)
                                 .ThenBy(skill => skill.def.defName, StringComparer.Ordinal)
                                 .Take(3))
                    {
                        topSkills.Add($"{skill.def.label} {skill.Level}");
                    }
                }

                pawnsArray.Add(pawnObj);
            }

            return new JObject { ["pawns"] = pawnsArray };
        }

        private void EnsureAlerts()
        {
            long currentTick = Find.TickManager.TicksGame;
            if (_cachedAlerts != null && currentTick - _lastDataRefreshTick < 500)
                return;

            try
            {
                _cachedAlerts = BuildAlertsData();
            }
            catch (Exception ex)
            {
                Log.Error($"[SmartRim] EnsureAlerts error: {ex.Message}\n{ex.StackTrace}");
            }
        }

        private JObject BuildAlertsData()
        {
            var activeLetters = Find.LetterStack?.LettersListForReading ?? new List<Letter>();
            var archived = Find.Archive?.ArchivablesListForReading ?? new List<IArchivable>();

            var active = BuildActiveAlerts();

            return new JObject
            {
                ["loaded"] = true,
                ["tick"] = Find.TickManager.TicksGame,
                ["activeAlerts"] = active,
                ["activeLetters"] = BuildLetters(activeLetters
                    .OrderByDescending(letter => letter.arrivalTick)
                    .ThenByDescending(letter => letter.ID)),
                ["recentLetters"] = BuildLetters(archived.OfType<Letter>()
                    .OrderByDescending(letter => letter.arrivalTick)
                    .ThenByDescending(letter => letter.ID)
                    .Take(20)),
                ["recentMessages"] = BuildMessages(archived.OfType<Message>()
                    .OrderByDescending(message => message.startingTick)
                    .ThenByDescending(message => message.GetUniqueLoadID(), StringComparer.Ordinal)
                    .Take(20))
            };
        }

        private JArray BuildActiveAlerts()
        {
            var result = new JArray();
            AlertsReadout? readout = Find.Alerts;
            if (readout == null) return result;

            var activeAlertsField = AccessTools.Field(typeof(AlertsReadout), "activeAlerts");
            if (activeAlertsField == null)
                return result;

            var active = activeAlertsField.GetValue(readout) as List<Alert>;
            if (active == null)
                return result;

            foreach (var alert in active.Where(alert => alert.Active)
                         .OrderByDescending(alert => alert.Priority)
                         .ThenBy(alert => alert.GetType().Name, StringComparer.Ordinal)
                         .ThenBy(alert => alert.Label, StringComparer.Ordinal))
            {
                result.Add(new JObject
                {
                    ["type"] = alert.GetType().Name,
                    ["label"] = alert.Label,
                    ["priority"] = alert.Priority.ToString(),
                    ["explanation"] = alert.GetExplanation().Resolve(),
                });
            }
            return result;
        }

        private JArray BuildLetters(IEnumerable<Letter> letters)
        {
            var result = new JArray();
            foreach (var letter in letters)
            {
                result.Add(new JObject
                {
                    ["id"] = letter.GetUniqueLoadID(),
                    ["defName"] = letter.def?.defName ?? "unknown",
                    ["label"] = letter.Label.ToString(),
                    ["text"] = ((IArchivable)letter).ArchivedTooltip ?? string.Empty,
                    ["tick"] = letter.arrivalTick,
                });
            }
            return result;
        }

        private JArray BuildMessages(IEnumerable<Message> messages)
        {
            var result = new JArray();
            foreach (var message in messages)
            {
                result.Add(new JObject
                {
                    ["id"] = message.GetUniqueLoadID(),
                    ["defName"] = message.def?.defName ?? "unknown",
                    ["label"] = message.text ?? string.Empty,
                    ["text"] = message.text ?? string.Empty,
                    ["tick"] = message.startingTick,
                });
            }
            return result;
        }

        private void EnsureResources()
        {
            long currentTick = Find.TickManager.TicksGame;
            if (_cachedResources != null && currentTick - _lastDataRefreshTick < 500)
                return;

            try
            {
                Map map = Find.CurrentMap;
                if (map != null)
                    _cachedResources = BuildResourcesData(map);
            }
            catch (Exception ex)
            {
                Log.Error($"[SmartRim] EnsureResources error: {ex.Message}\n{ex.StackTrace}");
            }
        }

        private JObject BuildResourcesData(Map map)
        {
            var resources = new JArray();
            foreach (var entry in map.resourceCounter.AllCountedAmounts
                         .OrderBy(entry => entry.Key.defName, StringComparer.Ordinal))
            {
                resources.Add(new JObject
                {
                    ["defName"] = entry.Key.defName,
                    ["label"] = entry.Key.label,
                    ["count"] = entry.Value,
                });
            }
            return new JObject
            {
                ["loaded"] = true,
                ["resources"] = resources,
                ["wealthTotal"] = Math.Round(map.wealthWatcher.WealthTotal, 2),
            };
        }

        private void EnsureResearch()
        {
            long currentTick = Find.TickManager.TicksGame;
            if (_cachedResearch != null && currentTick - _lastDataRefreshTick < 500)
                return;

            try
            {
                _cachedResearch = BuildResearchData();
            }
            catch (Exception ex)
            {
                Log.Error($"[SmartRim] EnsureResearch error: {ex.Message}\n{ex.StackTrace}");
            }
        }

        private JObject BuildResearchData()
        {
            ResearchProjectDef? current = Find.ResearchManager.GetProject();
            var projects = DefDatabase<ResearchProjectDef>.AllDefsListForReading
                .Where(project => !project.IsFinished && !project.IsHidden)
                .OrderBy(project => project.defName, StringComparer.Ordinal);
            var available = projects.Where(project => project.CanStartNow);
            return new JObject
            {
                ["current"] = current == null ? null : BuildResearchProject(current),
                ["currentDefName"] = current?.defName,
                ["progressPercent"] = current == null
                    ? 0
                    : Math.Round(current.ProgressPercent * 100.0, 1),
                ["available"] = new JArray(available.Select(BuildResearchProject)),
                ["projects"] = new JArray(projects.Select(BuildResearchProject)),
            };
        }

        private JObject BuildResearchProject(ResearchProjectDef project)
        {
            return new JObject
            {
                ["defName"] = project.defName,
                ["label"] = project.LabelCap.ToString(),
                ["cost"] = Math.Round(project.CostApparent, 1),
                ["baseCost"] = Math.Round(project.Cost, 1),
                ["progress"] = Math.Round(Find.ResearchManager.GetProgress(project), 2),
                ["progressPercent"] = Math.Round(project.ProgressPercent * 100.0, 1),
                ["canStartNow"] = project.CanStartNow,
                ["prerequisitesCompleted"] = project.PrerequisitesCompleted,
                ["finished"] = project.IsFinished,
                ["techLevel"] = project.techLevel.ToString(),
            };
        }

        private void EnsurePower()
        {
            long currentTick = Find.TickManager.TicksGame;
            if (_cachedPower != null && currentTick - _lastDataRefreshTick < 500)
                return;

            try
            {
                Map map = Find.CurrentMap;
                if (map != null)
                    _cachedPower = BuildPowerData(map);
            }
            catch (Exception ex)
            {
                Log.Error($"[SmartRim] EnsurePower error: {ex.Message}\n{ex.StackTrace}");
            }
        }

        private JObject BuildPowerData(Map map)
        {
            var values = map.powerNetManager.AllNetsListForReading.Select(net =>
            {
                float requested = net.powerComps.Where(comp => comp.PowerOutput < 0f)
                    .Sum(comp => -comp.PowerOutput);
                float consumed = net.powerComps
                    .Where(comp => comp.PowerOn && comp.PowerOutput < 0f)
                    .Sum(comp => -comp.PowerOutput);
                float produced = net.powerComps
                    .Where(comp => comp.PowerOn && comp.PowerOutput > 0f)
                    .Sum(comp => comp.PowerOutput);
                IntVec3 anchor = GridAnchor(net);
                return new
                {
                    Net = net,
                    Anchor = anchor,
                    Requested = requested,
                    Consumed = consumed,
                    Produced = produced,
                    Current = net.CurrentEnergyGainRate() / CompPower.WattsToWattDaysPerTick,
                    Stored = net.CurrentStoredEnergy(),
                };
            }).OrderBy(value => value.Anchor.x)
                .ThenBy(value => value.Anchor.z)
                .ThenBy(value => value.Net.transmitters
                    .Select(comp => comp.parent.ThingID)
                    .OrderBy(id => id, StringComparer.Ordinal)
                    .FirstOrDefault(), StringComparer.Ordinal)
                .ToList();

            var grids = new JArray();
            for (int index = 0; index < values.Count; index++)
            {
                var value = values[index];
                PowerNet net = value.Net;
                int consumers = net.powerComps.Count(comp => comp.PowerOutput < 0f);
                grids.Add(new JObject
                {
                    ["id"] = index + 1,
                    ["x"] = value.Anchor.x,
                    ["z"] = value.Anchor.z,
                    ["hasPowerSource"] = net.hasPowerSource,
                    ["activePowerSource"] = net.HasActivePowerSource,
                    ["current"] = Math.Round(value.Current, 2),
                    ["requested"] = Math.Round(value.Requested, 2),
                    ["consumed"] = Math.Round(value.Consumed, 2),
                    ["produced"] = Math.Round(value.Produced, 2),
                    ["storedEnergy"] = Math.Round(value.Stored, 2),
                    ["transmitterCount"] = net.transmitters.Count,
                    ["connectorCount"] = net.connectors.Count,
                    ["batteryCount"] = net.batteryComps.Count,
                    ["consumerCount"] = consumers,
                    ["poweredConsumers"] = net.powerComps
                        .Count(comp => comp.PowerOn && comp.PowerOutput < 0f),
                    ["unpoweredConsumers"] = net.powerComps
                        .Count(comp => !comp.PowerOn && comp.PowerOutput < 0f),
                });
            }

            return new JObject
            {
                ["loaded"] = true,
                ["grids"] = grids,
                ["nets"] = (JArray)grids.DeepClone(),
                ["current"] = Math.Round(values.Sum(value => value.Current), 2),
                ["requested"] = Math.Round(values.Sum(value => value.Requested), 2),
                ["consumed"] = Math.Round(values.Sum(value => value.Consumed), 2),
                ["produced"] = Math.Round(values.Sum(value => value.Produced), 2),
                ["storedEnergy"] = Math.Round(values.Sum(value => value.Stored), 2),
            };
        }

        private IntVec3 GridAnchor(PowerNet net)
        {
            if (net.transmitters.Count > 0)
                return net.transmitters.First().parent.Position;
            if (net.connectors.Count > 0)
                return net.connectors.First().parent.Position;
            if (net.batteryComps.Count > 0)
                return net.batteryComps.First().parent.Position;
            if (net.powerComps.Count > 0)
                return net.powerComps.First().parent.Position;
            return IntVec3.Invalid;
        }

        // Helper drawing methods
        private void DrawRectFast(Rect rect, Color color)
        {
            GUI.color = color;
            GUI.DrawTexture(rect, WhiteTexture);
            GUI.color = Color.white;
        }

        private void DrawRectOutline(Rect rect, Color color)
        {
            GUI.color = color;
            // Top
            GUI.DrawTexture(new Rect(rect.x, rect.y, rect.width, 1f), WhiteTexture);
            // Bottom
            GUI.DrawTexture(new Rect(rect.x, rect.yMax - 1f, rect.width, 1f), WhiteTexture);
            // Left
            GUI.DrawTexture(new Rect(rect.x, rect.y, 1f, rect.height), WhiteTexture);
            // Right
            GUI.DrawTexture(new Rect(rect.xMax - 1f, rect.y, 1f, rect.height), WhiteTexture);
            GUI.color = Color.white;
        }

        internal void SetAdvice(string advice)
        {
            _lastAdvice = advice;
        }
    }
}