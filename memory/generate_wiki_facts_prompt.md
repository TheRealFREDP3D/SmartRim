# Prompt: Generate `memory/wiki_facts.yaml`

Copy-paste prompt for an LLM to generate `memory/wiki_facts.yaml` from the cached
wiki pages. Tuned to the exact `verify-facts` heuristic (first 5 words must
appear in the cited page).

```
You are generating memory/wiki_facts.yaml for the SmartRim RimWorld sidecar.

GOAL
Read the cleaned RimWorld wiki pages in memory/wiki/*.md and distill them into a
curated list of atomic, verifiable facts. The list is injected into debrief
bundles so a downstream LLM reasons from grounded mechanics.

INPUTS
- memory/wiki/*.md  (e.g. Food.md, Power.md, Medicine.md, Herbal_medicine.md,
  Cooler.md, Turret.md, Research.md, Caravan.md, Temperature.md, ...).
- Use ONLY the page filenames that actually exist in memory/wiki/ as source_page.

OUTPUT
Emit ONLY raw YAML (no markdown code fences, no commentary), a top-level list
where each item has exactly these keys:
  - text: "<one atomic factual claim>"
    source_page: "<Page>"        # exact filename stem, e.g. Food, Herbal_medicine
    status: "verified"           # or "unverified"

RULES
1. One fact per entry. Each must be a single, checkable claim (a number, a
   recipe, a threshold, a mechanic). No compound "and also" facts.
2. source_page MUST be the exact stem of an existing memory/wiki/<Page>.md file.
   If a fact draws on several pages, pick the single most authoritative page.
3. status = "verified" ONLY if that page directly supports the claim. If you are
   inferring, generalizing, or the page is missing/uncertain, use "unverified".
4. CRITICAL for the CI check: verify-facts takes the FIRST 5 WORDS of `text` and
   requires at least ONE of them to appear verbatim (case-insensitive) inside the
   cited page. So begin every "verified" fact with a distinctive term that is
   literally present on that page (e.g. start with "Batteries", "Sandbags",
   "Geothermal", "Nutrient paste", "Herbal medicine"). After drafting, mentally
   confirm one of the first five words is on the page.
5. Scope: RimWorld 1.6 base game + official DLC mechanics only. Do NOT reference
   other mods. Keep text concise and quantitative where possible.
6. Deduplicate: do not restate the same fact twice. Prefer high-value facts a
   colony advisor would use (food, power, medicine, temperature, defense, mood,
   recreation, research, raids, caravans, beds/stockpiles).
7. Aim for broad coverage across pages, not many facts from one page.

SELF-CHECK BEFORE FINISHING
- Every source_page is a real filename in memory/wiki/.
- Every "verified" entry has one of its first five words present in that page.
- Output is valid YAML that yaml.safe_load parses to a list of dicts.

AFTER WRITING
Run:  python -m smartrim.situation verify-facts
Fix any reported "Source page not found" or "Key terms not found" errors by
rewording the fact (front-load a page term) or changing status to "unverified".
```