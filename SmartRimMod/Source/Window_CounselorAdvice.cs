using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;
using Verse;

namespace SmartRimMod
{
    public class Window_CounselorAdvice : Window
    {
        private Vector2 _scrollPosition = Vector2.zero;
        private bool _autoScroll = true;
        private bool _scrollToBottomPending;
        private int _lastSeenCount;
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

        private float WindowTransparency => SmartRimModClass.Settings?.WindowTransparency ?? 0.5f;

        public override Vector2 InitialSize => new Vector2(700f, 500f);

        public Window_CounselorAdvice()
        {
            doCloseX = true;
            draggable = true;
            resizeable = true;
            preventCameraMotion = false;
            absorbInputAroundWindow = false;
            closeOnClickedOutside = false;
            closeOnAccept = false;
            closeOnCancel = true;
            optionalTitle = "SmartRim Counselor Advice";
        }

        public static void OpenWindow()
        {
            var existing = Find.WindowStack?.WindowOfType<Window_CounselorAdvice>();
            if (existing != null)
            {
                // Bring to front by re-adding: simplest is to do nothing, it's already open
                return;
            }
            Find.WindowStack?.Add(new Window_CounselorAdvice());
        }

        public static void ToggleWindow()
        {
            var existing = Find.WindowStack?.WindowOfType<Window_CounselorAdvice>();
            if (existing != null)
            {
                existing.Close();
            }
            else
            {
                OpenWindow();
            }
        }

        internal void NotifyNewAdvice()
        {
            _scrollToBottomPending = true;
        }

        public override void DoWindowContents(Rect inRect)
        {
            DrawTransparentBackground(inRect);

            float y = inRect.y;
            float padding = 6f;

            // Header row
            Rect headerRect = new Rect(inRect.x + padding, y, inRect.width - padding * 2f, 28f);
            DrawHeader(headerRect);
            y += 34f;

            // Advice list
            Rect listRect = new Rect(inRect.x + padding, y, inRect.width - padding * 2f, inRect.height - (y - inRect.y) - padding);
            DrawAdviceList(listRect);
        }

        private void DrawTransparentBackground(Rect rect)
        {
            Color bgColor = new Color(0.08f, 0.08f, 0.1f, 1f - WindowTransparency);
            GUI.color = bgColor;
            GUI.DrawTexture(rect, WhiteTexture);
            GUI.color = Color.white;

            Color borderColor = new Color(0.2f, 0.2f, 0.25f, 1f - WindowTransparency * 0.5f);
            GUI.color = borderColor;
            Widgets.DrawBox(rect, 1, WhiteTexture);
            GUI.color = Color.white;
        }

        private void DrawHeader(Rect rect)
        {
            List<CounselorMethods.AdviceEntry> history = CounselorMethods.AdviceHistoryForUi();
            Text.Font = GameFont.Small;
            GUI.color = Color.white;

            float buttonWidth = 90f;
            float gap = 6f;
            Rect countRect = new Rect(rect.x, rect.y, rect.width - (buttonWidth * 2 + gap * 2), 24f);
            Widgets.Label(countRect, $"Counselor Advice ({history.Count}) — continuous feed");

            Rect autoScrollRect = new Rect(rect.xMax - buttonWidth * 2 - gap, rect.y, buttonWidth, 24f);
            string autoLabel = _autoScroll ? "Auto-scroll: ON" : "Auto-scroll: OFF";
            GUI.color = _autoScroll ? new Color(0.3f, 0.7f, 0.3f, 0.9f) : new Color(0.4f, 0.4f, 0.4f, 0.9f);
            if (Widgets.ButtonText(autoScrollRect, autoLabel))
                _autoScroll = !_autoScroll;

            GUI.color = new Color(0.5f, 0.3f, 0.3f, 0.9f);
            Rect closeRect = new Rect(rect.xMax - buttonWidth, rect.y, buttonWidth, 24f);
            if (Widgets.ButtonText(closeRect, "Close"))
                Close();
            GUI.color = Color.white;
        }

        private void DrawAdviceList(Rect rect)
        {
            List<CounselorMethods.AdviceEntry> history = CounselorMethods.AdviceHistoryForUi();

            if (history.Count == 0)
            {
                Text.Font = GameFont.Small;
                GUI.color = Color.gray;
                Widgets.Label(rect, "No advice received yet. Start the sidecar monitor to receive continuous counselor advice.");
                GUI.color = Color.white;
                Text.Font = GameFont.Small;
                return;
            }

            // Calculate content height
            float contentWidth = rect.width - 16f;
            float totalHeight = 0f;
            Text.Font = GameFont.Tiny;
            for (int i = 0; i < history.Count; i++)
            {
                totalHeight += GetEntryHeight(history[i], contentWidth) + 6f;
            }
            Text.Font = GameFont.Small;

            Rect viewRect = new Rect(0f, 0f, contentWidth, Mathf.Max(totalHeight, rect.height));

            // Auto-scroll to bottom when new advice arrives
            if (_autoScroll && (_scrollToBottomPending || history.Count != _lastSeenCount))
            {
                _scrollPosition.y = Mathf.Max(0f, totalHeight - rect.height);
                _scrollToBottomPending = false;
            }
            _lastSeenCount = history.Count;

            Widgets.BeginScrollView(rect, ref _scrollPosition, viewRect);

            float curY = 0f;
            for (int i = 0; i < history.Count; i++)
            {
                var entry = history[i];
                float entryHeight = GetEntryHeight(entry, contentWidth);
                Rect entryRect = new Rect(0f, curY, contentWidth, entryHeight);
                DrawAdviceEntry(entryRect, entry, i);
                curY += entryHeight + 6f;
            }

            Widgets.EndScrollView();
        }

        private float GetEntryHeight(CounselorMethods.AdviceEntry entry, float width)
        {
            Text.Font = GameFont.Tiny;
            float msgHeight = Text.CalcHeight(entry.Message ?? "", width - 16f);
            Text.Font = GameFont.Small;
            return Mathf.Max(44f, 22f + msgHeight + 8f);
        }

        private void DrawAdviceEntry(Rect rect, CounselorMethods.AdviceEntry entry, int index)
        {
            // Background
            Color bg = index % 2 == 0 ? new Color(0.12f, 0.12f, 0.15f, 0.85f) : new Color(0.10f, 0.10f, 0.13f, 0.85f);
            GUI.color = bg;
            GUI.DrawTexture(rect, WhiteTexture);
            GUI.color = Color.white;

            // Source color accent
            Color accent = GetSourceColor(entry.Source);
            Rect accentBar = new Rect(rect.x, rect.y, 3f, rect.height);
            GUI.color = accent;
            GUI.DrawTexture(accentBar, WhiteTexture);
            GUI.color = Color.white;

            float x = rect.x + 8f;
            float innerWidth = rect.width - 16f;

            // Meta line: time, tick, source
            Text.Font = GameFont.Tiny;
            GUI.color = Color.gray;
            string timeStr = entry.Timestamp.ToString("HH:mm:ss");
            string meta = $"{timeStr}  |  tick {entry.Tick}  |  {entry.Source}";
            Widgets.Label(new Rect(x, rect.y + 3f, innerWidth, 18f), meta);

            // Message
            GUI.color = Color.white;
            float msgHeight = Text.CalcHeight(entry.Message ?? "", innerWidth);
            Widgets.Label(new Rect(x, rect.y + 20f, innerWidth, msgHeight), entry.Message ?? "");
            GUI.color = Color.white;
            Text.Font = GameFont.Small;
        }

        private static Color GetSourceColor(string source)
        {
            string s = (source ?? "").ToLowerInvariant();
            if (s.Contains("alert") || s.Contains("warning")) return new Color(1f, 0.6f, 0.2f);
            if (s.Contains("planner") || s.Contains("task")) return new Color(0.4f, 0.7f, 1f);
            if (s.Contains("reflex")) return new Color(1f, 0.4f, 0.4f);
            if (s.Contains("daily")) return new Color(0.6f, 0.9f, 0.6f);
            return new Color(0.3f, 0.8f, 0.5f); // counselor default
        }
    }
}