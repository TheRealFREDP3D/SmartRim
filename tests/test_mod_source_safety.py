"""Static regressions for C# safety paths that have no in-game test runner."""

from pathlib import Path

ROOT = Path(__file__).parents[1] / "SmartRimMod"
SOURCE = ROOT / "Source"


def _source(name):
    return (SOURCE / name).read_text(encoding="utf-8")


def test_mod_never_mutates_long_event_handler_from_http_threads():
    for path in SOURCE.glob("*.cs"):
        assert "LongEventHandler.QueueLongEvent" not in path.read_text(encoding="utf-8")


def test_main_tab_does_not_make_blocking_self_http_calls():
    text = _source("MainTabWindow_SmartRim.cs")
    assert "HttpWebRequest" not in text
    assert "WebRequest.Create" not in text
    assert "CounselorMethods.LatestAdviceForUi" in text
    assert "FullAutoMethods.RecordHumanAction" in text


def test_ui_selection_does_not_serialize_live_pawns():
    text = _source("UiMethods.cs")
    assert "ToObject<Pawn>" not in text
    assert "JToken.FromObject(new { pawn })" not in text
    assert text.count("MainThreadQueue.Run") >= 2


def test_full_auto_plan_execution_is_fail_closed():
    text = _source("FullAutoMethods.cs")
    assert "Full-auto plan execution is disabled" in text
    execute = text.split("private static JObject ExecutePlan", 1)[1].split("internal static bool TryReserve", 1)[0]
    assert "EnqueueMainThreadAction" not in execute
    assert "RpcRegistry.Dispatch" not in execute
    assert "TryReserve" in text
    assert "EnsureDailyReset" in text
    assert "RecordHumanAction" in text


def test_http_server_has_auth_limits_and_generation_lifecycle():
    text = _source("SmartRimMod.cs")
    assert "ModAuth.IsAuthorized" in text
    assert "_ = ModAuth.Token" in text
    assert "MaxBodyBytes" in text
    assert "MaxQueuedRequests" in text
    assert "TimeoutManager" not in text
    assert "WriteTimeout" not in text
    assert "ReadTimeout" not in text
    assert "pending.Wait(5000)" in text
    assert "write.Wait(5000)" in text
    assert "class ServerGeneration" in text
    assert ".Join(2000)" in text
    lifecycle = _source("SmartRimModClass.cs")
    assert "SmartRimMod.ConfigureServer()" in lifecycle
    assert "LoadAllPlayData" in lifecycle
    assert "LongEventHandler.ExecuteWhenFinished" in lifecycle


def test_real_human_input_is_observed_on_the_gui_thread():
    text = _source("HarmonyPatches.cs")
    assert "GameInfo.GameInfoOnGUI" in text
    assert "UIRoot.UIRootOnGUI" in text
    assert "current.rawType" in text
    assert "FullAutoMethods.RecordHumanAction" in text
    full_auto = _source("FullAutoMethods.cs")
    assert "cannot be reset over HTTP" in full_auto


def test_copy_to_mods_includes_defs():
    text = (ROOT / "SmartRimMod.csproj").read_text(encoding="utf-8")
    assert '<DefFiles Include="Defs\\**\\*.xml" />' in text


def test_production_logging_is_not_per_job_or_per_request():
    assert "Job executed" not in _source("MainThreadQueue.cs")
    server = _source("SmartRimMod.cs")
    assert '#if DEBUG\n            Log.Message($"[SmartRim] Dispatching:' in server
