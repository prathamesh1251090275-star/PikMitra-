import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

// Minimal localStorage polyfill for Node SSR environment before importing FarmContext
if (!globalThis.localStorage) {
  const store = new Map();
  globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
    clear: () => store.clear(),
  };
}

import { FarmContext } from '../context/FarmContext.jsx';
import { translations } from '../data/translations.js';
import { CROPS_DATA } from '../data/cropsData.js';
import { validateSoilLabInputs } from '../data/soilLabEngine.js';
import {
  API_STATUS,
  buildOfflineDemoCrops,
  buildRecommendationPayload,
  createRequestSequence,
  deriveCropEconomics,
  deriveRecommendationState,
  extractSoilProvenance,
  formatCriticalConstraint,
  formatEconomicPotentialTier,
  formatFactorValue,
  formatMissingFactor,
  formatScoreValue,
  partitionRecommendations,
  serializeFarmInputs,
} from '../utils/recommendationState.js';
import Recommendations from '../pages/Recommendations.jsx';
import CheckCrop from '../pages/CheckCrop.jsx';
import CropDetails from '../pages/CropDetails.jsx';
import Compare from '../pages/Compare.jsx';
import FindCropForm from '../pages/FindCropForm.jsx';
import Home from '../pages/Home.jsx';
import RadialGauge from '../components/RadialGauge.jsx';

function makeTranslator(lang = 'en') {
  return (key, params = {}) => {
    let str = translations[lang]?.[key] || translations.mr?.[key] || key;
    for (const p of Object.keys(params)) {
      str = str.replace(`{${p}}`, params[p]);
    }
    return str;
  };
}

function makeCrop({
  id = 'soybean',
  name_en = 'Soybean',
  name_mr = 'सोयाबीन',
  recommendation_status = 'suitable',
  score = 86,
  provisional_score = null,
  agronomic_score = 86,
  economic_score = 79,
  economic_potential = 'high',
  confidence = 'high',
  data_coverage_percent = 92,
  missing_data = [],
  critical_constraints = [],
  reasons = ['Well suited to Latur black soil and Kharif rains'],
  reasons_mr = ['लातूरच्या काळ्या मातीस व खरीप पावसास अनुकूल'],
  notSuitable = false,
  marketInfo = {
    avgModal: 4650,
    observationDate: '2026-11-28',
    dataSource: 'Agmarknet APMC',
    provenanceType: 'cached_db',
    freshnessStatus: 'fresh',
    isStale: false,
  },
  soil_metadata = { source: 'Latur SHC Baseline 2024', measurement_date: '2024-06-01' },
} = {}) {
  const base = CROPS_DATA[0];
  return {
    ...base,
    id,
    name_en,
    name_mr,
    recommendation_status,
    is_confirmed_recommendation:
      recommendation_status === 'suitable' || recommendation_status === 'moderately_suitable',
    score,
    provisional_score,
    agronomic_score,
    economic_score,
    economic_potential,
    confidence,
    data_coverage_percent,
    missing_data,
    critical_constraints,
    reasons,
    reasons_mr,
    matchReason_en: reasons[0] || '',
    matchReason_mr: reasons_mr[0] || '',
    notSuitable,
    badgeKey: notSuitable ? 'badgeLimited' : 'badgeBest',
    badgeColor: notSuitable ? '#B3261E' : '#1B5E20',
    badgeBg: notSuitable ? '#FFEBEE' : '#E8F5E9',
    marketInfo,
    soil_metadata,
    soil_provenance: { source: soil_metadata.source, measurement_date: soil_metadata.measurement_date },
    factors: {
      soil: 88,
      rain: 84,
      temp: 85,
      irrigation: 82,
      market: economic_score,
      soilStatus_en: 'Suitable',
      soilStatus_mr: 'योग्य',
      rainStatus_en: 'Suitable',
      rainStatus_mr: 'योग्य',
      tempStatus_en: 'Suitable',
      tempStatus_mr: 'योग्य',
      irrigationStatus_en: 'Suitable',
      irrigationStatus_mr: 'योग्य',
      marketStatus_en: 'Good',
      marketStatus_mr: 'चांगला',
    },
  };
}

function makeContextValue(overrides = {}) {
  const lang = overrides.lang || 'en';
  const crops = overrides.crops ?? [];
  const partitioned = partitionRecommendations(crops);
  const recommendationState = overrides.recommendationState || deriveRecommendationState({
    loading: Boolean(overrides.loadingRecommendations),
    error: overrides.recommendationError || null,
    backendCrops: overrides.backendCrops !== undefined ? overrides.backendCrops : (crops.length ? crops : null),
    backendMeta: overrides.backendMeta || null,
    currentInputsKey: overrides.currentInputsKey || 'k1',
    lastSyncedInputsKey: overrides.lastSyncedInputsKey || 'k1',
    isOfflineDemo: Boolean(overrides.isOfflineDemoActive),
  });

  return {
    lang,
    setLang: () => {},
    t: makeTranslator(lang),
    district: 'Latur',
    setDistrict: () => {},
    tehsil: 'Ausa',
    setTehsil: () => {},
    districtName: lang === 'mr' ? 'लातूर' : 'Latur',
    tehsilName: lang === 'mr' ? 'औसा' : 'Ausa',
    availableTehsils: [{ id: 'Ausa', name_en: 'Ausa', name_mr: 'औसा' }],
    landArea: 2,
    setLandArea: () => {},
    landUnit: 'acre',
    setLandUnit: () => {},
    normalizedAcres: 2,
    soilType: 'black',
    setSoilType: () => {},
    waterSource: 'limited',
    setWaterSource: () => {},
    season: 'kharif',
    setSeason: () => {},
    crops,
    catalogCrops: crops.length ? crops : CROPS_DATA,
    confirmedCrops: partitioned.confirmedCrops,
    unsuitableCrops: partitioned.unsuitableCrops,
    insufficientDataCrops: partitioned.insufficientDataCrops,
    apiStatus: recommendationState.apiStatus,
    API_STATUS,
    recommendationState,
    isOfflineDemoActive: Boolean(overrides.isOfflineDemoActive),
    enableOfflineDemo: () => {},
    disableOfflineDemo: () => {},
    fetchDistrictWeather: async () => null,
    bookmarks: [],
    toggleBookmark: () => {},
    history: [],
    addToHistory: () => {},
    speakText: () => {},
    stopAudio: () => {},
    isPlayingAudio: false,
    isLocationModalOpen: false,
    setLocationModalOpen: () => {},
    recommendationMode: overrides.recommendationMode || 'standard',
    setRecommendationMode: () => {},
    soilLabData: overrides.soilLabData || null,
    setSoilLabData: () => {},
    soilLabValidation: overrides.soilLabValidation || { isValid: true, errors: {}, warnings: {} },
    hasInvalidSoilLabInput: Boolean(overrides.hasInvalidSoilLabInput),
    savedSoilProfiles: [],
    saveSoilLabProfile: async () => {},
    clearSoilLabData: () => {},
    soilHealthGap: overrides.soilHealthGap || null,
    loadingRecommendations: Boolean(overrides.loadingRecommendations),
    recommendationError: overrides.recommendationError || null,
    backendMeta: overrides.backendMeta || {
      regionalSoilSource: 'Latur SHC Baseline 2024',
      regionalSoilDate: '2024-06-01',
      climateDataSource: ['IMD_Latur_Normal'],
    },
    refreshRecommendations: async () => {},
    ...overrides,
  };
}

test('1. API loading state renders loading banner and does not expose static scores', () => {
  const state = deriveRecommendationState({
    loading: true,
    error: null,
    backendCrops: null,
  });
  assert.equal(state.apiStatus, API_STATUS.LOADING);
  assert.equal(state.isLoading, true);
  assert.equal(state.isOfflineDemoActive, false);

  const html = renderToStaticMarkup(
    <FarmContext.Provider value={makeContextValue({ loadingRecommendations: true, crops: [], backendCrops: null })}>
      <MemoryRouter>
        <Recommendations />
      </MemoryRouter>
    </FarmContext.Provider>
  );
  assert.match(html, /data-testid="loading-banner"/);
  assert.match(html, /Calculating hybrid recommendations/);
  assert.doesNotMatch(html, /ranked-crop-card/);
});

test('2. API failure never silently displays static CROPS_DATA scores as fresh recommendations', () => {
  const state = deriveRecommendationState({
    loading: false,
    error: 'Python engine unreachable',
    backendCrops: null,
    isOfflineDemo: false,
  });
  assert.equal(state.apiStatus, API_STATUS.ERROR);
  assert.equal(state.hasError, true);
  assert.equal(state.isOfflineDemoActive, false);

  const htmlEn = renderToStaticMarkup(
    <FarmContext.Provider value={makeContextValue({ recommendationError: 'Python engine unreachable', crops: [], backendCrops: null, lang: 'en' })}>
      <MemoryRouter>
        <Recommendations />
      </MemoryRouter>
    </FarmContext.Provider>
  );
  assert.match(htmlEn, /data-testid="recommendation-error-banner"/);
  assert.match(htmlEn, /Unable to Load Live Recommendations/);
  assert.match(htmlEn, /Retry/);
  assert.match(htmlEn, /View Offline Demo Preview/);
  assert.doesNotMatch(htmlEn, /ranked-crop-card/);

  // Explicit offline demo preview works only when explicitly activated and is clearly flagged
  const demoCrops = buildOfflineDemoCrops(CROPS_DATA.slice(0, 2), 2);
  assert.equal(demoCrops[0].isOfflineDemo, true);
  const demoState = deriveRecommendationState({
    loading: false,
    error: 'Python engine unreachable',
    backendCrops: null,
    isOfflineDemo: true,
  });
  assert.equal(demoState.isOfflineDemoActive, true);
});

test('3. Successful API response displays confirmed recommendations with agronomic, economic, coverage, market date/source, and soil provenance', () => {
  const soy = makeCrop({
    id: 'soybean',
    name_en: 'Soybean',
    recommendation_status: 'suitable',
    score: 88,
    agronomic_score: 88,
    economic_score: 81,
    economic_potential: 'high',
    confidence: 'high',
    data_coverage_percent: 95,
  });
  const html = renderToStaticMarkup(
    <FarmContext.Provider value={makeContextValue({ crops: [soy], backendCrops: [soy], lang: 'en' })}>
      <MemoryRouter>
        <Recommendations />
      </MemoryRouter>
    </FarmContext.Provider>
  );
  assert.match(html, /Soybean/);
  assert.match(html, /88%/);
  assert.match(html, /Agro: 88%/);
  assert.match(html, /Econ: 81%/);
  assert.match(html, /High Confidence \(95%\)/);
  assert.match(html, /Latur SHC Baseline 2024/);
  assert.match(html, /2026-11-28/);
  assert.match(html, /Agmarknet APMC/);
});

test('4. Rapid input changes (AbortController + monotonic sequence guard) prevent stale/cancelled responses or earlier finally blocks from corrupting latest state', async () => {
  const seq = createRequestSequence();
  let loading = false;
  let crops = null;
  let error = null;
  const abortedSignals = [];

  async function simulatedFetch({ shouldAbort, delayMs, result, failWith }) {
    const controller = new AbortController();
    controller.signal.addEventListener('abort', () => abortedSignals.push(true));
    const reqId = seq.next();
    loading = true;
    error = null;
    try {
      await new Promise((resolve) => setTimeout(resolve, delayMs));
      if (shouldAbort) controller.abort();
      if (controller.signal.aborted || !seq.isLatest(reqId)) {
        return;
      }
      if (failWith) throw new Error(failWith);
      crops = result;
    } catch (err) {
      if (controller.signal.aborted || !seq.isLatest(reqId)) return;
      error = err.message;
    } finally {
      // Earlier request's finally block MUST NOT turn off loading when newer request is still active
      if (seq.isLatest(reqId)) {
        loading = false;
      }
    }
  }

  // Request 1 starts slow and fails late; Request 2 starts immediately after and succeeds fast
  const req1 = simulatedFetch({ shouldAbort: false, delayMs: 40, failWith: 'Stale error from req1' });
  const req2 = simulatedFetch({ shouldAbort: false, delayMs: 5, result: ['fresh-ausa-crop'] });

  await req2;
  assert.deepEqual(crops, ['fresh-ausa-crop']);
  assert.equal(loading, false);
  assert.equal(error, null);

  await req1;
  // Req 1 finishing late MUST NOT overwrite Req 2's crops or error
  assert.deepEqual(crops, ['fresh-ausa-crop']);
  assert.equal(error, null);
  assert.equal(loading, false);

  // Also verify Req 1 completing while Req 2 is still in-flight does not prematurely clear loading=true
  let inFlightLoading = false;
  const seq2 = createRequestSequence();
  const r1Id = seq2.next();
  inFlightLoading = true;
  const r2Id = seq2.next();
  // Even if r1 enters finally while r2 is active, seq2.isLatest(r1Id) is false:
  if (seq2.isLatest(r1Id)) inFlightLoading = false;
  assert.equal(inFlightLoading, true);
  if (seq2.isLatest(r2Id)) inFlightLoading = false;
  assert.equal(inFlightLoading, false);
});

test('5. insufficient_data crops are excluded from confirmed suitable picks and null scores render safely without null% or NaN%', () => {
  const confirmed = makeCrop({ id: 'soybean', name_en: 'Soybean', recommendation_status: 'suitable', score: 85 });
  const unsuitable = makeCrop({
    id: 'sugarcane',
    name_en: 'Sugarcane',
    recommendation_status: 'unsuitable',
    score: 25,
    notSuitable: true,
    critical_constraints: ['Water requirement exceeds rainfed availability'],
  });
  const insufficient = makeCrop({
    id: 'cotton',
    name_en: 'Cotton',
    recommendation_status: 'insufficient_data',
    score: null,
    provisional_score: 61,
    agronomic_score: null,
    economic_score: null,
    confidence: 'low',
    data_coverage_percent: 32,
    missing_data: ['rainfall', 'temperature'],
    notSuitable: false,
  });

  const partitioned = partitionRecommendations([confirmed, unsuitable, insufficient]);
  assert.deepEqual(partitioned.confirmedCrops.map((c) => c.id), ['soybean']);
  assert.deepEqual(partitioned.unsuitableCrops.map((c) => c.id), ['sugarcane']);
  assert.deepEqual(partitioned.insufficientDataCrops.map((c) => c.id), ['cotton']);

  // State when ALL crops are insufficient_data
  const insuffState = deriveRecommendationState({
    loading: false,
    error: null,
    backendCrops: [insufficient],
    backendMeta: { confirmedCount: 0, insufficientDataCount: 1, unsuitableCount: 0 },
    currentInputsKey: 'a',
    lastSyncedInputsKey: 'a',
  });
  assert.equal(insuffState.apiStatus, API_STATUS.INSUFFICIENT_DATA);
  assert.equal(insuffState.isInsufficientData, true);

  // Formatters and RadialGauge never render null% or NaN%
  assert.equal(formatScoreValue(null), '—');
  assert.equal(formatScoreValue(undefined), '—');
  assert.equal(formatFactorValue(null, 'Unavailable'), 'Unavailable');

  const gaugeHtml = renderToStaticMarkup(<RadialGauge score={null} label="Provisional" />);
  assert.match(gaugeHtml, /—/);
  assert.doesNotMatch(gaugeHtml, /null%|NaN%/);

  const recHtml = renderToStaticMarkup(
    <FarmContext.Provider value={makeContextValue({ crops: [insufficient], backendCrops: [insufficient], lang: 'en' })}>
      <MemoryRouter>
        <Recommendations />
      </MemoryRouter>
    </FarmContext.Provider>
  );
  assert.match(recHtml, /data-testid="insufficient-data-banner"/);
  assert.match(recHtml, /Provisional Only: 61%/);
  assert.match(recHtml, /Missing Data:/);
  assert.doesNotMatch(recHtml, /null%|NaN%/);

  // CheckCrop and Compare also handle null score safely
  const checkHtml = renderToStaticMarkup(
    <FarmContext.Provider value={makeContextValue({ crops: [insufficient], backendCrops: [insufficient], lang: 'en' })}>
      <MemoryRouter>
        <CheckCrop />
      </MemoryRouter>
    </FarmContext.Provider>
  );
  assert.doesNotMatch(checkHtml, /null%|NaN%/);

  const compareHtml = renderToStaticMarkup(
    <FarmContext.Provider value={makeContextValue({ crops: [confirmed, insufficient], backendCrops: [confirmed, insufficient], lang: 'en' })}>
      <MemoryRouter>
        <Compare />
      </MemoryRouter>
    </FarmContext.Provider>
  );
  assert.doesNotMatch(compareHtml, /null%|NaN%/);
});

test('6. stale_results state triggers cleanly when farm inputs diverge from last synced response', () => {
  const k1 = serializeFarmInputs({ district: 'Latur', tehsil: 'Ausa', soilType: 'black', waterSource: 'limited', season: 'kharif' });
  const k2 = serializeFarmInputs({ district: 'Latur', tehsil: 'Nilanga', soilType: 'red', waterSource: 'rainfed', season: 'kharif' });
  assert.notEqual(k1, k2);

  const soy = makeCrop();
  const staleState = deriveRecommendationState({
    loading: true,
    error: null,
    backendCrops: [soy],
    currentInputsKey: k2,
    lastSyncedInputsKey: k1,
  });
  assert.equal(staleState.isStaleResults, true);
  assert.equal(staleState.apiStatus, API_STATUS.STALE_RESULTS);
  assert.equal(staleState.isLoading, true);

  const htmlMr = renderToStaticMarkup(
    <FarmContext.Provider
      value={makeContextValue({
        lang: 'mr',
        crops: [soy],
        backendCrops: [soy],
        loadingRecommendations: true,
        currentInputsKey: k2,
        lastSyncedInputsKey: k1,
      })}
    >
      <MemoryRouter>
        <Recommendations />
      </MemoryRouter>
    </FarmContext.Provider>
  );
  assert.match(htmlMr, /data-testid="stale-results-banner"/);
  assert.match(htmlMr, /जुनी माहिती दाखवली जात आहे/);
});

test('7. Optional Soil Lab mode preserves standard mode, validates all 6 parameters, and avoids sending corrupted lab inputs', () => {
  // Standard mode ignores unmeasured lab data
  const stdPayload = buildRecommendationPayload({
    district: 'Latur',
    tehsil: 'Ausa',
    landArea: 2,
    landUnit: 'acre',
    soilType: 'black',
    waterSource: 'limited',
    season: 'kharif',
    recommendationMode: 'standard',
    soilLabData: null,
  });
  assert.equal(stdPayload.effectiveMode, 'standard');
  assert.equal(stdPayload.payload.mode, 'standard');
  assert.equal(stdPayload.payload.soil_lab_data, null);

  // Valid Soil Lab mode
  const labValid = buildRecommendationPayload({
    district: 'Latur',
    tehsil: 'Ausa',
    landArea: 2,
    landUnit: 'acre',
    soilType: 'black',
    waterSource: 'limited',
    season: 'kharif',
    recommendationMode: 'soil_lab',
    soilLabData: { ph: 7.4, nitrogen: 240, phosphorus: '', potassium: null },
  });
  assert.equal(labValid.effectiveMode, 'soil_lab');
  assert.equal(labValid.hasInvalidSoilLabInput, false);
  assert.equal(labValid.payload.soil_lab_data.ph, 7.4);
  assert.equal(labValid.payload.soil_lab_data.nitrogen, 240);

  // Invalid Soil Lab values (including NPK out-of-range) fall back safely without crashing backend and expose errors
  const labInvalid = buildRecommendationPayload({
    district: 'Latur',
    tehsil: 'Ausa',
    recommendationMode: 'soil_lab',
    soilLabData: { ph: 14.0, nitrogen: -50, phosphorus: 999, potassium: 2500 },
  });
  assert.equal(labInvalid.hasInvalidSoilLabInput, true);
  assert.equal(labInvalid.payload.mode, 'standard');
  assert.ok(labInvalid.soilLabValidation.errors.ph);
  assert.ok(labInvalid.soilLabValidation.errors.nitrogen);
  assert.ok(labInvalid.soilLabValidation.errors.phosphorus);
  assert.ok(labInvalid.soilLabValidation.errors.potassium);

  // FindCropForm renders inline validation error text for invalid N/P/K/pH fields
  const formHtml = renderToStaticMarkup(
    <FarmContext.Provider
      value={makeContextValue({
        recommendationMode: 'soil_lab',
        soilLabData: { ph: 14, nitrogen: -10, phosphorus: 999, potassium: 2000 },
        soilLabValidation: validateSoilLabInputs({ ph: 14, nitrogen: -10, phosphorus: 999, potassium: 2000 }),
        hasInvalidSoilLabInput: true,
      })}
    >
      <MemoryRouter>
        <FindCropForm />
      </MemoryRouter>
    </FarmContext.Provider>
  );
  assert.match(formHtml, /Nitrogen must be between 0 and 1500/);
  assert.match(formHtml, /Phosphorus must be between 0 and 400/);
  assert.match(formHtml, /Potassium must be between 0 and 1500/);
});

test('8. Backend object contracts (critical_constraints & economic_potential) and bilingual provenance render without crashes or [object Object]', () => {
  const constrainedCrop = makeCrop({
    id: 'sugarcane',
    name_en: 'Sugarcane',
    name_mr: 'ऊस',
    recommendation_status: 'unsuitable',
    score: 40,
    agronomic_score: 40,
    economic_score: 88,
    economic_potential: { score: 88, tier: 'high', reliability: 'medium' },
    notSuitable: true,
    missing_data: ['ec', 'regional_soil_chemistry'],
    soil_metadata: { source: null, measurement_date: null },
    critical_constraints: [
      {
        code: 'water_deficit_conflict',
        factor: 'water',
        severity: 'critical',
        message_en: 'High water-demand crop is unsuitable without supplemental irrigation',
        message_mr: 'कोरडवाहू शेतीत जास्त पाणी लागणारे पीक अत्यंत जोखमीचे व अयोग्य',
      },
    ],
  });
  constrainedCrop.soil_provenance = 'regional_estimate';

  const confirmCrop = makeCrop({
    id: 'soybean',
    name_en: 'Soybean',
    name_mr: 'सोयाबीन',
    recommendation_status: 'suitable',
    score: 88,
    agronomic_score: 88,
    economic_score: 82,
    economic_potential: { score: 82, tier: 'high', reliability: 'medium' },
    critical_constraints: [],
  });

  // 1. Formatters handle object & string shapes cleanly in both languages
  assert.equal(formatCriticalConstraint(constrainedCrop.critical_constraints[0], 'en'), 'High water-demand crop is unsuitable without supplemental irrigation');
  assert.equal(formatCriticalConstraint(constrainedCrop.critical_constraints[0], 'mr'), 'कोरडवाहू शेतीत जास्त पाणी लागणारे पीक अत्यंत जोखमीचे व अयोग्य');
  assert.equal(formatEconomicPotentialTier(constrainedCrop.economic_potential, 'en', makeTranslator('en')), 'high');
  assert.equal(formatEconomicPotentialTier(constrainedCrop.economic_potential, 'mr', makeTranslator('mr')), 'उच्च');
  assert.equal(formatMissingFactor('ec', makeTranslator('mr')), 'विद्युत वाहकता (EC)');
  assert.equal(formatMissingFactor('regional_soil_chemistry', makeTranslator('mr')), 'प्रादेशिक माती रासायनिक गुणधर्म');
  assert.equal(extractSoilProvenance(constrainedCrop, null, makeTranslator('mr')).sourceLabel, 'प्रादेशिक मातीचा अंदाज (मर्यादित डेटा)');

  // 2. Recommendations, CheckCrop, and CropDetails render cleanly without throwing or outputting [object Object]
  const recHtml = renderToStaticMarkup(
    <FarmContext.Provider value={makeContextValue({ crops: [confirmCrop, constrainedCrop], backendCrops: [confirmCrop, constrainedCrop], lang: 'en' })}>
      <MemoryRouter>
        <Recommendations />
      </MemoryRouter>
    </FarmContext.Provider>
  );
  assert.doesNotMatch(recHtml, /\[object Object\]/);
  assert.match(recHtml, /Econ: 82% • high/);

  const checkHtml = renderToStaticMarkup(
    <FarmContext.Provider value={makeContextValue({ crops: [confirmCrop, constrainedCrop], backendCrops: [confirmCrop, constrainedCrop], lang: 'mr' })}>
      <MemoryRouter>
        <CheckCrop />
      </MemoryRouter>
    </FarmContext.Provider>
  );
  assert.doesNotMatch(checkHtml, /\[object Object\]/);
  assert.match(checkHtml, /कोरडवाहू शेतीत जास्त पाणी लागणारे पीक/);

  const detailsHtml = renderToStaticMarkup(
    <FarmContext.Provider value={makeContextValue({ crops: [confirmCrop, constrainedCrop], backendCrops: [confirmCrop, constrainedCrop], lang: 'en' })}>
      <MemoryRouter initialEntries={['/crop/sugarcane']}>
        <Routes>
          <Route path="/crop/:name" element={<CropDetails />} />
        </Routes>
      </MemoryRouter>
    </FarmContext.Provider>
  );
  assert.doesNotMatch(detailsHtml, /\[object Object\]/);
  assert.match(detailsHtml, /High water-demand crop is unsuitable without supplemental irrigation/);
});

test('9. Home omits removed Market Explorer card and CropDetails renders 3 tabs with real costs, profit, MSP & Peak Arrivals cleanly', () => {
  const homeHtml = renderToStaticMarkup(
    <FarmContext.Provider value={makeContextValue({ lang: 'en' })}>
      <MemoryRouter initialEntries={['/']}>
        <Home />
      </MemoryRouter>
    </FarmContext.Provider>
  );
  assert.match(homeHtml, /Find Crop For Me/);
  assert.match(homeHtml, /Smart Soil Lab/);
  assert.doesNotMatch(homeHtml, /Mandi Market Explorer/);
  assert.doesNotMatch(homeHtml, /\/market/);

  const detailsHtml = renderToStaticMarkup(
    <FarmContext.Provider value={makeContextValue({ lang: 'en', soilLabData: { ph: 7.2, ec: 0.4 } })}>
      <MemoryRouter initialEntries={['/crop/soybean']}>
        <Routes>
          <Route path="/crop/:name" element={<CropDetails />} />
        </Routes>
      </MemoryRouter>
    </FarmContext.Provider>
  );
  assert.match(detailsHtml, /General Info/);
  assert.match(detailsHtml, /Technical Info/);
  assert.match(detailsHtml, /Cost &amp; Profit/);
  assert.match(detailsHtml, /5,708/);
  assert.match(detailsHtml, /25,500/);
  assert.match(detailsHtml, /View Full Cost &amp; Profit Breakdown/);
  assert.match(detailsHtml, /Peak Market Arrival/);
  assert.match(detailsHtml, /October to December/);
  assert.doesNotMatch(detailsHtml, /Live Agri Advisories &amp; Scheme Updates/);
  assert.doesNotMatch(detailsHtml, /Not recorded/);
  assert.doesNotMatch(detailsHtml, /₹\s*-\s*</);
});

test('10. deriveCropEconomics computes scaled sowing/maintenance/total costs, revenue, profit, ROI, and scenarios from catalog baseline', () => {
  const soybean = CROPS_DATA.find((c) => c.id === 'soybean');
  const econ = deriveCropEconomics(soybean, 2);
  assert.equal(econ.sowingArea.available, true);
  assert.equal(econ.maintArea.available, true);
  assert.equal(econ.areaCostMin, 25500);
  assert.equal(econ.areaCostMax, 34500);
  assert.equal(econ.areaYieldMin, 15.2);
  assert.equal(econ.areaYieldMax, 20.6);
  assert.ok(econ.areaRevenueMin > 80000);
  assert.ok(econ.areaProfitMin > 50000);
  assert.ok(econ.roiPercent > 100);
  assert.equal(econ.scenarios.available, true);
  assert.ok(econ.scenarios.average.areaNetProfit > 50000);
});

test('11. Indicative baseline crops render Econ (Est.) / (अंदाज) pill cleanly instead of Market: Unavailable', () => {
  const estCrop = makeCrop({
    id: 'mosambi',
    name_en: 'Mosambi',
    name_mr: 'मोसंबी',
    economic_score: 84,
    economic_potential: { score: 84, tier: 'high', isIndicativeEstimate: true, reliability: 'low' },
    missing_data: ['market'],
    marketInfo: { status: 'unavailable', isStale: false },
  });
  estCrop.factors.market = null;

  const htmlEn = renderToStaticMarkup(
    <FarmContext.Provider value={makeContextValue({ crops: [estCrop], backendCrops: [estCrop], lang: 'en' })}>
      <MemoryRouter>
        <Recommendations />
      </MemoryRouter>
    </FarmContext.Provider>
  );
  assert.match(htmlEn, /Econ: 84% • high \(Est\.\)/);
  assert.match(htmlEn, /Local APMC\/MSP/);
  assert.doesNotMatch(htmlEn, /Market: Unavailable/);

  const htmlMr = renderToStaticMarkup(
    <FarmContext.Provider value={makeContextValue({ crops: [estCrop], backendCrops: [estCrop], lang: 'mr' })}>
      <MemoryRouter>
        <Recommendations />
      </MemoryRouter>
    </FarmContext.Provider>
  );
  assert.match(htmlMr, /आर्थिक: 84% • उच्च \(अंदाज\)/);
});

test('12. deriveCropEconomics and CropDetails recognize division_apmc, frp, and state_benchmark provenance cleanly', () => {
  const caneFrp = makeCrop({
    id: 'sugarcane',
    name_en: 'Sugarcane',
    name_mr: 'ऊस',
    mspPrice: null,
    marketInfo: {
      status: 'frp_reference',
      activePriceSource: 'frp',
      avgModal: null,
      referencePrice: 3000,
      referencePriceType: 'frp_reference',
      sourceLabel_en: 'Statutory Govt FRP floor price (₹3,000)',
      sourceLabel_mr: 'शासकीय रास्त व किफायतशीर दर FRP (₹3,000)',
      provenanceType: 'frp_reference',
    },
  });
  caneFrp.mspPrice = null;
  const econFrp = deriveCropEconomics(caneFrp, 1);
  assert.equal(econFrp.priceSourceKind, 'frp');
  assert.equal(econFrp.referencePrice, 3000);

  const capBenchmark = makeCrop({
    id: 'capsicum',
    name_en: 'Capsicum',
    name_mr: 'ढोबळी मिरची',
    marketInfo: {
      status: 'state_benchmark_reference',
      activePriceSource: 'state_benchmark',
      avgModal: null,
      referencePrice: 8000,
      referencePriceType: 'state_benchmark_reference',
      sourceLabel_en: 'MSAMB Maharashtra Vegetable APMC Benchmark (₹8,000/qtl)',
      sourceLabel_mr: 'महाराष्ट्र राज्य भाजीपाला / MSAMB संदर्भ दर (₹8,000/क्विं.)',
      provenanceType: 'state_benchmark_reference',
    },
  });
  capBenchmark.mspPrice = null;
  const econBench = deriveCropEconomics(capBenchmark, 1);
  assert.equal(econBench.priceSourceKind, 'state_benchmark');
  assert.equal(econBench.referencePrice, 8000);

  const divOnion = makeCrop({
    id: 'onion',
    name_en: 'Onion',
    name_mr: 'कांदा',
    marketInfo: {
      status: 'division_apmc_fallback',
      activePriceSource: 'division_apmc',
      avgModal: 2150,
      isRegionalFallback: true,
      fallbackSourceDistrict: 'Solapur',
      fallbackDivision: 'Pune',
      sourceLabel_en: 'Solapur APMC (Pune Division Hub • 2026-11-28 • not Pune direct yard)',
      sourceLabel_mr: 'Solapur APMC (Pune विभाग केंद्र • 2026-11-28 • Pune थेट यार्ड नाही)',
      provenanceType: 'cached_db',
    },
  });
  const econDiv = deriveCropEconomics(divOnion, 1);
  assert.equal(econDiv.priceSourceKind, 'division_apmc');
  assert.equal(econDiv.referencePrice, 2150);

  const detailsFrp = renderToStaticMarkup(
    <FarmContext.Provider value={makeContextValue({ crops: [caneFrp], backendCrops: [caneFrp], lang: 'en' })}>
      <MemoryRouter initialEntries={['/crop/sugarcane']}>
        <Routes>
          <Route path="/crop/:name" element={<CropDetails />} />
        </Routes>
      </MemoryRouter>
    </FarmContext.Provider>
  );
  assert.match(detailsFrp, /Statutory Govt FRP floor price/);

  assert.doesNotMatch(translations.en.marketNote, /currently available for Latur and Nagpur/);
  assert.doesNotMatch(translations.mr.marketNote, /लातूर व नागपूर जिल्ह्यांसाठी उपलब्ध/);
});
