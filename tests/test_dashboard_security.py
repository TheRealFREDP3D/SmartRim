"""Dashboard HTML escaping and fail-closed mutation authorization regressions."""

import json
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace

import pytest

from smartrim import (
    blueprints,
    capability_store,
    counselor,
    dashboard,
    data,
    lesson_store,
    timelapse,
)
from smartrim.dashboard_security import (
    MutationAccess,
    authorize_mutation,
    bearer_token,
    escape_html,
    is_loopback_address,
)

XSS = '</div><script>alert("xss")</script><img src=x onerror=alert(1)> & "\''


class _Context:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _Slot(_Context):
    success = error = info = warning = lambda self, *a, **kw: None


class RecordingStreamlit:
    """Small Streamlit stand-in for rendering the dashboard's data-only tabs."""

    def __init__(self):
        self.markdown_calls = []
        self.session_state = SimpleNamespace(theme="light")
        self.cache_data = SimpleNamespace(clear=lambda: None)

    def markdown(self, body, unsafe_allow_html=False, **kwargs):
        self.markdown_calls.append((str(body), unsafe_allow_html))
        return None

    def columns(self, spec, **kwargs):
        return [_Context() for _ in range(spec if isinstance(spec, int) else len(spec))]

    def expander(self, label, expanded=False, **kwargs):
        return _Context()

    def form(self, **kwargs):
        return _Context()

    def empty(self):
        return _Slot()

    def button(self, *args, **kwargs):
        return False

    def checkbox(self, *args, **kwargs):
        return False

    def form_submit_button(self, *args, **kwargs):
        return False

    def selectbox(self, label, options, index=0, **kwargs):
        options = list(options)
        return options[index]

    def radio(self, label, options, index=0, **kwargs):
        options = list(options)
        return options[index]

    def multiselect(self, label, options, default=None, **kwargs):
        return list(options if default is None else default)

    def text_input(self, label, value="", **kwargs):
        return value

    def text_area(self, label, value="", **kwargs):
        return value

    def number_input(self, label, value=0, **kwargs):
        return value

    def slider(self, label, min_value, max_value, value=None, **kwargs):
        return min_value if value is None else value

    def dataframe(self, *args, **kwargs):
        return None

    def plotly_chart(self, *args, **kwargs):
        return None

    def metric(self, *args, **kwargs):
        return None

    def caption(self, *args, **kwargs):
        return None

    def subheader(self, *args, **kwargs):
        return None

    def header(self, *args, **kwargs):
        return None

    def divider(self, *args, **kwargs):
        return None

    def info(self, *args, **kwargs):
        return None

    def warning(self, *args, **kwargs):
        return None

    def error(self, *args, **kwargs):
        return None

    def success(self, *args, **kwargs):
        return None

    def write(self, *args, **kwargs):
        return None

    def json(self, *args, **kwargs):
        return None

    def image(self, *args, **kwargs):
        return None

    def code(self, *args, **kwargs):
        return None

    def download_button(self, *args, **kwargs):
        return None

    def rerun(self, *args, **kwargs):
        return None


def _assert_escaped_rendering(st):
    class Tags(HTMLParser):
        def __init__(self):
            super().__init__()
            self.names = set()
            self.attrs = []

        def handle_starttag(self, tag, attrs):
            self.names.add(tag)
            self.attrs.extend(attrs)

    bodies = [body for body, _ in st.markdown_calls]
    unsafe = [body for body, is_unsafe in st.markdown_calls if is_unsafe]
    assert unsafe, "the test must exercise at least one trusted HTML template"
    for body in bodies:
        parser = Tags()
        parser.feed(body)
        assert parser.names.isdisjoint({"script", "img", "svg", "iframe", "object", "embed"})
        assert not any(name.lower().startswith("on") for name, _value in parser.attrs)
        if body in unsafe:
            assert XSS not in body
    assert any("&lt;script&gt;" in body for body in bodies)
    assert any("&lt;img" in body for body in bodies)


class TestHtmlEscaping:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (XSS, ("&lt;/div&gt;&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;"
                   "&lt;img src=x onerror=alert(1)&gt; &amp; &quot;&#x27;")),
            (None, ""),
            (12, "12"),
        ],
    )
    def test_escape_html_covers_markup_and_attribute_contexts(self, value, expected):
        assert escape_html(value) == expected

    @pytest.mark.parametrize("alert_type", ["urgent", "warning"])
    def test_command_center_escapes_alerts_colonists_jobs_and_actions(
        self, alert_type, monkeypatch,
    ):
        st = RecordingStreamlit()
        monkeypatch.setattr(dashboard, "st", st)
        monkeypatch.setattr(dashboard, "get_live_game_state", lambda: {"paused": False})
        monkeypatch.setattr(dashboard, "load_current_alerts", lambda: [
            {"type": alert_type, "message": XSS, "timestamp": XSS},
        ])
        monkeypatch.setattr(dashboard, "load_dismissed_alerts", list)
        monkeypatch.setattr(dashboard, "_game_colonists", lambda state: [
            {"name": XSS, "mood": XSS, "health": XSS, "job": XSS,
             "skills": {}, "needs": {}, "healthConditions": [], "equipment": []},
        ])
        game_alert = {"priority": "High", "label": XSS, "explanation": XSS}
        recent_message = {"tick": XSS, "text": XSS}
        monkeypatch.setattr(dashboard, "_game_alerts", lambda state: (
            [game_alert], [recent_message],
        ))
        monkeypatch.setattr(dashboard, "fetch_resources", lambda: {
            "resources": [{"label": "Meal " + XSS, "count": 4}],
        })
        monkeypatch.setattr(dashboard, "load_run_snapshots", lambda run_id: [])
        monkeypatch.setattr(dashboard, "load_reflex_actions", lambda limit=8: [
            {"timestamp": XSS, "action": XSS, "message": XSS,
             "would_do": XSS, "dry_run": True, "success": False},
        ])
        monkeypatch.setattr(dashboard, "load_lessons", list)
        monkeypatch.setattr(dashboard, "load_all_advice", list)
        monkeypatch.setattr(dashboard, "resolve_run_id", lambda: None)

        dashboard.command_center_body()

        _assert_escaped_rendering(st)

    def test_live_monitor_escapes_alert_severity_message_and_timestamp(self, monkeypatch):
        st = RecordingStreamlit()
        monkeypatch.setattr(dashboard, "st", st)
        monkeypatch.setattr(dashboard, "get_live_game_state", lambda: {
            "daysPassed": 1, "colonistCount": 1, "wealthTotal": 2,
            "difficulty": XSS,
        })
        monkeypatch.setattr(dashboard, "load_current_alerts", lambda: [
            {"type": XSS, "message": XSS, "timestamp": XSS},
        ])

        class EmptyClient:
            def __init__(self, *args, **kwargs):
                pass

            def call_tool(self, name):
                return {}

        monkeypatch.setattr("smartrim.game_client.SmartRimClient", EmptyClient)

        dashboard.live_monitor_tab()

        _assert_escaped_rendering(st)
        assert 'class="status-info"' in st.markdown_calls[0][0]

    def test_capability_surface_escapes_recipes_whitelist_and_proposals(self, monkeypatch):
        st = RecordingStreamlit()
        monkeypatch.setattr(dashboard, "st", st)
        monkeypatch.setattr(dashboard._data, "load_capability_registry", lambda: {
            "available": True, "tools": [], "counts": {},
        })
        monkeypatch.setattr(dashboard._data, "load_capability_recipes", lambda: [
            {"id": XSS, "description": XSS, "policy": "allow",
             "tools": [XSS], "steps": 1},
        ])
        monkeypatch.setattr(dashboard._data, "load_reflex_whitelist", lambda: [
            {"id": XSS, "alerts": [XSS], "gated": False, "dry_run": True},
        ])
        monkeypatch.setattr(dashboard._data, "load_capability_proposals", lambda: [
            {"id": XSS, "ok": True, "errors": [], "rationale": XSS,
             "evidence": XSS, "proposed_by": XSS, "proposed_at": XSS},
        ])
        monkeypatch.setattr(dashboard._data, "load_task_board", lambda: {
            "tasks": [], "summary": {},
        })

        dashboard.capabilities_tab()

        _assert_escaped_rendering(st)

    def test_blueprints_escape_provenance_tags_notes_and_ascii(self, monkeypatch):
        st = RecordingStreamlit()
        monkeypatch.setattr(dashboard, "st", st)
        blueprint = SimpleNamespace(
            id=XSS, section=XSS, outcome=XSS, kind=XSS,
            times_helped=0, times_failed=0, title=XSS, description=XSS,
            source_run=XSS, source_day=XSS, tags=[XSS], ascii=XSS,
            legend=XSS, bounds=None, notes=XSS,
        )
        monkeypatch.setattr(blueprints, "load_blueprints", lambda: [blueprint])
        monkeypatch.setattr(blueprints, "summary", dict)

        dashboard.blueprints_tab()

        _assert_escaped_rendering(st)

    def test_survey_escapes_summary_findings_and_ascii_layers(self, monkeypatch):
        st = RecordingStreamlit()
        monkeypatch.setattr(dashboard, "st", st)
        monkeypatch.setattr(dashboard._data, "load_latest_survey", lambda: {
            "available": True, "run_id": XSS, "day": XSS, "timestamp": XSS,
            "ascii_layers": {"overview": {
                "ascii": XSS, "legend": XSS, "scale": 1, "orientation": XSS,
            }},
            "ascii_bounds": {}, "sections": {},
            "gaps": [{"title": XSS, "evidence": XSS, "action": XSS}],
        })
        monkeypatch.setattr(dashboard._data, "load_surveys", lambda limit=20: [])
        monkeypatch.setattr(dashboard, "_survey_summary_line", lambda survey: XSS)

        dashboard.survey_tab()

        _assert_escaped_rendering(st)

    def test_debrief_markdown_is_escaped_even_without_raw_html_enabled(self, monkeypatch):
        st = RecordingStreamlit()
        monkeypatch.setattr(dashboard, "st", st)
        monkeypatch.setattr(dashboard, "load_debriefs", lambda: [
            {"filename": XSS, "content": XSS},
        ])

        dashboard.debrief_viewer_tab()

        body, unsafe = st.markdown_calls[0]
        assert unsafe is False
        assert "<script>" not in body
        assert "&lt;script&gt;" in body


def test_lesson_editor_statuses_match_the_persisted_schema(monkeypatch):
    class StatusRecording(RecordingStreamlit):
        def selectbox(self, label, options, index=0, **kwargs):
            self.status_options = list(options)
            return options[index]

    st = StatusRecording()
    monkeypatch.setattr(dashboard, "st", st)
    dashboard._lesson_edit_form({"id": "L-0001", "status": "active"})
    schema = json.loads(
        (Path(__file__).parents[1] / "schemas" / "lesson.schema.json").read_text(
            encoding="utf-8"
        )
    )
    assert st.status_options == schema["properties"]["status"]["enum"]


class TestMutationAuthorization:
    @pytest.mark.parametrize("address", [
        "127.0.0.1", "127.0.0.2", "::1", "[::1]", "localhost", "LOCALHOST.",
        "::ffff:127.0.0.1",
    ])
    def test_literal_loopback_bind_plus_bearer_token_allows_writes(self, address):
        access = authorize_mutation(
            server_address=address,
            configured_token="secret-token",
            authorization="Bearer secret-token",
        )
        assert access.allowed and access.authenticated and access.loopback
        assert access.read_only is False

    def test_browser_session_token_allows_writes_without_a_header(self):
        access = authorize_mutation(
            server_address="127.0.0.1",
            configured_token="secret-token",
            session_token="secret-token",
        )
        assert access.allowed

    def test_valid_session_token_still_works_with_an_unrelated_bearer_header(self):
        access = authorize_mutation(
            server_address="127.0.0.1",
            configured_token="secret-token",
            authorization="Bearer unrelated",
            session_token="secret-token",
        )
        assert access.allowed

    def test_non_ascii_tokens_are_compared_without_crashing(self):
        access = authorize_mutation(
            server_address="127.0.0.1",
            configured_token="sëcret-token",
            session_token="sëcret-token",
        )
        assert access.allowed is True
        wrong = authorize_mutation(
            server_address="127.0.0.1",
            configured_token="sëcret-token",
            authorization="Bearer wröng-token",
        )
        assert wrong.allowed is False

    @pytest.mark.parametrize("address", [None, "", "0.0.0.0", "::", "192.0.2.10"])
    def test_non_loopback_or_unknown_bind_fails_closed_even_with_a_valid_token(self, address):
        access = authorize_mutation(
            server_address=address,
            configured_token="secret-token",
            authorization="Bearer secret-token",
        )
        assert access.allowed is False
        assert access.authenticated is True
        assert access.loopback is False
        assert access.read_only is True
        assert "loopback" in access.reason

    def test_missing_configured_token_keeps_local_use_read_only(self):
        access = authorize_mutation(
            server_address="127.0.0.1",
            configured_token="",
            authorization="Bearer anything",
        )
        assert access.allowed is False and access.read_only is True
        assert access.loopback is True
        assert "SMARTRIM_DASHBOARD_TOKEN" in access.reason

    @pytest.mark.parametrize("authorization", [
        None, "", "secret-token", "Basic secret-token", "Bearer",
        "Bearer secret-token extra", "Bearer wrong-token",
    ])
    def test_missing_malformed_or_wrong_credentials_are_denied(self, authorization):
        access = authorize_mutation(
            server_address="127.0.0.1",
            configured_token="secret-token",
            authorization=authorization,
        )
        assert access.allowed is False and access.authenticated is False

    def test_remote_writes_require_explicit_opt_in_and_authentication(self):
        kwargs = {
            "server_address": "0.0.0.0",
            "configured_token": "secret-token",
            "authorization": "Bearer secret-token",
        }
        assert authorize_mutation(**kwargs).allowed is False
        assert authorize_mutation(**kwargs, allow_remote=True).allowed is True
        assert authorize_mutation(
            **{**kwargs, "authorization": "Bearer wrong"}, allow_remote=True,
        ).allowed is False
        assert authorize_mutation(
            **{**kwargs, "configured_token": ""}, allow_remote=True,
        ).allowed is False

    @pytest.mark.parametrize(("value", "expected"), [
        ("127.0.0.1", True), ("::1", True), ("localhost.", True),
        ("0.0.0.0", False), ("example.com", False), (None, False),
        ("127.0.0.1:8501", False), ("[::1]:8501", False),
    ])
    def test_loopback_detection_is_literal_and_strict(self, value, expected):
        assert is_loopback_address(value) is expected

    @pytest.mark.parametrize(("header", "expected"), [
        ("Bearer abc", "abc"), ("bEaReR abc", "abc"), ("Bearer   abc", "abc"),
        ("Basic abc", None), ("Bearer", None), ("Bearer a b", None), (None, None),
    ])
    def test_bearer_parser_rejects_ambiguous_headers(self, header, expected):
        assert bearer_token(header) == expected

    def test_streamlit_adapter_uses_bind_bearer_and_session_state(self, monkeypatch):
        fake_st = SimpleNamespace(
            config=SimpleNamespace(get_option=lambda name: "127.0.0.1"),
            context=SimpleNamespace(headers={"authorization": "Bearer secret-token"}),
            session_state={},
        )
        monkeypatch.setattr(dashboard, "st", fake_st)
        monkeypatch.setenv("SMARTRIM_DASHBOARD_TOKEN", "secret-token")
        monkeypatch.delenv("SMARTRIM_DASHBOARD_ALLOW_REMOTE", raising=False)
        assert dashboard._mutation_access().allowed is True

        fake_st.context.headers = {}
        fake_st.session_state["dashboard_session_token"] = "secret-token"
        assert dashboard._mutation_access().allowed is True

        fake_st.config.get_option = lambda name: None
        assert dashboard._mutation_access().allowed is False

    def test_streamlit_adapter_honors_explicit_authenticated_remote_opt_in(self, monkeypatch):
        fake_st = SimpleNamespace(
            config=SimpleNamespace(get_option=lambda name: "0.0.0.0"),
            context=SimpleNamespace(headers={"Authorization": "Bearer secret-token"}),
            session_state={},
        )
        monkeypatch.setattr(dashboard, "st", fake_st)
        monkeypatch.setenv("SMARTRIM_DASHBOARD_TOKEN", "secret-token")
        monkeypatch.setenv("SMARTRIM_DASHBOARD_ALLOW_REMOTE", "1")
        assert dashboard._mutation_access().allowed is True


class TestMutationGuards:
    @pytest.fixture()
    def denied(self, monkeypatch):
        denied = MutationAccess(False, False, True, "mutations disabled for test")
        monkeypatch.setattr(dashboard, "_mutation_access", lambda: denied)

        def forbidden(*args, **kwargs):
            pytest.fail("a denied dashboard mutation reached its side effect")

        for module, names in (
            (data, ("dismiss_alert",)),
            (counselor, ("pause", "resume", "daily_summary")),
            (lesson_store, ("update_lesson",)),
            (capability_store, ("promote", "reject")),
            (blueprints, ("judge", "edit")),
            (timelapse, ("capture", "build_gif")),
        ):
            for name in names:
                monkeypatch.setattr(module, name, forbidden)
        return denied

    @pytest.mark.parametrize("operation", [
        lambda: dashboard.dismiss_alert(XSS, "urgent"),
        lambda: dashboard._pause_game(),
        lambda: dashboard._resume_game(),
        lambda: dashboard._daily_summary(),
        lambda: dashboard._edit_lesson("L-0001", {"title": XSS}),
        lambda: dashboard._promote_proposal("proposal"),
        lambda: dashboard._reject_proposal("proposal", "no"),
        lambda: dashboard._judge_blueprint("blueprint", "helped"),
        lambda: dashboard._edit_blueprint("blueprint", {"title": XSS}),
        lambda: dashboard._capture_timelapse("run-test"),
        lambda: dashboard._build_timelapse("run-test"),
    ])
    def test_every_dashboard_mutation_boundary_fails_before_side_effects(
        self, denied, operation,
    ):
        with pytest.raises(dashboard.DashboardMutationDenied, match="mutations disabled"):
            operation()

    def test_guard_allows_an_authorized_operation(self, monkeypatch):
        calls = []
        monkeypatch.setattr(dashboard, "_mutation_access", lambda: MutationAccess(
            True, True, True, "test authorization",
        ))

        @dashboard._mutation_required
        def operation(value):
            calls.append(value)
            return value

        assert operation("ok") == "ok"
        assert calls == ["ok"]
