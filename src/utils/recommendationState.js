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
  return list.map((c, idx) => {
    const midCost = ((Number(c.totalCostMin) || 0) + (Number(c.totalCostMax) || 0)) / 2;
    const midProfit = ((Number(c.profitMin) || 0) + (Number(c.profitMax) || 0)) / 2;
    const roiRatio = midCost > 0 ? midProfit / Math.max(1000, midCost) : 0;
    const derivedEcon = c.factors?.market ?? (
      midCost > 0
        ? Math.round(Math.max(25, Math.min(95, (roiRatio <= 0 ? 42 + roiRatio * 20 : 45 + 50 * (1 - Math.exp(-0.85 * roiRatio))) - 5)))
        : null
    );
    const econTier = derivedEcon === null ? 'unavailable' : (derivedEcon >= 78 ? 'high' : derivedEcon >= 60 ? 'moderate' : 'low');
    return {
      ...c,
      recommendation_status: c.notSuitable ? 'unsuitable' : 'moderately_suitable',
      is_confirmed_recommendation: !c.notSuitable,
      isOfflineDemo: true,
      agronomic_score: c.score ?? null,
      suitability_score: c.score ?? null,
      economic_score: derivedEcon,
      economic_potential: derivedEcon !== null ? { score: derivedEcon, tier: econTier, isIndicativeEstimate: true, reliability: 'low' } : { score: null, tier: 'unavailable' },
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
    };
  });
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

function toFiniteNumber(val) {
  if (val === null || val === undefined || val === '') return null;
  const n = Number(val);
  return Number.isFinite(n) ? n : null;
}

export function deriveCropEconomics(crop, normalizedAcres = 1) {
  const acres = Number(normalizedAcres) > 0 ? Number(normalizedAcres) : 1;
  if (!crop || typeof crop !== 'object') {
    return {
      acres,
      areaYieldMin: null,
      areaYieldMax: null,
      sowingPerAcre: { min: null, max: null, available: false },
      maintPerAcre: { min: null, max: null, available: false },
      totalPerAcre: { min: null, max: null, available: false },
      sowingArea: { min: null, max: null, available: false },
      maintArea: { min: null, max: null, available: false },
      areaCostMin: null,
      areaCostMax: null,
      referencePrice: null,
      priceSourceKind: 'unavailable',
      areaRevenueMin: null,
      areaRevenueMax: null,
      areaProfitMin: null,
      areaProfitMax: null,
      perAcreProfitMin: null,
      perAcreProfitMax: null,
      roiPercent: null,
      scenarios: { available: false },
      itemizedNote: '',
    };
  }

  const yieldPerAcreMin = toFiniteNumber(crop.yieldPerAcreMin);
  const yieldPerAcreMax = toFiniteNumber(crop.yieldPerAcreMax);

  const areaYieldMin =
    toFiniteNumber(crop.areaYieldMin) ??
    (yieldPerAcreMin !== null ? Number((yieldPerAcreMin * acres).toFixed(1)) : null);
  const areaYieldMax =
    toFiniteNumber(crop.areaYieldMax) ??
    (yieldPerAcreMax !== null ? Number((yieldPerAcreMax * acres).toFixed(1)) : null);

  const cbPerAcre = crop.costBreakdown?.perAcre;
  const cbScaled = crop.costBreakdown?.scaledForArea;

  const sowingMinPA = cbPerAcre?.sowing?.available
    ? toFiniteNumber(cbPerAcre.sowing.min)
    : toFiniteNumber(crop.sowingCostMin);
  const sowingMaxPA = cbPerAcre?.sowing?.available
    ? toFiniteNumber(cbPerAcre.sowing.max)
    : toFiniteNumber(crop.sowingCostMax);
  const sowingPerAcre = {
    min: sowingMinPA,
    max: sowingMaxPA,
    available: sowingMinPA !== null && sowingMaxPA !== null,
  };

  const maintMinPA = cbPerAcre?.maintenance?.available
    ? toFiniteNumber(cbPerAcre.maintenance.min)
    : toFiniteNumber(crop.maintCostMin);
  const maintMaxPA = cbPerAcre?.maintenance?.available
    ? toFiniteNumber(cbPerAcre.maintenance.max)
    : toFiniteNumber(crop.maintCostMax);
  const maintPerAcre = {
    min: maintMinPA,
    max: maintMaxPA,
    available: maintMinPA !== null && maintMaxPA !== null,
  };

  const totalMinPA = cbPerAcre?.total?.available
    ? toFiniteNumber(cbPerAcre.total.min)
    : toFiniteNumber(crop.totalCostMin);
  const totalMaxPA = cbPerAcre?.total?.available
    ? toFiniteNumber(cbPerAcre.total.max)
    : toFiniteNumber(crop.totalCostMax);
  const totalPerAcre = {
    min: totalMinPA,
    max: totalMaxPA,
    available: totalMinPA !== null && totalMaxPA !== null,
  };

  const sowingArea = cbScaled?.sowing?.available
    ? { min: toFiniteNumber(cbScaled.sowing.min), max: toFiniteNumber(cbScaled.sowing.max), available: true }
    : sowingPerAcre.available
      ? { min: Math.round(sowingMinPA * acres), max: Math.round(sowingMaxPA * acres), available: true }
      : { min: null, max: null, available: false };

  const maintArea = cbScaled?.maintenance?.available
    ? { min: toFiniteNumber(cbScaled.maintenance.min), max: toFiniteNumber(cbScaled.maintenance.max), available: true }
    : maintPerAcre.available
      ? { min: Math.round(maintMinPA * acres), max: Math.round(maintMaxPA * acres), available: true }
      : { min: null, max: null, available: false };

  const areaCostMin =
    toFiniteNumber(crop.areaCostMin) ??
    (cbScaled?.total?.available ? toFiniteNumber(cbScaled.total.min) : null) ??
    (totalMinPA !== null ? Math.round(totalMinPA * acres) : null);
  const areaCostMax =
    toFiniteNumber(crop.areaCostMax) ??
    (cbScaled?.total?.available ? toFiniteNumber(cbScaled.total.max) : null) ??
    (totalMaxPA !== null ? Math.round(totalMaxPA * acres) : null);

  const activeSource = crop.marketInfo?.activePriceSource;
  const apmcPrice = toFiniteNumber(crop.marketInfo?.avgModal);
  const refPrice = toFiniteNumber(crop.marketInfo?.referencePrice);
  const mspPrice = toFiniteNumber(crop.mspPrice);
  const baselinePrice = toFiniteNumber(crop.mandiPriceAvg);

  let referencePrice = null;
  let priceSourceKind = 'unavailable';
  if (apmcPrice !== null && apmcPrice > 0) {
    referencePrice = apmcPrice;
    priceSourceKind = activeSource === 'division_apmc' ? 'division_apmc' : 'apmc';
  } else if (activeSource === 'frp' && refPrice !== null && refPrice > 0) {
    referencePrice = refPrice;
    priceSourceKind = 'frp';
  } else if (activeSource === 'state_benchmark' && refPrice !== null && refPrice > 0) {
    referencePrice = refPrice;
    priceSourceKind = 'state_benchmark';
  } else if (mspPrice !== null && mspPrice > 0) {
    referencePrice = mspPrice;
    priceSourceKind = 'msp';
  } else if (refPrice !== null && refPrice > 0) {
    referencePrice = refPrice;
    priceSourceKind = crop.marketInfo?.referencePriceType === 'frp_reference' ? 'frp' : 'state_benchmark';
  } else if (baselinePrice !== null && baselinePrice > 0) {
    referencePrice = baselinePrice;
    priceSourceKind = 'baseline';
  }

  let areaRevenueMin = toFiniteNumber(crop.areaRevenueMin);
  let areaRevenueMax = toFiniteNumber(crop.areaRevenueMax);
  if (areaRevenueMin === null || areaRevenueMax === null) {
    if (referencePrice !== null && areaYieldMin !== null && areaYieldMax !== null) {
      areaRevenueMin = Math.round(areaYieldMin * referencePrice);
      areaRevenueMax = Math.round(areaYieldMax * referencePrice);
    } else if (toFiniteNumber(crop.revenueMin) !== null && toFiniteNumber(crop.revenueMax) !== null) {
      areaRevenueMin = Math.round(Number(crop.revenueMin) * acres);
      areaRevenueMax = Math.round(Number(crop.revenueMax) * acres);
    }
  }

  let areaProfitMin = toFiniteNumber(crop.areaProfitMin);
  let areaProfitMax = toFiniteNumber(crop.areaProfitMax);
  if (areaProfitMin === null || areaProfitMax === null) {
    if (areaRevenueMin !== null && areaRevenueMax !== null && areaCostMin !== null && areaCostMax !== null) {
      areaProfitMin = Math.round(areaRevenueMin - areaCostMax);
      areaProfitMax = Math.round(areaRevenueMax - areaCostMin);
    } else if (toFiniteNumber(crop.profitMin) !== null && toFiniteNumber(crop.profitMax) !== null) {
      areaProfitMin = Math.round(Number(crop.profitMin) * acres);
      areaProfitMax = Math.round(Number(crop.profitMax) * acres);
    }
  }

  const perAcreProfitMin = areaProfitMin !== null ? Math.round(areaProfitMin / acres) : null;
  const perAcreProfitMax = areaProfitMax !== null ? Math.round(areaProfitMax / acres) : null;

  let roiPercent = toFiniteNumber(crop.marketInfo?.roiPercent) ?? toFiniteNumber(crop.economic_potential?.roiPercent);
  if (roiPercent === null && areaProfitMin !== null && areaProfitMax !== null && areaCostMin !== null && areaCostMax !== null) {
    const midProfit = (areaProfitMin + areaProfitMax) / 2;
    const midCost = (areaCostMin + areaCostMax) / 2;
    if (midCost > 0) {
      roiPercent = Number(((midProfit / midCost) * 100).toFixed(1));
    }
  }

  let scenarios = crop.profitabilityScenarios;
  if (!scenarios || !scenarios.available) {
    if (referencePrice !== null && totalPerAcre.available && yieldPerAcreMin !== null && yieldPerAcreMax !== null) {
      const midYieldPA = (yieldPerAcreMin + yieldPerAcreMax) / 2;
      const midCostPA = (totalMinPA + totalMaxPA) / 2;
      const buildScenario = (label, price, yPA, cPA) => {
        const revPA = Math.round(yPA * price);
        const netPA = Math.round(revPA - cPA);
        const areaNet = Math.round(netPA * acres);
        const areaCost = Math.round(cPA * acres);
        const areaY = Number((yPA * acres).toFixed(1));
        const roi = cPA > 0 ? Number(((netPA / cPA) * 100).toFixed(1)) : 0;
        return {
          label,
          pricePerQuintal: Math.round(price),
          yieldPerAcre: Number(yPA.toFixed(1)),
          areaYield: areaY,
          grossRevenuePerAcre: revPA,
          areaGrossRevenue: Math.round(revPA * acres),
          costPerAcre: Math.round(cPA),
          areaCost,
          netProfitPerAcre: netPA,
          areaNetProfit: areaNet,
          roiPercent: roi,
        };
      };
      scenarios = {
        available: true,
        isIndicativeBaseline: true,
        priceBasis:
          priceSourceKind === 'msp'
            ? 'govt_msp_reference'
            : priceSourceKind === 'frp'
              ? 'govt_frp_reference'
              : priceSourceKind === 'state_benchmark'
                ? 'state_benchmark_reference'
                : 'estimated_baseline',
        conservative: buildScenario('conservative', referencePrice, yieldPerAcreMin, totalMaxPA),
        average: buildScenario('average', referencePrice, midYieldPA, midCostPA),
        optimistic: buildScenario('optimistic', referencePrice, yieldPerAcreMax, totalMinPA),
      };
    } else {
      scenarios = { available: false };
    }
  }

  return {
    acres,
    areaYieldMin,
    areaYieldMax,
    sowingPerAcre,
    maintPerAcre,
    totalPerAcre,
    sowingArea,
    maintArea,
    areaCostMin,
    areaCostMax,
    referencePrice,
    priceSourceKind,
    areaRevenueMin,
    areaRevenueMax,
    areaProfitMin,
    areaProfitMax,
    perAcreProfitMin,
    perAcreProfitMax,
    roiPercent,
    scenarios,
    itemizedNote: crop.costBreakdown?.perAcre?.itemizedNote || '',
  };
}

