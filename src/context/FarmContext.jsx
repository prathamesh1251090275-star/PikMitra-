import React, { createContext, useContext, useState, useEffect, useMemo, useCallback, useRef } from 'react';
import { translations } from '../data/translations';
import { CROPS_DATA } from '../data/cropsData';
import { DISTRICTS, TEHSILS_BY_DISTRICT } from '../data/locations';
import {
  API_STATUS,
  buildOfflineDemoCrops,
  buildRecommendationPayload,
  createRequestSequence,
  deriveRecommendationState,
  partitionRecommendations,
  serializeFarmInputs,
} from '../utils/recommendationState';

export const FarmContext = createContext();

/**
 * Single-Authority Farm Context:
 * All suitability scoring, soil lab scoring, Soil Health Gap analysis, confidence,
 * and market scoring are computed exclusively by the Python Hybrid Recommendation Engine
 * via /api/recommendations, /api/soil-gap, and /api/market/*.
 */
export function FarmProvider({ children }) {
  const [lang, setLang] = useState(() => localStorage.getItem('pm_lang') || 'mr');
  const [district, setDistrictState] = useState(() => localStorage.getItem('pm_district') || 'Latur');
  const [tehsil, setTehsil] = useState(() => localStorage.getItem('pm_tehsil') || 'Ausa');
  const [landArea, setLandArea] = useState(() => Number(localStorage.getItem('pm_landArea')) || 2);
  const [landUnit, setLandUnit] = useState(() => localStorage.getItem('pm_landUnit') || 'acre');
  const [soilType, setSoilType] = useState(() => localStorage.getItem('pm_soilType') || 'black');
  const [waterSource, setWaterSource] = useState(() => localStorage.getItem('pm_waterSource') || 'limited');
  const [season, setSeason] = useState(() => localStorage.getItem('pm_season') || 'all');
  const [recommendationMode, setRecommendationMode] = useState(() => localStorage.getItem('pm_rec_mode') || 'standard');

  const [soilLabData, setSoilLabData] = useState(() => {
    try {
      const saved = localStorage.getItem('pm_soil_lab_profile');
      return saved ? JSON.parse(saved) : null;
    } catch {
      return null;
    }
  });

  const [savedSoilProfiles, setSavedSoilProfiles] = useState(() => {
    try {
      return JSON.parse(localStorage.getItem('pm_saved_soil_profiles')) || [];
    } catch {
      return [];
    }
  });

  const [bookmarks, setBookmarks] = useState(() => {
    try {
      return JSON.parse(localStorage.getItem('pm_bookmarks')) || ['soybean'];
    } catch {
      return ['soybean'];
    }
  });

  const [history, setHistory] = useState(() => {
    try {
      return JSON.parse(localStorage.getItem('pm_history')) || [
        { cropId: 'soybean', date: 'आज', area: 2, tehsil: 'Ausa' },
        { cropId: 'cotton', date: 'काल', area: 2, tehsil: 'Ausa' }
      ];
    } catch {
      return [];
    }
  });

  const [isPlayingAudio, setIsPlayingAudio] = useState(false);
  const [isLocationModalOpen, setLocationModalOpen] = useState(false);
  const [farmerToken, setFarmerToken] = useState(null);
  const [farmerUser, setFarmerUser] = useState(null);

  // Authoritative Python Backend State
  const [backendCrops, setBackendCrops] = useState(null);
  const [dbCropsCatalog, setDbCropsCatalog] = useState(null);
  const [soilHealthGap, setSoilHealthGap] = useState(null);
  const [backendMeta, setBackendMeta] = useState(null);
  const [lastSyncedInputsKey, setLastSyncedInputsKey] = useState('');
  const [loadingRecommendations, setLoadingRecommendations] = useState(true);
  const [recommendationError, setRecommendationError] = useState(null);
  const [isOfflineDemo, setIsOfflineDemo] = useState(false);

  // Monotonic sequence guards prevent stale/cancelled responses or earlier finally blocks
  // from overwriting newer state or falsely clearing loadingRecommendations.
  const recRequestSeqRef = useRef(createRequestSequence());
  const recAbortRef = useRef(null);

  // Sync preferences with localStorage
  useEffect(() => { localStorage.setItem('pm_lang', lang); }, [lang]);
  useEffect(() => {
    localStorage.setItem('pm_district', district);
    localStorage.setItem('pm_tehsil', tehsil);
  }, [district, tehsil]);
  useEffect(() => { localStorage.setItem('pm_landArea', landArea); }, [landArea]);
  useEffect(() => { localStorage.setItem('pm_landUnit', landUnit); }, [landUnit]);
  useEffect(() => { localStorage.setItem('pm_soilType', soilType); }, [soilType]);
  useEffect(() => { localStorage.setItem('pm_waterSource', waterSource); }, [waterSource]);
  useEffect(() => { localStorage.setItem('pm_season', season); }, [season]);
  useEffect(() => { localStorage.setItem('pm_rec_mode', recommendationMode); }, [recommendationMode]);
  useEffect(() => {
    if (soilLabData) localStorage.setItem('pm_soil_lab_profile', JSON.stringify(soilLabData));
    else localStorage.removeItem('pm_soil_lab_profile');
  }, [soilLabData]);
  useEffect(() => {
    localStorage.setItem('pm_saved_soil_profiles', JSON.stringify(savedSoilProfiles));
  }, [savedSoilProfiles]);
  useEffect(() => { localStorage.setItem('pm_bookmarks', JSON.stringify(bookmarks)); }, [bookmarks]);
  useEffect(() => { localStorage.setItem('pm_history', JSON.stringify(history)); }, [history]);

  const setDistrict = (newDistrict) => {
    setDistrictState(newDistrict);
    const availableTehsils = TEHSILS_BY_DISTRICT[newDistrict] || [];
    const isTehsilValid = availableTehsils.some(t => t.id === tehsil);
    if (!isTehsilValid && availableTehsils.length > 0) {
      setTehsil(availableTehsils[0].id);
    }
  };

  const normalizedAcres = useMemo(() => {
    const val = Number(landArea) || 1;
    if (landUnit === 'guntha') return val / 40;
    if (landUnit === 'hectare') return val * 2.471;
    return val;
  }, [landArea, landUnit]);

  const currentInputs = useMemo(() => ({
    district,
    tehsil,
    landArea,
    landUnit,
    soilType,
    waterSource,
    season,
    recommendationMode,
    soilLabData,
  }), [district, tehsil, landArea, landUnit, soilType, waterSource, season, recommendationMode, soilLabData]);

  const currentInputsKey = useMemo(() => serializeFarmInputs(currentInputs), [currentInputs]);

  const payloadSpec = useMemo(() => buildRecommendationPayload(currentInputs), [currentInputs]);

  // Fetch recommendations from Python Hybrid Engine whenever farm inputs change
  const fetchRecommendations = useCallback(async (externalSignal) => {
    if (recAbortRef.current) {
      recAbortRef.current.abort();
    }
    const controller = new AbortController();
    recAbortRef.current = controller;

    if (externalSignal) {
      if (externalSignal.aborted) {
        controller.abort();
      } else {
        externalSignal.addEventListener('abort', () => controller.abort(), { once: true });
      }
    }

    const requestId = recRequestSeqRef.current.next();
    const requestInputsKey = currentInputsKey;
    const { payload } = buildRecommendationPayload(currentInputs);

    setLoadingRecommendations(true);
    setRecommendationError(null);

    try {
      const res = await fetch('/api/recommendations', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
        signal: controller.signal,
      });

      if (!res.ok) {
        const errBody = await res.json().catch(() => ({}));
        throw new Error(errBody.error || `HTTP ${res.status}`);
      }

      const data = await res.json();

      // Guard: discard out-of-order or superseded responses
      if (!recRequestSeqRef.current.isLatest(requestId) || controller.signal.aborted) {
        return;
      }

      setBackendCrops(Array.isArray(data.recommendations) ? data.recommendations : []);
      setSoilHealthGap(data.soil_health_gap || null);
      setBackendMeta({
        regionalSoilAvailable: data.regional_soil_available,
        regionalSoilSource: data.regional_soil_source,
        regionalSoilDate: data.regional_soil_date,
        soilProvenance: data.soil_provenance || null,
        soilMetadata: data.soil_metadata || null,
        climateMetadata: data.climate_metadata || null,
        climateDataSource: data.climate_data_source || null,
        climateDataLimitations: data.climate_data_limitations || null,
        effectiveMode: data.mode,
        division: data.division,
        confirmedCount: data.confirmed_count,
        suitableCount: data.suitable_count,
        moderatelySuitableCount: data.moderately_suitable_count,
        unsuitableCount: data.unsuitable_count,
        insufficientDataCount: data.insufficient_data_count,
        scoringMethodology: data.scoring_methodology || null,
      });
      setLastSyncedInputsKey(requestInputsKey);
      setIsOfflineDemo(false);
    } catch (err) {
      if (err?.name === 'AbortError' || controller.signal.aborted) return;
      if (!recRequestSeqRef.current.isLatest(requestId)) return;
      setRecommendationError(err?.message || 'Unable to load recommendations');
    } finally {
      if (recRequestSeqRef.current.isLatest(requestId)) {
        setLoadingRecommendations(false);
      }
    }
  }, [currentInputs, currentInputsKey]);

  useEffect(() => {
    const controller = new AbortController();
    fetchRecommendations(controller.signal);
    return () => {
      controller.abort();
    };
  }, [fetchRecommendations]);

  useEffect(() => {
    const controller = new AbortController();
    fetch('/api/crops', { signal: controller.signal })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (data && Array.isArray(data.crops) && data.crops.length > 0) {
          setDbCropsCatalog(data.crops);
        }
      })
      .catch(() => {});
    return () => controller.abort();
  }, []);

  const fetchDistrictWeather = useCallback(async (targetDistrict = district, targetTehsil = tehsil, signal = undefined) => {
    const cleanDistrict = typeof targetDistrict === 'string' ? targetDistrict.trim() : '';
    if (!cleanDistrict) return null;
    const qs = new URLSearchParams({ district: cleanDistrict });
    if (targetTehsil) qs.set('tehsil', targetTehsil);
    const res = await fetch(`/api/weather?${qs.toString()}`, { signal });
    const data = await res.json().catch(() => null);
    if (!res.ok) throw new Error(data?.error || `HTTP ${res.status}`);
    return data;
  }, [district, tehsil]);

  const saveSoilLabProfile = async (profile) => {
    if (!profile) return;
    const newEntry = {
      ...profile,
      id: Date.now().toString(),
      date: new Date().toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' })
    };
    setSavedSoilProfiles(prev => [newEntry, ...prev.filter(p => p.id !== newEntry.id)].slice(0, 10));
    setSoilLabData(profile);
    try {
      const headers = { 'Content-Type': 'application/json' };
      if (farmerToken) {
        headers.Authorization = `Bearer ${farmerToken}`;
      }
      const res = await fetch('/api/soil-gap', {
        method: 'POST',
        headers,
        body: JSON.stringify({
          district,
          tehsil,
          save: true,
          soil_lab_data: profile,
        }),
      });
      if (res.ok) {
        const data = await res.json();
        if (data.access_token) {
          setFarmerToken(data.access_token);
        }
        if (data.soil_health_gap) {
          setSoilHealthGap(data.soil_health_gap);
        }
      }
    } catch {
      // Handled gracefully by recommendations effect
    }
  };

  const clearSoilLabData = () => {
    setSoilLabData(null);
    setSoilHealthGap(null);
    setRecommendationMode('standard');
    localStorage.removeItem('pm_soil_lab_profile');
  };

  const recommendationState = useMemo(() => deriveRecommendationState({
    loading: loadingRecommendations,
    error: recommendationError,
    backendCrops,
    backendMeta,
    currentInputsKey,
    lastSyncedInputsKey,
    isOfflineDemo,
  }), [loadingRecommendations, recommendationError, backendCrops, backendMeta, currentInputsKey, lastSyncedInputsKey, isOfflineDemo]);

  // Never silently replace backend failures with fake static recommendation scores.
  // Static CROPS_DATA is only surfaced as recommendations if the user explicitly opens Offline Demo mode.
  const crops = useMemo(() => {
    if (recommendationState.isOfflineDemoActive) {
      return buildOfflineDemoCrops(CROPS_DATA, normalizedAcres);
    }
    if (Array.isArray(backendCrops)) {
      return backendCrops;
    }
    return [];
  }, [backendCrops, recommendationState.isOfflineDemoActive, normalizedAcres]);

  // Hydrate crop encyclopedia catalog from SQLite (/api/crops) first, using static JS only when backend is offline
  const catalogCrops = useMemo(() => {
    if (crops.length > 0) return crops;
    if (Array.isArray(dbCropsCatalog) && dbCropsCatalog.length > 0) {
      return dbCropsCatalog.map((c) => ({
        ...c,
        score: null,
        agronomic_score: null,
        economic_score: null,
      }));
    }
    return CROPS_DATA.map((c) => ({
      ...c,
      score: null,
      agronomic_score: null,
      economic_score: null,
      isStaticCatalogFallback: true,
    }));
  }, [crops, dbCropsCatalog]);

  const partitionedCrops = useMemo(() => partitionRecommendations(crops), [crops]);

  const enableOfflineDemo = useCallback(() => {
    setIsOfflineDemo(true);
  }, []);

  const disableOfflineDemo = useCallback(() => {
    setIsOfflineDemo(false);
    fetchRecommendations();
  }, [fetchRecommendations]);

  const loginFarmer = useCallback(async ({ phone, pin }) => {
    const res = await fetch('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ phone, pin }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data?.token) {
      throw new Error(data?.error || (lang === 'mr' ? 'मोबाईल नंबर किंवा पिन चुकीचा आहे' : 'Invalid mobile number or security PIN'));
    }
    setFarmerToken(data.token);
    setFarmerUser(data.farmer || null);
    if (data.farmer?.district) {
      setDistrictState(data.farmer.district);
      const list = TEHSILS_BY_DISTRICT[data.farmer.district] || [];
      if (list.length > 0 && !list.some((item) => item.id === tehsil)) {
        setTehsil(list[0].id);
      }
    }
    return data.farmer;
  }, [lang, tehsil]);

  const registerFarmer = useCallback(async ({ fullName, phone, pin, confirmPin, district: selectedDistrict }) => {
    const targetDist = selectedDistrict || district;
    const res = await fetch('/api/auth/register', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        fullName,
        phone,
        pin,
        confirmPin,
        district: targetDist,
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data?.token) {
      throw new Error(data?.error || (lang === 'mr' ? 'खाते तयार करता आले नाही' : 'Unable to create farmer account'));
    }
    setFarmerToken(data.token);
    setFarmerUser(data.farmer || null);
    if (data.farmer?.district) {
      setDistrictState(data.farmer.district);
      const list = TEHSILS_BY_DISTRICT[data.farmer.district] || [];
      if (list.length > 0 && !list.some((item) => item.id === tehsil)) {
        setTehsil(list[0].id);
      }
    }
    return data.farmer;
  }, [district, lang, tehsil]);

  const logoutFarmer = useCallback(() => {
    setFarmerToken(null);
    setFarmerUser(null);
    setLocationModalOpen(false);
  }, []);

  // Audio Text-to-Speech
  const speakText = (text) => {
    if (!('speechSynthesis' in window)) return;
    window.speechSynthesis.cancel();
    if (isPlayingAudio) {
      setIsPlayingAudio(false);
      return;
    }
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = lang === 'mr' ? 'mr-IN' : 'en-IN';
    utterance.rate = 0.9;
    utterance.pitch = 1.0;
    utterance.onstart = () => setIsPlayingAudio(true);
    utterance.onend = () => setIsPlayingAudio(false);
    utterance.onerror = () => setIsPlayingAudio(false);
    window.speechSynthesis.speak(utterance);
  };

  const stopAudio = () => {
    if ('speechSynthesis' in window) {
      window.speechSynthesis.cancel();
      setIsPlayingAudio(false);
    }
  };

  const toggleBookmark = (cropId) => {
    setBookmarks(prev =>
      prev.includes(cropId) ? prev.filter(id => id !== cropId) : [...prev, cropId]
    );
  };

  const addToHistory = (cropId) => {
    setHistory(prev => {
      const filtered = prev.filter(h => h.cropId !== cropId);
      const newEntry = {
        cropId,
        date: lang === 'mr' ? 'आज' : 'Today',
        area: landArea,
        unit: landUnit,
        tehsil,
        mode: recommendationMode,
        soilLabSummary: recommendationMode === 'soil_lab' && soilLabData ? {
          ph: soilLabData.ph,
          ec: soilLabData.ec,
          oc: soilLabData.organicCarbon,
          n: soilLabData.nitrogen,
          p: soilLabData.phosphorus,
          k: soilLabData.potassium
        } : null
      };
      return [newEntry, ...filtered].slice(0, 10);
    });
  };

  const t = (key, params = {}) => {
    let str = translations[lang]?.[key] || translations['mr']?.[key] || key;
    Object.keys(params).forEach(p => {
      str = str.replace(`{${p}}`, params[p]);
    });
    return str;
  };

  const currentDistrictObj = DISTRICTS.find(d => d.id === district) || DISTRICTS[0];
  const availableTehsils = TEHSILS_BY_DISTRICT[district] || [];
  const currentTehsilObj = availableTehsils.find(t => t.id === tehsil) || availableTehsils[0] || { id: tehsil, name_en: tehsil, name_mr: tehsil };

  const districtName = lang === 'mr' ? currentDistrictObj.name_mr : currentDistrictObj.name_en;
  const tehsilName = lang === 'mr' ? currentTehsilObj.name_mr : currentTehsilObj.name_en;

  const value = {
    lang,
    setLang,
    t,
    district,
    setDistrict,
    tehsil,
    setTehsil,
    districtName,
    tehsilName,
    availableTehsils,
    landArea,
    setLandArea,
    landUnit,
    setLandUnit,
    normalizedAcres,
    soilType,
    setSoilType,
    waterSource,
    setWaterSource,
    season,
    setSeason,
    crops,
    catalogCrops,
    confirmedCrops: partitionedCrops.confirmedCrops,
    unsuitableCrops: partitionedCrops.unsuitableCrops,
    insufficientDataCrops: partitionedCrops.insufficientDataCrops,
    apiStatus: recommendationState.apiStatus,
    API_STATUS,
    recommendationState,
    isOfflineDemoActive: recommendationState.isOfflineDemoActive,
    enableOfflineDemo,
    disableOfflineDemo,
    fetchDistrictWeather,
    bookmarks,
    toggleBookmark,
    history,
    addToHistory,
    speakText,
    stopAudio,
    isPlayingAudio,
    isLocationModalOpen,
    setLocationModalOpen,
    recommendationMode,
    setRecommendationMode,
    soilLabData,
    setSoilLabData,
    soilLabValidation: payloadSpec.soilLabValidation,
    hasInvalidSoilLabInput: payloadSpec.hasInvalidSoilLabInput,
    savedSoilProfiles,
    saveSoilLabProfile,
    clearSoilLabData,
    soilHealthGap,
    loadingRecommendations,
    recommendationError,
    backendMeta,
    refreshRecommendations: fetchRecommendations,
    isAuthenticated: Boolean(farmerToken),
    farmerUser,
    loginFarmer,
    registerFarmer,
    logoutFarmer,
  };

  return <FarmContext.Provider value={value}>{children}</FarmContext.Provider>;
}

export function useFarm() {
  const context = useContext(FarmContext);
  if (!context) throw new Error('useFarm must be used within FarmProvider');
  return context;
}
