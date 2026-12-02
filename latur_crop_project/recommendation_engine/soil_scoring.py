"""Scientific soil scoring & Soil Health Gap Analysis (Problems 2, 3, and 4).

Supports:
- Mode A (Regional Soil Mode): Uses regional DB soil_data ONLY when source and
  measurement_date are known, evaluating only non-null columns (e.g., EC=NULL is
  excluded rather than invented), combined with farmer soil texture affinity.
- Mode B (Soil Laboratory Mode): Evaluates farmer-provided pH (35%), EC (25%),
  NPK (25%), and Organic Carbon (15%). Missing parameters are strictly excluded
  from numerator & denominator and reported via soil_coverage_percent.
"""

from datetime import datetime
import math
from typing import Any, Dict, List, Optional, Tuple

from ..config import (
    COVERAGE_RELIABILITY_FACTORS,
    SOIL_LAB_WEIGHTS,
    SOIL_PARAM_UNITS,
    VALID_SOIL_PROVENANCE,
    VALID_SOIL_TYPES,
)


def _compute_soil_freshness(measurement_date: Optional[str]) -> Dict[str, Any]:
    """Evaluate soil test measurement_date age without inventing missing dates."""
    if not measurement_date or not str(measurement_date).strip():
        return {"age_days": None, "freshness_status": "undated", "is_stale": False}
    try:
        dt = datetime.strptime(str(measurement_date).strip()[:10], "%Y-%m-%d").date()
        age_days = max(0, (datetime.utcnow().date() - dt).days)
        stale_days = int(COVERAGE_RELIABILITY_FACTORS["soil"]["stale_age_days"])
        if age_days > stale_days:
            return {"age_days": age_days, "freshness_status": "stale", "is_stale": True}
        if age_days > 365:
            return {"age_days": age_days, "freshness_status": "aging", "is_stale": False}
        return {"age_days": age_days, "freshness_status": "fresh", "is_stale": False}
    except ValueError:
        return {"age_days": None, "freshness_status": "undated", "is_stale": False}

PARAM_ALIASES = {
    "ph": ("ph",),
    "ec": ("ec",),
    "organic_carbon": ("organic_carbon", "organicCarbon"),
    "nitrogen": ("nitrogen",),
    "phosphorus": ("phosphorus",),
    "potassium": ("potassium",),
}

PARAM_RANGES = {
    "ph": (3.0, 11.0),
    "ec": (0.0, 25.0),
    "organic_carbon": (0.01, 6.0),
    "nitrogen": (0.0, 1500.0),
    "phosphorus": (0.0, 400.0),
    "potassium": (0.0, 1500.0),
}

ERROR_FIELD_KEYS = {
    "ph": "ph",
    "ec": "ec",
    "organic_carbon": "organicCarbon",
    "nitrogen": "nitrogen",
    "phosphorus": "phosphorus",
    "potassium": "potassium",
}


def _to_float_or_none(val: Any) -> Optional[float]:
    """Parse finite numeric value; reject booleans, blanks, NaN, and Infinity."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, str):
        stripped = val.strip()
        if not stripped:
            return None
        val = stripped
    try:
        num = float(val)
        if not math.isfinite(num):
            return None
        return num
    except (TypeError, ValueError):
        return None


def _extract_raw_value_and_unit(raw: Dict[str, Any], param: str) -> Tuple[Any, Optional[str]]:
    """Extract raw value and optional unit for a soil parameter supporting snake/camelCase and {value, unit}."""
    aliases = PARAM_ALIASES[param]
    present_key = None
    for k in aliases:
        if k in raw:
            present_key = k
            break

    raw_entry = raw.get(present_key) if present_key else None
    unit: Optional[str] = None
    val: Any = raw_entry

    if isinstance(raw_entry, dict):
        val = raw_entry.get("value")
        if raw_entry.get("unit") is not None:
            unit = str(raw_entry.get("unit"))

    if unit is None:
        units_map = raw.get("units")
        if isinstance(units_map, dict):
            for k in aliases:
                if k in units_map and units_map[k] is not None:
                    unit = str(units_map[k])
                    break

    if unit is None:
        unit_keys = [f"{k}_unit" for k in aliases] + [f"{k}Unit" for k in aliases]
        if param == "organic_carbon":
            unit_keys.extend(["oc_unit", "ocUnit"])
        for uk in unit_keys:
            if uk in raw and raw[uk] is not None:
                unit = str(raw[uk])
                break

    return val, unit


def _is_unit_compatible(param: str, unit: Optional[str]) -> bool:
    if unit is None:
        return True
    norm_unit = str(unit).strip().lower()
    if not norm_unit:
        return True
    return norm_unit in SOIL_PARAM_UNITS[param]["accepted"]


def classify_soil_provenance(
    data_source: Optional[str] = None,
    explicit_provenance: Optional[str] = None,
    is_measured: Any = None,
    default_provenance: str = "farmer_submitted",
    verified: Optional[bool] = None,
) -> Dict[str, Any]:
    """Classify soil data provenance without mislabeling modelled data as lab measurements."""
    src_str = (str(data_source).strip() if data_source else "")
    src_lower = src_str.lower()
    exp_lower = (str(explicit_provenance).strip().lower() if explicit_provenance else "")

    # Rule: SoilGrids is ALWAYS modelled, never a field laboratory measurement
    if "soilgrids" in src_lower or exp_lower == "soilgrids_modelled":
        provenance = "soilgrids_modelled"
    elif exp_lower in VALID_SOIL_PROVENANCE:
        provenance = exp_lower
    elif any(tok in src_lower for tok in ("government soil", "govt shc", "icar shc", "state shc", "krishi vibhag")):
        provenance = "government_soil_card"
    elif any(tok in src_lower for tok in ("lab", "laboratory", "kvk", "testing center", "soil test")):
        provenance = "measured_lab"
    elif "farmer" in src_lower:
        provenance = "farmer_submitted"
    elif "shc" in src_lower or "soil health card" in src_lower:
        provenance = "government_soil_card" if bool(is_measured) else "farmer_submitted"
    elif any(tok in src_lower for tok in ("estimate", "texture", "regional")):
        provenance = "regional_estimate"
    else:
        provenance = default_provenance if default_provenance in VALID_SOIL_PROVENANCE else "farmer_submitted"

    is_field_lab = provenance in ("measured_lab", "government_soil_card")
    if verified is None:
        is_verified = provenance in ("measured_lab", "government_soil_card")
    else:
        is_verified = bool(verified) and provenance != "soilgrids_modelled" and provenance != "regional_estimate"

    return {
        "provenance": provenance,
        "is_field_lab_measurement": is_field_lab,
        "verified": is_verified,
    }


def normalize_lab_inputs(raw: Optional[Dict[str, Any]]) -> Optional[Dict[str, Optional[float]]]:
    """Normalize snake_case/camelCase or {value, unit} soil inputs without inventing missing values."""
    if not raw or not isinstance(raw, dict):
        return None
    # Support already-normalized records from normalize_soil_record()
    source_dict = raw.get("values") if isinstance(raw.get("values"), dict) and "provenance" in raw else raw

    normalized: Dict[str, Optional[float]] = {}
    for param in PARAM_ALIASES:
        val, unit = _extract_raw_value_and_unit(source_dict, param)
        if not _is_unit_compatible(param, unit):
            normalized[param] = None
            continue
        num = _to_float_or_none(val)
        if num is not None and num < 0.0:
            num = None
        normalized[param] = num

    if all(v is None for v in normalized.values()):
        return None
    return normalized


def normalize_soil_record(
    raw: Optional[Dict[str, Any]],
    default_provenance: str = "farmer_submitted",
    location: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Build a unified normalized soil record shared by Soil Health Gap and crop-specific scoring."""
    if not raw or not isinstance(raw, dict):
        return None

    # Idempotent if already normalized
    if isinstance(raw.get("values"), dict) and "provenance" in raw:
        rec = dict(raw)
        if location and not rec.get("location"):
            rec["location"] = location
        return rec

    values = normalize_lab_inputs(raw)
    if not values:
        return None

    units_out: Dict[str, str] = {}
    for param in PARAM_ALIASES:
        _, unit = _extract_raw_value_and_unit(raw, param)
        units_out[param] = (
            str(unit).strip()
            if (unit is not None and str(unit).strip() and _is_unit_compatible(param, unit))
            else SOIL_PARAM_UNITS[param]["canonical"]
        )

    data_source = raw.get("data_source") or raw.get("dataSource")
    explicit_prov = raw.get("provenance") or raw.get("source_type") or raw.get("sourceType")
    measurement_date = raw.get("measurement_date") or raw.get("measurementDate")
    verified_raw = raw.get("verified") if "verified" in raw else None

    prov_info = classify_soil_provenance(
        data_source=data_source,
        explicit_provenance=explicit_prov,
        is_measured=raw.get("is_measured"),
        default_provenance=default_provenance,
        verified=verified_raw,
    )

    return {
        "values": values,
        "units": units_out,
        "provenance": prov_info["provenance"],
        "is_field_lab_measurement": prov_info["is_field_lab_measurement"],
        "verified": prov_info["verified"],
        "data_source": data_source or (
            "Farmer Soil Test Submission" if prov_info["provenance"] == "farmer_submitted" else None
        ),
        "measurement_date": measurement_date,
        "location": location or raw.get("location"),
    }


def validate_soil_lab_inputs(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Validate Soil Health Card laboratory measurements, units, NaN/Infinity, and physical ranges."""
    errors: Dict[str, str] = {}
    warnings: Dict[str, str] = {}
    if raw is None:
        return {"isValid": True, "errors": errors, "warnings": warnings}
    if not isinstance(raw, dict):
        errors["soil_lab_data"] = "Soil laboratory payload must be a JSON object."
        return {"isValid": False, "errors": errors, "warnings": warnings}
    if not raw:
        return {"isValid": True, "errors": errors, "warnings": warnings}

    source_dict = raw.get("values") if isinstance(raw.get("values"), dict) and "provenance" in raw else raw

    for param, (lo, hi) in PARAM_RANGES.items():
        err_key = ERROR_FIELD_KEYS[param]
        val, unit = _extract_raw_value_and_unit(source_dict, param)
        canonical_unit = SOIL_PARAM_UNITS[param]["canonical"]

        # 1. Unit check whenever unit is supplied
        if unit is not None and str(unit).strip() and not _is_unit_compatible(param, unit):
            errors[err_key] = (
                f"Incompatible unit '{unit}' for {param}; expected '{canonical_unit}'. "
                f"Do not mix incompatible measurement units."
            )
            continue

        # Skip blank/None values (missing measurements are allowed and never invented)
        if val is None or (isinstance(val, str) and not val.strip()):
            continue

        # 2. Finite numeric check (reject bool, NaN, Infinity, -Infinity, non-numeric)
        num = _to_float_or_none(val)
        if num is None:
            errors[err_key] = f"Invalid numeric value for {param}: must be a finite number ({canonical_unit})."
            continue

        # 3. Negative check
        if num < 0.0:
            errors[err_key] = f"{param} cannot be negative (must be between {lo} and {hi} {canonical_unit})."
            continue

        # 4. Physical agronomic range check
        if num < lo or num > hi:
            unit_suffix = f" {canonical_unit}" if param != "ph" else ""
            errors[err_key] = f"{param} must be between {lo} and {hi}{unit_suffix}."
            continue

        # 5. Advisory warnings for extreme valid measurements
        if param == "ph" and (num < 5.0 or num > 9.0):
            warnings["ph"] = "Extreme soil pH detected; special soil amendment required."
        elif param == "ec" and num > 3.0:
            warnings["ec"] = "High salinity (> 3.0 dS/m); prefer salt-tolerant crops."
        elif param == "organic_carbon" and num < 0.35:
            warnings["organicCarbon"] = "Very low organic carbon; FYM/compost strongly advised."

    # Also validate explicit provenance if supplied
    explicit_prov = raw.get("provenance") or raw.get("source_type") or raw.get("sourceType")
    if explicit_prov is not None and str(explicit_prov).strip():
        if str(explicit_prov).strip().lower() not in VALID_SOIL_PROVENANCE:
            errors["provenance"] = (
                f"Invalid soil provenance '{explicit_prov}'. Must be one of: {', '.join(VALID_SOIL_PROVENANCE)}."
            )

    return {"isValid": len(errors) == 0, "errors": errors, "warnings": warnings}


def analyze_soil_health_gap(
    raw_lab_data: Optional[Dict[str, Any]],
    location: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Evaluate ICAR / SHC soil health gaps ONLY on actually measured parameters."""
    record = normalize_soil_record(raw_lab_data, location=location)
    if not record:
        return None
    lab = record["values"]

    params: Dict[str, Dict[str, Any]] = {}
    penalties: List[float] = []
    measured_params: List[str] = []
    missing_params: List[str] = []

    # 1. pH
    ph = lab["ph"]
    if ph is None:
        missing_params.append("ph")
        params["ph"] = {
            "value": None, "measured": False, "status": "not_measured", "category": "unavailable",
            "label_mr": "मोजमाप उपलब्ध नाही", "label_en": "Not Measured",
            "gap_mr": "प्रयोगशाळा सामू (pH) नोंद उपलब्ध नाही", "gap_en": "Lab soil pH measurement not provided",
            "advisory_mr": "अचूक शिफारसीसाठी मातीचा pH तपासून घ्या.", "advisory_en": "Test soil pH for precise lime/gypsum dosing.",
        }
    else:
        measured_params.append("ph")
        if ph < 5.5:
            penalties.append(25)
            params["ph"] = {
                "value": ph, "measured": True, "status": "danger", "category": "stronglyAcidic",
                "label_mr": "अति आम्लधर्मी (pH < 5.5)", "label_en": "Strongly Acidic",
                "gap_mr": "कॅल्शियम व मॅग्नेशियमची तीव्र कमतरता, सूक्ष्मजीव कार्य मंदावते",
                "gap_en": "Severe Ca/Mg deficiency and aluminum toxicity risk",
                "advisory_mr": "शेतात हेक्टरी २ ते ३ टन कृषी चुना (Agricultural Lime) किंवा डोलोमाईट मिसळा.",
                "advisory_en": "Apply agricultural lime (CaCO3) or dolomite @ 2-3 tons/ha before monsoon.",
            }
        elif ph < 6.5:
            penalties.append(10)
            params["ph"] = {
                "value": ph, "measured": True, "status": "warning", "category": "moderatelyAcidic",
                "label_mr": "मध्यम आम्लधर्मी (pH 5.5 - 6.5)", "label_en": "Moderately Acidic",
                "gap_mr": "किंचित आम्लता, फळबाग व भातास योग्य पण कापूस-गव्हासाठी मर्यादा",
                "gap_en": "Mild acidity; suitable for fruits and rice, marginal for cotton",
                "advisory_mr": "सेंद्रिय शेणखत व लाकडी राख वापरा.",
                "advisory_en": "Incorporate well-decomposed FYM and wood ash.",
            }
        elif ph <= 7.5:
            penalties.append(0)
            params["ph"] = {
                "value": ph, "measured": True, "status": "good", "category": "optimal",
                "label_mr": "उत्तम उदासीन (pH 6.5 - 7.5)", "label_en": "Optimal / Neutral",
                "gap_mr": "सर्व मुख्य व सूक्ष्म अन्नद्रव्ये पिकांना सहज उपलब्ध होतात",
                "gap_en": "Ideal balanced nutrient availability for most crops",
                "advisory_mr": "सध्याची सुपीकता टिकवण्यासाठी नियमित सेंद्रिय खतांचा वापर सुरू ठेवा.",
                "advisory_en": "Maintain balanced organic matter and crop rotation.",
            }
        elif ph <= 8.5:
            penalties.append(10)
            params["ph"] = {
                "value": ph, "measured": True, "status": "warning", "category": "moderatelyAlkaline",
                "label_mr": "मध्यम विम्लधर्मी / चुनखडीयुक्त (pH 7.5 - 8.5)", "label_en": "Moderately Alkaline",
                "gap_mr": "स्फुरद, लोह (Fe) व जस्त (Zn) मातीत अडकून पिकास कमी मिळतात",
                "gap_en": "Phosphorus fixation and iron/zinc micronutrient lockup common",
                "advisory_mr": "शेणखतात मिसळून सिंगल सुपर फॉस्फेट (SSP) व फेरस/झिंक सल्फेट चिलेटेड स्वरूपात द्या.",
                "advisory_en": "Use Single Super Phosphate (SSP) with FYM; spray chelated Fe and Zn.",
            }
        else:
            penalties.append(25)
            params["ph"] = {
                "value": ph, "measured": True, "status": "danger", "category": "stronglyAlkaline",
                "label_mr": "अति विम्लधर्मी / चोपण (pH > 8.5)", "label_en": "Strongly Sodic / Alkali",
                "gap_mr": "सोडियमचे प्रमाण वाढल्याने जमीन घट्ट होते व पाण्याचा निचरा थांबतो",
                "gap_en": "High exchangeable sodium degrades soil structure and permeability",
                "advisory_mr": "माती परीक्षणानुसार हेक्टरी २.५ ते ४ टन जिप्सम टाका व धैंचा/ताग गाडून हिरवळीचे खत करा.",
                "advisory_en": "Apply gypsum @ 2.5-4 t/ha followed by leaching; green manure with Dhaincha.",
            }

    # 2. EC (dS/m at 25°C)
    ec = lab["ec"]
    if ec is None:
        missing_params.append("ec")
        params["ec"] = {
            "value": None, "measured": False, "status": "not_measured", "category": "unavailable",
            "label_mr": "क्षारता (EC) उपलब्ध नाही", "label_en": "Not Measured",
            "gap_mr": "विद्युत वाहकता (EC dS/m) चाचणी दिलेली नाही", "gap_en": "Electrical conductivity (EC) was not measured",
            "advisory_mr": "क्षारता तपासणी (EC at 25°C) करून घेणे हिताचे.", "advisory_en": "Include EC (dS/m at 25°C) in your next lab test.",
        }
    else:
        measured_params.append("ec")
        if ec <= 1.0:
            penalties.append(0)
            params["ec"] = {
                "value": ec, "measured": True, "status": "good", "category": "normal",
                "label_mr": "उत्तम / क्षारमुक्त (< 1.0 dS/m)", "label_en": "Normal / Safe",
                "gap_mr": "क्षारतेचा कोणताही ताण नाही, सर्व संवेदनशील पिकांसाठी सुरक्षित",
                "gap_en": "No salinity stress; safe for all sensitive crops",
                "advisory_mr": "पाण्याचा योग्य निचरा कायम ठेवा.",
                "advisory_en": "Maintain good sub-surface drainage.",
            }
        elif ec <= 2.0:
            penalties.append(12)
            params["ec"] = {
                "value": ec, "measured": True, "status": "warning", "category": "critical",
                "label_mr": "मध्यम क्षारता (1.0 - 2.0 dS/m)", "label_en": "Critical / Slight Salinity",
                "gap_mr": "कांदा, स्ट्रॉबेरी व कडधान्यांच्या उत्पादनावर परिणाम संभवतो",
                "gap_en": "Possible yield reduction in salt-sensitive vegetables and pulses",
                "advisory_mr": "ठिबक सिंचनाने पाणी द्या, सेंद्रिय आच्छादन (Mulching) करा.",
                "advisory_en": "Use drip irrigation and apply organic mulch to suppress salt buildup.",
            }
        else:
            penalties.append(25)
            params["ec"] = {
                "value": ec, "measured": True, "status": "danger", "category": "saline",
                "label_mr": "हानिकारक क्षारता (> 2.0 dS/m)", "label_en": "Harmful Saline Soil",
                "gap_mr": "जमीन खारवट असल्याने झाडांना पाणी शोषण्यास अडथळा होतो",
                "gap_en": "High osmotic pressure restricts crop water uptake",
                "advisory_mr": "क्षार सहन करणारी पिके (कापूस, ज्वारी, करडई) निवडा; चर खोदून क्षार निचरा करा.",
                "advisory_en": "Grow salt-tolerant crops (cotton, jowar, safflower); leach salts via drains.",
            }

    # 3. Organic Carbon
    oc = lab["organic_carbon"]
    if oc is None:
        missing_params.append("organic_carbon")
        params["organicCarbon"] = {
            "value": None, "measured": False, "status": "not_measured", "category": "unavailable",
            "label_mr": "सेंद्रिय कर्ब उपलब्ध नाही", "label_en": "Not Measured",
            "gap_mr": "सेंद्रिय कर्ब (OC %) नोंद दिलेली नाही", "gap_en": "Organic Carbon (%) not provided",
            "advisory_mr": "शेणखत किंवा गांडूळ खताचे प्रमाण ठरवण्यासाठी OC तपासणी करा.", "advisory_en": "Measure Organic Carbon (%) for humus management.",
        }
    else:
        measured_params.append("organic_carbon")
        if oc < 0.50:
            penalties.append(20)
            params["organicCarbon"] = {
                "value": oc, "measured": True, "status": "danger", "category": "low",
                "label_mr": "कमी सेंद्रिय कर्ब (< 0.50%)", "label_en": "Low (< 0.50%)",
                "gap_mr": "मातीची पाणी धरून ठेवण्याची क्षमता व उपयुक्त जिवाणू कमी",
                "gap_en": "Low moisture retention and poor microbial activity",
                "advisory_mr": "हेक्टरी ५ ते ८ टन चांगले कुजलेले शेणखत किंवा गांडूळ खत वापरा.",
                "advisory_en": "Incorporate 5-8 tons/ha FYM or vermicompost; avoid residue burning.",
            }
        elif oc <= 0.75:
            penalties.append(8)
            params["organicCarbon"] = {
                "value": oc, "measured": True, "status": "warning", "category": "medium",
                "label_mr": "मध्यम सेंद्रिय कर्ब (0.50 - 0.75%)", "label_en": "Moderate (0.50 - 0.75%)",
                "gap_mr": "मातीची रचना सर्वसाधारण पिकांसाठी समाधानकारक",
                "gap_en": "Moderate soil structure and water retention",
                "advisory_mr": "पिकांचे अवशेष जमिनीत गाडा व आंतरपीक पद्धत अवलंबा.",
                "advisory_en": "Practice crop residue mulching and legume intercropping.",
            }
        else:
            penalties.append(0)
            params["organicCarbon"] = {
                "value": oc, "measured": True, "status": "good", "category": "high",
                "label_mr": "उत्तम सेंद्रिय कर्ब (> 0.75%)", "label_en": "High / Optimal (> 0.75%)",
                "gap_mr": "जमीन कसदार असून जिवाणूंची क्रियाशीलता उत्कृष्ट",
                "gap_en": "Rich organic matter, fertile and resilient soil",
                "advisory_mr": "सेंद्रिय पद्धतीचे व्यवस्थापन पुढे चालू ठेवा.",
                "advisory_en": "Maintain current organic recycling practices.",
            }

    # 4. Nitrogen
    n = lab["nitrogen"]
    if n is None:
        missing_params.append("nitrogen")
        params["nitrogen"] = {
            "value": None, "measured": False, "status": "not_measured", "category": "unavailable",
            "label_mr": "नत्र (N) उपलब्ध नाही", "label_en": "Not Measured",
            "gap_mr": "उपलब्ध नत्र (N kg/ha) मोजले गेले नाही", "gap_en": "Available Nitrogen (N) not provided",
            "advisory_mr": "नत्र मोजमाप उपलब्ध झाल्यावर युरियाची अचूक मात्रा ठरवा.", "advisory_en": "Test available N to calibrate urea dosage.",
        }
    else:
        measured_params.append("nitrogen")
        if n < 280:
            penalties.append(10)
            params["nitrogen"] = {
                "value": n, "measured": True, "status": "danger", "category": "low",
                "label_mr": "कमी नत्र (< 280 kg/ha)", "label_en": "Low (< 280 kg/ha)",
                "gap_mr": "झाडांची शाकीय वाढ खुंटू शकते, पाने पिवळी पडतात",
                "gap_en": "Stunted vegetative growth in heavy nitrogen feeders",
                "advisory_mr": "कडधान्य पिकांना प्राधान्य द्या; इतर पिकांना नत्र हप्त्याने द्या.",
                "advisory_en": "Legumes recommended; apply split doses of neem-coated urea or compost.",
            }
        elif n <= 560:
            penalties.append(0)
            params["nitrogen"] = {
                "value": n, "measured": True, "status": "good", "category": "medium",
                "label_mr": "मध्यम नत्र (280 - 560 kg/ha)", "label_en": "Medium (280 - 560 kg/ha)",
                "gap_mr": "बहुतेक पिकांच्या वाढीसाठी संतुलित नत्र उपलब्ध",
                "gap_en": "Adequate baseline nitrogen for normal crop growth",
                "advisory_mr": "शिफारशीनुसार सामान्य खतमात्रा द्या.",
                "advisory_en": "Follow standard recommended fertilizer doses (RDF).",
            }
        else:
            penalties.append(0)
            params["nitrogen"] = {
                "value": n, "measured": True, "status": "good", "category": "high",
                "label_mr": "भरपूर नत्र (> 560 kg/ha)", "label_en": "High (> 560 kg/ha)",
                "gap_mr": "नत्राचे प्रमाण उत्तम; अतिरिक्त युरिया टाळावा",
                "gap_en": "High nitrogen reserve; reduce basal chemical nitrogen",
                "advisory_mr": "जादा युरिया टाळा जेणेकरून कीड-रोग वाढणार नाहीत.",
                "advisory_en": "Reduce basal urea application to prevent succulent pest-prone growth.",
            }

    # 5. Phosphorus
    p = lab["phosphorus"]
    if p is None:
        missing_params.append("phosphorus")
        params["phosphorus"] = {
            "value": None, "measured": False, "status": "not_measured", "category": "unavailable",
            "label_mr": "स्फुरद (P) उपलब्ध नाही", "label_en": "Not Measured",
            "gap_mr": "उपलब्ध स्फुरद (P kg/ha) मोजले गेले नाही", "gap_en": "Available Phosphorus (P) not provided",
            "advisory_mr": "स्फुरद चाचणी उपलब्ध झाल्यावर SSP/DAP मात्रा ठरवा.", "advisory_en": "Test Olsen-P before high P-fertilizer expenditure.",
        }
    else:
        measured_params.append("phosphorus")
        if p < 23:
            penalties.append(15)
            params["phosphorus"] = {
                "value": p, "measured": True, "status": "danger", "category": "low",
                "label_mr": "कमी स्फुरद (< 23 kg/ha)", "label_en": "Low (< 23 kg/ha)",
                "gap_mr": "मुळांचा विकास मंदावतो, फुलोरा व शेंगा धारणा घटते",
                "gap_en": "Poor root branching and delayed flowering/pod set",
                "advisory_mr": "पेरणीवेळी बियाण्याखाली SSP द्या व PSB जिवाणू संवर्धक वापरा.",
                "advisory_en": "Apply Single Super Phosphate (SSP) at root zone with PSB biofertilizer.",
            }
        elif p <= 56:
            penalties.append(0)
            params["phosphorus"] = {
                "value": p, "measured": True, "status": "good", "category": "medium",
                "label_mr": "मध्यम स्फुरद (23 - 56 kg/ha)", "label_en": "Medium (23 - 56 kg/ha)",
                "gap_mr": "मुळांच्या वाढीसाठी समाधानकारक स्फुरद",
                "gap_en": "Adequate phosphorus for root network and seed formation",
                "advisory_mr": "शिफारशीत स्फुरदयुक्त खतमात्रा द्या.",
                "advisory_en": "Apply standard balanced phosphorus doses.",
            }
        else:
            penalties.append(0)
            params["phosphorus"] = {
                "value": p, "measured": True, "status": "good", "category": "high",
                "label_mr": "भरपूर स्फुरद (> 56 kg/ha)", "label_en": "High (> 56 kg/ha)",
                "gap_mr": "स्फुरदाचे प्रमाण भरपूर आहे",
                "gap_en": "High phosphorus reserve in soil",
                "advisory_mr": "रासायनिक स्फुरद खतांचा खर्च कमी करता येईल.",
                "advisory_en": "Economize on external chemical phosphorus fertilizers.",
            }

    # 6. Potassium
    k = lab["potassium"]
    if k is None:
        missing_params.append("potassium")
        params["potassium"] = {
            "value": None, "measured": False, "status": "not_measured", "category": "unavailable",
            "label_mr": "पालाश (K) उपलब्ध नाही", "label_en": "Not Measured",
            "gap_mr": "उपलब्ध पालाश (K kg/ha) मोजले गेले नाही", "gap_en": "Available Potassium (K) not provided",
            "advisory_mr": "पालाश तपासणीनंतर पोटॅश खत ठरवा.", "advisory_en": "Test available K before applying MOP/SOP.",
        }
    else:
        measured_params.append("potassium")
        if k < 140:
            penalties.append(10)
            params["potassium"] = {
                "value": k, "measured": True, "status": "danger", "category": "low",
                "label_mr": "कमी पालाश (< 140 kg/ha)", "label_en": "Low (< 140 kg/ha)",
                "gap_mr": "फळे व दाण्यांची चकाकी, गोडवा व रोगप्रतिकारक शक्ती कमी होते",
                "gap_en": "Lower pest resistance, poor grain filling, and reduced fruit brix",
                "advisory_mr": "म्युरेट ऑफ पोटॅश (MOP) किंवा SOP चा वापर करा.",
                "advisory_en": "Apply MOP or SOP, especially for fruits, sugarcane, and vegetables.",
            }
        elif k <= 280:
            penalties.append(0)
            params["potassium"] = {
                "value": k, "measured": True, "status": "good", "category": "medium",
                "label_mr": "मध्यम पालाश (140 - 280 kg/ha)", "label_en": "Medium (140 - 280 kg/ha)",
                "gap_mr": "सर्वसाधारण पिकांसाठी पुरेसे पालाश",
                "gap_en": "Satisfactory potassium reserve for field crops",
                "advisory_mr": "फळबाग व नगदी पिकांना शिफारशीनुसार पालाश द्या.",
                "advisory_en": "Maintain maintenance potash dose for heavy feeders.",
            }
        else:
            penalties.append(0)
            params["potassium"] = {
                "value": k, "measured": True, "status": "good", "category": "high",
                "label_mr": "भरपूर पालाश (> 280 kg/ha)", "label_en": "High (> 280 kg/ha)",
                "gap_mr": "जमिनीत भरपूर नैसर्गिक पालाश उपलब्ध आहे",
                "gap_en": "Rich potassium reserve; excellent for fruit quality and cane",
                "advisory_mr": "पालाश खतांवरचा अतिरिक्त खर्च वाचवता येईल.",
                "advisory_en": "Minimal external potash needed, saving input costs.",
            }

    # Scale penalty fairly to the fraction of parameters actually measured
    total_possible_penalty = 105.0
    measured_count = len(measured_params)
    coverage_percent = round((measured_count / 6.0) * 100.0, 1)
    if measured_count == 0:
        return None

    # Normalize penalty relative to measured max penalty so partial tests aren't distorted
    max_penalty_map = {"ph": 25.0, "ec": 25.0, "organic_carbon": 20.0, "nitrogen": 10.0, "phosphorus": 15.0, "potassium": 10.0}
    measured_max_penalty = sum(max_penalty_map[m] for m in measured_params) or 1.0
    raw_penalty = sum(penalties)
    health_score = round(max(30.0, min(98.0, 100.0 - (raw_penalty / measured_max_penalty) * 68.0)))

    if health_score < 60:
        health_status_mr = "माती सुधारणेची तातडीची गरज"
        health_status_en = "Urgent Soil Amelioration Needed"
        badge_color, badge_bg = "#C62828", "#FFEBEE"
    elif health_score < 80:
        health_status_mr = "मध्यम सुपीकता - काही त्रुटी"
        health_status_en = "Moderate Fertility - Minor Deficiencies"
        badge_color, badge_bg = "#E65100", "#FFF3E0"
    else:
        health_status_mr = "उत्तम जमीन आरोग्य"
        health_status_en = "Good Soil Health"
        badge_color, badge_bg = "#1B5E20", "#E8F5E9"

    return {
        "params": params,
        "healthScore": health_score,
        "healthStatus_mr": health_status_mr,
        "healthStatus_en": health_status_en,
        "badgeColor": badge_color,
        "badgeBg": badge_bg,
        "measuredParams": measured_params,
        "missingParams": missing_params,
        "coveragePercent": coverage_percent,
        "summaryValues": lab,
        "units": record["units"],
        "provenance": record["provenance"],
        "provenanceMeta": {
            "provenance": record["provenance"],
            "source": record["data_source"],
            "measurement_date": record["measurement_date"],
            "location": record["location"],
            "verified": record["verified"],
            "is_field_lab_measurement": record["is_field_lab_measurement"],
        },
    }


def _score_ph_component(ph: float, crop: Dict[str, Any]) -> Tuple[float, Optional[str], Optional[str], bool]:
    ph_opt_min = crop["ph_opt_min"]
    ph_opt_max = crop["ph_opt_max"]
    ph_abs_min = crop["ph_abs_min"]
    ph_abs_max = crop["ph_abs_max"]

    if ph_opt_min <= ph <= ph_opt_max:
        return 100.0, None, None, False
    if ph_abs_min <= ph <= ph_abs_max:
        if ph < ph_opt_min:
            span = (ph_opt_min - ph_abs_min) or 0.5
            s = max(65.0, round(100.0 - ((ph_opt_min - ph) / span) * 35.0))
            return s, f"किंचित आम्लधर्मी जमीन (pH {ph}) - आदर्श {ph_opt_min}-{ph_opt_max}", f"Slightly acidic (pH {ph}; ideal {ph_opt_min}-{ph_opt_max})", False
        span = (ph_abs_max - ph_opt_max) or 0.5
        s = max(65.0, round(100.0 - ((ph - ph_opt_max) / span) * 35.0))
        return s, f"किंचित विम्ल जमीन (pH {ph}) - सूक्ष्म अन्नद्रव्ये कमतरता शक्य", f"Moderately alkaline (pH {ph}; micronutrient lockup risk)", False

    severe = False
    if ph < ph_abs_min:
        s = max(20.0, round(50.0 - (ph_abs_min - ph) * 30.0))
        severe = True
        return s, f"अति आम्लधर्मी जमीन (pH {ph}) या पिकासाठी प्रतिकूल", f"Strongly acidic soil (pH {ph}) restricts this crop", severe
    s = max(20.0, round(50.0 - (ph - ph_abs_max) * 30.0))
    severe = True
    return s, f"अति विम्ल / चोपण जमीन (pH {ph}) या पिकासाठी अयोग्य", f"Alkalinity (pH {ph}) exceeds crop tolerance (max {ph_abs_max})", severe


def _score_ec_component(ec: float, crop: Dict[str, Any]) -> Tuple[float, Optional[str], Optional[str], bool]:
    ec_max = crop["ec_max"] or 2.0
    if ec <= 1.0:
        return 100.0, None, None, False
    if ec <= ec_max:
        ratio = (ec - 1.0) / ((ec_max - 1.0) or 0.5)
        s = max(68.0, round(100.0 - ratio * 30.0))
        return s, f"मध्यम क्षारता (EC {ec} dS/m) मुळे उत्पादनात किरकोळ घट शक्य", f"Moderate salinity (EC {ec} dS/m) may slightly suppress yield", False
    excess = ec - ec_max
    s = max(15.0, round(60.0 - excess * 25.0))
    severe = excess > 0.5
    return s, f"जमिनीची क्षारता ({ec} dS/m) सहनशीलतेपेक्षा ({ec_max} dS/m) जास्त", f"Salinity ({ec} dS/m) exceeds crop tolerance ({ec_max} dS/m)", severe


def _score_nitrogen_component(n: float, crop: Dict[str, Any]) -> Tuple[float, Optional[str], Optional[str]]:
    if crop["is_n_fixer"]:
        if n < 280:
            return 95.0, None, None
        if n <= 560:
            return 90.0, None, None
        return 80.0, None, None

    if crop["n_demand"] in ("very_high", "high"):
        if n < 280:
            return (
                65.0,
                "जमिनीत नत्र (N) कमी असल्याने जादा खत व्यवस्थापन लागेल",
                "Low soil nitrogen requires supplemental top dressing",
            )
        if n > 560:
            return 95.0, None, None
        return 85.0, None, None

    if n < 280:
        return 78.0, None, None
    if n > 560:
        return 92.0, None, None
    return 88.0, None, None


def _score_phosphorus_component(p: float, crop: Dict[str, Any]) -> Tuple[float, Optional[str], Optional[str]]:
    if crop["p_demand"] == "high" or crop["is_n_fixer"]:
        if p < 23:
            return (
                68.0,
                "स्फुरद (P) ची कमतरता - मुळांच्या वाढीसाठी SSP खत आवश्यक",
                "Low soil phosphorus may restrict root development",
            )
        if p > 56:
            return 95.0, None, None
        return 86.0, None, None

    if p < 23:
        return 78.0, None, None
    if p > 56:
        return 92.0, None, None
    return 88.0, None, None


def _score_potassium_component(k: float, crop: Dict[str, Any]) -> Tuple[float, Optional[str], Optional[str]]:
    if crop["k_demand"] == "very_high":
        if k < 140:
            return (
                55.0,
                "पालाश (K) तीव्र कमी - फळांचा आकार व दर्जा घटू शकतो",
                "Deficient potassium limits fruit size, brix, and cane yield",
            )
        if k > 280:
            return 98.0, None, None
        return 82.0, None, None

    if crop["k_demand"] == "high":
        if k < 140:
            return (
                70.0,
                "पालाश कमी असल्याने पोटॅश खत देणे गरजेचे",
                "Low potassium requires external potash management",
            )
        if k > 280:
            return 95.0, None, None
        return 85.0, None, None

    if k < 140:
        return 78.0, None, None
    if k > 280:
        return 94.0, None, None
    return 88.0, None, None


def _score_oc_component(oc: float, crop: Dict[str, Any]) -> Tuple[float, Optional[str], Optional[str]]:
    min_oc = crop["min_oc"] or 0.45
    if oc < min_oc:
        gap = min_oc - oc
        s = max(40.0, round(90.0 - (gap / min_oc) * 45.0))
        if min_oc >= 0.65:
            return s, "सेंद्रिय कर्ब (OC) कमी असल्याने भरपूर शेणखत आवश्यक", "Soil organic carbon is below crop's high organic matter need"
        return s, None, None
    if oc >= 0.75:
        return 100.0, None, None
    return 90.0, None, None


def _evaluate_chemistry(
    chem: Dict[str, Optional[float]], crop: Dict[str, Any]
) -> Dict[str, Any]:
    """Compute weighted soil chemistry score independently per parameter excluding any None values."""
    lim_mr: List[str] = []
    lim_en: List[str] = []
    severe_conflict = False

    component_scores: Dict[str, Optional[float]] = {
        "ph": None,
        "ec": None,
        "nitrogen": None,
        "phosphorus": None,
        "potassium": None,
        "organic_carbon": None,
    }
    missing_components: List[str] = []

    if chem.get("ph") is not None:
        ph_s, m_mr, m_en, sev = _score_ph_component(chem["ph"], crop)
        component_scores["ph"] = ph_s
        if m_mr:
            lim_mr.append(m_mr)
            lim_en.append(m_en or "")
        severe_conflict = severe_conflict or sev
    else:
        missing_components.append("ph")

    if chem.get("ec") is not None:
        ec_s, m_mr, m_en, sev = _score_ec_component(chem["ec"], crop)
        component_scores["ec"] = ec_s
        if m_mr:
            lim_mr.append(m_mr)
            lim_en.append(m_en or "")
        severe_conflict = severe_conflict or sev
    else:
        missing_components.append("ec")

    if chem.get("nitrogen") is not None:
        n_s, m_mr, m_en = _score_nitrogen_component(chem["nitrogen"], crop)
        component_scores["nitrogen"] = n_s
        if m_mr:
            lim_mr.append(m_mr)
            lim_en.append(m_en or "")
    else:
        missing_components.append("nitrogen")

    if chem.get("phosphorus") is not None:
        p_s, m_mr, m_en = _score_phosphorus_component(chem["phosphorus"], crop)
        component_scores["phosphorus"] = p_s
        if m_mr:
            lim_mr.append(m_mr)
            lim_en.append(m_en or "")
    else:
        missing_components.append("phosphorus")

    if chem.get("potassium") is not None:
        k_s, m_mr, m_en = _score_potassium_component(chem["potassium"], crop)
        component_scores["potassium"] = k_s
        if m_mr:
            lim_mr.append(m_mr)
            lim_en.append(m_en or "")
    else:
        missing_components.append("potassium")

    if chem.get("organic_carbon") is not None:
        oc_s, m_mr, m_en = _score_oc_component(chem["organic_carbon"], crop)
        component_scores["organic_carbon"] = oc_s
        if m_mr:
            lim_mr.append(m_mr)
            lim_en.append(m_en or "")
    else:
        missing_components.append("organic_carbon")

    # Weighted aggregate NPK summary only across actually measured N, P, K (None if all 3 missing)
    npk_keys = ("nitrogen", "phosphorus", "potassium")
    npk_avail_w = sum(SOIL_LAB_WEIGHTS[k] for k in npk_keys if component_scores[k] is not None)
    if npk_avail_w > 0:
        npk_summary = round(
            sum(component_scores[k] * SOIL_LAB_WEIGHTS[k] for k in npk_keys if component_scores[k] is not None)
            / npk_avail_w
        )
    else:
        npk_summary = None

    # Weighted sum strictly over available individual weights
    total_weight = sum(SOIL_LAB_WEIGHTS.values()) or 1.0
    avail_weight = sum(
        w for key, w in SOIL_LAB_WEIGHTS.items() if component_scores[key] is not None
    )
    if avail_weight <= 0:
        return {
            "score": None,
            "component_scores": component_scores,
            "npk_summary_score": None,
            "missing_components": missing_components,
            "soil_coverage_percent": 0.0,
            "limitations_mr": lim_mr,
            "limitations_en": lim_en,
            "severe_conflict": False,
        }

    weighted_sum = sum(
        component_scores[key] * w
        for key, w in SOIL_LAB_WEIGHTS.items()
        if component_scores[key] is not None
    )
    chem_score = round(weighted_sum / avail_weight)
    if severe_conflict:
        chem_score = min(chem_score, 48)
    chem_score = max(20, min(99, chem_score))

    return {
        "score": float(chem_score),
        "component_scores": component_scores,
        "npk_summary_score": float(npk_summary) if npk_summary is not None else None,
        "missing_components": missing_components,
        "soil_coverage_percent": round((avail_weight / total_weight) * 100.0, 1),
        "limitations_mr": lim_mr,
        "limitations_en": lim_en,
        "severe_conflict": severe_conflict,
    }


def _is_regional_soil_trustworthy(soil_row: Optional[Dict[str, Any]], max_age_years: int = 5) -> bool:
    """Mode A guard: Regional soil_data is only valid if source, location, and freshness are known."""
    if not soil_row:
        return False
    source = (soil_row.get("data_source") or "").strip()
    date_str = (soil_row.get("measurement_date") or "").strip()
    if not source or not date_str:
        return False
    try:
        dt = datetime.strptime(date_str[:10], "%Y-%m-%d")
        age_days = (datetime.utcnow() - dt).days
        if age_days > max_age_years * 365:
            return False
    except ValueError:
        return False
    # Must have at least one measured chemistry column
    has_any_chem = any(
        soil_row.get(k) is not None for k in ("ph", "ec", "organic_carbon", "nitrogen", "phosphorus", "potassium")
    )
    return has_any_chem


def score_soil(
    crop: Dict[str, Any],
    soil_type: Optional[str],
    mode: str,
    lab_data: Optional[Dict[str, Any]],
    regional_soil_row: Optional[Dict[str, Any]],
    location: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Unified single-authority soil scorer returning score (or None), coverage, mode, provenance, and diagnostics."""
    aff_map = crop.get("soil_affinity") or {}
    texture_score: Optional[float] = None
    severe_texture_conflict = False
    if soil_type in VALID_SOIL_TYPES and soil_type in aff_map:
        texture_score = float(aff_map[soil_type])
        if texture_score <= 35:
            severe_texture_conflict = True

    # Mode B: Soil Laboratory Mode
    lab_record = normalize_soil_record(lab_data, default_provenance="farmer_submitted", location=location) if (mode == "soil_lab" and lab_data) else None
    if mode == "soil_lab" and lab_record:
        chem_vals = lab_record["values"]
        chem_eval = _evaluate_chemistry(chem_vals, crop)
        chem_score = chem_eval["score"]
        if chem_score is None and texture_score is None:
            return {
                "score": None,
                "soil_mode": "soil_lab_unavailable",
                "soil_provenance": lab_record["provenance"],
                "soil_metadata": {
                    "provenance": lab_record["provenance"],
                    "source": lab_record["data_source"],
                    "measurement_date": lab_record["measurement_date"],
                    "location": lab_record["location"],
                    "verified": lab_record["verified"],
                    "is_field_lab_measurement": lab_record["is_field_lab_measurement"],
                    "units": lab_record["units"],
                },
                "soil_coverage_fraction": 0.0,
                "soil_lab_match": None,
                "severe_conflict": False,
                "missing_sub_params": ["ph", "ec", "nitrogen", "phosphorus", "potassium", "organic_carbon"],
                "reason_mr": "प्रयोगशाळा माती मोजमाप उपलब्ध नाही",
                "reason_en": "No soil laboratory parameters provided",
            }

        # Combine chemistry (80%) + texture fit (20%) when texture provided, otherwise pure chemistry
        if chem_score is not None and texture_score is not None:
            combined = round(chem_score * 0.80 + texture_score * 0.20)
        elif chem_score is not None:
            combined = round(chem_score)
        else:
            combined = round(texture_score)  # fallback if all chem fields blank

        severe = bool(chem_eval["severe_conflict"] or severe_texture_conflict)
        if severe:
            combined = min(combined, 48)
        combined = max(20, min(99, combined))

        # Match labels for UI Soil Lab Diagnostic
        lab_display_score = int(chem_score) if chem_score is not None else int(combined)
        if lab_display_score < 55 or chem_eval["severe_conflict"]:
            deg_mr, deg_en, col, bg = "माती मर्यादा / अयोग्य", "Severe Soil Limitations", "#C62828", "#FFEBEE"
        elif lab_display_score < 72:
            deg_mr, deg_en, col, bg = "मध्यम अनुकूल - खत व्यवस्थापन आवश्यक", "Moderate - Needs Amendments", "#E65100", "#FFF3E0"
        elif lab_display_score < 85:
            deg_mr, deg_en, col, bg = "चांगली माती अनुकूलता", "Good Soil Match", "#2E7D32", "#E8F5E9"
        else:
            deg_mr, deg_en, col, bg = "उत्तम माती अनुकूलता", "Optimal Soil Match", "#1B5E20", "#E8F5E9"

        exp_mr = crop.get("soil_note_mr") or ""
        exp_en = crop.get("soil_note_en") or ""
        if chem_eval["limitations_mr"]:
            exp_mr += f" (लक्षात घ्या: {'; '.join(chem_eval['limitations_mr'][:2])})"
            exp_en += f" (Note: {'; '.join(chem_eval['limitations_en'][:2])})"

        freshness = _compute_soil_freshness(lab_record.get("measurement_date"))
        soil_meta = {
            "provenance": lab_record["provenance"],
            "source": lab_record["data_source"],
            "measurement_date": lab_record["measurement_date"],
            "measurement_age_days": freshness["age_days"],
            "freshness_status": freshness["freshness_status"],
            "is_stale": freshness["is_stale"],
            "raw_param_coverage_fraction": round(chem_eval["soil_coverage_percent"] / 100.0, 3),
            "location": lab_record["location"],
            "verified": lab_record["verified"],
            "is_field_lab_measurement": lab_record["is_field_lab_measurement"],
            "units": lab_record["units"],
        }

        soil_cov_table = COVERAGE_RELIABILITY_FACTORS["soil"]
        prov_mult = soil_cov_table.get(lab_record["provenance"], soil_cov_table["farmer_submitted"])
        fresh_mult = soil_cov_table["stale_multiplier"] if freshness["is_stale"] else 1.0
        effective_soil_cov = round(
            min(1.0, (chem_eval["soil_coverage_percent"] / 100.0) * prov_mult * fresh_mult),
            3,
        )

        soil_lab_match = {
            "cropId": crop["crop_id"],
            "soilLabScore": lab_display_score,
            "phScore": chem_eval["component_scores"]["ph"],
            "ecScore": chem_eval["component_scores"]["ec"],
            "nitrogenScore": chem_eval["component_scores"]["nitrogen"],
            "phosphorusScore": chem_eval["component_scores"]["phosphorus"],
            "potassiumScore": chem_eval["component_scores"]["potassium"],
            "npkScore": chem_eval["npk_summary_score"],
            "ocScore": chem_eval["component_scores"]["organic_carbon"],
            "soilCoveragePercent": chem_eval["soil_coverage_percent"],
            "missingSoilParams": chem_eval["missing_components"],
            "provenance": lab_record["provenance"],
            "units": lab_record["units"],
            "matchDegree_mr": deg_mr,
            "matchDegree_en": deg_en,
            "matchColor": col,
            "matchBg": bg,
            "limitations_mr": chem_eval["limitations_mr"],
            "limitations_en": chem_eval["limitations_en"],
            "explanation_mr": exp_mr,
            "explanation_en": exp_en,
            "severeConflict": chem_eval["severe_conflict"],
            "cropProfile": {
                "phOpt": [crop["ph_opt_min"], crop["ph_opt_max"]],
                "phAbs": [crop["ph_abs_min"], crop["ph_abs_max"]],
                "ecMax": crop["ec_max"],
                "isNFixer": bool(crop["is_n_fixer"]),
                "nDemand": crop["n_demand"],
                "pDemand": crop["p_demand"],
                "kDemand": crop["k_demand"],
                "minOC": crop["min_oc"],
                "note_mr": crop.get("soil_note_mr") or "",
                "note_en": crop.get("soil_note_en") or "",
            },
        }

        return {
            "score": float(combined),
            "soil_mode": "soil_lab",
            "soil_provenance": lab_record["provenance"],
            "soil_metadata": soil_meta,
            "soil_coverage_fraction": effective_soil_cov,
            "soil_lab_match": soil_lab_match,
            "severe_conflict": severe,
            "missing_sub_params": chem_eval["missing_components"],
            "reason_mr": f"माती परीक्षण जुळणी {lab_display_score}% (कव्हरेज {chem_eval['soil_coverage_percent']}%)",
            "reason_en": f"Soil test match {lab_display_score}% ({chem_eval['soil_coverage_percent']}% soil param coverage)",
        }

    # Mode A: Regional Soil Mode
    if _is_regional_soil_trustworthy(regional_soil_row):
        reg_record = normalize_soil_record(
            {
                "ph": regional_soil_row.get("ph"),
                "ec": regional_soil_row.get("ec"),  # May be None (e.g., SoilGrids without EC)
                "organic_carbon": regional_soil_row.get("organic_carbon"),
                "nitrogen": regional_soil_row.get("nitrogen"),
                "phosphorus": regional_soil_row.get("phosphorus"),
                "potassium": regional_soil_row.get("potassium"),
                "ec_unit": regional_soil_row.get("ec_unit") or "dS/m at 25°C",
                "data_source": regional_soil_row.get("data_source"),
                "measurement_date": regional_soil_row.get("measurement_date"),
                "is_measured": regional_soil_row.get("is_measured"),
            },
            default_provenance="regional_estimate",
            location=location,
        )
        chem_eval = _evaluate_chemistry(reg_record["values"], crop)
        chem_score = chem_eval["score"]
        if texture_score is not None and chem_score is not None:
            combined = round(texture_score * 0.55 + chem_score * 0.45)
        elif chem_score is not None:
            combined = round(chem_score)
        else:
            combined = round(texture_score)

        severe = bool(chem_eval["severe_conflict"] or severe_texture_conflict)
        if severe:
            combined = min(combined, 48)
        combined = max(20, min(99, combined))

        # Regional modelled/baseline coverage reflects missing sub-params (e.g. ec=NULL) and modelled/regional nature
        reg_prov = reg_record["provenance"]
        freshness = _compute_soil_freshness(regional_soil_row.get("measurement_date"))
        soil_cov_table = COVERAGE_RELIABILITY_FACTORS["soil"]
        prov_cap = soil_cov_table.get(reg_prov, 0.72)
        fresh_mult = soil_cov_table["stale_multiplier"] if freshness["is_stale"] else 1.0
        cov_frac = round(min(prov_cap, (prov_cap * (chem_eval["soil_coverage_percent"] / 100.0) + 0.08) * fresh_mult), 3)

        src_name = regional_soil_row.get("data_source")
        if reg_prov == "soilgrids_modelled":
            r_mr = f"प्रादेशिक मॉडेल माती संदर्भ ({src_name}; प्रयोगशाळा चाचणी नव्हे) व {soil_type or 'स्थानिक'} पोत"
            r_en = f"Regional modelled soil baseline ({src_name}; not a field lab measurement) + {soil_type or 'local'} texture"
        else:
            r_mr = f"प्रादेशिक माती डेटा ({src_name}) व {soil_type or 'स्थानिक'} पोत जुळणी"
            r_en = f"Regional soil baseline ({src_name}) + {soil_type or 'local'} texture"

        return {
            "score": float(combined),
            "soil_mode": "regional_measured",
            "soil_provenance": reg_prov,
            "soil_metadata": {
                "provenance": reg_prov,
                "source": src_name,
                "measurement_date": regional_soil_row.get("measurement_date"),
                "measurement_age_days": freshness["age_days"],
                "freshness_status": freshness["freshness_status"],
                "is_stale": freshness["is_stale"],
                "location": location,
                "verified": reg_record["verified"],
                "is_field_lab_measurement": reg_record["is_field_lab_measurement"],
                "units": reg_record["units"],
            },
            "soil_coverage_fraction": cov_frac,
            "soil_lab_match": None,
            "severe_conflict": severe,
            "missing_sub_params": chem_eval["missing_components"],
            "data_source": src_name,
            "measurement_date": regional_soil_row.get("measurement_date"),
            "reason_mr": r_mr,
            "reason_en": r_en,
        }

    # Mode A fallback when region has NO trustworthy soil_data row in DB
    if texture_score is not None:
        final_tex = min(48.0, texture_score) if severe_texture_conflict else texture_score
        return {
            "score": float(round(max(20.0, min(95.0, final_tex)))),
            "soil_mode": "regional_texture_only",
            "soil_provenance": "regional_estimate",
            "soil_metadata": {
                "provenance": "regional_estimate",
                "source": f"Selected soil texture ({soil_type})",
                "measurement_date": None,
                "location": location,
                "verified": False,
                "is_field_lab_measurement": False,
                "units": {},
            },
            "soil_coverage_fraction": 0.25,  # Texture only; regional lab chemistry unavailable
            "soil_lab_match": None,
            "severe_conflict": severe_texture_conflict,
            "missing_sub_params": ["regional_soil_chemistry"],
            "reason_mr": "केवळ निवडलेल्या मातीच्या प्रकारावर आधारित (प्रादेशिक लॅब नमुना उपलब्ध नाही)",
            "reason_en": f"Based on selected {soil_type} soil texture only (regional measured chemistry unavailable)",
        }

    # Neither regional soil_data nor soil_type available -> missing!
    return {
        "score": None,
        "soil_mode": "unavailable",
        "soil_provenance": "regional_estimate",
        "soil_metadata": {
            "provenance": "regional_estimate",
            "source": None,
            "measurement_date": None,
            "location": location,
            "verified": False,
            "is_field_lab_measurement": False,
            "units": {},
        },
        "soil_coverage_fraction": 0.0,
        "soil_lab_match": None,
        "severe_conflict": False,
        "missing_sub_params": ["soil"],
        "reason_mr": "मातीची माहिती उपलब्ध नाही",
        "reason_en": "Soil data unavailable",
    }
