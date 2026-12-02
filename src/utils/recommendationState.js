import { validateSoilLabInputs } from '../data/soilLabEngine.js';

export const API_STATUS = {
  LOADING: 'loading',
  SUCCESS: 'success',
  ERROR: 'error',
  INSUFFICIENT_DATA: 'insufficient_data',
  STALE_RESULTS: 'stale_results',
};

const SOIL_LAB_KEYS = ['ph', 'ec', 'organicCarbon', 'nitrogen', 'phosphorus', 'potassium'];

export function sanitizeSoilLabData(soilLabData) {
  if (!soilLabData || typeof soilLabData !== 'object') return null;
  const cleaned = {};
  let hasAny = false;
  for (const key of SOIL_LAB_KEYS) {
    const raw = soilLabData[key];
    if (raw === undefined || raw === null || raw === '') {
      cleaned[key] = null;
      continue;
    }
    const num = Number(raw);
    if (Number.isFinite(num)) {
      cleaned[key] = num;
      hasAny = true;
    } else {
      cleaned[key] = raw;
      hasAny = true;
    }
  }
  return hasAny ? cleaned : null;
}

export function hasMeasuredSoilLabValues(soilLabData) {
  if (!soilLabData || typeof soilLabData !== 'object') return false;
  return SOIL_LAB_KEYS.some((key) => {
    const val = soilLabData[key];
    return val !== undefined && val !== null && val !== '' && Number.isFinite(Number(val));
  });
}

export function serializeFarmInputs({
  district,
  tehsil,
  landArea,
  landUnit,
  soilType,
  waterSource,
  season,
  recommendationMode,
  soilLabData,
}) {
  const normalizedLab =
    recommendationMode === 'soil_lab' ? sanitizeSoilLabData(soilLabData) : null;
  return JSON.stringify({
    district: district || '',
    tehsil: tehsil || '',
    landArea: Number(landArea) || 1,
    landUnit: landUnit || 'acre',
    soilType: soilType || 'black',
    waterSource: waterSource || 'limited',
    season: season || 'all',
    recommendationMode: recommendationMode || 'standard',
    soilLabData: normalizedLab,
  });
}

export function buildRecommendationPayload(inputs) {
  const sanitizedLab = sanitizeSoilLabData(inputs?.soilLabData);
  const wantsSoilLab = inputs?.recommendationMode === 'soil_lab' && hasMeasuredSoilLabValues(sanitizedLab);

  let effectiveMode = 'standard';
  let activeLabData = null;
  let soilLabValidation = { isValid: true, errors: {}, warnings: {} };

  if (wantsSoilLab) {
    soilLabValidation = validateSoilLabInputs(sanitizedLab);
    if (soilLabValidation.isValid) {
      effectiveMode = 'soil_lab';
      activeLabData = sanitizedLab;
    } else {
      // Fall back to standard payload so we do not crash backend with invalid partial edits,
      // while surfacing soilLabValidation errors in the UI.
      effectiveMode = 'standard';
      activeLabData = null;
    }
  }

  return {
    payload: {
      district: inputs?.district,
      tehsil: inputs?.tehsil,
      land_area: Number(inputs?.landArea) || 1,
      land_unit: inputs?.landUnit || 'acre',
      soil_type: inputs?.soilType || 'black',
      water_source: inputs?.waterSource || 'limited',
      season: inputs?.season || 'all',
      mode: effectiveMode,
      soil_lab_data: activeLabData,
    },
    effectiveMode,
    soilLabValidation,
    hasInvalidSoilLabInput: wantsSoilLab && !soilLabValidation.isValid,
  };
}

export function isConfirmedCrop(crop) {
  if (!crop) return false;
  if (crop.recommendation_status === 'suitable' || crop.recommendation_status === 'moderately_suitable') {
    return true;
  }
  if (crop.recommendation_status === 'insufficient_data' || crop.recommendation_status === 'unsuitable') {
    return false;
  }
  if (crop.is_confirmed_recommendation === false) {
    return false;
  }
  if (crop.is_confirmed_recommendation === true) {
    return true;
  }
  return !crop.notSuitable;
}

export function isInsufficientDataCrop(crop) {
  return Boolean(crop && crop.recommendation_status === 'insufficient_data');
}

export function isUnsuitableCrop(crop) {
  if (!crop) return false;
  if (crop.recommendation_status === 'insufficient_data') return false;
  if (crop.recommendation_status === 'unsuitable') return true;
  return Boolean(crop.notSuitable);
}

export function partitionRecommendations(cropsList) {
  const list = Array.isArray(cropsList) ? cropsList : [];
  const confirmedCrops = [];
  const unsuitableCrops = [];
  const insufficientDataCrops = [];

  for (const crop of list) {
    if (isInsufficientDataCrop(crop)) {
      insufficientDataCrops.push(crop);
    } else if (isUnsuitableCrop(crop)) {
      unsuitableCrops.push(crop);
    } else if (isConfirmedCrop(crop)) {
      confirmedCrops.push(crop);
    }
  }

  return {
    confirmedCrops,
    unsuitableCrops,
    insufficientDataCrops,
  };
}

export function buildOfflineDemoCrops(catalogCrops, normalizedAcres = 1) {
  const list = Array.isArray(catalogCrops) ? catalogCrops : [];
  const acres = Number(normalizedAcres) > 0 ? Number(normalizedAcres) : 1;
  return list.map((c, idx) => ({
    ...c,
    recommendation_status: c.notSuitable ? 'unsuitable' : 'moderately_suitable',
    is_confirmed_recommendation: !c.notSuitable,
    isOfflineDemo: true,
    agronomic_score: c.score ?? null,
    suitability_score: c.score ?? null,
    economic_score: c.factors?.market ?? null,
    confidence: 'low',
    data_coverage_percent: 0,
    agronomic_coverage_percent: 0,
    missing_data: ['live_backend_unavailable'],
    critical_constraints: [],
    reasons: ['Static offline demo baseline (not live backend scoring)'],
    reasons_mr: ['ऑफलाइन डेमो नमुना माहिती (थेट सर्व्हर गुणांक नाही)'],
    areaProfitMin: Math.round((c.profitMin || 0) * acres),
    areaProfitMax: Math.round((c.profitMax || 0) * acres),
    areaCostMin: Math.round((c.totalCostMin || 0) * acres),
    areaCostMax: Math.round((c.totalCostMax || 0) * acres),
    areaRevenueMin: Math.round((c.revenueMin || 0) * acres),
    areaRevenueMax: Math.round((c.revenueMax || 0) * acres),
    areaYieldMin: Number(((c.yieldPerAcreMin || 0) * acres).toFixed(1)),
    areaYieldMax: Number(((c.yieldPerAcreMax || 0) * acres).toFixed(1)),
    rank: c.rank || idx + 1,
  }));
}

export function deriveRecommendationState({
  loading = false,
  error = null,
  backendCrops = null,
  backendMeta = null,
  currentInputsKey = '',
  lastSyncedInputsKey = '',
  isOfflineDemo = false,
}) {
  const hasSyncedData = Array.isArray(backendCrops);
  const { confirmedCrops, unsuitableCrops, insufficientDataCrops } = partitionRecommendations(backendCrops);

  const confirmedCount =
    backendMeta?.confirmedCount !== undefined && backendMeta?.confirmedCount !== null
      ? backendMeta.confirmedCount
      : confirmedCrops.length;
  const insufficientCount =
    backendMeta?.insufficientDataCount !== undefined && backendMeta?.insufficientDataCount !== null
      ? backendMeta.insufficientDataCount
      : insufficientDataCrops.length;
  const unsuitableCount =
    backendMeta?.unsuitableCount !== undefined && backendMeta?.unsuitableCount !== null
      ? backendMeta.unsuitableCount
      : unsuitableCrops.length;

  const isStaleResults = Boolean(
    hasSyncedData &&
      !isOfflineDemo &&
      lastSyncedInputsKey &&
      currentInputsKey &&
      lastSyncedInputsKey !== currentInputsKey
  );

  const isInsufficientData = Boolean(
    hasSyncedData &&
      !error &&
      !isStaleResults &&
      confirmedCount === 0 &&
      (insufficientCount > 0 || backendCrops.length === 0)
  );

  const hasPartialInsufficientData = Boolean(
    hasSyncedData && !error && confirmedCount > 0 && insufficientCount > 0
  );

  let apiStatus = API_STATUS.LOADING;
  if (error) {
    apiStatus = API_STATUS.ERROR;
  } else if (loading && !hasSyncedData) {
    apiStatus = API_STATUS.LOADING;
  } else if (isStaleResults) {
    apiStatus = API_STATUS.STALE_RESULTS;
  } else if (loading) {
    apiStatus = API_STATUS.LOADING;
  } else if (isInsufficientData) {
    apiStatus = API_STATUS.INSUFFICIENT_DATA;
  } else if (hasSyncedData) {
    apiStatus = API_STATUS.SUCCESS;
  }

  return {
    apiStatus,
    isLoading: Boolean(loading),
    hasError: Boolean(error),
    isStaleResults,
    isInsufficientData,
    hasPartialInsufficientData,
    isOfflineDemoActive: Boolean(isOfflineDemo && (!hasSyncedData || error)),
    hasSyncedData,
    confirmedCount,
    insufficientCount,
    unsuitableCount,
  };
}

export function createRequestSequence() {
  let currentId = 0;
  return {
    next() {
      currentId += 1;
      return currentId;
    },
    isLatest(requestId) {
      return requestId === currentId;
    },
    getCurrent() {
      return currentId;
    },
  };
}

export function formatScoreValue(score) {
  if (score === null || score === undefined || score === '') return '—';
  const num = Number(score);
  if (!Number.isFinite(num)) return '—';
  return `${Math.round(num)}%`;
}

export function formatFactorValue(value, unavailableLabel = 'Unavailable') {
  if (value === null || value === undefined || value === '') return unavailableLabel;
  const num = Number(value);
  if (!Number.isFinite(num)) return unavailableLabel;
  return `${Math.round(num)}%`;
}

export function formatMissingFactor(key, t) {
  const map = {
    soil: 'factor_soil',
    rainfall: 'factor_rainfall',
    temperature: 'factor_temperature',
    water: 'factor_water',
    growing_water: 'factor_water',
    market: 'factor_market',
    history: 'factor_history',
    regional_history: 'factor_history',
    soil_lab: 'factor_soil_lab',
    soil_lab_npk: 'factor_soil_lab',
    regional_soil: 'factor_regional_soil',
    regional_soil_chemistry: 'factor_regional_soil_chemistry',
    ph: 'factor_ph',
    ec: 'factor_ec',
    nitrogen: 'factor_nitrogen',
    phosphorus: 'factor_phosphorus',
    potassium: 'factor_potassium',
    organic_carbon: 'factor_organic_carbon',
  };
  const tKey = map[key];
  return tKey ? t(tKey) : String(key).replace(/_/g, ' ');
}

export function formatCriticalConstraint(constraint, lang = 'en') {
  if (!constraint) return '';
  if (typeof constraint === 'string') return constraint;
  if (typeof constraint === 'object') {
    if (lang === 'mr') {
      return constraint.message_mr || constraint.message_en || constraint.code || '';
    }
    return constraint.message_en || constraint.message_mr || constraint.code || '';
  }
  return String(constraint);
}

export function formatEconomicPotentialTier(economicPotential, lang = 'en', t) {
  if (!economicPotential) return '';
  const rawTier = typeof economicPotential === 'object'
    ? economicPotential.tier
    : economicPotential;
  if (!rawTier || typeof rawTier !== 'string') return '';
  const norm = rawTier.toLowerCase();
  if (norm === 'unavailable') {
    return t ? t('unavailableLabel') : (lang === 'mr' ? 'उपलब्ध नाही' : 'unavailable');
  }
  const tierKey = `tier_${norm}`;
  if (t) {
    const translated = t(tierKey);
    if (translated !== tierKey) return translated;
  }
  return rawTier;
}

export function getStatusMeta(crop, t) {
  const status = crop?.recommendation_status;
  if (status === 'insufficient_data') {
    return {
      label: t('statusInsufficientData'),
      color: '#546E7A',
      bg: '#ECEFF1',
      border: '#B0BEC5',
    };
  }
  if (status === 'unsuitable' || crop?.notSuitable) {
    return {
      label: t('statusUnsuitable'),
      color: '#B3261E',
      bg: '#FFEBEE',
      border: '#EF9A9A',
    };
  }
  if (status === 'moderately_suitable') {
    return {
      label: t('statusModeratelySuitable'),
      color: '#E65100',
      bg: '#FFF3E0',
      border: '#FFCC80',
    };
  }
  return {
    label: crop?.badgeKey ? t(crop.badgeKey) : t('statusSuitable'),
    color: crop?.badgeColor || '#1B5E20',
    bg: crop?.badgeBg || '#E8F5E9',
    border: '#A5D6A7',
  };
}

const PROVENANCE_TRANSLATION_MAP = {
  measured_lab: 'prov_measured_lab',
  government_soil_card: 'prov_government_soil_card',
  soilgrids_modelled: 'prov_soilgrids_modelled',
  regional_estimate: 'prov_regional_estimate',
  farmer_submitted: 'prov_farmer_submitted',
};

export function extractSoilProvenance(crop, backendMeta, t) {
  const rawSource =
    crop?.soil_metadata?.source ||
    crop?.soil_provenance?.source ||
    (typeof crop?.soil_provenance === 'string' ? crop.soil_provenance : null) ||
    backendMeta?.soilMetadata?.source ||
    backendMeta?.regionalSoilSource ||
    (typeof backendMeta?.soilProvenance === 'string' ? backendMeta.soilProvenance : null) ||
    null;

  const date =
    crop?.soil_metadata?.measurement_date ||
    crop?.soil_provenance?.measurement_date ||
    backendMeta?.soilMetadata?.measurement_date ||
    backendMeta?.regionalSoilDate ||
    null;

  const mode = crop?.soil_mode || crop?.soil_provenance?.mode || backendMeta?.effectiveMode || 'standard';

  if (!rawSource && mode !== 'soil_lab') {
    return { sourceLabel: t('unavailableLabel'), date: null };
  }
  if (mode === 'soil_lab' && !rawSource) {
    return { sourceLabel: t('factor_soil_lab'), date };
  }
  const provKey = rawSource ? PROVENANCE_TRANSLATION_MAP[rawSource] : null;
  return { sourceLabel: provKey ? t(provKey) : rawSource, date };
}
