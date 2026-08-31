"""
Pest Risk Forecasting Model - Improved Threshold-Based Methodology
===================================================================

A simple, explainable, threshold-based pest risk forecasting model suitable
for operational advisory systems. The model uses four independent components:

1. Threshold Parameter Matching - Binary match of weather against pest thresholds
2. Weighted Parameter Score - Fuzzy membership weighted by pest & crop stage importance
3. Daily Weather Favourability Score - Average favourability across forecast period
4. Weather Interaction Score - Pest-specific rule-based interaction bonuses

Each component contributes independently to the final risk score, which is
classified into operational advisory categories (Very Low to Very High).

The model is modular, interpretable, and designed for easy addition of new
crops, pests, and weather parameters without major code changes.
"""

import json
import os
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import requests
import xarray as xr
from requests.auth import HTTPBasicAuth
from dotenv import load_dotenv

load_dotenv()

# ============================================================================
# Configuration & Constants
# ============================================================================

ROOT = Path(__file__).resolve().parent
WEIGHT_TABLE_PATH = os.getenv("PEST_PARAMETER_WEIGHT_DB")

# Weather cache configuration (bounded to 10 dates)
WEATHER_CACHE_DIR = ROOT / "weather_cache"
WEATHER_CACHE_MAX = 10
WEATHER_CACHE_MANIFEST = WEATHER_CACHE_DIR / "cache_manifest.json"

# Floating-point tolerance for threshold boundary comparisons.
# Weather data from NC files uses np.float32, which can introduce tiny
# differences (e.g. 28.999168 vs 29.0). This epsilon prevents false negatives
# when a parameter value is essentially at the boundary.
FLOAT_EPSILON = 0.001

# Initialize weather cache directory and manifest
WEATHER_CACHE_DIR.mkdir(parents=True, exist_ok=True)
if not WEATHER_CACHE_MANIFEST.exists():
    with open(WEATHER_CACHE_MANIFEST, "w") as f:
        json.dump([], f)

# Standard weather parameter keys used throughout the model
# RH is split into three sub-parameters because the weather data provides
# RH (average), RH_min, and RH_max separately — each with different pest
# threshold ranges (rhavg, rhmin, rhmax) in the pest database.
PARAM_KEYS = ["Rainfall", "Tmin", "Tmax", "RH", "RH_min", "RH_max", "SSH", "Wind"]

# Default risk classification thresholds (configurable)
# Format: (upper_bound_exclusive, label)
DEFAULT_RISK_THRESHOLDS = [
    (0.20, "Very Low"),
    (0.40, "Low"),
    (0.60, "Moderate"),
    (0.80, "High"),
    (1.01, "Very High"),  # 1.01 as sentinel to catch up to 1.0
]

# Default final risk component weights
# Component 1 (Threshold Match) : Component 2 (Weighted Score) : Component 3 (Persistence) : Component 4 (Interaction)
FINAL_RISK_WEIGHTS = {
    "threshold_match": 0.20,
    "weighted_score": 0.40,
    "daily_favourability": 0.25,
    "interaction": 0.15,
}

# Maximum interaction bonus cap
MAX_INTERACTION_BONUS = 0.25


# ============================================================================
# Weather Cache Utilities
# ============================================================================

def _get_cached_weather(date: datetime) -> Path | None:
    """Return cached weather file path if it exists in the cache."""
    date_str = date.strftime("%Y%m%d")
    cached_file = WEATHER_CACHE_DIR / f"{date_str}.nc"
    return cached_file if cached_file.exists() else None


def _cache_weather(date: datetime, source_path: Path) -> Path:
    """
    Add a weather file to the bounded cache.
    Evicts the oldest entry if the cache exceeds WEATHER_CACHE_MAX entries.
    """
    import shutil
    date_str = date.strftime("%Y%m%d")
    dest_path = WEATHER_CACHE_DIR / f"{date_str}.nc"

    # Copy downloaded file into cache
    shutil.copy2(source_path, dest_path)

    # Update manifest (move date_str to end = most recently used)
    with open(WEATHER_CACHE_MANIFEST, "r") as f:
        manifest = json.load(f)

    if date_str in manifest:
        manifest.remove(date_str)
    manifest.append(date_str)

    # Evict oldest entries beyond the limit
    while len(manifest) > WEATHER_CACHE_MAX:
        oldest = manifest.pop(0)
        oldest_path = WEATHER_CACHE_DIR / f"{oldest}.nc"
        if oldest_path.exists():
            oldest_path.unlink()

    with open(WEATHER_CACHE_MANIFEST, "w") as f:
        json.dump(manifest, f)

    return dest_path


# ============================================================================
# Component 1: Threshold Parameter Matching
# ============================================================================

def threshold_match_probability(
    actual: dict[str, float],
    target_ranges: dict[str, tuple[float, float]],
) -> tuple[float, int, int, list[str]]:
    """
    Evaluate each weather parameter individually against pest-specific thresholds.

    For each parameter:
    - If observed value lies within the pest threshold range → MATCH
    - Otherwise → NO MATCH

    Returns:
        probability: Matched / Total valid parameters
        matched: Number of matched parameters
        valid: Number of valid (non-NaN) parameters
        details: Per-parameter match explanation list
    """
    matched = 0
    valid = 0
    details = []

    for param in PARAM_KEYS:
        low, high = target_ranges.get(param, (np.nan, np.nan))
        if np.isnan(low) or np.isnan(high):
            continue

        valid += 1
        if param == "Wind":
            value = float(actual.get("Wind", actual.get("Wind_max", np.nan)))
        else:
            value = float(actual.get(param, np.nan))

        if np.isnan(value):
            details.append(f"{param} N/A")
            continue

        # Binary match: within threshold range (inclusive)
        if (low - FLOAT_EPSILON) <= value <= (high + FLOAT_EPSILON):
            matched += 1
            details.append(f"{param} MATCH")
        else:
            details.append(f"{param} NO MATCH")

    probability = matched / valid if valid else 0.0
    return probability, matched, valid, details


# ============================================================================
# Component 2: Weighted Parameter Score (Fuzzy Membership x Weights)
# ============================================================================

def trapezoidal_membership(value: float, minimum: float, maximum: float, param: str = "") -> float:
    """
    Calculate fuzzy membership using a trapezoidal function with parameter-specific shoulder widths.

    Returns 1.0 within the optimal range [minimum, maximum], with smooth
    shoulders on either side to represent partial suitability near boundaries.
    """
    if np.isnan(value) or np.isnan(minimum) or np.isnan(maximum):
        return 0.0

    lower, upper = sorted((float(minimum), float(maximum)))
    if lower == upper:
        return 1.0 if np.isclose(value, lower, atol=0.5) else 0.0

    # Parameter-specific biological shoulder widths
    range_span = upper - lower
    if param in {"Tmin", "Tmax"}:
        shoulder = max(0.5, 0.10 * range_span)
    elif param in {"RH", "RH_min", "RH_max"}:
        shoulder = max(2.0, 0.10 * range_span)
    elif param == "Rainfall":
        shoulder = max(1.0, 0.15 * range_span)
    elif param == "Wind":
        shoulder = max(1.0, 0.15 * range_span)
    elif param == "SSH":
        shoulder = max(0.5, 0.10 * range_span)
    else:
        shoulder = max(1.0, 0.15 * range_span)

    left = lower - shoulder
    right = upper + shoulder

    if value <= left or value >= right:
        return 0.0
    if value < lower:
        return (value - left) / (lower - left)
    if value <= upper:
        return 1.0
    return (right - value) / (right - upper)


def compute_weighted_parameter_score(
    actual: dict[str, float],
    target_ranges: dict[str, tuple[float, float]],
    weights: dict[str, float],
) -> tuple[float, dict[str, float]]:
    """
    Calculate weighted parameter score using fuzzy membership x normalized weights.
    """
    membership_details = {}
    weighted_sum = 0.0

    for param in PARAM_KEYS:
        low, high = target_ranges.get(param, (np.nan, np.nan))
        if np.isnan(low) or np.isnan(high):
            continue

        if param == "Wind":
            value = float(actual.get("Wind", actual.get("Wind_max", np.nan)))
        else:
            value = float(actual.get(param, np.nan))

        membership = trapezoidal_membership(value, low, high, param=param)
        membership_details[param] = round(membership, 3)
        weighted_sum += membership * weights.get(param, 0.0)

    return min(max(weighted_sum, 0.0), 1.0), membership_details


# ============================================================================
# Component 3: Temporal Persistence & Daily Favourability Score
# ============================================================================

def daily_favourability_score(
    daily_weather: pd.DataFrame,
    target_ranges: dict[str, tuple[float, float]],
    weights: dict[str, float] | None = None,
) -> float:
    """
    Calculate temporal persistence and daily suitability score across forecast period.

    Measures:
    1. Average daily weighted fuzzy suitability score.
    2. Consecutive favorable days bonus (sustained suitability required for disease cycles).

    Returns:
        Combined temporal persistence score (0.0 to 1.0)
    """
    if daily_weather.empty:
        return 0.0

    daily_scores = []
    consecutive_favorable_days = 0
    max_consecutive_days = 0

    for _, row in daily_weather.iterrows():
        day_dict = {}
        for param in PARAM_KEYS:
            if param == "Wind":
                day_dict[param] = float(row.get("Wind", row.get("Wind_max", np.nan)))
            else:
                day_dict[param] = float(row.get(param, np.nan))

        if weights:
            day_score, _ = compute_weighted_parameter_score(day_dict, target_ranges, weights)
        else:
            # Fallback to threshold match ratio if weights not provided
            satisfied, total = 0, 0
            for param in PARAM_KEYS:
                low, high = target_ranges.get(param, (np.nan, np.nan))
                if np.isnan(low) or np.isnan(high):
                    continue
                val = day_dict[param]
                if not np.isnan(val) and (low - FLOAT_EPSILON) <= val <= (high + FLOAT_EPSILON):
                    satisfied += 1
                total += 1
            day_score = satisfied / total if total > 0 else 0.0

        daily_scores.append(day_score)

        # Favorable day threshold (day suitability >= 0.5)
        if day_score >= 0.5:
            consecutive_favorable_days += 1
            if consecutive_favorable_days > max_consecutive_days:
                max_consecutive_days = consecutive_favorable_days
        else:
            consecutive_favorable_days = 0

    mean_daily_score = float(np.mean(daily_scores)) if daily_scores else 0.0
    
    # Persistence modifier: up to +20% boost for 3+ consecutive favorable days
    total_days = len(daily_weather)
    persistence_ratio = max_consecutive_days / total_days if total_days > 0 else 0.0
    persistence_score = 0.8 * mean_daily_score + 0.2 * persistence_ratio

    return float(min(max(persistence_score, 0.0), 1.0))


# ============================================================================
# Component 4: Weather Interaction Score (Pest-Specific Dynamic Rules)
# ============================================================================

def weather_interaction_score(
    weather: dict[str, float],
    target_ranges: dict[str, tuple[float, float]],
    pest_type: str,
    pest_name: str = "",
) -> tuple[float, list[str]]:
    """
    Calculate pest-specific weather interaction bonus using dynamic target ranges.

    Multi-parameter interaction rules reference the pest's specific target thresholds.
    """
    bonus = 0.0
    triggered_rules = []

    rh = weather.get("RH", np.nan)
    rain = weather.get("Rainfall", np.nan)
    tmax = weather.get("Tmax", np.nan)
    tmin = weather.get("Tmin", np.nan)
    wind = weather.get("Wind", weather.get("Wind_max", np.nan))
    ssh = weather.get("SSH", np.nan)

    r_low, r_high = target_ranges.get("Rainfall", (np.nan, np.nan))
    rh_low, rh_high = target_ranges.get("RH", (np.nan, np.nan))
    tmax_low, tmax_high = target_ranges.get("Tmax", (np.nan, np.nan))
    tmin_low, tmin_high = target_ranges.get("Tmin", (np.nan, np.nan))
    wind_low, wind_high = target_ranges.get("Wind", (np.nan, np.nan))
    ssh_low, ssh_high = target_ranges.get("SSH", (np.nan, np.nan))

    # --- Rule 1: Wetness + High Humidity Interaction (Fungal / Disease Synergism) ---
    rain_favorable = (not np.isnan(r_low) and rain >= r_low) or (rain >= 5.0)
    rh_favorable = (not np.isnan(rh_low) and rh >= rh_low) or (rh >= 70.0)
    if rain_favorable and rh_favorable:
        bonus += 0.08
        triggered_rules.append(f"Rainfall ({rain:.1f}mm) + RH ({rh:.1f}%) within pest threshold window")

    # --- Rule 2: High Humidity + Low Sunshine (Prolonged Leaf Wetness) ---
    ssh_low_condition = (not np.isnan(ssh_high) and ssh <= ssh_high) or (ssh <= 5.0)
    if rh_favorable and ssh_low_condition and not np.isnan(ssh):
        bonus += 0.06
        triggered_rules.append(f"High RH ({rh:.1f}%) + Low Sunshine ({ssh:.1f} hrs)")

    # --- Rule 3: Temperature Window + Calm Wind (Insect Canopy Microclimate) ---
    tmax_favorable = (not np.isnan(tmax_low) and tmax_low <= tmax <= tmax_high) if not np.isnan(tmax_high) else (tmax >= 25.0)
    wind_calm = (not np.isnan(wind_high) and wind <= wind_high) or (wind <= 10.0)
    if tmax_favorable and wind_calm and pest_type == "insect":
        bonus += 0.07
        triggered_rules.append(f"Insect Favorable Tmax ({tmax:.1f}°C) + Calm Wind ({wind:.1f} km/h)")

    # --- Rule 4: Fungal Warm & Wet Infection Window ---
    temp_in_range = (not np.isnan(tmin_low) and tmin >= tmin_low) or (tmax >= 20.0)
    if pest_type in {"fungal", "disease"} and rain_favorable and rh_favorable and temp_in_range:
        bonus += 0.06
        triggered_rules.append(f"Fungal Infection Window: Rain + RH + Favorable Temp ({tmax:.1f}°C)")

    # Cap total interaction bonus
    total_bonus = min(MAX_INTERACTION_BONUS, bonus)
    return total_bonus, triggered_rules



# ============================================================================
# Crop Stage & Pest-Specific Dynamic Weighting
# ============================================================================

def crop_growth_stage(week_number: float, pruning_type: str = "primary") -> str:
    """Convert crop age in weeks into a standardized grapevine growth stage label."""
    pruning_key = (pruning_type or "primary").strip().lower()

    if pruning_key == "secondary":
        if week_number < 1:
            return "Fruit pruning"
        if week_number < 3:
            return "Bud burst"
        if week_number < 5:
            return "Shoot development"
        if week_number < 7:
            return "Inflorescence development"
        if week_number < 9:
            return "Flowering"
        if week_number < 11:
            return "Fruit set"
        if week_number < 15:
            return "Berry development"
        if week_number < 18:
            return "Veraison"
        if week_number < 21:
            return "Berry ripening"
        return "Harvest"

    if week_number < 1:
        return "Primary pruning"
    if week_number < 3:
        return "Bud burst"
    if week_number < 6:
        return "Shoot development"
    if week_number < 10:
        return "Cane development"
    if week_number < 15:
        return "Canopy development"
    if week_number < 19:
        return "Cane maturation"
    return "Pre-Fruit pruning"


# Crop stage modifiers: biologically meaningful importance of each weather
# parameter at different growth stages.
# Scale: 0.5 (Low) → 1.0 (Medium) → 1.5 (High) → 2.0 (Very High)
STAGE_MODIFIERS: dict[str, dict[str, float]] = {
    "Shoot development": {
        "Rainfall": 1.2,  # Medium-High: moisture for shoot growth
        "Tmin": 1.0,      # Medium: general importance
        "Tmax": 1.0,      # Medium: general importance
        "RH": 1.3,        # High: humidity affects young tissue susceptibility
        "SSH": 1.0,       # Medium: sunshine for photosynthesis
        "Wind": 0.8,      # Low-Medium: less impact on young shoots
    },
    "Back pruning / Fruit pruning": {
        "Rainfall": 1.0,  # Medium: moderate importance
        "Tmin": 1.0,      # Medium: general
        "Tmax": 1.0,      # Medium: general
        "RH": 1.1,        # Medium-High: humidity affects wound healing
        "SSH": 1.0,       # Medium: general
        "Wind": 0.9,      # Medium: wind can damage pruning wounds
    },
    "Bud burst": {
        "Rainfall": 1.0,  # Medium: moisture for bud development
        "Tmin": 1.2,      # High: frost sensitivity at bud burst
        "Tmax": 1.2,      # High: temperature drives bud break
        "RH": 1.0,        # Medium: general
        "SSH": 1.1,       # Medium-High: sunshine for bud development
        "Wind": 0.8,      # Low-Medium: less critical
    },
    "Shoot growth": {
        "Rainfall": 1.1,  # Medium-High: moisture for growth
        "Tmin": 1.2,      # High: minimum temp affects growth rate
        "Tmax": 1.2,      # High: maximum temp affects growth rate
        "RH": 1.0,        # Medium: general
        "SSH": 1.1,       # Medium-High: sunshine for photosynthesis
        "Wind": 0.9,      # Medium: wind can damage tender shoots
    },
    "Flowering": {
        "Rainfall": 1.5,  # Very High: rain during flowering affects pollination
        "Tmin": 1.2,      # High: temperature affects flower development
        "Tmax": 1.3,      # High: temperature affects flower viability
        "RH": 1.5,        # Very High: humidity critical for flower health
        "SSH": 1.1,       # Medium-High: sunshine for flowering
        "Wind": 1.2,      # High: wind affects pollination
    },
    "Fruit set": {
        "Rainfall": 1.3,  # High: rain affects fruit set
        "Tmin": 1.2,      # High: temperature affects fruit development
        "Tmax": 1.2,      # High: temperature affects fruit development
        "RH": 1.3,        # High: humidity affects fruit quality
        "SSH": 1.1,       # Medium-High: sunshine for fruit development
        "Wind": 1.0,      # Medium: wind can damage young fruit
    },
    "Berry development": {
        "Rainfall": 1.2,  # Medium-High: rain affects berry quality
        "Tmin": 1.1,      # Medium-High: temperature affects ripening
        "Tmax": 1.1,      # Medium-High: temperature affects ripening
        "RH": 1.2,        # Medium-High: humidity affects disease susceptibility
        "SSH": 1.3,       # High: sunshine for sugar accumulation
        "Wind": 0.9,      # Medium: wind can damage berries
    },
}


def resolve_stage_modifier(stage: str) -> dict[str, float]:
    """Return stage modifiers for a growth stage, using aliases for legacy labels."""
    if stage in STAGE_MODIFIERS:
        return STAGE_MODIFIERS[stage]

    aliases = {
        "Primary pruning": "Back pruning / Fruit pruning",
        "Pre-Fruit pruning": "Back pruning / Fruit pruning",
        "Fruit pruning": "Back pruning / Fruit pruning",
        "Bud burst": "Bud burst",
        "Shoot development": "Shoot development",
        "Cane development": "Shoot growth",
        "Canopy development": "Berry development",
        "Cane maturation": "Berry development",
        "Berry ripening": "Berry development",
        "Veraison": "Berry development",
        "Harvest": "Berry development",
        "Inflorescence development": "Flowering",
        "Shoot growth": "Shoot growth",
    }

    normalized_stage = (stage or "").strip()
    if normalized_stage in aliases:
        return STAGE_MODIFIERS[aliases[normalized_stage]]

    return {key: 1.0 for key in PARAM_KEYS}


def infer_pest_type(pest_name: str) -> str:
    """Infer pest type (fungal, disease, insect, generic) from pest name."""
    normalized = pest_name.strip().lower()
    # Fungal diseases: keywords related to fungal infections
    if any(term in normalized for term in [
        "mildew", "blight", "rot", "rust", "spot", "blast", "smut",
        "anthracnose", "mold", "mould", "scab", "wilt", "damping",
    ]):
        return "fungal"
    # Bacterial/viral diseases
    if any(term in normalized for term in [
        "bacterial", "virus", "canker", "gall", "bacteria",
    ]):
        return "disease"
    # Insect pests
    if any(term in normalized for term in [
        "aphid", "borer", "fly", "caterpillar", "hopper", "weevil",
        "beetle", "mite", "thrips", "mealybug", "worm", "bug",
        "larva", "caterpillar", "maggot", "grub", "scale", "roller",
    ]):
        return "insect"
    return "generic"


def load_dynamic_weights(crop_name: str, pest_name: str) -> dict[str, float]:
    """
    Load pest-specific parameter weights from the weight database.

    Returns a dict with weights for each weather parameter.
    Falls back to uniform weights if database is unavailable.
    """
    if not WEIGHT_TABLE_PATH:
        return {key: 1.0 for key in PARAM_KEYS}

    weight_table_path = Path(WEIGHT_TABLE_PATH)
    if not weight_table_path.exists():
        return {key: 1.0 for key in PARAM_KEYS}

    weights = pd.read_csv(weight_table_path)
    pest_name_clean = pest_name.strip().lower()
    crop_name_clean = crop_name.strip().lower()

    row = weights.loc[
        (weights["Crop"].str.lower() == crop_name_clean) &
        (weights["Pest/Disease"].str.lower() == pest_name_clean)
    ]

    if row.empty:
        return {key: 1.0 for key in PARAM_KEYS}

    row = row.iloc[0]
    temp_weight = float(row["Temp"]) if not pd.isna(row["Temp"]) else 0.0

    rh_weight = float(row["RH"]) if not pd.isna(row["RH"]) else 1.0

    return {
        "Rainfall": float(row["Rainfall"]) if not pd.isna(row["Rainfall"]) else 1.0,
        "Tmin": temp_weight / 2.0,
        "Tmax": temp_weight / 2.0,
        "RH": rh_weight,
        # "RH_min": rh_weight * 0.30,
        # "RH_max": rh_weight * 0.30,
        "SSH": float(row["SSH"]) if "SSH" in row and not pd.isna(row["SSH"]) else 1.0,
        "Wind": float(row["Wind"]) if "Wind" in row and not pd.isna(row["Wind"]) else 1.0,
    }


def compute_final_weights(
    pest_weights: dict[str, float],
    stage_modifier: dict[str, float],
    pest_type: str,
) -> dict[str, float]:
    """
    Compute final parameter weights as: Pest Weight x Crop Stage Modifier.

    Then apply pest-type-specific adjustments and normalize.
    """
    weights = {
        key: pest_weights.get(key, 1.0) * stage_modifier.get(key, 1.0)
        for key in PARAM_KEYS
    }

    # Pest-type-specific biological adjustments
    if pest_type in {"fungal", "disease"}:
        weights["RH"] *= 1.15
        weights["Rainfall"] *= 1.05
        weights["SSH"] *= 1.05
    elif pest_type == "insect":
        weights["Tmax"] *= 1.10
        weights["Tmin"] *= 1.05
        weights["Wind"] *= 1.05

    return normalize_weights(weights)


def normalize_weights(weights: dict[str, float]) -> dict[str, float]:
    """Normalize weights so they sum to 1.0."""
    total = sum(weights.values())
    if total <= 0:
        return {key: 1.0 / len(weights) for key in weights}
    return {key: value / total for key, value in weights.items()}


# ============================================================================
# Target Range Builder
# ============================================================================

def build_target_ranges(row: pd.Series) -> dict[str, tuple[float, float]]:
    """
    Build target ranges from pest database row.

    RH is split into three separate sub-parameters because the weather data
    provides RH (daily average), RH_min, and RH_max — each with distinct
    pest threshold ranges in the database:
      - rhavg1/rhavg2 → average RH range
      - rhmin1/rhmin2 → minimum RH range (overnight moisture persistence)
      - rhmax1/rhmax2 → maximum RH range (fungal spore germination)
    """
    # --- RH average range (rhavg) ---
    if ("rhavg1" in row and "rhavg2" in row and
            not pd.isna(row.get("rhavg1", np.nan)) and
            not pd.isna(row.get("rhavg2", np.nan))):
        rh_low = row["rhavg1"]
        rh_high = row["rhavg2"]
    else:
        rh_low = np.nan
        rh_high = np.nan

    # --- RH minimum range (rhmin) ---
    if ("rhmin1" in row and "rhmin2" in row and
            not pd.isna(row.get("rhmin1", np.nan)) and
            not pd.isna(row.get("rhmin2", np.nan))):
        rh_min_low = row["rhmin1"]
        rh_min_high = row["rhmin2"]
    else:
        rh_min_low = np.nan
        rh_min_high = np.nan

    # --- RH maximum range (rhmax) ---
    if ("rhmax1" in row and "rhmax2" in row and
            not pd.isna(row.get("rhmax1", np.nan)) and
            not pd.isna(row.get("rhmax2", np.nan))):
        rh_max_low = row["rhmax1"]
        rh_max_high = row["rhmax2"]
    else:
        rh_max_low = np.nan
        rh_max_high = np.nan

    return {
        "Rainfall": (
            row.get("rain1", row.get("Rain1", np.nan)),
            row.get("rain2", row.get("Rain2", np.nan)),
        ),
        "Tmin": (
            row.get("tmin1", row.get("Tmin1", np.nan)),
            row.get("tmin2", row.get("Tmin2", np.nan)),
        ),
        "Tmax": (
            row.get("tmax1", row.get("Tmax1", np.nan)),
            row.get("tmax2", row.get("Tmax2", np.nan)),
        ),
        "RH": (rh_low, rh_high),
        "RH_min": (rh_min_low, rh_min_high),
        "RH_max": (rh_max_low, rh_max_high),
        "SSH": (
            row.get("ssh1", row.get("SSH1", np.nan)),
            row.get("ssh2", row.get("SSH2", np.nan)),
        ),
        "Wind": (
            row.get("wind1", row.get("Wind1", np.nan)),
            row.get("wind2", row.get("Wind2", np.nan)),
        ),
    }


# ============================================================================
# Risk Classification
# ============================================================================

def classify_risk(probability: float, thresholds: list[tuple[float, str]] | None = None) -> str:
    """
    Convert final probability into operational advisory category.

    Default thresholds:
        0-20%   → Very Low
        20-40%  → Low
        40-60%  → Moderate
        60-80%  → High
        80-100% → Very High

    Thresholds are configurable via the `thresholds` parameter.
    """
    if thresholds is None:
        thresholds = DEFAULT_RISK_THRESHOLDS

    for upper_bound, label in thresholds:
        if probability < upper_bound:
            return label
    return thresholds[-1][1]  # Fallback to highest category


# ============================================================================
# Weather Data Fetcher
# ============================================================================

class WeatherInspector:
    """Fetch and cache weather data from NC files - forecast only (no historical data)."""

    def __init__(
        self,
        latitude: float,
        longitude: float,
        base_url: str,
        current_date: datetime,
        auth: tuple[str, str] | None = None,
    ):
        self.latitude = float(latitude)
        self.longitude = float(longitude)
        self.base_url = base_url
        self.current_date = current_date
        self.auth = auth

    def _map_columns(self, daily: pd.DataFrame) -> pd.DataFrame:
        """Map NC file column names to expected parameter names."""
        if "SunSD" in daily.columns and "SSH" not in daily.columns:
            daily["SSH"] = daily["SunSD"]
        return daily

    def _download_nc(self, date: datetime) -> Path:
        """Download NC file for a given date, with caching."""
        cached = _get_cached_weather(date)
        if cached is not None:
            return cached

        with tempfile.NamedTemporaryFile(suffix=".nc", delete=False) as tmp:
            request_kwargs = {}
            if self.auth is not None:
                request_kwargs["auth"] = HTTPBasicAuth(self.auth[0], self.auth[1])

            date_str = date.strftime("%Y%m%d")
            file_url = self.base_url + date_str + "/" + date_str + "_daily.nc"

            response = requests.get(file_url, **request_kwargs)
            response.raise_for_status()
            tmp.write(response.content)
            tmp.flush()
            tmp_path = Path(tmp.name)

        return _cache_weather(date, tmp_path)

    def fetch(self) -> tuple[dict[str, float], pd.DataFrame]:
        """
        Fetch daily weather forecast data from the NC file.

        Returns:
            summary: Aggregated weather summary (mean/sum over all forecast days)
            daily_weather: DataFrame with daily forecast values for each day
        """
        # Fetch current date forecast file
        local_file = self._download_nc(self.current_date)
        dataset = xr.open_dataset(local_file)

        params = dataset.sel(
            Latitude=self.latitude,
            Longitude=self.longitude,
            method="nearest",
        )

        daily = params.to_dataframe()
        daily.index = pd.to_datetime(daily.index)
        daily = daily.sort_index()
        daily = self._map_columns(daily)
        daily = daily.assign(RH=lambda df: (df["RH_min"] + df["RH_max"]) / 2)

        # Summary across all forecast days
        summary = {
            "Rainfall": float(daily["Rainfall"].sum()),
            "Tmin": float(daily["Tmin"].mean()),
            "Tmax": float(daily["Tmax"].mean()),
            "RH": float(daily["RH"].mean()),
            "RH_min": float(daily["RH_min"].mean()),
            "RH_max": float(daily["RH_max"].mean()),
            "Wind_max": float(daily["Wind_max"].mean()),
            "Wind": float(daily["Wind_max"].mean()),
            "SSH": float(daily["SSH"].mean()) if "SSH" in daily.columns else np.nan,
        }

        dataset.close()

        return summary, daily


# ============================================================================
# Main Predictor Class
# ============================================================================

class ImprovedPestPredictor:
    """
    Threshold-based pest risk forecasting model.

    Predicts pest risk using four independent components:
    1. Threshold Parameter Matching
    2. Weighted Parameter Score (Fuzzy * Weights)
    3. Daily Weather Favourability Score
    4. Weather Interaction Score
    """

    def __init__(
        self,
        crop_name: str,
        latitude: float,
        longitude: float,
        sowing_date: datetime,
        current_date: datetime,
        pruning_type: str,
        risk_thresholds: list[tuple[float, str]] | None = None,
    ):
        self.crop_name = crop_name
        self.latitude = latitude
        self.longitude = longitude
        self.sowing_date = sowing_date
        self.current_date = current_date
        self.pruning_type = pruning_type
        self.risk_thresholds = risk_thresholds  # Configurable risk categories

        # Calculate crop week and growth stage
        self.crop_week = max(0.0, (self.current_date - self.sowing_date).days / 7.0)
        if self.pruning_type == 'secondary':
            self.stage = crop_growth_stage(self.crop_week + 20)
        else:
            self.stage = crop_growth_stage(self.crop_week)

    def _build_weights(self, pest_name: str, pest_type: str) -> dict[str, float]:
        """Build final normalized weights: pest weights x stage modifiers."""
        pest_weights = load_dynamic_weights(self.crop_name, pest_name)
        stage_modifier = resolve_stage_modifier(self.stage)
        return compute_final_weights(pest_weights, stage_modifier, pest_type)

    def _score_pest_risk(
        self,
        actual: dict[str, float],
        target_ranges: dict[str, tuple[float, float]],
        weights: dict[str, float],
        daily_weather: pd.DataFrame,
        pest_type: str,
        pest_name: str,
    ) -> dict:
        """
        Calculate all four risk components and the final risk score.

        Final Risk = 35% Threshold Match Probability
                   + 35% Weighted Parameter Score
                   + 20% Daily Favourability Score
                   + 10% Weather Interaction Score
        """
        normalized_actual = actual.copy()
        normalized_actual["Wind"] = float(actual.get("Wind", actual.get("Wind_max", np.nan)))

        # --- Component 1: Threshold Parameter Matching ---
        threshold_prob, matched, valid, param_details = threshold_match_probability(
            normalized_actual, target_ranges
        )

        print("threshold parameter mapping: ","\n threshold prob: ",threshold_prob, "\n matched: ",matched, "\n valid: ",valid, "\n param_details: ",param_details)

        # --- Component 2: Weighted Parameter Score ---
        weighted_score, membership_details = compute_weighted_parameter_score(
            normalized_actual, target_ranges, weights
        )

        # --- Component 3: Daily Weather Favourability & Persistence Score ---
        daily_score = daily_favourability_score(daily_weather, target_ranges, weights)

        # --- Component 4: Weather Interaction Score ---
        interaction_score, triggered_rules = weather_interaction_score(
            normalized_actual, target_ranges, pest_type, pest_name
        )

        # --- Final Risk Calculation ---
        final_probability = (
            FINAL_RISK_WEIGHTS["threshold_match"] * threshold_prob
            + FINAL_RISK_WEIGHTS["weighted_score"] * weighted_score
            + FINAL_RISK_WEIGHTS["daily_favourability"] * daily_score
            + FINAL_RISK_WEIGHTS["interaction"] * interaction_score
        )
        final_probability = float(min(max(final_probability, 0.0), 1.0))

        # --- Risk Classification ---
        risk_category = classify_risk(final_probability, self.risk_thresholds)

        # --- Build explanation ---
        explanation_parts = []
        if param_details:
            explanation_parts.append("Threshold matches: " + ", ".join(param_details))
        explanation_parts.append(
            f"Threshold Match: {threshold_prob:.0%}, "
            f"Weighted Score: {weighted_score:.2f}, "
            f"Favourability: {daily_score:.2f}, "
            f"Interaction: {interaction_score:.2f}"
        )
        if triggered_rules:
            explanation_parts.append("Interactions: " + "; ".join(triggered_rules))
        explanation_parts.append(f"Final Risk: {final_probability:.0%} → {risk_category}")

        explanation = " | ".join(explanation_parts)

        return {
            "matched_parameters": f"{matched}/{valid}",
            "threshold_match_probability": round(float(threshold_prob), 3),
            "weighted_parameter_score": round(float(weighted_score), 3),
            "daily_favourability_score": round(float(daily_score), 3),
            "weather_interaction_score": round(float(interaction_score), 3),
            "interaction_rules_triggered": triggered_rules,
            "final_probability": round(float(final_probability), 3),
            "risk_category": risk_category,
            "explanation": explanation,
            "membership_details": membership_details,
        }

    def predict(self) -> pd.DataFrame:
        """Run pest risk prediction for all relevant pests."""
        climatic_data = os.getenv("PEST_CLIMATIC_DB")
        if not climatic_data:
            raise ValueError("PEST_CLIMATIC_DB environment variable is not set")
        pest_data = pd.read_csv(climatic_data)
        pest_data = pest_data.copy()

        # Determine column names dynamically
        if "crop_name" in pest_data.columns:
            crop_column = "crop_name"
        elif "crop" in pest_data.columns:
            crop_column = "crop"
        else:
            raise KeyError("Pest DB does not contain Crop or Crop_Name column")

        if "pest_name" in pest_data.columns:
            pest_name_column = "pest_name"
        elif "name" in pest_data.columns:
            pest_name_column = "name"
        else:
            raise KeyError("Pest DB does not contain Pest_Name or Name column")

        # Filter relevant pests for this crop, week, and pruning type
        relevant = pest_data.loc[
            (pest_data[crop_column].str.strip().str.lower() == self.crop_name.strip().lower()) &
            (pest_data["week1"] <= self.crop_week) &
            (pest_data["week2"] >= self.crop_week) &
            (pest_data["pruning_type"].astype(str).str.strip().str.lower() == self.pruning_type.strip().lower())
        ]

        if relevant.empty:
            raise ValueError(
                f"No pest records found for {self.crop_name} at week {self.crop_week:.1f}"
            )

        # Initialize weather fetcher
        weather_base_url = os.getenv("WEATHER_URL")
        if not weather_base_url:
            raise ValueError("WEATHER_URL environment variable is not set")
        auth_username = os.getenv("WEATHER_USER")
        auth_password = os.getenv("WEATHER_PASS")
        auth = (auth_username, auth_password) if auth_username and auth_password else None

        weather_inspector = WeatherInspector(
            latitude=self.latitude,
            longitude=self.longitude,
            base_url=weather_base_url,
            current_date=self.current_date,
            auth=auth,
        )

        weather_summary, daily_weather = weather_inspector.fetch()
        weather_summary["RH"] = float(weather_summary["RH"])

        # Predict for each relevant pest
        results = []
        for _, row in relevant.iterrows():
            target_ranges = build_target_ranges(row)
            pest_name = str(row.get(
                pest_name_column,
                row.get("Name", row.get("Pest", row.get("Pest_Name", "")))
            ))
            pest_type = infer_pest_type(pest_name)
            weights = self._build_weights(pest_name, pest_type)
            print("target ranges: ",target_ranges,"\n")
            print("weights: ",weights,"\n")
            print(row['pest_name'])

            scores = self._score_pest_risk(
                actual=weather_summary,
                target_ranges=target_ranges,
                weights=weights,
                daily_weather=daily_weather,
                pest_type=pest_type,
                pest_name=pest_name,
            )

            results.append({
                # --- Context ---
                "Crop": row[crop_column],
                "Pest": pest_name,
                "Pest_Type": pest_type,
                "State": row.get("state", row.get("State", "")),
                "Lat": self.latitude,
                "Lon": self.longitude,
                "Pruning_type": self.pruning_type,
                "Crop_week": round(self.crop_week, 2),
                "Growth_stage": self.stage,

                # --- Weather Summary ---
                "Rainfall_sum": round(weather_summary.get("Rainfall", 0), 2),
                "Tmin_mean": round(weather_summary.get("Tmin", 0), 2),
                "Tmax_mean": round(weather_summary.get("Tmax", 0), 2),
                "RH_mean": round(weather_summary.get("RH", 0), 2),
                "Wind_mean": round(weather_summary.get("Wind", 0), 2),
                "SSH_mean": round(
                    weather_summary.get("SSH", 0), 2
                ) if not np.isnan(weather_summary.get("SSH", np.nan)) else 0,

                # --- Component Scores ---
                "Matched_parameters": scores["matched_parameters"],
                "Threshold_match_probability": scores["threshold_match_probability"],
                "Weighted_parameter_score": scores["weighted_parameter_score"],
                "Daily_favourability_score": scores["daily_favourability_score"],
                "Weather_interaction_score": scores["weather_interaction_score"],

                # --- Final Result ---
                "Final_probability": scores["final_probability"],
                "Risk_category": scores["risk_category"],

                # --- Explainability ---
                "Explanation": scores["explanation"],

                # --- Debug / Transparency Info ---
                "Weights": weights,
                "Target_ranges": target_ranges,
                "Membership_details": scores["membership_details"],
                "Interaction_rules": scores["interaction_rules_triggered"],
            })

        return pd.DataFrame(results)


# ============================================================================
# Main Entry Point
# ============================================================================

def main() -> None:
    """Run pest risk prediction with example parameters."""
    start_time = time.time()

    # Example: Grape, primary pruning, Nashik region
    pruning_date = datetime(year=2026, month=4, day=30)
    current_date = datetime(year=2026, month=8, day=31)
    pruning_type = 'primary'

    predictor = ImprovedPestPredictor(
        crop_name="Grape",
        latitude=19.7969,
        longitude=76.4505,
        sowing_date=pruning_date,
        current_date=current_date,
        pruning_type=pruning_type,
    )

    predictions = predictor.predict()

    output_folder = ROOT / "output"
    output_folder.mkdir(parents=True, exist_ok=True)
    output_path = output_folder / "pest_predictions.csv"
    predictions.to_csv(output_path, index=False)

    # Display results
    display_cols = [
        "Pest", "Pest_Type", "Growth_stage",
        "Matched_parameters", "Threshold_match_probability",
        "Weighted_parameter_score", "Daily_favourability_score",
        "Weather_interaction_score", "Final_probability", "Risk_category",
    ]
    print(predictions[display_cols].to_string(index=False))
    print(f"\nSaved predictions to {output_path}")

    elapsed = time.time() - start_time
    print(f"Script execution time: {elapsed:.2f} seconds")


if __name__ == "__main__":
    main()