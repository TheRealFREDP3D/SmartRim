Got it. Here’s the updated stance and the concrete adjustments this implies for the plan.

### Confirmed Decisions

1. **RimWorld 1.6 primary**  
   - Target .NET Framework 4.7.2.  
   - Use a Framework-compatible HTTP server (HttpListener + simple dispatcher, or the patterns RimBridge uses).  
   - Keep the door open for a later 1.7 / Waylith / net10.0 port, but do not block on it.

2. **Inspired by RimBridge, full reimplementation shaped around SmartRim’s core loop**  
   - Steal the proven patterns (MainThreadQueue, Lookup/Coerce, Snapshot-style state, RPC registry, error-as-`{ok:false}`, etc.).  
   - Do **not** aim for feature parity with rimagent’s full autonomous play + Steward.  
   - Optimize the surface and data model for: advice → outcomes → debrief → lesson extraction → better future advice / eventual autonomy.

3. **No Counselor Pawn**  
   - Remove ThingDef, spawn logic, floating icons, and click-to-dialog from the pawn.  
   - MainTab + a dedicated advice dialog (opened from the tab) + optional inspect-pane section is sufficient and cleaner.

### Plan Adjustments

**UI / Components to drop or simplify**
- Delete `CounselorPawn.cs`, `PawnKindDef_SmartRimCounselor.xml`, and all related spawn / icon / click handling.
- `Dialog_CounselorAdvice` stays, but is opened from the MainTab (or a button / hotkey), not from a pawn.
- Mode indicator lives in the MainTab (and optionally a small non-intrusive status widget if you want it visible without opening the tab).
- Inspect-pane extension remains useful and low-cost; keep it.

**Architecture emphasis shift**
The long-run goal (“collect lessons over time so an agent can become fully autonomous”) should be first-class in the design:

- Every advice entry should carry enough context for later debrief (situation snapshot hash or key fields, mode, reflex triggers, human overrides, final outcome).
- `advice_log` + `debrief_llm` + `lesson_store` become the central learning pipeline, not side features.
- Task list and reflex alerts are still valuable, but they feed the same learning loop.
- Success metrics should explicitly track progress toward autonomy (e.g., human interventions per day, fraction of critical events handled without pause, survival with decreasing human input, lesson hit-rate / usefulness).

**Phase 1 (revised, 1.6-focused)**
1. Create the C# project targeting net472 / RimWorld 1.6 assemblies + Harmony.
2. Minimal HTTP server (HttpListener or RimBridge-style) on 8788 + JSON-RPC registry.
3. `state.summary` + `state.pawns` (reuse/adapt Snapshot patterns).
4. `counselor.mode` get/set with proper Scribe persistence in a Map/World component.
5. Bare-bones MainTab: mode selector, connection status, placeholder advice area, basic colonist list.
6. Verify: mod loads, server responds, mode survives save/load, sidecar can read/write mode.

Everything else (full state surface, task list push, reflex hooks, LLM loop, etc.) builds on that vertical slice.

**HTTP server choice under 1.6**
Prefer the simplest reliable path:
- HttpListener + a thin request queue that drains on the main thread (same spirit as RimBridge’s MainThreadQueue).
- Or vendor / adapt the relevant RimBridge server bits if the license and structure make that clean.  
Avoid pulling in Kestrel or anything that assumes modern .NET until you deliberately target 1.7.

**Safety & autonomy trajectory**
Keep the existing kill switches, dry-run defaults, whitelist, and human-deferral. They become even more important once the system starts accumulating lessons and you eventually turn up Full-Auto aggression. Consider adding a simple “lesson quality / usefulness” signal later (player can mark advice as helpful / harmful / neutral) so the store doesn’t just grow—it improves.

### Updated High-Level Component List (C#)

Keep:
- Http server + RpcRegistry + State / Counselor / Time / Ui method groups (scoped)
- MainTabWindow_SmartRim
- Dialog_CounselorAdvice (tab-driven)
- InspectPaneExtension (optional but cheap)
- GameEventHooks + SaveLoadHooks
- SmartRimMapComponent / SmartRimWorldComponent
- JsonUtil + RenderUtil (or equivalent Snapshot helpers)

Drop:
- CounselorPawn and its Defs

### Next Immediate Actions

1. Scaffold the 1.6 / net472 project with the correct RimWorld + Harmony references.
2. Implement the minimal server + `state.summary` + mode persistence + skeleton MainTab.
3. Wire the existing Python sidecar to the new port and confirm mode sync + basic advice push.
4. Only after that vertical slice is green, expand the state surface and start feeding the lesson/debrief loop more deliberately.

This keeps the plan lean, aligned with the real long-term goal (lesson-driven autonomy), and free of the low-value pawn distraction. The rest of the original document (safety, data flows, phases 2–7, metrics) still holds with the above simplifications.

Ready to refine any specific section (server skeleton, MapComponent design, advice/lesson schema, Phase 1 checklist, etc.) whenever you want.