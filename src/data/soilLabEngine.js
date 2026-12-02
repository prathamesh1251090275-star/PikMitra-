/**
 * Client-side input validation & SHC reference labels for Soil Lab form inputs.
 * Note: All soil scoring and Soil Health Gap calculations are performed strictly
 * by the Python Hybrid Recommendation Engine backend (/api/recommendations, /api/soil-gap).
 */

export const SOIL_LAB_BENCHMARKS = {
  ph: {
    stronglyAcidic: { max: 5.5, label_mr: 'अति आम्लधर्मी (Strongly Acidic)', label_en: 'Strongly Acidic (< 5.5)', status: 'danger' },
    moderatelyAcidic: { min: 5.5, max: 6.5, label_mr: 'मध्यम आम्लधर्मी (Acidic)', label_en: 'Moderately Acidic (5.5 - 6.5)', status: 'warning' },
    optimal: { min: 6.5, max: 7.5, label_mr: 'योग्य / उदासीन (Neutral / Optimal)', label_en: 'Optimal / Neutral (6.5 - 7.5)', status: 'good' },
    moderatelyAlkaline: { min: 7.5, max: 8.5, label_mr: 'मध्यम विम्लधर्मी (Alkaline)', label_en: 'Moderately Alkaline (7.5 - 8.5)', status: 'warning' },
    stronglyAlkaline: { min: 8.5, label_mr: 'अति विम्लधर्मी / क्षारयुक्त (Strongly Alkaline/Sodic)', label_en: 'Strongly Alkaline (> 8.5)', status: 'danger' },
    unit: 'pH'
  },
  ec: {
    normal: { max: 1.0, label_mr: 'उत्तम / क्षारविरहित (Normal)', label_en: 'Normal / Non-saline (< 1.0 dS/m)', status: 'good' },
    critical: { min: 1.0, max: 2.0, label_mr: 'मध्यम क्षारता (Critical / Slight)', label_en: 'Critical / Slight Salinity (1.0 - 2.0 dS/m)', status: 'warning' },
    saline: { min: 2.0, max: 4.0, label_mr: 'हानिकारक क्षारता (Saline)', label_en: 'Harmful Salinity (2.0 - 4.0 dS/m)', status: 'danger' },
    stronglySaline: { min: 4.0, label_mr: 'अति हानिकारक क्षारता (Highly Saline)', label_en: 'Highly Saline (> 4.0 dS/m)', status: 'danger' },
    unit: 'dS/m'
  },
  organicCarbon: {
    low: { max: 0.50, label_mr: 'कमी सेंद्रिय कर्ब (Low)', label_en: 'Low (< 0.50%)', status: 'danger' },
    medium: { min: 0.50, max: 0.75, label_mr: 'मध्यम सेंद्रिय कर्ब (Medium)', label_en: 'Medium (0.50 - 0.75%)', status: 'warning' },
    high: { min: 0.75, label_mr: 'उत्तम सेंद्रिय कर्ब (High / Rich)', label_en: 'High / Optimal (> 0.75%)', status: 'good' },
    unit: '%'
  },
  nitrogen: {
    low: { max: 280, label_mr: 'कमी नत्र (Low)', label_en: 'Low (< 280 kg/ha)', status: 'danger' },
    medium: { min: 280, max: 560, label_mr: 'मध्यम नत्र (Medium)', label_en: 'Medium (280 - 560 kg/ha)', status: 'good' },
    high: { min: 560, label_mr: 'भरपूर नत्र (High)', label_en: 'High (> 560 kg/ha)', status: 'good' },
    unit: 'kg/ha'
  },
  phosphorus: {
    low: { max: 23, label_mr: 'कमी स्फुरद (Low)', label_en: 'Low (< 23 kg/ha)', status: 'danger' },
    medium: { min: 23, max: 56, label_mr: 'मध्यम स्फुरद (Medium)', label_en: 'Medium (23 - 56 kg/ha)', status: 'good' },
    high: { min: 56, label_mr: 'भरपूर स्फुरद (High)', label_en: 'High (> 56 kg/ha)', status: 'good' },
    unit: 'kg/ha'
  },
  potassium: {
    low: { max: 140, label_mr: 'कमी पालाश (Low)', label_en: 'Low (< 140 kg/ha)', status: 'danger' },
    medium: { min: 140, max: 280, label_mr: 'मध्यम पालाश (Medium)', label_en: 'Medium (140 - 280 kg/ha)', status: 'good' },
    high: { min: 280, label_mr: 'भरपूर पालाश (High)', label_en: 'High (> 280 kg/ha)', status: 'good' },
    unit: 'kg/ha'
  }
};

const EXPECTED_UNITS = {
  ph: { canonical: 'pH', accepted: ['ph', 'unitless', ''] },
  ec: { canonical: 'dS/m at 25°C', accepted: ['ds/m', 'ds/m at 25°c', 'ds/m at 25c', 'ms/cm'] },
  organicCarbon: { canonical: '%', accepted: ['%', 'percent', '% oc', 'pct'] },
  nitrogen: { canonical: 'kg/ha', accepted: ['kg/ha', 'kg/hectare'] },
  phosphorus: { canonical: 'kg/ha', accepted: ['kg/ha', 'kg/hectare'] },
  potassium: { canonical: 'kg/ha', accepted: ['kg/ha', 'kg/hectare'] },
};

function parseFiniteSoilNumber(raw) {
  if (raw === undefined || raw === null || typeof raw === 'boolean') return null;
  if (typeof raw === 'string' && raw.trim() === '') return null;
  const num = Number(raw);
  return Number.isFinite(num) ? num : NaN;
}

function getParamUnit(data, key) {
  const entry = data?.[key];
  if (entry && typeof entry === 'object' && entry.unit !== undefined) return entry.unit;
  if (data?.units?.[key] !== undefined) return data.units[key];
  if (key === 'organicCarbon' && data?.units?.organic_carbon !== undefined) return data.units.organic_carbon;
  return data?.[`${key}Unit`] ?? data?.[`${key}_unit`] ?? (key === 'organicCarbon' ? (data?.ocUnit ?? data?.oc_unit) : undefined);
}

export function validateSoilLabInputs(data) {
  const errors = {};
  const warnings = {};

  if (!data) return { isValid: true, errors, warnings };

  const checks = [
    { key: 'ph', aliases: ['ph'], min: 3.0, max: 11.0, msg: 'pH must be between 3.0 and 11.0 (जमिनीचा सामू ३.० ते ११.० दरम्यान असावा)' },
    { key: 'ec', aliases: ['ec'], min: 0.0, max: 25.0, msg: 'EC must be between 0.0 and 25.0 dS/m (क्षारता ० ते २५ dS/m असावी)' },
    { key: 'organicCarbon', aliases: ['organicCarbon', 'organic_carbon'], min: 0.01, max: 6.0, msg: 'Organic Carbon must be between 0.01% and 6.0% (सेंद्रिय कर्ब ०.०१ ते ६% दरम्यान)' },
    { key: 'nitrogen', aliases: ['nitrogen'], min: 0.0, max: 1500.0, msg: 'Nitrogen must be between 0 and 1500 kg/ha' },
    { key: 'phosphorus', aliases: ['phosphorus'], min: 0.0, max: 400.0, msg: 'Phosphorus must be between 0 and 400 kg/ha' },
    { key: 'potassium', aliases: ['potassium'], min: 0.0, max: 1500.0, msg: 'Potassium must be between 0 and 1500 kg/ha' },
  ];

  for (const cfg of checks) {
    const unit = getParamUnit(data, cfg.key);
    if (unit !== undefined && unit !== null && String(unit).trim() !== '') {
      const normUnit = String(unit).trim().toLowerCase();
      if (!EXPECTED_UNITS[cfg.key].accepted.includes(normUnit)) {
        errors[cfg.key] = `Incompatible unit '${unit}' for ${cfg.key}; expected '${EXPECTED_UNITS[cfg.key].canonical}'`;
        continue;
      }
    }

    let rawVal;
    for (const alias of cfg.aliases) {
      if (data[alias] !== undefined) {
        rawVal = data[alias];
        break;
      }
    }
    if (rawVal && typeof rawVal === 'object') {
      rawVal = rawVal.value;
    }
    if (rawVal === undefined || rawVal === null || (typeof rawVal === 'string' && rawVal.trim() === '')) {
      continue;
    }

    const numVal = parseFiniteSoilNumber(rawVal);
    if (!Number.isFinite(numVal) || numVal < 0 || numVal < cfg.min || numVal > cfg.max) {
      errors[cfg.key] = cfg.msg;
      continue;
    }

    if (cfg.key === 'ph' && (numVal < 5.0 || numVal > 9.0)) {
      warnings.ph = 'Extreme soil pH detected. Special amendment required (अति आम्ल/विम्ल जमीन)';
    } else if (cfg.key === 'ec' && numVal > 3.0) {
      warnings.ec = 'High salinity detected (> 3.0 dS/m). Salt-tolerant crops advised.';
    } else if (cfg.key === 'organicCarbon' && numVal < 0.35) {
      warnings.organicCarbon = 'Very low organic carbon. High FYM/vermicompost application required.';
    }
  }

  const isValid = Object.keys(errors).length === 0;
  return { isValid, errors, warnings };
}
