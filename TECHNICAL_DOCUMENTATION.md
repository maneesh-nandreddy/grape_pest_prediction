# Technical Documentation: Improved Grape Pest Risk Forecasting Model

## 1. Overview

This document describes the improved grape pest risk forecasting model implemented in the project. The model estimates pest risk from weather suitability, crop growth stage, pest-specific thresholds, and biologically meaningful interaction rules. It is designed for operational advisory use and produces both a numeric risk score and a human-readable explanation.

The implementation in the current code base is not a black-box statistical model. It is a transparent, rule-based scoring system that combines:

- threshold matching,
- fuzzy suitability scoring,
- multi-day forecast favourability,
- crop-stage-aware weighting,
- and interaction bonuses.

---

## 2. Purpose of the Model

The model answers a practical question: "How suitable are the recent and forecast weather conditions for pest development at the current crop stage?"

It uses a combination of:

- pest-specific threshold ranges from the pest database,
- pest/crop-specific parameter weights,
- crop stage modifiers,
- weather forecast values from NC files,
- and simple interaction logic for combined weather conditions.

The output is a probability-like score between 0 and 1, which is then classified into categories such as Very Low, Low, Moderate, High, or Very High.

---

## 3. Main Inputs

The model depends on both structured data files and runtime inputs.

### 3.1 Runtime inputs passed to the predictor

| Input | Type | Purpose |
|---|---|---|
| crop_name | string | Identifies the crop for which predictions are made, such as Grape |
| latitude | float | Latitude of the target location |
| longitude | float | Longitude of the target location |
| sowing_date | datetime | Reference date used to calculate crop age in weeks |
| current_date | datetime | Date of prediction or forecast evaluation |
| pruning_type | string | Either primary or secondary; affects growth stage mapping |
| risk_thresholds | list | Optional override for risk category boundaries |

### 3.2 Environment variables used by the code

| Variable | Required | Purpose |
|---|---|---|
| PEST_CLIMATIC_DB | Yes | Path to the pest database CSV containing pest records |
| WEATHER_URL | Yes | Base URL for the weather NC files |
| WEATHER_USER | Optional | Username for remote weather service authentication |
| WEATHER_PASS | Optional | Password for remote weather service authentication |
| PEST_PARAMETER_WEIGHT_DB | Optional | Override path for the parameter weight CSV |

### 3.3 Data files used by the model

| File | Purpose |
|---|---|
| db/pest_db.csv | Main biological knowledge base with pest threshold ranges and relevance windows |
| app/weights/weather_param_weights_by_at.csv | Pest- and crop-specific parameter importance values |
| setup/config.json | Basic configuration pointing to the pest DB and weather source |
| setup/model_config.json | Editable model settings including parameter keys, thresholds, weights, and weight-table path |
| setup/stage_modifiers.csv | Stage-specific multiplier values for weather parameters |
| setup/crop_stages.csv | Week-based mapping from crop age to growth stage |

---

## 4. Input Tables in Detail

### 4.1 Pest database table: db/pest_db.csv

This is the core biological input table.

| Column | Description |
|---|---|
| crop_name | Crop to which the pest record applies |
| state | Region or state field |
| district | Optional district or locality field |
| pruning_type | Pruning regime used for phenology alignment |
| pest_name | Pest or disease name |
| week1 | Start week of the relevance window |
| week2 | End week of the relevance window |
| tmin1 / tmin2 | Temperature minimum threshold range |
| tmax1 / tmax2 | Temperature maximum threshold range |
| rhavg1 / rhavg2 | Average relative humidity threshold range |
| rhmax1 / rhmax2 | Maximum relative humidity threshold range |
| rhmin1 / rhmin2 | Minimum relative humidity threshold range |
| rain1 / rain2 | Rainfall threshold range |
| ssh1 / ssh2 | Sunshine threshold range |
| wind1 / wind2 | Wind threshold range |

Role in the model:
- Every pest row defines the environmental conditions under which that pest is expected to become active or harmful.
- The model compares forecast weather against these ranges.

### 4.2 Parameter weight table: app/weights/weather_param_weights_by_at.csv

This table encodes how important each weather variable is for each pest.

| Column | Description |
|---|---|
| Crop | Crop name |
| Pest/Disease | Pest or disease name |
| Category | Biological category, such as disease or pest |
| Type | Fungal, Bacterial, or Insect |
| Temp | Relative importance of temperature |
| RH | Relative importance of humidity |
| SSH | Relative importance of sunshine |
| Wind | Relative importance of wind |
| Rainfall | Relative importance of rainfall |
| Rainy_days | Optional rainfall-related factor |
| Total_Weightage | A reference measure for total weight |

Role in the model:
- These values are converted into normalized weights.
- They influence how much each weather variable contributes to the weighted score.

### 4.3 Crop-stage modifier table: setup/stage_modifiers.csv

This table adjusts parameter importance by phenological stage.

| Column | Description |
|---|---|
| stage | Growth stage label |
| parameter | Weather parameter name |
| modifier | Multiplicative weight modifier |

Example values include:

| Stage | Rainfall | RH | SSH | Wind |
|---|---:|---:|---:|---:|
| Flowering | 1.5 | 1.5 | 1.1 | 1.2 |
| Fruit set | 1.3 | 1.3 | 1.1 | 1.0 |
| Berry development | 1.2 | 1.2 | 1.3 | 0.9 |

Role in the model:
- Humidity and rainfall become more important during flowering and fruit set.
- Sunshine becomes more important during berry development.

### 4.4 Crop-stage mapping table: setup/crop_stages.csv

This table maps week ranges to named growth stages.

| Column | Description |
|---|---|
| pruning_type | primary or secondary |
| week_start | Inclusive start week |
| week_end | Inclusive end week |
| stage | Growth stage label |

Example rows:

| pruning_type | week_start | week_end | stage |
|---|---:|---:|---|
| primary | 0 | 1 | Primary pruning |
| primary | 1 | 3 | Bud burst |
| primary | 3 | 6 | Shoot development |
| secondary | 7 | 9 | Flowering |
| secondary | 11 | 15 | Berry development |

### 4.5 Weather forecast input variables

The model expects weather values for the following variables.

| Variable | Meaning |
|---|---|
| Rainfall | Daily accumulated rainfall |
| Tmin | Daily minimum temperature |
| Tmax | Daily maximum temperature |
| RH_min | Daily minimum relative humidity |
| RH_max | Daily maximum relative humidity |
| RH | Daily average or representative humidity |
| SSH | Sunshine hours |
| Wind | Wind speed or daily wind value |
| Wind_max | Maximum wind value when provided separately |

### 4.6 Model configuration table: setup/model_config.json

| Setting | Example value | Role |
|---|---|---|
| parameter_keys | Rainfall, Tmin, Tmax, RH, RH_min, RH_max, SSH, Wind | Defines the parameters used in scoring |
| risk_thresholds | [0.2, 0.4, 0.6, 0.8, 1.01] | Maps final scores to risk classes |
| final_risk_weights | threshold 0.35, weighted 0.35, daily 0.20, interaction 0.10 | Controls final aggregation |
| max_interaction_bonus | 0.25 | Limits the effect of interaction rules |
| weight_table_path | app/weights/weather_param_weights_by_at.csv | Path to dynamic weights |

---

## 5. Algorithm Design

The model has four main scoring components that are combined into one final score.

### 5.1 Crop growth stage determination

The predictor converts the time difference between the current date and the sowing or pruning date into a crop week.

$$
CropWeek = \max(0, \frac{CurrentDate - SowingDate}{7})
$$

If the pruning type is secondary, the model adds 20 weeks before resolving the stage. This reflects a shifted phenological timeline.

Example:
- Sowing/pruning date = 31 May 2026
- Current date = 15 July 2026
- Difference = about 6 weeks
- Crop week ≈ 6
- The model maps this to a stage like Bud burst or Shoot development depending on the pruning regime

### 5.2 Build pest-specific target ranges

For each relevant pest row, the model builds a dictionary of acceptable ranges:

- Tmin range from tmin1 to tmin2
- Tmax range from tmax1 to tmax2
- RH range from rhavg1 to rhavg2
- RH_min range from rhmin1 to rhmin2
- RH_max range from rhmax1 to rhmax2
- Rainfall range from rain1 to rain2
- SSH range from ssh1 to ssh2
- Wind range from wind1 to wind2

Example:
- If a pest has a favourable Tmin range of 20 to 25°C, the model treats weather values within that interval as suitable.

### 5.3 Component 1: Threshold match probability

For each weather parameter, the model checks whether the observed value falls within the target range.

If it does, the parameter is marked as a match. If not, it is a non-match. Missing values are ignored from the denominator.

Formula:

$$
P_{threshold} = \frac{MatchedParameters}{ValidParameters}
$$

Example:
- Suppose 4 of 6 valid parameters are inside their target ranges.
- Threshold match probability = $4/6 = 0.67$

### 5.4 Component 2: Weighted parameter score with fuzzy membership

This component is more nuanced than a binary match. Instead of giving a parameter full credit only when it is inside the range, the model uses a trapezoidal membership function.

The function gives:
- 1.0 for values comfortably inside the favourable range,
- a gradually decreasing value near the edges of the range,
- 0.0 for values far outside the range.

The weighted score is then:

$$
P_{weighted} = \sum_i (Membership_i \times Weight_i)
$$

Example:
- A weather value slightly outside the range may still receive partial credit.
- This helps avoid a harsh jump from 0 to 1 when conditions are near the threshold boundary.

### 5.5 Component 3: Daily favourability score

The model does not evaluate only a single summary value. It also evaluates the full daily forecast table and computes the average proportion of parameters that match thresholds across all forecast days.

Formula:

$$
P_{daily} = \frac{1}{N} \sum_{d=1}^{N} \left( \frac{MatchedParameters_d}{TotalValidParameters_d} \right)
$$

Why this matters:
- Some pests are driven by sustained weather conditions rather than a single day.
- A short one-day spike may not be enough for pest development.

### 5.6 Component 4: Weather interaction score

This part adds bonus points for combined conditions that are biologically important.

Examples of interaction rules in the code include:

| Rule | Example condition | Bonus |
|---|---|---:|
| Rainfall + High RH | Rainfall >= 10 mm and RH >= 70% | 0.08 |
| High RH + Low Sunshine | RH >= 75% and SSH <= 5 | 0.06 |
| High Temperature + Low Wind | Tmax >= 30°C and Wind <= 5 | 0.05 |
| Fungal humidity rule | RH >= 80% | 0.05 |
| Insect warm rule | Tmax >= 32°C | 0.04 |

These rules create extra risk when multiple weather signals point in the same direction.

### 5.7 Final aggregation and classification

The final risk is computed as:

$$
P_{final} = 0.35P_{threshold} + 0.35P_{weighted} + 0.20P_{daily} + 0.10P_{interaction}
$$

The final score is then mapped to a risk class.

| Score range | Risk category |
|---|---|
| < 0.20 | Very Low |
| < 0.40 | Low |
| < 0.60 | Moderate |
| < 0.80 | High |
| >= 0.80 | Very High |

---

## 6. Worked Examples

### Example A: Threshold matching only

Assume a pest has favourable ranges:

| Parameter | Favourable range |
|---|---|
| Tmin | 20-25°C |
| RH | 70-90% |
| Rainfall | 5-12 mm |

Observed weather:

| Parameter | Value |
|---|---:|
| Tmin | 22°C |
| RH | 82% |
| Rainfall | 8 mm |

All three values are inside the target ranges, so the threshold match probability is:

$$
3/3 = 1.0
$$

### Example B: Fuzzy membership near the boundary

Suppose the target range for RH is 70-90%, but the observed RH is 65%.

A strict threshold-only model would count this as a non-match. The current model, however, may assign a partial membership score because the value is close to the lower boundary. This allows the model to express partial suitability rather than a hard yes/no outcome.

### Example C: Interaction bonus

Suppose the weather conditions are:

- Rainfall = 12 mm
- RH = 80%
- Tmax = 28°C

This can trigger the rainfall + high humidity rule and add a small bonus to the final score. A threshold-only model would likely miss this effect because it evaluates each parameter independently.

---

## 7. Comparison: Threshold-Only Heuristic Model vs Current Pest Prediction Model

The current model is more expressive than a simple threshold-only heuristic model.

| Aspect | Threshold-only heuristic model | Current pest prediction model |
|---|---|---|
| Core logic | Count the number of parameters inside their ranges | Combine multiple scoring components |
| Handling of borderline values | Hard yes/no | Partial credit through fuzzy membership |
| Crop stage awareness | Usually absent | Explicitly included through stage modifiers |
| Pest specificity | Often generic | Pest-specific thresholds and weights |
| Forecast horizon | Usually single-point or short lookback | Multi-day favourability across forecast days |
| Interaction effects | Usually ignored | Included via rule-based bonuses |
| Explainability | Basic | High, with details on matches, weights, and interactions |
| Operational usefulness | Good for screening | Better for advisory and decision support |

### Simple conceptual difference

A threshold-only heuristic model may say:

- "5 of 8 weather parameters matched, so risk is moderate."

The current model says:

- "The threshold match is moderate, but the values are close to the boundaries, the forecast is favourable for several days, the crop is in a sensitive growth stage, and some interaction rules are triggered."

That makes the current model more informative and better aligned with biological reality.

---

## 8. Strengths of the Current Model

The main strengths are:

- interpretable and transparent,
- adaptable to different pests and crops,
- sensitive to crop development stage,
- able to represent partial suitability,
- better suited for multi-day weather phenomena,
- and capable of generating explanation text for users.

---

## 9. Limitations and Practical Interpretation

The model is still a structured heuristic system rather than a calibrated probabilistic forecasting model. It should be interpreted as a decision-support tool.

Important limitations include:

- it uses rule-based logic rather than fitted statistical models,
- some thresholds and weights are manually defined,
- the interaction rules are simple and may not capture all biological behavior,
- and the final score is not a true probability from a statistical training process.

In practice, it is best used to support:

- scouting prioritization,
- farm advisory decisions,
- early warning for pest pressure,
- and field inspection planning.

---

## 10. Summary

The improved pest prediction model is a transparent and modular forecasting framework. It improves on a simple threshold-only heuristic by combining threshold matching, weighted fuzzy scoring, multi-day favourability, crop-stage-aware weighting, and interaction logic. This makes it more nuanced, more biologically realistic, and more suitable for operational use.
