from datetime import datetime

import Pest_prediction_improved as p


def test_stage_mapping_uses_known_modifier_keys():
    predictor = p.ImprovedPestPredictor(
        crop_name="grape",
        latitude=12.0,
        longitude=80.0,
        sowing_date=datetime(2025, 1, 1),
        current_date=datetime(2025, 2, 1),
        pruning_type="primary",
    )

    assert predictor.stage in p.STAGE_MODIFIERS
    weights = predictor._build_weights("powdery mildew", "fungal")
    assert weights
