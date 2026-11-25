using Newtonsoft.Json;
using RimWorld;
using System.Collections.Generic;
using Verse;

namespace SmartRimMod
{
    public class SmartRimSettings : ModSettings
    {
        private string _counselorMode = "off";
        internal bool _serverEnabled = true;
        private Dictionary<string, string> _mapCounselorModes = new Dictionary<string, string>();
        private Dictionary<string, string> _mapCachedSummaries = new Dictionary<string, string>();
        private Dictionary<string, long> _mapSummaryTicks = new Dictionary<string, long>();

        public string CounselorMode
        {
            get => _counselorMode;
            set => _counselorMode = value;
        }

        public bool ServerEnabled
        {
            get => _serverEnabled;
            set => _serverEnabled = value;
        }

        public override void ExposeData()
        {
            base.ExposeData();
            Scribe_Values.Look(ref _counselorMode, "counselorMode", "off");
            Scribe_Values.Look(ref _serverEnabled, "serverEnabled", true);
            
            Scribe_Collections.Look(ref _mapCounselorModes, "mapCounselorModes", LookMode.Value, LookMode.Value);
            Scribe_Collections.Look(ref _mapCachedSummaries, "mapCachedSummaries", LookMode.Value, LookMode.Value);
            Scribe_Collections.Look(ref _mapSummaryTicks, "mapSummaryTicks", LookMode.Value, LookMode.Value);

            _mapCounselorModes ??= new Dictionary<string, string>();
            _mapCachedSummaries ??= new Dictionary<string, string>();
            _mapSummaryTicks ??= new Dictionary<string, long>();
        }

        public string GetCounselorMode(Map map)
        {
            if (map == null) return _counselorMode;
            string key = GetMapKey(map);
            if (_mapCounselorModes.TryGetValue(key, out string mode))
                return mode;
            return _counselorMode;
        }

        public void SetCounselorMode(Map map, string mode)
        {
            if (mode != "off" && mode != "counselor" && mode != "full_auto")
            {
                throw new System.ArgumentException($"Invalid mode: {mode}. Must be off, counselor, or full_auto");
            }

            if (map == null)
            {
                _counselorMode = mode;
            }
            else
            {
                string key = GetMapKey(map);
                _mapCounselorModes[key] = mode;
            }
        }

        public string GetCachedSummary(Map map)
        {
            if (map == null) return "";
            string key = GetMapKey(map);
            _mapCachedSummaries.TryGetValue(key, out string summary);
            return summary ?? "";
        }

        public void SetCachedSummary(Map map, string summary)
        {
            if (map == null) return;
            string key = GetMapKey(map);
            _mapCachedSummaries[key] = summary;
        }

        public long GetLastSummaryTick(Map map)
        {
            if (map == null) return 0;
            string key = GetMapKey(map);
            _mapSummaryTicks.TryGetValue(key, out long tick);
            return tick;
        }

        public void SetLastSummaryTick(Map map, long tick)
        {
            if (map == null) return;
            string key = GetMapKey(map);
            _mapSummaryTicks[key] = tick;
        }

        private string GetMapKey(Map map)
        {
            return $"{map.Tile}_{map.uniqueID}";
        }
    }
}