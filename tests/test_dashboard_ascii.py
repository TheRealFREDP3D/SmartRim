"""ASCII rendering in the dashboard: the grid needs a monospace font.

`st.code` was not enough: its font stack falls back to a proportional face when
the pinned one is missing, and a grid of characters is only readable when every
character occupies the same width. The dashboard renders every grid through
``ascii_block``, which pins an explicit stack (``.ascii-map``), escapes the HTML
and keeps `white-space: pre` with no wrapping — these tests pin all three.
"""

from smartrim import dashboard


class TestAsciiBlock:
    def test_renders_in_a_monospace_pre_with_the_grid_escaped(self, monkeypatch):
        import streamlit as st

        calls = []
        original = st.markdown

        def spy(body, unsafe_allow_html=False):
            calls.append((body, unsafe_allow_html))
            return original(body, unsafe_allow_html=unsafe_allow_html)

        monkeypatch.setattr(st, "markdown", spy)
        dashboard.ascii_block("#####\n#...#\n#####")

        assert len(calls) == 1
        body, unsafe = calls[0]
        assert unsafe is True, "raw HTML is required to pin the font"
        assert '<pre class="ascii-map">' in body
        assert "#####\n#...#\n#####" in body

    def test_escapes_html_so_a_grid_cannot_inject_markup(self, monkeypatch):
        import streamlit as st

        captured = []
        monkeypatch.setattr(
            st, "markdown", lambda body, unsafe_allow_html=False: captured.append(body)
        )
        dashboard.ascii_block("### <script>alert(1)</script>")
        assert "<script>" not in captured[0]
        assert "&lt;script&gt;" in captured[0]

    def test_the_legend_rides_along_in_a_smaller_block(self, monkeypatch):
        import streamlit as st

        captured = []
        monkeypatch.setattr(
            st, "markdown", lambda body, unsafe_allow_html=False: captured.append(body)
        )
        dashboard.ascii_block("###", legend="# wall\n. ground")
        assert len(captured) == 2
        assert '<pre class="ascii-map ascii-legend">' in captured[1]
        assert "# wall" in captured[1]

    def test_no_legend_means_one_block(self, monkeypatch):
        import streamlit as st

        captured = []
        monkeypatch.setattr(
            st, "markdown", lambda body, unsafe_allow_html=False: captured.append(body)
        )
        dashboard.ascii_block("###")
        assert len(captured) == 1

    def test_large_asks_for_the_larger_size_class(self, monkeypatch):
        import streamlit as st

        captured = []
        monkeypatch.setattr(
            st, "markdown", lambda body, unsafe_allow_html=False: captured.append(body)
        )
        dashboard.ascii_block("###", large=True)
        assert 'class="ascii-map ascii-map-lg"' in captured[0]

    def test_an_empty_grid_still_renders_a_block(self, monkeypatch):
        import streamlit as st

        captured = []
        monkeypatch.setattr(
            st, "markdown", lambda body, unsafe_allow_html=False: captured.append(body)
        )
        dashboard.ascii_block(None)
        assert '<pre class="ascii-map">' in captured[0]


class TestAsciiCss:
    """The stylesheet must pin the stack in both themes."""

    def test_both_themes_pin_a_monospace_stack(self):
        for theme in ("dark", "light"):
            css = dashboard.get_theme_css(theme)
            assert ".ascii-map {" in css, theme
            assert "Consolas" in css, "the Windows default must come first"
            assert "monospace" in css, "the generic fallback must close the chain"
            assert "white-space: pre" in css, "leading/trailing spaces must survive"
            assert "letter-spacing: 0" in css, "spacing would skew the grid"
            assert "overflow-x: auto" in css, "a wide layer scrolls, never wraps"

    def test_the_dark_and_light_themes_differ_in_colour_only(self):
        dark = dashboard.get_theme_css("dark")
        light = dashboard.get_theme_css("light")
        assert "background: #0b1120" in dark
        assert "background: #f8fafc" in light

    def test_the_grids_go_through_ascii_block(self):
        """Regression: st.code's font stack broke the grid."""
        import inspect

        survey = inspect.getsource(dashboard.survey_tab)
        assert "ascii_block(" in survey
        assert 'ascii_block(layer.get("ascii")' in survey
        assert "st.code(layer" not in survey
        blueprint = inspect.getsource(dashboard.blueprints_tab)
        assert "ascii_block(blueprint.ascii" in blueprint
        assert "st.code(blueprint.ascii" not in blueprint
