# Grape Pest Prediction - Risk Forecasting & Advisory Model

An interpretable, threshold and fuzzy-logic based machine learning and agro-meteorological pest risk forecasting system tailored for grape cultivation.

## Overview
This system evaluates climatic data against pest-specific environmental thresholds, crop stage vulnerability, and parameter weights to predict pest and disease risks in grape vineyards.

## Key Features
- **4-Component Risk Engine**:
  1. **Threshold Parameter Matching**: Evaluates proportion of weather parameters within optimal pest threshold bounds.
  2. **Weighted Parameter Score**: Applies trapezoidal fuzzy membership functions modulated by pest importance weights and crop stage sensitivity.
  3. **Temporal Persistence Score**: Evaluates consecutive favorable days and daily suitability trends across the forecast window to measure persistence.
  4. **Dynamic Weather Interaction Score**: Evaluates synergistic weather events (e.g. wetness + temperature windows) dynamically anchored to pest-specific target ranges.
- **Configurable Architecture**: Dynamic loading of pest database, parameter weights, and crop stage modifiers from CSV/JSON configurations.
- **Explainable Output**: Generates detailed break-downs of matched parameters, fuzzy scores, triggered interaction rules, and risk categorization.

## Repository Branching Strategy
This project follows a 5-branch modular development workflow:
1. `main`: Stable production branch with full ML risk model implementation.
2. `feature/data-pipeline`: Weather data ingestion, caching, and NetCDF processing.
3. `feature/fuzzy-scoring-engine`: Trapezoidal fuzzy membership functions, dynamic weighting, and stage modifiers.
4. `feature/persistence-interaction-logic`: Consecutive day favourability, temporal persistence, and dynamic pest-specific weather interaction rules.
5. `feature/model-eval-and-cli`: CLI interface, batch evaluation pipelines, and JSON/CSV output generators.

## Setup & Running
1. Clone repository and install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Configure `.env` file with weather server credentials:
   ```env
   WEATHER_USER='your_username'
   WEATHER_PASS='your_password'
   PEST_CLIMATIC_DB="db/pest_db.csv"
   PEST_PARAMETER_WEIGHT_DB="app/weights/weather_param_weights_by_at.csv"
   WEATHER_URL="https://nc.niruthi.in/ncfiles/"
   ```
3. Execute prediction model:
   ```bash
   python Pest_prediction_improved.py
   ```
