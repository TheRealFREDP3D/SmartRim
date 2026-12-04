using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;
using Verse;

namespace SmartRimMod
{
    public class Window_CounselorTasks : Window
    {
        private Vector2 _scrollPosition = Vector2.zero;
        private bool _autoScroll = true;
        private bool _scrollToBottomPending;
        private int _lastSeenCount;
        private static Texture2D? _whiteTexture;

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

        public override Vector2 InitialSize => new Vector2(460f, 520f);

        public Window_CounselorTasks()
        {
            doCloseX = true;
            draggable = true;
            resizeable = true;
            preventCameraMotion = false;
            absorbInputAroundWindow = false;
            closeOnClickedOutside = false;
            closeOnAccept = false;
            closeOnCancel = true;
            optionalTitle = "SmartRim Counselor Tasks";
        }

        public static void OpenWindow()
        {
            var existing = Find.WindowStack?.WindowOfType<Window_CounselorTasks>();
            if (existing != null) return;
            Find.WindowStack?.Add(new Window_CounselorTasks());
        }

        public static void ToggleWindow()
        {
            var existing = Find.WindowStack?.WindowOfType<Window_CounselorTasks>();
            if (existing != null) existing.Close();
            else OpenWindow();
        }

        internal void NotifyNewTask()
        {
            _scrollToBottomPending = true;
        }

        public override void DoWindowContents(Rect inRect)
        {
            DrawTransparentBackground(inRect);

            float y = inRect.y;
            float padding = 6f;

            Rect headerRect = new Rect(inRect.x + padding, y, inRect.width - padding * 2f, 28f);
            DrawHeader(headerRect);
            y += 34f;

            Rect listRect = new Rect(inRect.x + padding, y, inRect.width - padding * 2f, inRect.height - (y - inRect.y) - padding);
            DrawTaskList(listRect);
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
            var tasks = VisibleTasks();
            Text.Font = GameFont.Small;
            GUI.color = Color.white;

            float buttonWidth = 90f;
            float gap = 6f;
            Rect countRect = new Rect(rect.x, rect.y, rect.width - (buttonWidth + gap), 24f);
            int candidates = tasks.Count(t => string.Equals(t.State, "candidate", StringComparison.OrdinalIgnoreCase));
            int active = tasks.Count(t => string.Equals(t.State, "active", StringComparison.OrdinalIgnoreCase));
            int verify = tasks.Count(t => string.Equals(t.State, "verify_pending", StringComparison.OrdinalIgnoreCase));
            Widgets.Label(countRect, $"Counselor Tasks ({candidates} yellow, {active} red, {verify} verify)");

            Rect autoScrollRect = new Rect(rect.xMax - buttonWidth, rect.y, buttonWidth, 24f);
            string autoLabel = _autoScroll ? "Auto-scroll: ON" : "Auto-scroll: OFF";
            GUI.color = _autoScroll ? new Color(0.3f, 0.7f, 0.3f, 0.9f) : new Color(0.4f, 0.4f, 0.4f, 0.9f);
            if (Widgets.ButtonText(autoScrollRect, autoLabel))
            {
                _autoScroll = !_autoScroll;
                if (_autoScroll) _scrollToBottomPending = true;
            }
            GUI.color = Color.white;
        }

        private static List<TaskMethods.TaskEntry> VisibleTasks()
        {
            var tasks = TaskMethods.TasksForUi();
            return tasks
                .Where(t => string.Equals(t.Source, "player", StringComparison.OrdinalIgnoreCase)
                         || string.Equals(t.Source, "counselor", StringComparison.OrdinalIgnoreCase)
                         || !string.IsNullOrWhiteSpace(t.AdviceId))
                .Where(t => !string.Equals(t.State, "resolved", StringComparison.OrdinalIgnoreCase)
                         && !string.Equals(t.State, "dismissed", StringComparison.OrdinalIgnoreCase)
                         && !string.Equals(t.State, "expired", StringComparison.OrdinalIgnoreCase)
                         && !string.Equals(t.State, "unrelated", StringComparison.OrdinalIgnoreCase))
                .OrderBy(t => t.CreatedAt ?? "")
                .ThenBy(t => t.Id)
                .ToList();
        }

        private void DrawTaskList(Rect outRect)
        {
            var tasks = VisibleTasks();
            if (tasks.Count != _lastSeenCount)
            {
                if (_autoScroll && tasks.Count > _lastSeenCount) _scrollToBottomPending = true;
                _lastSeenCount = tasks.Count;
            }

            if (tasks.Count == 0)
            {
                GUI.color = new Color(0.5f, 0.5f, 0.5f, 0.9f);
                Text.Anchor = TextAnchor.MiddleCenter;
                Widgets.Label(outRect, "No candidate or active counselor tasks.");
                Text.Anchor = TextAnchor.UpperLeft;
                GUI.color = Color.white;
                return;
            }

            float rowHeight = 92f;
            float contentHeight = tasks.Count * (rowHeight + 4f);
            Rect viewRect = new Rect(0f, 0f, outRect.width - 16f, Mathf.Max(contentHeight, outRect.height));

            if (_scrollToBottomPending || (_autoScroll && Event.current.type == EventType.Layout))
            {
                _scrollPosition.y = Mathf.Max(0f, contentHeight - outRect.height);
                _scrollToBottomPending = false;
            }

            Widgets.BeginScrollView(outRect, ref _scrollPosition, viewRect);
            float curY = 0f;
            foreach (var task in tasks)
            {
                DrawTaskRow(new Rect(0f, curY, viewRect.width, rowHeight), task);
                curY += rowHeight + 4f;
            }
            Widgets.EndScrollView();
        }

        private void DrawTaskRow(Rect rect, TaskMethods.TaskEntry task)
        {
            bool isActive = string.Equals(task.State, "active", StringComparison.OrdinalIgnoreCase);
            bool isCandidate = string.Equals(task.State, "candidate", StringComparison.OrdinalIgnoreCase);
            bool isVerify = string.Equals(task.State, "verify_pending", StringComparison.OrdinalIgnoreCase);
            Color bg = isActive ? new Color(0.35f, 0.10f, 0.10f, 0.85f)
                : isCandidate ? new Color(0.35f, 0.30f, 0.08f, 0.85f)
                : isVerify ? new Color(0.10f, 0.20f, 0.35f, 0.85f)
                : new Color(0.13f, 0.13f, 0.16f, 0.85f);
            DrawRectFast(rect, bg);

            Color accent = isActive ? new Color(1f, 0.25f, 0.25f, 1f)
                : isCandidate ? new Color(1f, 0.85f, 0.2f, 1f)
                : isVerify ? new Color(0.35f, 0.75f, 1f, 1f)
                : new Color(0.6f, 0.6f, 0.6f, 1f);
            DrawRectFast(new Rect(rect.x, rect.y, 4f, rect.height), accent);

            float x = rect.x + 10f;
            float w = rect.width - 14f;

            Text.Font = GameFont.Small;
            GUI.color = Color.white;
            string label = isActive ? "RED ALERT" : isCandidate ? "YELLOW ALERT" : isVerify ? "VERIFY" : task.State.ToUpperInvariant();
            Widgets.Label(new Rect(x, rect.y + 4f, w, 22f), $"[{label}] {task.Title}");

            Text.Font = GameFont.Tiny;
            GUI.color = new Color(0.9f, 0.9f, 0.9f, 0.9f);
            string meta = $"{task.Category} | {task.Source}";
            if (isCandidate)
                meta += $" | {FormatCountdown(task)}";
            else if (isActive)
                meta += " | active task";
            else if (isVerify)
                meta += " | did this help?";
            Widgets.Label(new Rect(x, rect.y + 26f, w, 18f), meta);

            GUI.color = new Color(0.75f, 0.75f, 0.75f, 0.9f);
            string detail = string.IsNullOrWhiteSpace(task.Rationale) ? task.Evidence : task.Rationale;
            if (isVerify && !string.IsNullOrWhiteSpace(task.Evidence))
                detail = "Evidence: " + task.Evidence;
            if (!string.IsNullOrWhiteSpace(detail))
            {
                if (detail.Length > 120) detail = detail.Substring(0, 117) + "...";
                Widgets.Label(new Rect(x, rect.y + 44f, w, 18f), detail);
            }

            DrawButtons(new Rect(x, rect.yMax - 28f, w, 24f), task, isCandidate, isActive, isVerify);

            GUI.color = Color.white;
            Text.Font = GameFont.Small;
        }

        private void DrawButtons(Rect rect, TaskMethods.TaskEntry task, bool isCandidate, bool isActive, bool isVerify)
        {
            float buttonW = 84f;
            float gap = 6f;
            float right = rect.xMax;

            if (isCandidate)
            {
                Rect rejectRect = new Rect(right - buttonW, rect.y, buttonW, rect.height);
                right -= buttonW + gap;
                Rect acceptRect = new Rect(right - buttonW, rect.y, buttonW, rect.height);

                GUI.color = new Color(0.8f, 0.25f, 0.25f, 0.95f);
                if (Widgets.ButtonText(rejectRect, "Reject"))
                    TaskMethods.PlayerRejectTaskRpc(task.Id);
                GUI.color = new Color(0.25f, 0.7f, 0.35f, 0.95f);
                if (Widgets.ButtonText(acceptRect, "Accept"))
                    TaskMethods.PlayerAcceptTaskRpc(task.Id);
                GUI.color = Color.white;
            }
            else if (isActive)
            {
                Rect dismissRect = new Rect(right - buttonW, rect.y, buttonW, rect.height);
                GUI.color = new Color(0.45f, 0.45f, 0.45f, 0.95f);
                if (Widgets.ButtonText(dismissRect, "Dismiss"))
                    TaskMethods.PlayerDismissTaskRpc(task.Id);
                GUI.color = Color.white;
            }
            else if (isVerify)
            {
                float smallW = 64f;
                Rect laterRect = new Rect(right - smallW, rect.y, smallW, rect.height); right -= smallW + gap;
                Rect nsRect = new Rect(right - smallW, rect.y, smallW, rect.height); right -= smallW + gap;
                Rect noRect = new Rect(right - smallW, rect.y, smallW, rect.height); right -= smallW + gap;
                Rect yesRect = new Rect(right - smallW, rect.y, smallW, rect.height);

                GUI.color = new Color(0.45f, 0.45f, 0.45f, 0.95f);
                if (Widgets.ButtonText(laterRect, "Later")) TaskMethods.PlayerRateTaskRpc(task.Id, "later");
                GUI.color = new Color(0.6f, 0.55f, 0.2f, 0.95f);
                if (Widgets.ButtonText(nsRect, "Not sure")) TaskMethods.PlayerRateTaskRpc(task.Id, "not_sure");
                GUI.color = new Color(0.8f, 0.25f, 0.25f, 0.95f);
                if (Widgets.ButtonText(noRect, "No")) TaskMethods.PlayerRateTaskRpc(task.Id, "no");
                GUI.color = new Color(0.25f, 0.7f, 0.35f, 0.95f);
                if (Widgets.ButtonText(yesRect, "Yes")) TaskMethods.PlayerRateTaskRpc(task.Id, "yes");
                GUI.color = Color.white;
            }
        }

        private static string FormatCountdown(TaskMethods.TaskEntry task)
        {
            if (task.TtlSeconds <= 0 || string.IsNullOrWhiteSpace(task.ExpiresAt))
                return "no TTL";
            if (DateTime.TryParse(task.ExpiresAt, null, System.Globalization.DateTimeStyles.RoundtripKind, out var exp))
            {
                TimeSpan remaining = exp - DateTime.UtcNow;
                if (remaining.TotalSeconds <= 0) return "expiring...";
                int total = (int)Math.Ceiling(remaining.TotalSeconds);
                int m = total / 60;
                int s = total % 60;
                return m > 0 ? $"TTL {m}:{s:00}" : $"TTL {s}s";
            }
            return "TTL active";
        }

        private static void DrawRectFast(Rect rect, Color color)
        {
            GUI.color = color;
            GUI.DrawTexture(rect, WhiteTexture);
            GUI.color = Color.white;
        }
    }
}
