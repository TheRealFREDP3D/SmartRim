import functools
import os
from datetime import datetime

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from smartrim import data as _data
from smartrim.config import (
    MOD_DELAY,
    MOD_URL,
    resolve_run_id,
)
from smartrim.dashboard_security import MutationAccess, authorize_mutation, escape_html

# Initialize session state for theme
if "theme" not in st.session_state:
    st.session_state.theme = "light"

try:
    from smartrim.game_client import SmartRimError
except ImportError:
    SmartRimError = Exception

# Page configuration
st.set_page_config(
    page_title="SmartRim Command Center",
    page_icon="🎮",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Custom CSS
def get_theme_css(theme):
    if theme == "dark":
        return """
<style>
    .main-header {
        font-size: 2.5rem;
        font-weight: bold;
        color: #60a5fa;
        margin-bottom: 1rem;
    }
    .metric-card {
        background: #1e293b;
        padding: 1rem;
        border-radius: 0.5rem;
        margin: 0.5rem 0;
    }
    .status-urgent { color: #f87171; font-weight: bold; }
    .status-warning { color: #fbbf24; font-weight: bold; }
    .status-info { color: #60a5fa; }
    .alert-banner-urgent {
        background: #7f1d1d; border-left: 6px solid #f87171;
        padding: 1rem; border-radius: 0.5rem; margin-bottom: 1rem;
        font-size: 1.1rem; color: #f1f5f9;
    }
    .alert-banner-ok {
        background: #14532d; border-left: 6px solid #4ade80;
        padding: 1rem; border-radius: 0.5rem; margin-bottom: 1rem;
        font-size: 1.1rem; color: #f1f5f9;
    }
    .colonist-card {
        background: #1e293b; border: 1px solid #334155;
        padding: 0.75rem; border-radius: 0.5rem; margin-bottom: 0.5rem;
        color: #f1f5f9;
    }
    .big-metric { font-size: 2rem; font-weight: bold; }
    .compact { font-size: 0.85rem; line-height: 1.2; }
    /* ASCII maps need a pinned monospace stack: a missing face falls back to a
       proportional font, which destroys the grid. Consolas ships with Windows;
       the rest cover Linux/macOS, and `monospace` is the last resort. */
    .ascii-map {
        font-family: Consolas, "Cascadia Mono", "Cascadia Code", "Courier New",
                     "DejaVu Sans Mono", "Liberation Mono", Menlo, Monaco,
                     "Ubuntu Mono", monospace;
        font-size: 12px;
        line-height: 1.15;
        letter-spacing: 0;
        white-space: pre;
        overflow-x: auto;
        overflow-y: auto;
        max-height: 26rem;
        background: #0b1120;
        color: #e2e8f0;
        border: 1px solid #334155;
        border-radius: 0.375rem;
        padding: 0.5rem 0.75rem;
        margin: 0.25rem 0 0.5rem 0;
    }
    .ascii-map-lg { font-size: 14px; }
    .ascii-legend { color: #94a3b8; font-size: 11px; max-height: 10rem; }
    .stMarkdown p { margin-bottom: 0.25rem; }
    section.main > div { padding-top: 0.25rem; }
    header[data-testid="stHeader"] { display: none; }
    #MainMenu { visibility: hidden; }
    footer { visibility: hidden; }
    .block-container { padding-top: 0.5rem; padding-bottom: 0.5rem; }
</style>
"""
    else:
        return """
<style>
    .main-header {
        font-size: 2.5rem;
        font-weight: bold;
        color: #1f77b4;
        margin-bottom: 1rem;
    }
    .metric-card {
        background: #f0f2f6;
        padding: 1rem;
        border-radius: 0.5rem;
        margin: 0.5rem 0;
    }
    .status-urgent { color: #dc2626; font-weight: bold; }
    .status-warning { color: #f59e0b; font-weight: bold; }
    .status-info { color: #3b82f6; }
    .alert-banner-urgent {
        background: #fee2e2; border-left: 6px solid #dc2626;
        padding: 1rem; border-radius: 0.5rem; margin-bottom: 1rem;
        font-size: 1.1rem; color: #111827;
    }
    .alert-banner-ok {
        background: #dcfce7; border-left: 6px solid #16a34a;
        padding: 1rem; border-radius: 0.5rem; margin-bottom: 1rem;
        font-size: 1.1rem; color: #111827;
    }
    .colonist-card {
        background: #f8fafc; border: 1px solid #e2e8f0;
        padding: 0.75rem; border-radius: 0.5rem; margin-bottom: 0.5rem;
        color: #111827;
    }
    .big-metric { font-size: 2rem; font-weight: bold; }
    .compact { font-size: 0.85rem; line-height: 1.2; }
    /* ASCII maps need a pinned monospace stack: a missing face falls back to a
       proportional font, which destroys the grid. Consolas ships with Windows;
       the rest cover Linux/macOS, and `monospace` is the last resort. */
    .ascii-map {
        font-family: Consolas, "Cascadia Mono", "Cascadia Code", "Courier New",
                     "DejaVu Sans Mono", "Liberation Mono", Menlo, Monaco,
                     "Ubuntu Mono", monospace;
        font-size: 12px;
        line-height: 1.15;
        letter-spacing: 0;
        white-space: pre;
        overflow-x: auto;
        overflow-y: auto;
        max-height: 26rem;
        background: #f8fafc;
        color: #0f172a;
        border: 1px solid #cbd5e1;
        border-radius: 0.375rem;
        padding: 0.5rem 0.75rem;
        margin: 0.25rem 0 0.5rem 0;
    }
    .ascii-map-lg { font-size: 14px; }
    .ascii-legend { color: #475569; font-size: 11px; max-height: 10rem; }
    .stMarkdown p { margin-bottom: 0.25rem; }
    section.main > div { padding-top: 0.25rem; }
    header[data-testid="stHeader"] { display: none; }
    #MainMenu { visibility: hidden; }
    footer { visibility: hidden; }
    .block-container { padding-top: 0.5rem; padding-bottom: 0.5rem; }
</style>
"""

st.markdown(get_theme_css(st.session_state.theme), unsafe_allow_html=True)


# ---------- Mutation authorization ----------


class DashboardMutationDenied(PermissionError):
    """A dashboard write was refused before its side effect started."""


def _h(value) -> str:
    """Escape untrusted text before it enters an HTML/Markdown template."""
    return escape_html(value)


def _mutation_access() -> MutationAccess:
    """Adapt Streamlit's request/session state to the pure authorization API.

    The bind address, not a spoofable client-IP/forwarded header, is the locality
    boundary.  Streamlit's unset address is an all-interface listener, so the
    helper denies writes until the operator explicitly selects loopback.
    """
    try:
        server_address = st.config.get_option("server.address")
    except (AttributeError, KeyError, RuntimeError):
        server_address = None
    try:
        authorization = st.context.headers.get("Authorization")
        if authorization is None:
            authorization = st.context.headers.get("authorization")
    except (AttributeError, RuntimeError):
        authorization = None
    try:
        session_token = st.session_state.get("dashboard_session_token", "")
    except (AttributeError, RuntimeError):
        session_token = ""
    return authorize_mutation(
        server_address=server_address,
        configured_token=os.getenv("SMARTRIM_DASHBOARD_TOKEN", ""),
        authorization=authorization,
        session_token=session_token,
        allow_remote=os.getenv("SMARTRIM_DASHBOARD_ALLOW_REMOTE", "0") == "1",
    )


def _require_mutation_access() -> None:
    access = _mutation_access()
    if not access.allowed:
        raise DashboardMutationDenied(access.reason)


def _mutation_required(operation):
    """Guard a mutation at its executable boundary, including direct callers."""
    @functools.wraps(operation)
    def guarded(*args, **kwargs):
        _require_mutation_access()
        return operation(*args, **kwargs)

    return guarded


def _mutation_auth_panel() -> None:
    """Show write status and accept an optional browser-session credential."""
    access = _mutation_access()
    if os.getenv("SMARTRIM_DASHBOARD_TOKEN", "").strip():
        st.text_input(
            "Dashboard session token",
            type="password",
            key="dashboard_session_token",
            help="Required for mutations unless an Authorization: Bearer header is supplied.",
        )
    if access.allowed:
        st.success("Mutations enabled")
    else:
        st.caption("Read-only mode")
        st.caption(access.reason)


# ---------- Data loading ----------

@st.cache_data(ttl=5)
def load_current_alerts():
    return _data.load_current_alerts()

@st.cache_data(ttl=60)
def load_dismissed_alerts():
    return _data.load_dismissed_alerts()


@_mutation_required
def dismiss_alert(alert_message, alert_type):
    _data.dismiss_alert(alert_message, alert_type)
    st.cache_data.clear()

@st.cache_data(ttl=30)
def load_all_advice():
    return _data.load_all_advice()


@st.cache_data(ttl=60)
def load_lessons():
    return _data.load_lessons()


@st.cache_data(ttl=60)
def load_runs_metadata():
    return _data.load_runs_metadata()


@st.cache_data(ttl=60)
def load_run_snapshots(run_id):
    return _data.load_run_snapshots(run_id)


@st.cache_data(ttl=60)
def load_debriefs():
    return _data.load_debriefs()


@st.cache_data(ttl=10)
def load_reflex_actions(limit=8):
    return _data.load_reflex_actions(limit)

def get_live_game_state():
    try:
        from smartrim.game_client import SmartRimClient
        client = SmartRimClient(MOD_URL, delay=MOD_DELAY)
        status = client.call_tool("get_status")
        if status and not status.get("error"):
            return status
    except (SmartRimError, ValueError, KeyError, TypeError, OSError, AttributeError) as e:
        st.error(f"Failed to connect to SmartRim mod: {e}")
    return None


@st.cache_data(ttl=8)
def fetch_colonists():
    return _data.fetch_colonists()


@st.cache_data(ttl=8)
def fetch_resources():
    return _data.fetch_resources()


def mood_color(mood):
    return _data.mood_color(mood)


# ---------- Command Center (dense second-screen layout) ----------

def _reflex_enabled():
    return _data.reflex_enabled()


def _reflex_dry_run():
    return _data.reflex_dry_run()


def _game_colonists(game_state):
    return _data.game_colonists(game_state)


def _game_alerts(game_state):
    return _data.game_alerts(game_state)


@_mutation_required
def _pause_game():
    from smartrim import counselor

    return counselor.pause()


@_mutation_required
def _resume_game():
    from smartrim import counselor

    return counselor.resume()


@_mutation_required
def _daily_summary():
    from smartrim import counselor

    return counselor.daily_summary()


def command_center_body():
    game_state = get_live_game_state()
    sm_alerts = load_current_alerts()

    if not game_state:
        st.error("❌ Game Not Connected")

    # ---------- Alert banner ----------
    urgent = [a for a in sm_alerts if a.get("type") == "urgent"]
    warnings = [a for a in sm_alerts if a.get("type") == "warning"]

    # Load dismissed alerts to filter them out
    dismissed = load_dismissed_alerts()
    dismissed_messages = {d.get("message") for d in dismissed}

    # Filter out dismissed alerts
    urgent = [a for a in urgent if a.get("message") not in dismissed_messages]
    warnings = [a for a in warnings if a.get("message") not in dismissed_messages]

    if urgent:
        for i, a in enumerate(urgent):
            cols = st.columns([10, 1])
            with cols[0]:
                st.markdown(
                    f'<div class="alert-banner-urgent">🚨 {_h(a.get("message", ""))}</div>',
                    unsafe_allow_html=True,
                )
            with cols[1]:
                if st.button("✕", key=f"dismiss_urgent_{i}"):
                    try:
                        dismiss_alert(a.get("message", ""), "urgent")
                    except DashboardMutationDenied as e:
                        st.error(str(e))
                    else:
                        st.rerun()
    elif warnings:
        for i, a in enumerate(warnings):
            cols = st.columns([10, 1])
            with cols[0]:
                st.markdown(
                    '<div class="alert-banner-urgent" style="background:#fef3c7;'
                    f'border-color:#f59e0b;">⚠️ {_h(a.get("message", ""))}</div>',
                    unsafe_allow_html=True,
                )
            with cols[1]:
                if st.button("✕", key=f"dismiss_warning_{i}"):
                    try:
                        dismiss_alert(a.get("message", ""), "warning")
                    except DashboardMutationDenied as e:
                        st.error(str(e))
                    else:
                        st.rerun()
    else:
        st.markdown('<div class="alert-banner-ok">✅ All clear — no active alerts</div>', unsafe_allow_html=True)

    # ---------- Colonists (full width) ----------
    st.subheader("👥 Colonists")
    colonists = _game_colonists(game_state)[:8]
    if colonists:
        ccols = st.columns(4)
        for i, c in enumerate(colonists):
            name = c.get("name", "?")
            mood = c.get("mood", 0)
            health = c.get("health", 0)
            job = c.get("job", "")
            downed = c.get("downed", False)
            badge = " [DOWNED]" if downed else ""
            color = mood_color(mood)
            with ccols[i % 4], st.expander(f"{name}{badge}", expanded=False):
                st.markdown(
                    f'<span style="color:{_h(color)};font-weight:bold;">Mood {_h(mood)}%</span> · '
                    f'HP {_h(health)}%<br><small>{_h(job)}</small>',
                    unsafe_allow_html=True,
                )
                # Additional details
                skills = c.get("skills", {})
                if skills:
                    st.markdown("**Skills:**")
                    for skill_name, skill_level in skills.items():
                        st.caption(f"{skill_name}: {skill_level}")
                needs = c.get("needs", {})
                if needs:
                    st.markdown("**Needs:**")
                    for need_name, need_value in needs.items():
                        st.caption(f"{need_name}: {need_value}%")
                health_conditions = c.get("healthConditions", [])
                if health_conditions:
                    st.markdown("**Health Conditions:**")
                    for condition in health_conditions:
                        st.caption(f"- {condition}")
                equipment = c.get("equipment", [])
                if equipment:
                    st.markdown("**Equipment:**")
                    for item in equipment:
                        st.caption(f"- {item}")
    else:
        st.info("No colonist data.")

    # ---------- Resources (full width, under colonists) ----------
    st.subheader("📦 Resources")
    res_data = fetch_resources()
    resources = (res_data or {}).get("resources", []) if isinstance(res_data, dict) else []

    # Load historical resource data for trend calculation
    snapshots = load_run_snapshots(resolve_run_id() or "")
    resource_history = {}
    if snapshots and len(snapshots) >= 2:
        for snap in snapshots[-5:]:  # Last 5 snapshots
            res_summary = snap.get("summary", {}).get("resources", {})
            for res_label, res_count in res_summary.items():
                if res_label not in resource_history:
                    resource_history[res_label] = []
                resource_history[res_label].append(res_count)

    if resources:
        important = ["Meal", "Medicine", "Steel", "Wood", "Component", "Food", "Cloth", "Leather"]
        filtered = [r for r in resources
                    if any(k.lower() in str(r.get("label", "")).lower() for k in important)]
        if filtered:
            icon_map = {
                "steel": "steel.png", "wood": "wood.png", "medicine": "medicine.png",
                "component": "component.png", "cloth": "cloth.png", "leather": "leather.png",
                "food": "food.png", "meal": "food.png",
            }
            def _icon_for(label):
                low = str(label).lower()
                for key, fn in icon_map.items():
                    if key in low:
                        return os.path.join(os.path.dirname(__file__), "assets", "icons", fn)
                return None

            def _get_trend_and_projection(label, current_count):
                # Calculate trend from history
                history = resource_history.get(label, [])
                if len(history) >= 2:
                    recent = history[-1]
                    prev = history[-2]
                    change = current_count - recent
                    # Simple daily consumption rate
                    consumption_rate = (prev - current_count) if prev > current_count else 0
                    # Project days until depletion
                    days_left = "∞" if consumption_rate == 0 else max(0, int(current_count / consumption_rate))
                    arrow = "↑" if change > 0 else "↓" if change < 0 else "→"
                    return arrow, days_left, consumption_rate
                return "→", "∞", 0

            rcols = st.columns(8)
            for i, r in enumerate(filtered[:8]):
                label = r.get("label", "?")
                count = r.get("count", 0)
                arrow, days_left, _consumption_rate = _get_trend_and_projection(label, count)

                # Color coding based on urgency
                if days_left != "∞":
                    if days_left < 5:
                        urgency_color = "🔴"
                    elif days_left < 10:
                        urgency_color = "🟡"
                    else:
                        urgency_color = "🟢"
                else:
                    urgency_color = ""

                with rcols[i % 8]:
                    ipath = _icon_for(label)
                    if ipath and os.path.exists(ipath):
                        st.image(ipath, width=28)
                    st.caption(f"{label}: {count} {arrow}")
                    if days_left != "∞":
                        st.caption(f"{urgency_color} ~{days_left}d left")
        else:
            st.info("No key resources.")
    else:
        st.info("No resource data.")

    # ---------- Alerts + Reflex | Lessons (two columns) ----------
    aleft, aright = st.columns([3, 2])
    with aleft:
        st.subheader("🚨 Live Alerts")
        active_game, _ = _game_alerts(game_state)
        for a in sm_alerts[:4]:
            sev = a.get("type", "info")
            icon = "🔴" if sev == "urgent" else "🟡" if sev == "warning" else "🟢"
            st.markdown(
                f"{icon} **{_h(a.get('message', ''))}**  \n"
                f"<small>{_h(a.get('timestamp', ''))}</small>",
                unsafe_allow_html=True,
            )
        for ga in active_game[:4]:
            prio = ga.get("priority", "Medium")
            icon = "🔴" if prio == "High" else "🟡" if prio == "Medium" else "🟢"
            explanation = str(ga.get("explanation") or "")[:120]
            st.markdown(
                f"{icon} {_h(ga.get('label', ''))}  \n<small>{_h(explanation)}</small>",
                unsafe_allow_html=True,
            )
        if not sm_alerts and not active_game:
            st.info("No active alerts.")

        st.subheader("⏸ Why paused? / Reflex")
        if game_state and game_state.get("paused"):
            st.warning("Game is paused.")
        last_urgent = urgent[-1] if urgent else None
        if last_urgent:
            st.markdown(
                f"Last urgent: **{_h(last_urgent.get('message', ''))}** at "
                f"{_h(str(last_urgent.get('timestamp') or '')[:16])}"
            )
        ractions = load_reflex_actions(3)
        if ractions:
            ra = ractions[0]
            status = "dry-run" if ra.get("dry_run") else ("ok" if ra.get("success") else "failed")
            st.markdown(
                f"Last reflex: `{_h(ra.get('action', '?'))}` — {status} "
                f"({_h(str(ra.get('timestamp') or '')[:16])})"
            )
            st.markdown(f"Would: {_h(ra.get('would_do', ra.get('message', '')))}")
        else:
            st.info("No reflex actions yet.")
        st.markdown(f"Reflex: {'enabled' if _reflex_enabled() else 'disabled'} · "
                    f"{'dry-run' if _reflex_dry_run() else 'LIVE writes'}")

        st.subheader("📜 Dismissed Alerts")
        dismissed = load_dismissed_alerts()
        if dismissed:
            with st.expander(f"View {len(dismissed)} dismissed alerts", expanded=False):
                for d in dismissed[-10:]:  # Show last 10
                    st.caption(f"🗑 {d.get('type','info').upper()}: {d.get('message','')} "
                              f"({d.get('dismissed_at','')[:16]})")
        else:
            st.caption("No dismissed alerts.")

    with aright:
        st.subheader("📚 Active Lessons")
        lessons = [ls for ls in load_lessons() if ls.get("status", "active") == "active"]
        lessons.sort(key=lambda x: (x.get("confidence") or 0), reverse=True)
        for ls in lessons[:5]:
            st.markdown(
                f"- **{_h(ls.get('id', '?'))}** (conf {_h(ls.get('confidence', '?'))})  \n  "
                f"{_h(ls.get('title', ''))}"
            )
        if not lessons:
            st.info("No active lessons.")

    # ---------- Trends (full width) ----------
    st.subheader("📈 Trends")
    snapshots = load_run_snapshots(resolve_run_id() or "")
    if snapshots:
        tdata = []
        for snap in snapshots:
            s = snap.get("summary", {})
            tdata.append({
                "day": str(s.get("day", "?")),
                "mood": s.get("min_mood", 0),
                "food": s.get("food_days", 0),
                "wealth": s.get("wealth", 0),
            })
        tdf = pd.DataFrame(tdata)

        # Theme colors
        mood_line_color = "#4ade80" if st.session_state.theme == "dark" else "#16a34a"
        food_color = "#fbbf24" if st.session_state.theme == "dark" else "#f59e0b"
        wealth_color = "#60a5fa" if st.session_state.theme == "dark" else "#3b82f6"
        bg_color = "#1e293b" if st.session_state.theme == "dark" else "#ffffff"
        text_color = "#f1f5f9" if st.session_state.theme == "dark" else "#111827"

        fig_mood = go.Figure()
        fig_mood.add_trace(go.Scatter(x=tdf["day"], y=tdf["mood"], name="Min mood", mode="lines+markers", fill="tozeroy", line={"color": mood_line_color}))
        fig_mood.update_layout(height=140, margin={"l": 10, "r": 10, "t": 5, "b": 10},
                               yaxis={"title": "Mood", "range": [0, 100]},
                               xaxis={"tickangle": -30, "tickfont": {"size": 8}},
                               yaxis_tickfont={"size": 8},
                               plot_bgcolor=bg_color, paper_bgcolor=bg_color,
                               font={"color": text_color})
        st.plotly_chart(fig_mood, width='stretch')

        fig_food = go.Figure()
        fig_food.add_trace(go.Scatter(x=tdf["day"], y=tdf["food"], name="Food days", mode="lines+markers", fill="tozeroy", line={"color": food_color}))
        fig_food.update_layout(height=140, margin={"l": 10, "r": 10, "t": 5, "b": 10},
                               yaxis={"title": "Food days"},
                               xaxis={"tickangle": -30, "tickfont": {"size": 8}},
                               yaxis_tickfont={"size": 8},
                               plot_bgcolor=bg_color, paper_bgcolor=bg_color,
                               font={"color": text_color})
        st.plotly_chart(fig_food, width='stretch')

        fig2 = go.Figure()
        fig2.add_trace(go.Scatter(x=tdf["day"], y=tdf["wealth"], name="Wealth", mode="lines+markers", fill="tozeroy", line={"color": wealth_color}))
        fig2.update_layout(height=120, margin={"l": 10, "r": 10, "t": 5, "b": 10},
                           xaxis={"tickangle": -30, "tickfont": {"size": 8}},
                           yaxis={"tickfont": {"size": 8}},
                           plot_bgcolor=bg_color, paper_bgcolor=bg_color,
                           font={"color": text_color})
        st.plotly_chart(fig2, width='stretch')
    else:
        st.info("No trend data yet.")

    # ---------- Bottom: streaming panels ----------
    st.divider()
    bleft, bright = st.columns(2)
    with bleft:
        st.subheader("🧾 Action Audit Log")
        ractions = load_reflex_actions(6)
        if ractions:
            for ra in ractions:
                status = "✅" if ra.get("success") else "🟡" if ra.get("dry_run") else "❌"
                st.markdown(
                    f"{status} `{_h(str(ra.get('timestamp') or '')[:16])}` "
                    f"{_h(ra.get('action', '?'))}  \n<small>{_h(ra.get('message', ''))}</small>",
                    unsafe_allow_html=True,
                )
        else:
            st.info("No actions yet.")
    with bright:
        st.subheader("💬 In-Game Say Stream")
        _, recent_msgs = _game_alerts(game_state)
        if recent_msgs:
            for m in recent_msgs[:6]:
                st.markdown(f"`{_h(m.get('tick', '?'))}` {_h(m.get('text', ''))}")
        else:
            # Fall back to recent advice situations
            adv = sorted(load_all_advice(), key=lambda x: x.get("timestamp", ""), reverse=True)[:5]
            for a in adv:
                st.markdown(
                    f"`{_h(str(a.get('timestamp') or '')[:16])}` {_h(a.get('situation', ''))}"
                )
            if not adv:
                st.info("No messages yet.")

    # ---------- Quick actions ----------
    st.divider()
    q1, q2, q3, q4 = st.columns(4)
    with q1:
        if st.button("⏸ Pause Game", width='stretch'):
            try:
                st.write(_pause_game())
            except DashboardMutationDenied as e:
                st.error(str(e))
            except Exception as e:
                st.error(str(e))
    with q2:
        if st.button("▶️ Resume Game", width='stretch'):
            try:
                st.write(_resume_game())
            except DashboardMutationDenied as e:
                st.error(str(e))
            except Exception as e:
                st.error(str(e))
    with q3:
        if st.button("📋 Daily Summary", width='stretch'):
            try:
                st.write(_daily_summary())
            except DashboardMutationDenied as e:
                st.error(str(e))
            except Exception as e:
                st.error(str(e))
    with q4:
        if st.button("🔄 Refresh Now", width='stretch'):
            st.cache_data.clear()
            st.rerun()


# ---------- Existing tabs (kept) ----------

def live_monitor_tab():
    st.header("📡 Live Game Monitor")

    col1, col2, col3 = st.columns(3)
    with col1:
        if st.button("🔄 Refresh", width='stretch'):
            st.cache_data.clear()
            st.rerun()
    with col2:
        game_connected = st.empty()
    with col3:
        run_id_display = st.empty()

    game_state = get_live_game_state()

    if game_state:
        game_connected.success("✅ Game Connected")
        run_id_display.info(f"Run ID: {resolve_run_id() or 'no active run'}")

        col1, col2, col3, col4 = st.columns(4)
        with col1:
            st.metric("Days Passed", game_state.get('daysPassed', 0))
        with col2:
            st.metric("Colonists", game_state.get('colonistCount', 0))
        with col3:
            st.metric("Wealth", f"{game_state.get('wealthTotal', 0):,}")
        with col4:
            st.metric("Difficulty", game_state.get('difficulty', 'Unknown'))

        alerts = load_current_alerts()
        st.subheader("Current Alerts")
        if alerts:
            for alert in alerts:
                severity = alert.get('type', 'info')
                icon = "🚨" if severity == "urgent" else "⚠️" if severity == "warning" else "ℹ️"
                severity_class = f"status-{severity}" if severity in {
                    "urgent", "warning", "info"
                } else "status-info"
                st.markdown(f"""
                <div class="metric-card">
                    <span class="{severity_class}">{icon} {_h(str(severity).upper())}</span>: {_h(alert.get('message', 'No message'))}
                    <br><small>{_h(alert.get('timestamp', ''))}</small>
                </div>
                """, unsafe_allow_html=True)
        else:
            st.info("No current alerts")

        try:
            from smartrim.game_client import SmartRimClient
            client = SmartRimClient(MOD_URL, delay=MOD_DELAY)
            colonists = client.call_tool("list_colonists")
            if colonists and colonists.get('colonists'):
                st.subheader("Colonists")
                colonist_df = pd.DataFrame(colonists['colonists'])
                display_cols = ['name', 'age', 'mood', 'health', 'job']
                available_cols = [col for col in display_cols if col in colonist_df.columns]
                if available_cols:
                    st.dataframe(colonist_df[available_cols], width='stretch')
        except (SmartRimError, ValueError, KeyError, TypeError, OSError, AttributeError) as e:
            st.warning(f"Could not load colonist data: {e}")

        try:
            from smartrim.game_client import SmartRimClient
            client = SmartRimClient(MOD_URL, delay=MOD_DELAY)
            resources = client.call_tool("get_resources")
            if resources and resources.get('resources'):
                st.subheader("Key Resources")
                res_df = pd.DataFrame(resources['resources'])
                important = ['Meal', 'Medicine', 'Steel', 'Wood', 'Component', 'Food']
                filtered = res_df[res_df['label'].str.contains('|'.join(important), case=False, na=False)]
                if not filtered.empty:
                    st.dataframe(filtered, width='stretch')
        except (SmartRimError, ValueError, KeyError, TypeError, OSError, AttributeError) as e:
            st.warning(f"Could not load resource data: {e}")
    else:
        game_connected.error("❌ Game Not Connected")
        run_id_display.info(f"Run ID: {resolve_run_id() or 'no active run'}")
        st.warning("Unable to connect to RimWorld SmartRim mod. Make sure RimWorld is running with the SmartRim mod.")


def advice_browser_tab():
    st.header("📚 Advice Browser")
    advice_list = load_all_advice()
    if not advice_list:
        st.info("No advice records found.")
        return
    df = pd.DataFrame(advice_list)
    for column in ("run_id", "severity", "status"):
        if column not in df.columns:
            df[column] = ""
    col1, col2, col3 = st.columns(3)
    with col1:
        run_filter = st.multiselect("Filter by Run ID", options=df['run_id'].unique(), default=df['run_id'].unique())
    with col2:
        severity_filter = st.multiselect("Filter by Severity", options=df['severity'].unique(), default=df['severity'].unique())
    with col3:
        status_filter = st.multiselect("Filter by Status", options=df['status'].unique(), default=df['status'].unique())
    filtered_df = df[df['run_id'].isin(run_filter) & df['severity'].isin(severity_filter) & df['status'].isin(status_filter)]
    st.metric("Total Advice Records", len(filtered_df))

    # CSV Export
    if st.button("📥 Export Filtered Advice as CSV"):
        csv = filtered_df.to_csv(index=False)
        st.download_button(
            label="Download CSV",
            data=csv,
            file_name=f"advice_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
            mime="text/csv",
        )

    for _, row in filtered_df.iterrows():
        severity = str(row.get('severity') or 'info')
        with st.expander(f"{row.get('timestamp', '')} - {severity.upper()} - {row.get('trigger', '')}"):
            st.markdown(f"**Situation:** {_h(row.get('situation', 'N/A'))}")
            st.markdown(f"**Status:** {_h(row.get('status', 'N/A'))}")
            if row.get('risks'):
                st.markdown("**Risks:**")
                for risk in row['risks']:
                    if isinstance(risk, dict):
                        st.markdown(
                            f"- {_h(risk.get('label', ''))} ({_h(risk.get('severity', ''))})"
                        )
            if row.get('actions'):
                st.markdown("**Recommended Actions:**")
                for action in row['actions']:
                    if isinstance(action, dict):
                        st.markdown(
                            f"- {_h(action.get('action', ''))} "
                            f"(Rank: {_h(action.get('rank', 'N/A'))})"
                        )
                        st.markdown(f"  *Rationale:* {_h(action.get('rationale', 'N/A'))}")
            if row.get('linked_lessons'):
                linked = ", ".join(_h(item) for item in row['linked_lessons'])
                st.markdown(f"**Linked Lessons:** {linked}")
            if row.get('outcome_note'):
                st.markdown(f"**Outcome:** {_h(row['outcome_note'])}")


def lesson_explorer_tab():
    st.header("📖 Lesson Explorer")
    lessons_list = load_lessons()
    if not lessons_list:
        st.info("No lessons found in lessons.jsonl")
        return
    df = pd.DataFrame(lessons_list)
    if 'status' not in df.columns:
        df['status'] = 'active'
    if 'tags' not in df.columns:
        df['tags'] = [[] for _ in range(len(df))]
    if 'times_applied' not in df.columns:
        df['times_applied'] = 0
    if 'times_helped' not in df.columns:
        df['times_helped'] = 0
    if 'times_failed' not in df.columns:
        df['times_failed'] = 0
    col1, col2 = st.columns(2)
    with col1:
        status_options = sorted(df['status'].dropna().unique().tolist())
        status_filter = st.multiselect("Filter by Status", options=status_options, default=status_options)
    with col2:
        all_tags = sorted({t for tags in df['tags'] for t in (tags or [])})
        tag_filter = st.multiselect("Filter by Tag", options=all_tags, default=all_tags)
    filtered_df = df[df['status'].isin(status_filter)]
    if tag_filter:
        filtered_df = filtered_df[filtered_df['tags'].apply(lambda ts: any(t in (ts or []) for t in tag_filter))]
    st.metric("Total Lessons", len(filtered_df))

    # CSV Export
    if st.button("📥 Export Filtered Lessons as CSV"):
        csv = filtered_df.to_csv(index=False)
        st.download_button(
            label="Download CSV",
            data=csv,
            file_name=f"lessons_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
            mime="text/csv",
        )
    col1, col2, col3 = st.columns(3)
    with col1:
        st.metric("Total Times Used", int(filtered_df['times_applied'].sum()))
    with col2:
        st.metric("Times Helped", int(filtered_df['times_helped'].sum()))
    with col3:
        st.metric("Times Failed", int(filtered_df['times_failed'].sum()))
    total_used = int(filtered_df['times_applied'].sum())
    if total_used > 0:
        effectiveness_data = {
            'Helped': int(filtered_df['times_helped'].sum()),
            'Failed': int(filtered_df['times_failed'].sum()),
            'Unknown': total_used - int(filtered_df['times_helped'].sum()) - int(filtered_df['times_failed'].sum()),
        }
        bg_color = "#1e293b" if st.session_state.theme == "dark" else "#ffffff"
        text_color = "#f1f5f9" if st.session_state.theme == "dark" else "#111827"
        fig = px.pie(values=list(effectiveness_data.values()), names=list(effectiveness_data.keys()),
                     title="Lesson Effectiveness")
        fig.update_layout(plot_bgcolor=bg_color, paper_bgcolor=bg_color, font={"color": text_color})
        st.plotly_chart(fig, width='stretch')
    for _, row in filtered_df.iterrows():
        with st.expander(f"{row.get('title', 'Untitled')} - {row.get('status', 'N/A')}"):
            st.markdown(f"**ID:** {_h(row.get('id', 'N/A'))}")
            st.markdown(f"**Trigger:** {_h(row.get('trigger', 'N/A'))}")
            st.markdown(f"**Recommendation:** {_h(row.get('recommendation', 'N/A'))}")
            st.markdown(f"**Rationale:** {_h(row.get('rationale', 'N/A'))}")
            st.markdown(f"**Confidence:** {_h(row.get('confidence', 'N/A'))}")
            st.markdown(f"**Tags:** {', '.join(_h(tag) for tag in (row.get('tags') or []))}")
            st.markdown(f"**Used Count:** {_h(row.get('times_applied', 0))}")
            st.markdown(f"**Helped Count:** {_h(row.get('times_helped', 0))}")
            st.markdown(f"**Failed Count:** {_h(row.get('times_failed', 0))}")
            _lesson_edit_form(row)


def ascii_block(text, legend=None, large=False):
    """Render an ASCII grid in a pinned monospace block.

    ``st.code`` was not enough here: its font stack falls back to a proportional
    face when the pinned one is missing, which destroys the grid — and a grid is
    only readable when every character occupies the same width. So this renders
    a ``<pre>`` with an explicit stack (see ``.ascii-map``), escaped HTML, no
    wrapping, and horizontal scroll for wide layers.
    """
    body = _h(str(text or "").rstrip("\n"))
    size = " ascii-map-lg" if large else ""
    st.markdown(f'<pre class="ascii-map{size}">{body}</pre>',
                unsafe_allow_html=True)
    if legend:
        note = _h(str(legend).rstrip("\n"))
        st.markdown(f'<pre class="ascii-map ascii-legend">{note}</pre>',
                    unsafe_allow_html=True)


@_mutation_required
def _edit_lesson(lesson_id, changes: dict, note: str = "") -> tuple[bool, str]:
    from smartrim.lesson_store import update_lesson

    return update_lesson(lesson_id, changes, note=note)


def _lesson_edit_form(row):
    """Edit one lesson through the store that owns lessons.jsonl.

    Only operator-owned fields are offered: the id, the outcome counters and the
    source-run lineage belong to the learning loop, so an edit here cannot
    rewrite history or reset a track record. Every save is validated against the
    lesson schema *before* the file is touched, and recorded in the edit trail.
    """
    lesson_id = row.get("id")
    trigger = row.get("trigger") or {}
    if not isinstance(trigger, dict):
        trigger = {}
    statuses = ["active", "needs_review", "retired"]
    current_status = str(row.get("status") or "active")
    with st.form(key=f"lesson-edit-{lesson_id}"):
        st.caption("Editing rewrites memory/lessons.jsonl. The id, the outcome "
                   "counters and the source-run lineage are not editable.")
        title = st.text_input("Title", value=str(row.get("title") or ""))
        recommendation = st.text_area(
            "Recommendation", value=str(row.get("recommendation") or ""),
            height=90)
        rationale = st.text_area(
            "Rationale", value=str(row.get("rationale") or ""), height=90)
        status = st.selectbox(
            "Status", statuses,
            index=statuses.index(current_status) if current_status in statuses else 0)
        tags = st.text_input("Tags (comma-separated)",
                             value=", ".join(row.get("tags") or []))
        confidence = st.number_input(
            "Confidence", min_value=0.0, max_value=1.0, step=0.05,
            value=float(row.get("confidence") or 0.0))
        phases = st.text_input(
            "Trigger phases (comma-separated)",
            value=", ".join(trigger.get("phases") or []))
        threats = st.text_input(
            "Trigger threats (comma-separated)",
            value=", ".join(trigger.get("threats") or []))
        note = st.text_input("Note for the edit trail (optional)")
        if st.form_submit_button(f"Save {lesson_id}"):
            try:
                ok, detail = _edit_lesson(lesson_id, {
                    "title": title,
                    "recommendation": recommendation,
                    "rationale": rationale,
                    "status": status,
                    "tags": tags,
                    "confidence": confidence,
                    "phases": phases,
                    "threats": threats,
                }, note=note)
            except DashboardMutationDenied as e:
                st.error(str(e))
            else:
                (st.success if ok else st.error)(detail)
                if ok:
                    st.cache_data.clear()


def run_history_tab():
    st.header("📈 Run History")
    runs = load_runs_metadata()
    if not runs:
        st.info("No run metadata found.")
        return
    df = pd.DataFrame(runs)
    display_cols = ['run_id', 'arm', 'days_passed', 'urgent_alerts', 'auto_pauses',
                    'reflex_snapshots', 'difficulty', 'storyteller', 'stop_reason']
    available_cols = [col for col in display_cols if col in df.columns]
    st.dataframe(df[available_cols], width='stretch')
    selected_run = st.selectbox("Select Run for Details", options=df['run_id'].unique())
    if selected_run:
        run_data = df[df['run_id'] == selected_run].iloc[0]
        col1, col2, col3 = st.columns(3)
        with col1:
            st.metric("Days Survived", run_data['days_passed'])
        with col2:
            st.metric("Urgent Alerts", run_data['urgent_alerts'])
        with col3:
            st.metric("Auto Pauses", run_data['auto_pauses'])
        snapshots = load_run_snapshots(selected_run)
        if snapshots:
            st.subheader(f"Snapshots for {selected_run}")
            timeline_data = []
            for snap in snapshots:
                summary = snap.get('summary', {})
                timeline_data.append({
                    'day': summary.get('day', 'Unknown'),
                    'colonist_count': summary.get('colonist_count', 0),
                    'min_mood': summary.get('min_mood', 0),
                    'min_health': summary.get('min_health', 0),
                    'food_days': summary.get('food_days', 0),
                    'wealth': summary.get('wealth', 0),
                })
            timeline_df = pd.DataFrame(timeline_data)
            bg_color = "#1e293b" if st.session_state.theme == "dark" else "#ffffff"
            text_color = "#f1f5f9" if st.session_state.theme == "dark" else "#111827"
            col1, col2 = st.columns(2)
            with col1:
                fig_mood = px.line(timeline_df, x='day', y='min_mood', title='Minimum Mood Over Time', markers=True)
                fig_mood.update_layout(plot_bgcolor=bg_color, paper_bgcolor=bg_color, font={"color": text_color})
                st.plotly_chart(fig_mood, width='stretch')
            with col2:
                fig_food = px.line(timeline_df, x='day', y='food_days', title='Food Days Supply Over Time', markers=True)
                fig_food.update_layout(plot_bgcolor=bg_color, paper_bgcolor=bg_color, font={"color": text_color})
                st.plotly_chart(fig_food, width='stretch')
            st.subheader("Snapshot Details")
            for snap in snapshots:
                with st.expander(f"Day: {snap.get('day', 'Unknown')}"):
                    st.json(snap.get('summary', {}))


def capabilities_tab():
    """The capability surface as data: registry, skills, proposals, board."""
    st.header("🧩 Capability Surface")

    registry = _data.load_capability_registry()
    recipes = _data.load_capability_recipes()
    proposals = _data.load_capability_proposals()
    whitelist = _data.load_reflex_whitelist()
    board = _data.load_task_board()

    # --- top line: what the sidecar can do ---------------------------------
    c1, c2, c3, c4 = st.columns(4)
    counts = registry.get("counts") or {}
    with c1:
        st.metric("Tools visible", len(registry.get("tools") or []),
                  help=None if registry.get("available") else
                  "No live server and no cached catalog")
    with c2:
        st.metric("May write live", counts.get("allow", 0),
                  help="Explicitly allow-listed in capability_policy.yaml")
    with c3:
        st.metric("Dry-run only", counts.get("dry-run", 0),
                  help="Writable in principle, never executed without an opt-in")
    with c4:
        st.metric("Forbidden", counts.get("forbid", 0),
                  help="Session-level operations: save/load/return to title")
    if not registry.get("available"):
        st.warning("No tool catalog available. Start the monitor (or SmartRim) once "
                   "to populate the cache at runtime/control/catalog.json.")

    st.divider()

    # --- the registry table ------------------------------------------------
    with st.expander(f"Tool catalog ({len(registry.get('tools') or [])})", expanded=False):
        tools = registry.get("tools") or []
        if not tools:
            st.info("No catalog loaded.")
        else:
            filter_col, search_col = st.columns(2)
            with filter_col:
                policy_filter = st.multiselect(
                    "Policy", ["read", "allow", "dry-run", "forbid"],
                    default=["allow", "dry-run", "forbid"])
            with search_col:
                query = st.text_input("Search tool name")
            rows = []
            for spec in tools:
                policy = spec.get("policy") or "read"
                if policy not in policy_filter:
                    continue
                if query and query.lower() not in spec.get("name", "").lower():
                    continue
                rows.append({
                    "tool": spec.get("name"),
                    "policy": policy,
                    "summary": (spec.get("summary") or "")[:90],
                })
            if rows:
                st.dataframe(pd.DataFrame(rows), width='stretch', height=320)
            else:
                st.info("No tool matches that filter.")

    st.divider()

    # --- skills: shipped recipes + reflex whitelist ------------------------
    left, right = st.columns(2)
    with left:
        st.subheader("Declarative capabilities")
        if not recipes:
            st.info("No recipes in memory/capabilities/recipes/.")
        else:
            for recipe in recipes:
                badge = "🟢 allow" if recipe["policy"] == "allow" else "🟡 dry-run"
                lines = ", ".join(recipe["tools"]) if recipe["tools"] else "no call steps"
                st.markdown(
                    f"**{_h(recipe['id'])}** {badge}<br><small>{_h(recipe['description'])}"
                    f"<br>{_h(recipe['steps'])} step(s) · {_h(lines)}</small>",
                    unsafe_allow_html=True)
    with right:
        st.subheader("Reflex whitelist")
        if not whitelist:
            st.info("No reflex actions in memory/capabilities/reflex.yaml.")
        else:
            for action in whitelist:
                state = "⛔ gated" if action["gated"] else "▶ runnable"
                runs = "dry-run" if action["dry_run"] else "live"
                alerts = ", ".join(_h(alert) for alert in action["alerts"]) or "any"
                st.markdown(
                    f"**{_h(action['id'])}** — {state} <small>({runs})</small><br>"
                    f"<small>alerts: {alerts}</small>",
                    unsafe_allow_html=True)

    st.divider()

    # --- pending proposals: the review queue -------------------------------
    st.subheader("Pending capability proposals")
    if not proposals:
        st.caption("Nothing waiting. The tool-maker loop parks proposals here, "
                   "inert, until a human promotes them.")
    else:
        for proposal in proposals:
            valid = proposal.get("ok") and not proposal.get("errors")
            title = f"{'✅' if valid else '⚠️'} {proposal['id']}"
            with st.expander(title, expanded=not valid):
                st.markdown(f"**Rationale:** {_h(proposal.get('rationale') or '—')}")
                st.markdown(f"**Evidence:** `{_h(proposal.get('evidence') or '—')}`")
                st.markdown(f"**Proposed by:** {_h(proposal.get('proposed_by') or '—')}"
                            f" · *{_h(proposal.get('proposed_at') or '—')}*")
                for error in proposal.get("errors") or []:
                    st.error(_h(error))
                key = proposal["id"]
                if st.checkbox(f"Promote {key} (lands as dry-run)", key=f"promote-{key}") \
                        and st.button(f"Promote {key}", key=f"promote-btn-{key}"):
                    try:
                        ok, detail = _promote_proposal(key)
                    except DashboardMutationDenied as e:
                        st.error(str(e))
                    else:
                        (st.success if ok else st.error)(detail)
                        st.cache_data.clear()
                if st.checkbox(f"Reject {key}", key=f"reject-{key}"):
                    reason = st.text_input("Reason", key=f"reason-{key}")
                    if st.button(f"Reject {key}", key=f"reject-btn-{key}"):
                        try:
                            ok, detail = _reject_proposal(key, reason)
                        except DashboardMutationDenied as e:
                            st.error(str(e))
                        else:
                            (st.success if ok else st.error)(detail)
                            st.cache_data.clear()

    st.divider()

    # --- the planner board -------------------------------------------------
    st.subheader("Task board")
    summary = board.get("summary") or {}
    if not board.get("tasks"):
        st.info("No tasks. The board fills when TASK_BOARD=1 and a planner turn "
                "has been applied.")
    else:
        counts = " · ".join(f"{status}: {count}" for status, count in summary.items())
        st.caption(counts)
        st.dataframe(pd.DataFrame(board["tasks"])[
            ["title", "category", "tier", "status", "action", "retry_count"]],
            width='stretch', height=260)


@_mutation_required
def _promote_proposal(proposal_id: str) -> tuple[bool, str]:
    from smartrim import capability_store
    from smartrim import registry as capability_registry

    try:
        return capability_store.promote(
            proposal_id, registry=capability_registry.get_default())
    except Exception as e:  # a review action must never break the dashboard
        return False, f"promote failed: {e}"


@_mutation_required
def _reject_proposal(proposal_id: str, reason: str) -> tuple[bool, str]:
    from smartrim import capability_store

    try:
        return capability_store.reject(proposal_id, reason=reason)
    except Exception as e:
        return False, f"reject failed: {e}"


@_mutation_required
def _judge_blueprint(blueprint_id: str, outcome: str) -> tuple[bool, str]:
    from smartrim import blueprints

    return blueprints.judge(blueprint_id, outcome)


@_mutation_required
def _edit_blueprint(blueprint_id: str, changes: dict, note: str = "") -> tuple[bool, str]:
    from smartrim.blueprints import edit

    return edit(blueprint_id, changes, note=note)


def blueprints_tab():
    """The remembered-layout library: what worked, and what did not."""
    st.header("🧱 Blueprints")
    from smartrim import blueprints as _blueprints

    rows = _blueprints.load_blueprints()
    counts = _blueprints.summary()
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.metric("Blueprints", counts.get("total", 0))
    with c2:
        st.metric("Proven", counts.get("helped", 0))
    with c3:
        st.metric("Failed", counts.get("failed", 0))
    with c4:
        st.metric("Cautionary", counts.get("cautionary", 0))

    if not rows:
        st.info("No blueprints yet. Promote one from a survey:")
        st.code("python -m smartrim.cli blueprint promote --section defense "
                '--title "..." [--from-survey path]', language=None)
        return

    section = st.selectbox("Section",
                           ["all", *sorted({b.section for b in rows})])
    visible = [b for b in rows if section == "all" or b.section == section]
    for blueprint in visible:
        badge = "🟢" if blueprint.outcome == "helped" else (
            "🔴" if blueprint.outcome == "failed" else "⚪")
        kind = " ⚠️ cautionary" if blueprint.kind == "cautionary" else ""
        counters = (f"{blueprint.times_helped}h / {blueprint.times_failed}f"
                    if (blueprint.times_helped or blueprint.times_failed) else "unproven")
        label = (f"{badge} {blueprint.id} — {blueprint.section}{kind} "
                 f"({blueprint.outcome}, {counters})")
        with st.expander(label):
            st.markdown(f"**{_h(blueprint.title)}**")
            if blueprint.description:
                st.markdown(_h(blueprint.description))
            tags = ", ".join(_h(tag) for tag in blueprint.tags) or "none"
            source_day = blueprint.source_day if blueprint.source_day is not None else "?"
            st.markdown(
                f"<small>source run `{_h(blueprint.source_run or '?')}` · "
                f"day {_h(source_day)} · tags: {tags}</small>",
                unsafe_allow_html=True)
            if blueprint.ascii:
                ascii_block(blueprint.ascii, legend=blueprint.legend,
                            large=blueprint.bounds is None)
            else:
                st.caption("No grid stored in this blueprint.")
            if blueprint.notes:
                st.markdown("**Notes**")
                st.markdown(_h(blueprint.notes))
            key = blueprint.id
            if st.checkbox(f"Judge {key} as helped", key=f"bp-help-{key}") \
                    and st.button("helped", key=f"bp-help-btn-{key}"):
                try:
                    ok, detail = _judge_blueprint(key, "helped")
                except DashboardMutationDenied as e:
                    st.error(str(e))
                else:
                    (st.success if ok else st.error)(detail)
                    st.cache_data.clear()
            if st.checkbox(f"Judge {key} as failed", key=f"bp-fail-{key}") \
                    and st.button("failed", key=f"bp-fail-btn-{key}"):
                try:
                    ok, detail = _judge_blueprint(key, "failed")
                except DashboardMutationDenied as e:
                    st.error(str(e))
                else:
                    (st.success if ok else st.error)(detail)
                    st.cache_data.clear()
            _blueprint_edit_form(blueprint)


def _blueprint_edit_form(blueprint):
    """Edit one blueprint through its store.

    ``ascii``, ``legend``, ``bounds``, ``center`` and the ``source_*``
    provenance are evidence — the survey the layout came from — so they are
    read-only here: a UI must not rewrite what the agent actually saw. Everything
    operator-owned (title, description, tags, notes, kind, outcome, section) is
    editable, validated, and recorded in the edit trail.
    """
    from smartrim import blueprints as _blueprints
    from smartrim.blueprints import EDITABLE_BLUEPRINT_FIELDS

    sections = sorted(_blueprints.SECTIONS)
    outcomes = list(_blueprints.OUTCOMES)
    with st.form(key=f"bp-edit-{blueprint.id}"):
        st.caption("Editing rewrites this blueprint's YAML. The map, legend, "
                   "bounds and provenance are evidence and stay read-only.")
        title = st.text_input("Title", value=blueprint.title)
        description = st.text_area("Description", value=blueprint.description,
                                   height=80)
        tags = st.text_input("Tags (comma-separated)",
                             value=", ".join(blueprint.tags))
        notes = st.text_area("Notes", value=blueprint.notes, height=100)
        kind = st.selectbox("Kind", list(_blueprints.KINDS),
                            index=list(_blueprints.KINDS).index(blueprint.kind)
                            if blueprint.kind in _blueprints.KINDS else 0)
        outcome = st.selectbox(
            "Outcome", outcomes,
            index=outcomes.index(blueprint.outcome)
            if blueprint.outcome in outcomes else 0)
        section = st.selectbox(
            "Section", sections,
            index=sections.index(blueprint.section)
            if blueprint.section in sections else 0)
        note = st.text_input("Note for the edit trail (optional)")
        if st.form_submit_button(f"Save {blueprint.id}"):
            try:
                ok, detail = _edit_blueprint(blueprint.id, {
                    "title": title, "description": description, "tags": tags,
                    "notes": notes, "kind": kind, "outcome": outcome,
                    "section": section,
                }, note=note)
            except DashboardMutationDenied as e:
                st.error(str(e))
            else:
                (st.success if ok else st.error)(detail)
                if ok:
                    st.cache_data.clear()
    st.caption("Editable fields: " + ", ".join(EDITABLE_BLUEPRINT_FIELDS))


def survey_tab():
    """What the agent believes the base looks like: ASCII layers + sections."""
    st.header("🗺 Colony Survey")
    survey = _data.load_latest_survey()
    if not survey.get("available"):
        st.info("No survey yet. The monitor writes one per day (or run "
                "`python -m smartrim.cli survey --save`).")
        return

    st.caption(f"run {survey.get('run_id')} · day {survey.get('day')} · "
               f"{survey.get('timestamp')}")
    summary = _survey_summary_line(survey)
    st.markdown(f"**{_h(summary)}**")

    layers = survey.get("ascii_layers") or {}
    if layers:
        names = [n for n in ("overview", "terrain") if layers.get(n)]
        choice = st.radio("Layer", names, horizontal=True)
        layer = layers.get(choice) or {}
        bounds = (survey.get("ascii_bounds") or {}).get(choice)
        if bounds:
            st.caption(f"bounds x {bounds[0]}..{bounds[2]}, z {bounds[1]}..{bounds[3]}"
                       f" · 1 char ≈ {layer.get('scale', 1)} cell(s)")
        ascii_block(layer.get("ascii"), legend=layer.get("legend"),
                    large=(choice == "terrain"))
        orientation = layer.get("orientation")
        if orientation:
            st.caption(orientation)
    else:
        st.warning("No ASCII layer in this survey (the map call failed or was "
                   "skipped). Sections below are still usable.")

    st.subheader("Sections")
    sections = survey.get("sections") or {}
    for name, section in sections.items():
        with st.expander(f"{name.title()} ({'ok' if section.get('available') else 'n/a'})"):
            st.json(section)

    gaps = survey.get("gaps") or []
    st.subheader("Findings")
    if gaps:
        for gap in gaps:
            st.markdown(
                f"- **{_h(gap.get('title'))}** "
                f"<small>(evidence `{_h(gap.get('evidence'))}`, "
                f"action `{_h(gap.get('action') or 'none')}`)</small>",
                unsafe_allow_html=True,
            )
    else:
        st.info("No spatial findings in this survey.")

    history = _data.load_surveys(limit=6)
    if len(history) > 1:
        st.caption("Survey history: " + ", ".join(
            f"day {s.get('day')}" for s in history))


def _survey_summary_line(survey) -> str:
    from smartrim import survey as _survey

    return _survey.survey_summary(survey)


def debrief_viewer_tab():
    st.header("📝 Debrief Viewer")
    debriefs = load_debriefs()
    if not debriefs:
        st.info("No debriefs found.")
        return
    debrief_options = [d['filename'] for d in debriefs]
    selected_debrief = st.selectbox("Select Debrief", options=debrief_options)
    if selected_debrief:
        debrief_content = next(d['content'] for d in debriefs if d['filename'] == selected_debrief)
        st.markdown(_h(debrief_content))


@_mutation_required
def _capture_timelapse(run_id: str):
    from smartrim.timelapse import capture

    return capture(run_id)


@_mutation_required
def _build_timelapse(run_id: str):
    from smartrim.timelapse import build_gif

    return build_gif(run_id)


def timelapse_tab():
    st.header("🎞 Timelapse")
    try:
        from smartrim.timelapse import list_captures
    except Exception as e:
        st.error(f"Timelapse module unavailable: {e}")
        return
    run_id = resolve_run_id()
    data = list_captures(run_id)
    if data["run_id"] is None:
        st.info("No active run — no captures yet. Start the monitor to begin a session.")
        return
    st.write(f"Run: {data['run_id']}  |  Captures: {len(data['files'])}")
    c1, c2 = st.columns(2)
    with c1:
        if st.button("📸 Capture now", width='stretch'):
            try:
                r = _capture_timelapse(data['run_id'])
            except DashboardMutationDenied as e:
                st.error(str(e))
            except Exception as e:
                st.error(str(e))
            else:
                st.write(r)
                st.cache_data.clear()
    with c2:
        if st.button("🎞 Build GIF", width='stretch'):
            try:
                r = _build_timelapse(data['run_id'])
            except DashboardMutationDenied as e:
                st.error(str(e))
            except Exception as e:
                st.error(str(e))
            else:
                st.write(r)
                st.cache_data.clear()
    files = data["files"]
    d = data["dir"]
    if not files:
        st.info("No captures yet. Enable TIMELAPSE_ENABLED and wait for configured hours, or click Capture now.")
        return
    latest = os.path.join(d, files[-1])
    st.image(latest, caption=f"Latest: {files[-1]}", width='stretch')
    gif_path = os.path.join(d, "timelapse.gif")
    if os.path.exists(gif_path):
        st.subheader("Animated GIF")
        st.image(gif_path)
    st.subheader("Browse frames")
    idx = st.slider("Frame", 0, len(files) - 1, len(files) - 1)
    st.image(os.path.join(d, files[idx]), caption=files[idx], width='stretch')


# ---------- Main ----------

def main():
    st.markdown('<h1 class="main-header">🎮 SmartRim</h1>', unsafe_allow_html=True)

    # Sidebar
    with st.sidebar:
        st.markdown("### Navigation")
        mode = st.radio(
            "View",
            ["🎯 Command Center", "📡 Live Monitor", "🧩 Capability Surface",
             "🗺 Survey", "🧱 Blueprints", "🎞 Timelapse", "📚 Advice Browser",
             "📖 Lesson Explorer", "📈 Run History", "📝 Debrief Viewer"],
            index=0,
        )
        st.divider()

        # Theme toggle
        st.markdown("### Appearance")
        theme = st.selectbox("Theme", ["light", "dark"], index=0 if st.session_state.theme == "light" else 1)
        if theme != st.session_state.theme:
            st.session_state.theme = theme
            st.rerun()
        st.divider()
        st.markdown("### Write access")
        _mutation_auth_panel()
        st.divider()
        # Session details (moved from top bar)
        try:
            gs = get_live_game_state()
        except Exception:
            gs = None
        if gs:
            cond = gs.get("conditions") or {}
            temp = (cond.get("temperature") or {}).get("outdoorC", "?")
            hour = cond.get("hour", "?")
            day = gs.get("daysPassed", "?")
            storyteller = gs.get("storyteller", "?")
            difficulty = gs.get("difficulty", "?")
            paused = "⏸ PAUSED" if gs.get("paused") else "▶ running"
            reflex = "● live" if _reflex_enabled() else "○ off"
            dry = "dry" if _reflex_dry_run() else "LIVE"
            st.markdown("### Session")
            st.markdown(f"**Day {_h(day)}** · Hour {_h(hour)} · {_h(temp)}°C")
            st.markdown(f"{_h(storyteller)} · {_h(difficulty)}")
            st.markdown(f"{paused} · reflex {reflex} ({dry})")
            st.markdown(f"Colonists: {_h(gs.get('colonistCount', '?'))}")
        else:
            st.markdown("### Session")
            st.error("Game not connected")
        st.divider()
        st.markdown("### Auto-refresh")
        refresh = st.selectbox("Interval (s)", [0, 5, 10, 30], index=2,
                               help="0 disables auto-refresh")
        run_every = None if refresh == 0 else refresh
        st.divider()
        st.caption(f"Run: {resolve_run_id() or 'no active run'} · {datetime.now().strftime('%H:%M:%S')}")

    if mode == "🎯 Command Center":
        # Define fragment with chosen interval
        @st.fragment(run_every=run_every)
        def _cc():
            command_center_body()
        _cc()
    elif mode == "📡 Live Monitor":
        live_monitor_tab()
    elif mode == "🧩 Capability Surface":
        capabilities_tab()
    elif mode == "🗺 Survey":
        survey_tab()
    elif mode == "🧱 Blueprints":
        blueprints_tab()
    elif mode == "🎞 Timelapse":
        timelapse_tab()
    elif mode == "📚 Advice Browser":
        advice_browser_tab()
    elif mode == "📖 Lesson Explorer":
        lesson_explorer_tab()
    elif mode == "📈 Run History":
        run_history_tab()
    elif mode == "📝 Debrief Viewer":
        debrief_viewer_tab()


if __name__ == "__main__":
    main()
