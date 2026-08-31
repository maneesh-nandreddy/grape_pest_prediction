# Methodological Review: Pest Risk Forecasting Model

**Review Date:** 15 July 2026  
**Reviewer:** Expert - Crop Protection, Plant Pathology, Entomology, Agro-meteorology, and Agricultural Decision Support Systems  
**File Reviewed:** `Pest_prediction_improved.py`  

---

## Executive Summary

This review evaluates the four-component pest risk forecasting model from a **methodological and biological perspective**. The model is well-structured, modular, and demonstrates clear intent to create an interpretable, threshold-based system suitable for operational advisory. However, there are **critical methodological overlaps between components**, **redundant calculations**, and **biologically questionable implementation choices** that reduce the model's independence and explanatory power.

The most significant issue is that **Components 1 and 3 measure the exact same biological concept** (binary threshold compliance) at different temporal aggregations, creating substantial redundancy. Component 4 uses **fixed hard-coded thresholds** instead of **pest-specific threshold ranges**, which undermines biological specificity.

---

## 1. Component 1: Threshold Match Probability

**Intent:** *"How many weather parameters satisfy the pest-specific climatic thresholds?"*

### ✅ What is done correctly:
- Each weather parameter is independently compared with pest threshold ranges.
- Matching is properly binary (inside threshold = match, outside = non-match).
- Missing parameters (NaN) are correctly excluded from the denominator.
- Score is calculated as `Matched Parameters / Total Valid Parameters`.
- No parameter importance, crop stage, fuzzy logic, or weather interaction is incorporated.

### ⚠️ Issue: Wind parameter ambiguity
```python
if param == "Wind":
    value = float(actual.get("Wind", actual.get("Wind_max", np.nan)))
```
The model uses `Wind` if available, falling back to `Wind_max`. In the `WeatherInspector.fetch()` method, both `Wind` and `Wind_max` are set to the mean of `Wind_max`. This means the fallback always succeeds, but if a future data source provides `Wind` (average) separately from `Wind_max`, this could produce inconsistent matching. The intent should be clarified: are we matching against average wind speed or maximum wind speed?

### ✅ Verdict:
This component **correctly measures threshold compliance only** and does not overlap with other components in intent. However, see Section 5 regarding the **implementation overlap with Component 3**.

---

## 2. Component 2: Weighted Parameter Score

**Intent:** *"How suitable are the forecast weather conditions after considering pest importance and crop stage?"*

### ✅ What is done correctly:
- Fuzzy membership (trapezoidal) is calculated for each parameter against the threshold range.
- Pest-specific parameter weights are loaded from the database.
- Crop-stage modifiers adjust parameter importance biologically.
- Final weights are normalized to sum to 1.0.
- Pest-type-specific adjustments (fungal: RH×1.15, insect: Tmax×1.10) reflect real biology.

### ⚠️ Issue 1: Fuzzy membership shoulder width
```python
shoulder = max(1.0, 0.15 * (upper - lower))
```
The 15% shoulder width is arbitrary and not biologically justified. For parameters with very narrow ranges (e.g., Tmin 5-6°C), the shoulder is 1.0, meaning values from -∞ to 4°C get 0% membership while 4-5°C gets partial membership. For parameters with wide ranges (e.g., Tmax 15-35°C), the shoulder is 3.0, meaning values 12-15°C get partial membership. The biological meaning of "shoulder" as a measure of partial suitability should be parameter-specific, not a fixed percentage of the range.

### ⚠️ Issue 2: Threshold ranges used for both binary matching AND fuzzy membership
This component uses the exact same `target_ranges` as Component 1. While Component 1 uses these for binary matching, Component 2 uses them for fuzzy membership. The biological problem: a parameter can be:
- **Component 1**: 1.0 (binary match)
- **Component 2**: 0.5 (partial fuzzy membership near boundary)

This creates a scenario where the same parameter contributes to two different scores from the same weather data using the same threshold range but different functions. **This is not duplication of information, but it requires careful weighting in the final score to avoid double-counting the same biological signal.**

### ⚠️ Issue 3: `load_dynamic_weights` splits temperature weight equally
```python
"Tmin": temp_weight / 2.0,
"Tmax": temp_weight / 2.0,
```
If the pest database provides "Temp" = 3.0, it's split equally as Tmin=1.5, Tmax=1.5. This implies equal importance of minimum and maximum temperature for all pests, which is biologically questionable. For fungal diseases, minimum temperature (night-time humidity interaction) may be more critical. For insect pests, maximum temperature (daytime activity) may dominate. This should be pest-type-specific.

### ✅ Verdict:
This component **correctly measures weather suitability** (not just threshold matching) by incorporating fuzzy logic and differential weighting. However, the shoulder width is arbitrary and the equal Tmin/Tmax split may not reflect real biology for all pest types.

---

## 3. Component 3: Daily Favourability Score

**Intent:** *"How consistently favourable are the forecast weather conditions across the coming forecast days?"*

### ❌ Critical Issue: This component is essentially redundant with Component 1

The current implementation:
```python
for _, row in daily_weather.iterrows():
    for param in PARAM_KEYS:
        ...
        if not np.isnan(value) and low <= value <= high:
            params_satisfied += 1
    day_scores.append(params_satisfied / params_total)
return float(np.mean(day_scores))
```

This does **exactly the same binary threshold matching** as Component 1, but applied to each day individually and then averaged. Component 1 does binary threshold matching on **aggregated weather summary** (mean/sum across forecast period). 

**The mathematical relationship:**
- Component 1 score = `count(Match(mean_of_params)) / valid_params`
- Component 3 score = `mean(count(Match(day_params)) / valid_params)`

When weather is relatively stable across the forecast period (which is common in 7-10 day forecasts), these two scores will be **nearly identical**. When weather varies significantly, Component 3 will differ slightly, but it still measures **threshold compliance**, not **temporal consistency**.

**This is the most significant overlap in the model.**

### What should Component 3 measure instead?

The prompt asks: *"How consistently favourable are the forecast weather conditions across the coming forecast days?"*

The biological concept of "persistence" or "consistency" is distinct from "what proportion of parameters match." Suggested alternatives:

| Approach | Description | Biological Meaning |
|----------|-------------|-------------------|
| **Consecutive favourable days** | Count of consecutive days where a minimum threshold match (e.g., ≥50% of parameters) is satisfied | Pathogens need sustained favourable periods for infection cycles |
| **Days exceeding threshold** | Count of days where daily score > some threshold | Duration of exposure above a minimum risk level |
| **Daily weighted fuzzy average** | Average of daily weighted fuzzy membership scores across forecast period | Consistency of weather suitability (uses Component 2 per day) |
| **Spatio-temporal persistence** | Standard deviation or variance of daily scores (inverted) | Measures how stable favourable conditions are |

**Recommended approach:** Use **number of consecutive favourable days** (with a minimum threshold match of, say, 60% of parameters) OR **average daily weighted fuzzy membership**. These would:
- Measure persistence (a distinct biological concept from threshold compliance)
- Not duplicate Component 1
- Provide information about the temporal pattern, not just aggregate compliance

### ✅ Verdict:
**This component fails to measure a distinct biological concept.** It duplicates Component 1 with a slightly different temporal aggregation. It must be redesigned to measure **temporal consistency** or **persistence** of favourable conditions.

---

## 4. Component 4: Weather Interaction Score

**Intent:** *"Are multiple favourable weather conditions occurring together in combinations that enhance pest infection or development?"*

### ⚠️ Issue 1: Fixed hard-coded thresholds instead of pest-specific ranges

The prompt specifically calls this out, and the code confirms it:

```python
if rain >= 10 and rh >= 70:    # Fixed thresholds
if rh >= 75 and ssh <= 5:       # Fixed thresholds
if tmax >= 30 and wind <= 5:    # Fixed thresholds
```

These should reference the **pest's actual threshold ranges** from `target_ranges`:

```python
# Instead of:
if rain >= 10 and rh >= 70:

# Consider:
rain_low, rain_high = target_ranges.get("Rainfall", (nan, nan))
rh_low, rh_high = target_ranges.get("RH", (nan, nan))
if (rain_low <= rain <= rain_high) and (rh_low <= rh <= rh_high):
```

This would make interactions pest-specific and biologically meaningful.

### ⚠️ Issue 2: Single-parameter rules disguised as interactions

```python
# Fungal: prolonged high humidity
if rh >= 80:
    bonus += 0.05

# Insect: warm conditions favour activity
if tmax >= 32:
    bonus += 0.04
```

These are **single-parameter thresholds**, not interactions. They duplicate the information already captured in Components 1 and 2 (which already evaluate whether RH or Tmax are in the pest's threshold range). These should either:
- Be removed (since Components 1 and 2 already capture this), or
- Be reformulated as true multi-parameter interactions (e.g., "RH ≥ pest threshold AND no rainfall for 3 consecutive days")

### ⚠️ Issue 3: Additive bonus accumulation

The current implementation adds bonuses linearly:
```python
bonus += 0.08  # Rule 1
bonus += 0.06  # Rule 2
bonus += 0.05  # Rule 3
bonus += 0.05  # Rule 4
```

Multiple overlapping rules can trigger from the same weather event. For example, a day with rain=12mm, RH=80%, Tmax=28°C would trigger Rules 1, 4, and the fungal warm-wet rule, giving bonus = 0.08 + 0.05 + 0.04 = 0.17. Some of these rules capture overlapping biological phenomena (all relate to "wet conditions favour disease"), creating **double-counting of the same biological signal**.

### ⚠️ Issue 4: Interaction score entered into final risk as additive bonus

The interaction score is added to the weighted sum of other components. This means:
- If Components 1-3 already give risk = 0.7 (High), the interaction bonus can push it to 0.8 (Very High).
- This is appropriate if interactions represent genuinely additional risk beyond what individual parameters suggest.
- However, if Components 1 and 2 already capture that RH and rainfall are within threshold ranges, the interaction rule "Rain + RH → bonus" is **counting the same information a second time**.

### ✅ Verdict:
Good intent but flawed implementation. Fixed thresholds must be replaced with pest-specific threshold ranges. Single-parameter rules should be removed or converted to true interactions. Overlapping additive bonuses need to be consolidated.

---

## 5. Component Independence Analysis

| Aspect | Component 1 | Component 2 | Component 3 | Component 4 |
|--------|-------------|-------------|-------------|-------------|
| **Biological concept** | Threshold compliance | Weather suitability × importance | ~~Threshold compliance (same as C1)~~ | Synergistic interactions |
| **Input weather** | Aggregated (mean/sum) | Aggregated (mean/sum) | Per-day (then averaged) | Aggregated (mean/sum) |
| **Threshold ranges** | Yes (binary) | Yes (fuzzy) | Yes (binary, same as C1) | No (fixed values) |
| **Parameter weights** | No | Yes | No | No |
| **Crop stage** | No | Yes | No | No (pest-type only) |

### Identified Overlaps:

**Overlap 1: Component 1 ↔ Component 3 (SEVERE)**
Both measure binary threshold compliance using the same `target_ranges` and `PARAM_KEYS`. The only difference is temporal aggregation (average vs. per-day). For stable weather, these are nearly identical. **This is the primary redundancy that must be fixed.**

**Overlap 2: Component 1 ↔ Component 2 (MODERATE)**
Both use the same `target_ranges`. Component 1 gives binary (0/1) while Component 2 gives fuzzy (0-1) membership. When a parameter is well-inside or well-outside its threshold range, both scores converge. The fuzzy membership in Component 2 adds value only for near-boundary conditions. This is acceptable but means Component 1 adds limited unique information when Component 2 is present.

**Overlap 3: Component 2 ↔ Component 4 (MINOR)**
`compute_final_weights` applies pest-type-specific adjustments (e.g., fungal: RH×1.15) which already account for the increased importance of humidity for fungal pests. Component 4's fungal rules (RH≥80% → bonus) then add additional bonus for the same humidity signal. This is a mild double-counting of humidity importance.

**Overlap 4: Component 1/2 ↔ Component 4 (MODERATE)**
Component 1 and 2 evaluate whether rainfall and RH are within threshold ranges. Component 4 adds bonus for rain+RH combinations. If both are within thresholds, Component 1 gives a match, Component 2 gives high fuzzy membership, **and** Component 4 adds interaction bonus. The same biological fact (favourable humidity and rainfall) is counted three times.

### Recommended Restructuring to Ensure Independence:

1. **Remove Component 1 entirely**, OR merge its biological concept into Component 3.
   - Rationale: Component 2's fuzzy membership already captures threshold compliance continuously. The binary version adds no new information.
   - If retained, Component 1 should use the **minimum** match across parameters (e.g., "all critical parameters must be in range") rather than proportion, to measure a different concept.

2. **Redesign Component 3** to measure **consecutive favourable days** (persistence), not binary threshold averages.

3. **Make Component 4** use pest-specific threshold ranges for interaction rules, and remove single-parameter rules.

4. **Consolidate pest-type adjustments**: Either apply them in `compute_final_weights` (Component 2) OR in interaction rules (Component 4), not both.

---

## 6. Final Risk Calculation Review

### Current Structure:
```
Final Risk = 0.35 × Threshold Match (C1)
           + 0.35 × Weighted Score (C2)
           + 0.20 × Favourability (C3)
           + 0.10 × Interaction (C4)
```

### Weight Analysis:

| Component | Weight | Information Contribution | Appropriate? |
|-----------|--------|-------------------------|--------------|
| C1: Threshold Match | 0.35 | Low-Medium (mostly redundant with C2 fuzzy membership) | **Overweighted** |
| C2: Weighted Score | 0.35 | High (incorporates thresholds, fuzzy suitability, weights, crop stage) | Appropriate |
| C3: Favourability | 0.20 | Very Low (nearly identical to C1 for stable forecasts) | **Overweighted** |
| C4: Interaction | 0.10 | Low (adds some new info but with overlapping rules) | Underweighted (if redesigned) |

### Recommended Weights (after component redesign):

If we restructure to eliminate overlap:

**Option A (3-component model):**
```
Final Risk = 0.50 × Weighted Parameter Score (incorporating fuzzy + weights + crop stage)
           + 0.30 × Persistence Score (consecutive favourable days or temporal consistency)
           + 0.20 × Interaction Score (using pest-specific threshold ranges, true multi-parameter rules only)
```

**Option B (4-component model with fixed C1):**
```
Final Risk = 0.20 × Binary Threshold Match (retained but using minimum/critical-parameter matching)
           + 0.40 × Weighted Parameter Score
           + 0.25 × Persistence Score (temporal consistency, redesigned)
           + 0.15 × Interaction Score (using pest-specific thresholds, no single-param rules)
```

### Justification for Option A (Recommended):
1. **Weighted Score (0.50)**: This is the most information-rich component. It captures threshold compliance (through fuzzy membership), parameter importance (through weights), crop stage sensitivity (through stage modifiers), and pest-type adjustments. It deserves the highest weight.
2. **Persistence Score (0.30)**: Temporal consistency is a biologically critical concept (pathogen infection cycles require sustained favourable periods) that is distinct from aggregate suitability. It deserves substantial weight.
3. **Interaction Score (0.20)**: True synergistic effects (e.g., rainfall during a susceptible stage creates infection windows beyond what individual parameters suggest) add genuine additional information but should be conservative.

---

## 7. Complete Recommendations

### Critical (Must Fix):

1. **Redesign Component 3 (Daily Favourability Score)** to measure temporal persistence (e.g., consecutive days with ≥60% parameter match, or average daily weighted fuzzy membership) instead of averaging binary threshold matches. This eliminates the primary overlap with Component 1.

2. **Replace fixed hard-coded thresholds in Component 4** with pest-specific threshold ranges from `target_ranges`. Every interaction rule should reference the pest's actual threshold bounds.

3. **Remove single-parameter rules from Component 4** (e.g., "RH ≥ 80%", "Tmax ≥ 32°C") since these are already captured by Components 1 and 2. Only true multi-parameter interactions should remain.

### Important (Should Fix):

4. **Review and consolidate overlapping interaction rules** in Component 4. The current rules for "Rain + RH" and "Rain + Warm" and "Fungal: Rain + RH + Warm" all trigger from similar conditions, creating additive double-counting. Consolidate into fewer, more specific rules.

5. **Make the trapezoidal shoulder width parameter-specific** rather than a fixed 15% of range. Consider using expert-elicited values for each parameter (e.g., temperature may have narrower biologically-meaningful shoulders than rainfall).

6. **Split temperature weight by pest ecology** instead of equal Tmin/Tmax division in `load_dynamic_weights`. Fungal: Tmin > Tmax. Insect: Tmax > Tmin.

### Good Practice (Consider):

7. **Clarify Wind parameter policy**: Document whether the model matches against average wind speed or maximum wind speed, and ensure the pest database thresholds are calibrated for the same metric.

8. **Add a "minimum threshold match" guard**: Before computing Component 2, ensure at least a minimum number (or proportion) of critical parameters satisfy the pest's thresholds. If not, the risk should be capped regardless of weighted score (a "limiting factor" biological principle).

9. **Export intermediate results** to a JSON file in addition to CSV, to facilitate debugging and expert validation of individual component scores.

10. **Add a "model version" field** to the output to track which methodology version produced the results as the model evolves.

---

## Summary Table

| # | Component | Current Biological Concept | Issues | Recommendation |
|---|-----------|---------------------------|--------|----------------|
| 1 | Threshold Match Probability | Threshold compliance | Redundant with C3 | Merge into C2 or keep with lower weight, but redesign C3 |
| 2 | Weighted Parameter Score | Suitability × Importance | Arbitrary shoulder width, equal Tmin/Tmax | Make shoulders parameter-specific, split temperature by pest type |
| 3 | Daily Favourability | Threshold compliance (binary average) | **Redundant with C1** | Redesign to measure temporal persistence |
| 4 | Weather Interaction | Synergistic effects | Fixed thresholds, single-param rules, overlapping bonuses | Use pest-specific ranges, remove single-param rules, consolidate |
| Final | Weighted Sum | Composite risk | → C1/C3 overweighted | → Option A (0.50/0.30/0.20) recommended |

---

*This review was conducted to ensure the model remains lightweight, transparent, threshold-based, and suitable for operational pest risk advisory systems while eliminating methodological redundancies.*