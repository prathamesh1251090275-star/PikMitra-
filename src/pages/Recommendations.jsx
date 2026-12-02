import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useFarm } from '../context/FarmContext';
import {
  extractSoilProvenance,
  formatCriticalConstraint,
  formatEconomicPotentialTier,
  formatMissingFactor,
  formatScoreValue,
  getStatusMeta,
} from '../utils/recommendationState';
import {
  ChevronLeft,
  ChevronRight,
  BarChart2,
  Sparkles,
  CheckCircle2,
  IndianRupee,
  FlaskConical,
  Activity,
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  Info,
  ShieldCheck,
  RefreshCw,
  AlertCircle,
  Clock,
  HelpCircle,
} from 'lucide-react';

export default function Recommendations() {
  const navigate = useNavigate();
  const {
    lang,
    t,
    crops,
    confirmedCrops,
    unsuitableCrops,
    insufficientDataCrops,
    landArea,
    landUnit,
    districtName,
    tehsilName,
    addToHistory,
    recommendationMode,
    soilLabData,
    soilHealthGap,
    loadingRecommendations,
    recommendationError,
    recommendationState,
    isOfflineDemoActive,
    enableOfflineDemo,
    disableOfflineDemo,
    refreshRecommendations,
    backendMeta,
    hasInvalidSoilLabInput,
  } = useFarm();

  const [activeCategory, setActiveCategory] = useState('all');
  const [showGapAnalysis, setShowGapAnalysis] = useState(true);
  const [showUnsuitable, setShowUnsuitable] = useState(false);
  const [showInsufficient, setShowInsufficient] = useState(false);

  const isSoilLabMode = recommendationMode === 'soil_lab' && !!soilLabData && !hasInvalidSoilLabInput;

  const getConfidenceMeta = (conf) => {
    if (conf === 'high') return { label: t('confidenceHigh'), color: '#1B5E20', bg: '#E8F5E9' };
    if (conf === 'medium') return { label: t('confidenceMedium'), color: '#E65100', bg: '#FFF3E0' };
    return { label: t('confidenceLow'), color: '#C62828', bg: '#FFEBEE' };
  };

  const getUnitName = () => {
    if (landUnit === 'guntha') return t('unitGuntha');
    if (landUnit === 'hectare') return t('unitHectare');
    return t('unitAcre');
  };

  const categories = [
    { id: 'all', labelKey: 'tabAllPicks' },
    { id: 'fruits', labelKey: 'tabFruits' },
    { id: 'kharif', labelKey: 'tabKharif' },
    { id: 'rabi', labelKey: 'tabRabi' },
    { id: 'vegetables', labelKey: 'tabVegetables' }
  ];

  const filterByCategory = (list) =>
    list.filter((c) => {
      if (activeCategory === 'all') return true;
      if (activeCategory === 'fruits') return c.category === 'fruits';
      if (activeCategory === 'kharif') return c.seasonType === 'kharif';
      if (activeCategory === 'rabi') return c.seasonType === 'rabi';
      if (activeCategory === 'vegetables') return c.category === 'vegetables';
      return true;
    });

  // Strict filtering: confirmedCrops only includes `suitable` & `moderately_suitable`
  const displayedConfirmedCrops = filterByCategory(confirmedCrops).slice(0, 8);
  const displayedUnsuitableCrops = filterByCategory(unsuitableCrops);
  const displayedInsufficientCrops = filterByCategory(insufficientDataCrops);

  const handleSelectCrop = (crop) => {
    addToHistory(crop.id);
    navigate(`/crop/${crop.id}`);
  };

  const topLevelSoilSource =
    backendMeta?.soilMetadata?.source ||
    backendMeta?.soilProvenance?.source ||
    backendMeta?.regionalSoilSource ||
    null;

  const topLevelClimateSources = Array.isArray(backendMeta?.climateDataSource) && backendMeta.climateDataSource.length > 0
    ? backendMeta.climateDataSource.join(', ')
    : null;

  const renderCropCard = (crop, index, variant = 'confirmed') => {
    const cropName = lang === 'mr' ? crop.name_mr : crop.name_en;
    const reasonsList = (lang === 'mr' ? crop.reasons_mr : crop.reasons) || [];
    const reason = (lang === 'mr' ? crop.matchReason_mr : crop.matchReason_en) || reasonsList[0] || '';
    const hasLabMatch = isSoilLabMode && crop.soilLabMatch;
    const confMeta = getConfidenceMeta(crop.confidence);
    const statusMeta = getStatusMeta(crop, t);
    const marketUnavailable = crop.factors?.market === null || crop.missing_data?.includes('market');
    const soilProv = extractSoilProvenance(crop, backendMeta, t);
    const isInsufficient = variant === 'insufficient';
    const isUnsuitable = variant === 'unsuitable';
    const scoreDisplay = isInsufficient
      ? formatScoreValue(crop.provisional_score)
      : formatScoreValue(crop.score);

    return (
      <div
        key={crop.id}
        className="ranked-crop-card"
        onClick={() => handleSelectCrop(crop)}
        style={{
          border: isInsufficient
            ? '1.5px dashed #90A4AE'
            : isUnsuitable
              ? '1.5px solid #EF9A9A'
              : crop.isGISpecialty
                ? '1.5px solid #00897B'
                : hasLabMatch && crop.soilLabMatch.soilLabScore >= 85
                  ? '1.5px solid #2E7D32'
                  : '1px solid #EBEBEB',
          background: isInsufficient
            ? '#F8FAFC'
            : isUnsuitable
              ? '#FFF9F9'
              : crop.isGISpecialty
                ? '#F2FAF9'
                : hasLabMatch && crop.soilLabMatch.soilLabScore >= 85
                  ? '#F9FBF9'
                  : '#FFFFFF'
        }}
      >
        {/* Rank Number Circle */}
        <div
          className="rank-badge-circle"
          style={{
            backgroundColor: isInsufficient
              ? '#ECEFF1'
              : isUnsuitable
                ? '#FFEBEE'
                : crop.isGISpecialty
                  ? '#E0F2F1'
                  : hasLabMatch
                    ? '#E8F5E9'
                    : '#FFF3E0',
            color: isInsufficient
              ? '#455A64'
              : isUnsuitable
                ? '#B3261E'
                : crop.isGISpecialty
                  ? '#00695C'
                  : hasLabMatch
                    ? '#1B5E20'
                    : '#E65100',
            borderColor: isInsufficient
              ? '#CFD8DC'
              : isUnsuitable
                ? '#EF9A9A'
                : crop.isGISpecialty
                  ? '#80CBC4'
                  : hasLabMatch
                    ? '#A5D6A7'
                    : '#FFE082'
          }}
        >
          <span>{isInsufficient ? '?' : index + 1}</span>
        </div>

        {/* Crop Image Thumbnail */}
        <div className="crop-img-thumb-box">
          <img
            src={crop.image}
            alt={cropName}
            className="crop-thumb-img"
            onError={(e) => {
              e.target.style.display = 'none';
              if (e.target.nextElementSibling) {
                e.target.nextElementSibling.style.display = 'flex';
              }
            }}
          />
          <div className="crop-icon-fallback" style={{ display: 'none' }}>
            {crop.icon}
          </div>
        </div>

        {/* Name, Score, Reason and Provenance */}
        <div className="crop-info-meta" style={{ flex: 1, minWidth: 0 }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '0.3rem', flexWrap: 'wrap' }}>
            <h4 className="crop-card-name" style={{ margin: 0, fontSize: '0.95rem' }}>{cropName}</h4>
            <div className="crop-score-row" style={{ margin: 0 }}>
              <span className="crop-pct-score" style={{ fontSize: '0.88rem', fontWeight: 800 }}>
                {isInsufficient ? `${t('provisionalScoreLabel')}: ${scoreDisplay}` : scoreDisplay}
              </span>
              <span
                className="crop-status-pill"
                style={{
                  fontSize: '0.68rem',
                  padding: '0.15rem 0.4rem',
                  color: statusMeta.color,
                  backgroundColor: statusMeta.bg,
                  border: `1px solid ${statusMeta.border}`
                }}
              >
                {statusMeta.label}
              </span>
            </div>
          </div>

          {/* Smart Soil Lab Match Pill (If in Soil Lab Mode) */}
          {hasLabMatch && (
            <div style={{ display: 'flex', alignItems: 'center', gap: '0.3rem', marginTop: '0.2rem', flexWrap: 'wrap' }}>
              <span
                style={{
                  fontSize: '0.68rem',
                  fontWeight: 700,
                  padding: '0.1rem 0.4rem',
                  borderRadius: '12px',
                  color: crop.soilLabMatch.matchColor,
                  background: crop.soilLabMatch.matchBg,
                  border: `1px solid ${crop.soilLabMatch.matchColor}`
                }}
              >
                🧪 {t('soilScorePill')}: {crop.soilLabMatch.soilLabScore}%
              </span>
              <span style={{ fontSize: '0.68rem', color: '#666' }}>
                ({lang === 'mr' ? crop.soilLabMatch.matchDegree_mr : crop.soilLabMatch.matchDegree_en})
              </span>
            </div>
          )}

          {/* Match reason snippet */}
          {reason && (
            <p style={{
              fontSize: '0.72rem',
              color: isUnsuitable ? '#B3261E' : isInsufficient ? '#455A64' : crop.isGISpecialty ? '#00695C' : '#2E7D32',
              margin: '0.2rem 0 0 0',
              fontWeight: 600,
              display: 'flex',
              alignItems: 'center',
              gap: '0.25rem'
            }}>
              {isUnsuitable ? <AlertTriangle size={12} /> : isInsufficient ? <HelpCircle size={12} /> : crop.isGISpecialty ? <Sparkles size={12} /> : <CheckCircle2 size={12} />}
              <span>{reason}</span>
            </p>
          )}

          {/* Critical Constraints warning if present */}
          {Array.isArray(crop.critical_constraints) && crop.critical_constraints.length > 0 && (
            <div style={{ marginTop: '0.25rem', padding: '0.25rem 0.45rem', background: '#FFEBEE', borderRadius: '6px', border: '1px solid #FFCDD2' }}>
              <div style={{ fontSize: '0.66rem', fontWeight: 700, color: '#B3261E', display: 'flex', alignItems: 'center', gap: '0.25rem' }}>
                <AlertCircle size={11} />
                <span>{t('criticalConstraintsLabel')}: {formatCriticalConstraint(crop.critical_constraints[0], lang)}</span>
              </div>
            </div>
          )}

          {/* Confidence, Coverage, Agronomic vs Economic */}
          <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: '0.35rem', marginTop: '0.28rem' }}>
            <span style={{
              fontSize: '0.64rem',
              fontWeight: 700,
              padding: '0.08rem 0.35rem',
              borderRadius: '6px',
              color: confMeta.color,
              background: confMeta.bg
            }}>
              {confMeta.label} ({crop.data_coverage_percent ?? 0}%)
            </span>
            <span style={{
              fontSize: '0.64rem',
              fontWeight: 700,
              padding: '0.08rem 0.35rem',
              borderRadius: '6px',
              color: '#1B5E20',
              background: '#E8F5E9'
            }}>
              {lang === 'mr' ? 'कृषी' : 'Agro'}: {formatScoreValue(crop.agronomic_score ?? crop.score)}
            </span>
            {crop.economic_score !== null && crop.economic_score !== undefined ? (
              <span style={{
                fontSize: '0.64rem',
                fontWeight: 700,
                padding: '0.08rem 0.35rem',
                borderRadius: '6px',
                color: crop.marketInfo?.isStale ? '#E65100' : '#4A148C',
                background: crop.marketInfo?.isStale ? '#FFF3E0' : '#F3E5F5'
              }}>
                {lang === 'mr' ? 'आर्थिक' : 'Econ'}: {formatScoreValue(crop.economic_score)}
                {formatEconomicPotentialTier(crop.economic_potential, lang, t)
                  ? ` • ${formatEconomicPotentialTier(crop.economic_potential, lang, t)}`
                  : ''}
                {crop.marketInfo?.isStale ? ` (${lang === 'mr' ? 'जुना' : 'Stale'})` : ''}
              </span>
            ) : marketUnavailable ? (
              <span style={{ fontSize: '0.64rem', color: '#607D8B', background: '#ECEFF1', padding: '0.08rem 0.35rem', borderRadius: '6px' }}>
                {t('factorMarket')}: {t('unavailableLabel')}
              </span>
            ) : null}
          </div>

          {/* Missing Data Badges */}
          {Array.isArray(crop.missing_data) && crop.missing_data.length > 0 && (
            <div style={{ fontSize: '0.63rem', color: '#546E7A', marginTop: '0.22rem' }}>
              <strong>{t('missingDataLabel')}:</strong>{' '}
              {crop.missing_data.map((m) => formatMissingFactor(m, t)).join(', ')}
            </div>
          )}

          {/* Soil & Market Provenance line */}
          <div style={{ fontSize: '0.63rem', color: '#607D8B', marginTop: '0.18rem', display: 'flex', flexWrap: 'wrap', gap: '0.4rem' }}>
            <span>
              {t('soilSourceLabel')}: <strong>{soilProv.sourceLabel}</strong>
            </span>
            {crop.marketInfo?.observationDate && (
              <span>
                • {t('observationDateLabel')}: <strong>{crop.marketInfo.observationDate}</strong>
                {crop.marketInfo.dataSource ? ` (${crop.marketInfo.dataSource})` : ''}
              </span>
            )}
          </div>

          {/* Specific soil lab limitation warning if present */}
          {hasLabMatch && crop.soilLabMatch.limitations_mr?.length > 0 && (
            <p style={{
              fontSize: '0.68rem',
              color: '#D84315',
              margin: '0.15rem 0 0 0',
              display: 'flex',
              alignItems: 'center',
              gap: '0.25rem',
              fontWeight: 600
            }}>
              <AlertTriangle size={11} color="#D84315" />
              <span>{lang === 'mr' ? crop.soilLabMatch.limitations_mr[0] : crop.soilLabMatch.limitations_en[0]}</span>
            </p>
          )}

          {/* Estimated Profit snippet */}
          {crop.areaProfitMin > 0 && (
            <p style={{
              fontSize: '0.72rem',
              color: '#555',
              margin: '0.2rem 0 0 0',
              display: 'flex',
              alignItems: 'center',
              gap: '0.2rem'
            }}>
              <IndianRupee size={11} color="#1B5E20" />
              <span>{t('estProfitForArea')}: <strong>₹{crop.areaProfitMin?.toLocaleString()} - ₹{crop.areaProfitMax?.toLocaleString()}</strong></span>
            </p>
          )}
        </div>

        <ChevronRight size={18} className="crop-card-arrow" />
      </div>
    );
  };

  return (
    <div className="mobile-screen recs-screen">
      {/* Top Navbar */}
      <div className="screen-header-bar">
        <button type="button" className="back-btn" onClick={() => navigate(-1)}>
          <ChevronLeft size={24} />
        </button>
        <div className="screen-header-text">
          <h2 className="screen-header-title">{t('bestOptionsTitle')}</h2>
          <p className="screen-header-sub">
            {t('bestOptionsSubtitle', {
              area: landArea,
              unit: getUnitName(),
              district: districtName,
              tehsil: tehsilName
            })}
          </p>
        </div>
      </div>

      {/* Category Filter Chips Bar */}
      <div className="tabs-bar" style={{ padding: '0.4rem 0.8rem', background: '#F5F5F5', overflowX: 'auto', display: 'flex', gap: '0.4rem' }}>
        {categories.map((cat) => (
          <button
            key={cat.id}
            type="button"
            className={`tab-item ${activeCategory === cat.id ? 'active' : ''}`}
            onClick={() => setActiveCategory(cat.id)}
            style={{
              padding: '0.4rem 0.8rem',
              fontSize: '0.82rem',
              whiteSpace: 'nowrap',
              borderRadius: '20px',
              border: activeCategory === cat.id ? '1.5px solid #1B5E20' : '1px solid #DDD',
              background: activeCategory === cat.id ? '#E8F5E9' : '#FFF',
              color: activeCategory === cat.id ? '#1B5E20' : '#444',
              fontWeight: activeCategory === cat.id ? 700 : 500
            }}
          >
            {t(cat.labelKey)}
          </button>
        ))}
      </div>

      <main className="screen-content pad-body">
        {/* Invalid Soil Lab Notice */}
        {hasInvalidSoilLabInput && (
          <div style={{
            background: '#FFF3E0',
            border: '1px solid #FFB74D',
            color: '#E65100',
            padding: '0.6rem 0.8rem',
            borderRadius: '10px',
            fontSize: '0.76rem',
            marginBottom: '0.8rem',
            display: 'flex',
            alignItems: 'center',
            gap: '0.45rem'
          }}>
            <AlertTriangle size={16} />
            <span>{t('soilLabInvalidBanner')}</span>
          </div>
        )}

        {/* API STATE BANNER: STALE RESULTS */}
        {recommendationState.isStaleResults && (
          <div
            data-testid="stale-results-banner"
            style={{
              background: '#FFF8E1',
              border: '1.5px solid #FFB300',
              color: '#8D4E00',
              padding: '0.7rem 0.85rem',
              borderRadius: '10px',
              marginBottom: '0.8rem',
              display: 'flex',
              alignItems: 'flex-start',
              gap: '0.5rem',
            }}
          >
            <Clock size={18} style={{ flexShrink: 0, marginTop: '0.1rem' }} />
            <div style={{ flex: 1 }}>
              <strong style={{ fontSize: '0.82rem', display: 'block' }}>{t('staleResultsTitle')}</strong>
              <span style={{ fontSize: '0.72rem' }}>{t('staleResultsDesc')}</span>
            </div>
          </div>
        )}

        {/* API STATE BANNER: EXPLICIT OFFLINE DEMO PREVIEW */}
        {isOfflineDemoActive && (
          <div
            data-testid="offline-demo-banner"
            style={{
              background: '#ECEFF1',
              border: '1.5px solid #607D8B',
              color: '#263238',
              padding: '0.7rem 0.85rem',
              borderRadius: '10px',
              marginBottom: '0.8rem',
            }}
          >
            <strong style={{ fontSize: '0.82rem', display: 'block' }}>{t('offlineDemoBannerTitle')}</strong>
            <p style={{ margin: '0.2rem 0 0.5rem 0', fontSize: '0.72rem' }}>{t('offlineDemoBannerDesc')}</p>
            <button
              type="button"
              onClick={disableOfflineDemo}
              style={{
                background: '#1B5E20',
                color: '#FFF',
                border: 'none',
                padding: '0.35rem 0.7rem',
                borderRadius: '6px',
                fontSize: '0.74rem',
                fontWeight: 700,
                cursor: 'pointer'
              }}
            >
              {t('exitOfflineDemoButton')}
            </button>
          </div>
        )}

        {/* API STATE BANNER: ERROR */}
        {recommendationError && !isOfflineDemoActive && (
          <div
            data-testid="recommendation-error-banner"
            style={{
              background: '#FFEBEE',
              border: '1.5px solid #E57373',
              color: '#B71C1C',
              padding: '0.85rem',
              borderRadius: '12px',
              marginBottom: '0.9rem',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: '0.45rem', marginBottom: '0.3rem' }}>
              <AlertCircle size={18} />
              <strong style={{ fontSize: '0.86rem' }}>{t('apiErrorTitle')}</strong>
            </div>
            <p style={{ margin: '0 0 0.6rem 0', fontSize: '0.74rem', color: '#7F0000' }}>
              {t('apiErrorDesc')} ({recommendationError})
            </p>
            <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
              <button
                type="button"
                onClick={() => refreshRecommendations()}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: '0.3rem',
                  background: '#C62828',
                  color: '#FFF',
                  border: 'none',
                  padding: '0.45rem 0.85rem',
                  borderRadius: '8px',
                  fontSize: '0.76rem',
                  fontWeight: 700,
                  cursor: 'pointer'
                }}
              >
                <RefreshCw size={14} />
                <span>{t('retryButton')}</span>
              </button>
              <button
                type="button"
                onClick={enableOfflineDemo}
                style={{
                  background: '#FFF',
                  color: '#455A64',
                  border: '1px solid #B0BEC5',
                  padding: '0.45rem 0.85rem',
                  borderRadius: '8px',
                  fontSize: '0.76rem',
                  fontWeight: 600,
                  cursor: 'pointer'
                }}
              >
                {t('viewOfflineDemoButton')}
              </button>
            </div>
          </div>
        )}

        {/* API STATE BANNER: LOADING */}
        {loadingRecommendations && (
          <div
            data-testid="loading-banner"
            style={{
              fontSize: '0.78rem',
              color: '#1B5E20',
              textAlign: 'center',
              padding: '0.55rem',
              marginBottom: '0.75rem',
              background: '#E8F5E9',
              border: '1px solid #A5D6A7',
              borderRadius: '8px',
              fontWeight: 600
            }}
          >
            {t('loadingRecs')}
          </div>
        )}

        {/* Regional Soil & Climate Provenance Summary */}
        {(topLevelSoilSource || topLevelClimateSources) && !isOfflineDemoActive && (
          <div style={{
            background: '#F5F7FA',
            border: '1px solid #CFD8DC',
            borderRadius: '8px',
            padding: '0.45rem 0.7rem',
            marginBottom: '0.8rem',
            fontSize: '0.68rem',
            color: '#455A64',
            display: 'flex',
            flexWrap: 'wrap',
            gap: '0.5rem'
          }}>
            {topLevelSoilSource && (
              <span>
                <strong>{t('soilSourceLabel')}:</strong> {topLevelSoilSource}
                {backendMeta?.regionalSoilDate ? ` (${backendMeta.regionalSoilDate})` : ''}
              </span>
            )}
            {topLevelClimateSources && (
              <span>
                <strong>{t('climateSourceLabel')}:</strong> {topLevelClimateSources}
              </span>
            )}
          </div>
        )}

        {/* =========================================================
            SMART SOIL LAB MODE BANNER & SOIL HEALTH GAP ANALYSIS CARD
           ========================================================= */}
        {isSoilLabMode && soilHealthGap && (
          <div style={{ marginBottom: '1.2rem' }}>
            {/* Mode Indicator Pill Bar */}
            <div
              style={{
                background: 'linear-gradient(135deg, #004D40 0%, #00796B 100%)',
                color: '#FFFFFF',
                borderRadius: '12px',
                padding: '0.7rem 0.9rem',
                boxShadow: '0 4px 12px rgba(0, 77, 64, 0.15)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                cursor: 'pointer'
              }}
              onClick={() => setShowGapAnalysis(!showGapAnalysis)}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                <div style={{ background: 'rgba(255,255,255,0.2)', padding: '0.3rem', borderRadius: '50%' }}>
                  <FlaskConical size={18} color="#FFF" />
                </div>
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
                    <strong style={{ fontSize: '0.88rem' }}>{t('activeModeSoilLab')}</strong>
                    <span style={{ fontSize: '0.65rem', background: '#E0F2F1', color: '#004D40', padding: '0.1rem 0.35rem', borderRadius: '4px', fontWeight: 700 }}>
                      ICAR / SHC
                    </span>
                  </div>
                  <p style={{ margin: 0, fontSize: '0.72rem', opacity: 0.9 }}>
                    {lang === 'mr' ? 'माती परीक्षणानुसार पिकांची अचूक जुळणी व सुधारणा सल्ला' : 'Precision crop match & nutrient gap analysis'}
                  </p>
                </div>
              </div>

              <div style={{ display: 'flex', alignItems: 'center', gap: '0.3rem', fontSize: '0.75rem', fontWeight: 600 }}>
                <span>{showGapAnalysis ? t('hideSoilGapAnalysis') : t('viewSoilGapAnalysis')}</span>
                {showGapAnalysis ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
              </div>
            </div>

            {/* Collapsible Soil Health Gap Analysis Card */}
            {showGapAnalysis && (
              <div
                style={{
                  background: '#FFFFFF',
                  borderRadius: '12px',
                  border: '1.5px solid #80CBC4',
                  marginTop: '0.5rem',
                  padding: '0.85rem',
                  boxShadow: '0 2px 8px rgba(0,0,0,0.05)'
                }}
              >
                {/* Header with Health Score */}
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', borderBottom: '1px solid #ECEFF1', paddingBottom: '0.6rem', marginBottom: '0.7rem' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
                    <Activity size={18} color="#00695C" />
                    <strong style={{ fontSize: '0.9rem', color: '#004D40' }}>{t('soilHealthGapTitle')}</strong>
                  </div>
                  <div style={{
                    fontSize: '0.75rem',
                    fontWeight: 700,
                    padding: '0.2rem 0.5rem',
                    borderRadius: '20px',
                    color: soilHealthGap.badgeColor,
                    background: soilHealthGap.badgeBg,
                    border: `1px solid ${soilHealthGap.badgeColor}`
                  }}>
                    {soilHealthGap.healthScore}% • {lang === 'mr' ? soilHealthGap.healthStatus_mr : soilHealthGap.healthStatus_en}
                  </div>
                </div>

                {/* 6-Parameters Diagnostic Grid */}
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0.5rem' }}>
                  {Object.entries(soilHealthGap.params).map(([key, item]) => {
                    const statusColor = !item.measured ? '#546E7A' : item.status === 'good' ? '#1B5E20' : item.status === 'warning' ? '#E65100' : '#C62828';
                    const statusBg = !item.measured ? '#ECEFF1' : item.status === 'good' ? '#E8F5E9' : item.status === 'warning' ? '#FFF3E0' : '#FFEBEE';
                    const unitStr = key === 'ph' ? '' : key === 'ec' ? 'dS/m' : key === 'organicCarbon' ? '%' : 'kg/ha';
                    return (
                      <div
                        key={key}
                        style={{
                          background: '#F9FAF9',
                          border: `1px solid ${item.status === 'danger' ? '#EF9A9A' : '#E0E0E0'}`,
                          borderRadius: '8px',
                          padding: '0.5rem'
                        }}
                      >
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.2rem' }}>
                          <span style={{ fontSize: '0.72rem', fontWeight: 700, color: '#333' }}>
                            {key.toUpperCase()}
                          </span>
                          <span style={{
                            fontSize: '0.65rem',
                            fontWeight: 700,
                            padding: '0.1rem 0.35rem',
                            borderRadius: '4px',
                            color: statusColor,
                            background: statusBg
                          }}>
                            {item.measured && item.value !== null ? `${item.value} ${unitStr}`.trim() : t('notMeasuredLabel')}
                          </span>
                        </div>
                        <p style={{ margin: 0, fontSize: '0.68rem', color: statusColor, fontWeight: 600 }}>
                          {lang === 'mr' ? item.label_mr : item.label_en}
                        </p>
                        <p style={{ margin: '0.2rem 0 0 0', fontSize: '0.65rem', color: '#555', lineHeight: 1.2 }}>
                          {lang === 'mr' ? item.gap_mr : item.gap_en}
                        </p>
                      </div>
                    );
                  })}
                </div>

                {/* Corrective Action Summary Box */}
                <div style={{ marginTop: '0.7rem', padding: '0.6rem', background: '#F1F8E9', borderRadius: '8px', border: '1px solid #C5E1A5' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '0.3rem', marginBottom: '0.3rem' }}>
                    <ShieldCheck size={16} color="#2E7D32" />
                    <strong style={{ fontSize: '0.75rem', color: '#1B5E20' }}>
                      {lang === 'mr' ? 'शास्त्रोक्त माती सुधारणा सल्ला (Corrective Advisory):' : 'Soil Amendment Guidance:'}
                    </strong>
                  </div>
                  <ul style={{ margin: 0, paddingLeft: '1.1rem', fontSize: '0.68rem', color: '#33691E', lineHeight: 1.35 }}>
                    {Object.entries(soilHealthGap.params)
                      .filter(([, p]) => p.measured && p.status !== 'good')
                      .map(([key, p]) => (
                        <li key={key}>{lang === 'mr' ? p.advisory_mr : p.advisory_en}</li>
                      ))}
                    {soilHealthGap.healthScore >= 80 && (
                      <li>{lang === 'mr' ? 'मातीतील मूलद्रव्ये समाधानकारक आहेत; सेंद्रिय खतांचा नियमित वापर कायम ठेवा.' : 'Soil elements are well balanced; maintain organic recycling.'}</li>
                    )}
                  </ul>
                </div>
              </div>
            )}
          </div>
        )}

        {/* API STATE BANNER: INSUFFICIENT DATA */}
        {recommendationState.isInsufficientData && (
          <div
            data-testid="insufficient-data-banner"
            style={{
              background: '#ECEFF1',
              border: '1.5px solid #90A4AE',
              color: '#37474F',
              padding: '0.85rem',
              borderRadius: '12px',
              marginBottom: '0.9rem'
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: '0.45rem', marginBottom: '0.25rem' }}>
              <Info size={18} color="#455A64" />
              <strong style={{ fontSize: '0.85rem' }}>{t('insufficientBannerTitle')}</strong>
            </div>
            <p style={{ margin: 0, fontSize: '0.74rem' }}>{t('insufficientBannerDesc')}</p>
          </div>
        )}

        {/* =========================================================
            CONFIRMED SUITABLE CROPS LIST
           ========================================================= */}
        {crops.length > 0 && displayedConfirmedCrops.length === 0 && !recommendationState.isInsufficientData && (
          <div style={{ textAlign: 'center', padding: '1.5rem 1rem', color: '#666', background: '#FAFAFA', borderRadius: '12px', border: '1px solid #E0E0E0' }}>
            <p style={{ margin: 0 }}>{t('noCropsInTab')}</p>
            {activeCategory !== 'all' && (
              <button
                type="button"
                className="btn-primary-large"
                style={{ marginTop: '0.9rem', width: 'auto', padding: '0.55rem 1.2rem' }}
                onClick={() => setActiveCategory('all')}
              >
                {t('tabAllPicks')}
              </button>
            )}
          </div>
        )}

        {displayedConfirmedCrops.length > 0 && (
          <>
            <p style={{ fontSize: '0.7rem', color: '#455A64', margin: '0 0 0.5rem 0' }}>
              {t('confirmedOnlyNote')}
            </p>
            <div className="ranked-crops-list">
              {displayedConfirmedCrops.map((crop, index) => renderCropCard(crop, index, 'confirmed'))}
            </div>
          </>
        )}

        {/* =========================================================
            INSUFFICIENT DATA CROPS (SEPARATE PROVISIONAL SECTION)
           ========================================================= */}
        {displayedInsufficientCrops.length > 0 && (
          <div style={{ marginTop: '1.2rem' }}>
            <button
              type="button"
              onClick={() => setShowInsufficient((prev) => !prev)}
              style={{
                width: '100%',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                padding: '0.65rem 0.85rem',
                borderRadius: '10px',
                border: '1px solid #B0BEC5',
                background: '#ECEFF1',
                color: '#37474F',
                cursor: 'pointer',
                fontWeight: 700,
                fontSize: '0.82rem'
              }}
            >
              <span>{t('sectionInsufficientTitle')} ({displayedInsufficientCrops.length})</span>
              <span>{(showInsufficient || recommendationState.isInsufficientData) ? t('hideSections') : t('showMoreSections')}</span>
            </button>
            {(showInsufficient || recommendationState.isInsufficientData) && (
              <div style={{ marginTop: '0.6rem' }}>
                <p style={{ fontSize: '0.72rem', color: '#546E7A', margin: '0 0 0.5rem 0' }}>
                  {t('sectionInsufficientSub')}
                </p>
                <div className="ranked-crops-list">
                  {displayedInsufficientCrops.map((crop, index) => renderCropCard(crop, index, 'insufficient'))}
                </div>
              </div>
            )}
          </div>
        )}

        {/* =========================================================
            UNSUITABLE CROPS (SEPARATE CONFLICT SECTION)
           ========================================================= */}
        {displayedUnsuitableCrops.length > 0 && (
          <div style={{ marginTop: '1rem' }}>
            <button
              type="button"
              onClick={() => setShowUnsuitable((prev) => !prev)}
              style={{
                width: '100%',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                padding: '0.65rem 0.85rem',
                borderRadius: '10px',
                border: '1px solid #EF9A9A',
                background: '#FFEBEE',
                color: '#B3261E',
                cursor: 'pointer',
                fontWeight: 700,
                fontSize: '0.82rem'
              }}
            >
              <span>{t('sectionUnsuitableTitle')} ({displayedUnsuitableCrops.length})</span>
              <span>{showUnsuitable ? t('hideSections') : t('showMoreSections')}</span>
            </button>
            {showUnsuitable && (
              <div style={{ marginTop: '0.6rem' }}>
                <p style={{ fontSize: '0.72rem', color: '#B3261E', margin: '0 0 0.5rem 0' }}>
                  {t('sectionUnsuitableSub')}
                </p>
                <div className="ranked-crops-list">
                  {displayedUnsuitableCrops.map((crop, index) => renderCropCard(crop, index, 'unsuitable'))}
                </div>
              </div>
            )}
          </div>
        )}

        {/* View Comparison Button */}
        {confirmedCrops.length > 0 && (
          <div className="comparison-cta-box" style={{ marginTop: '1.2rem' }}>
            <button
              type="button"
              className="btn-outline-compare"
              onClick={() => navigate('/compare')}
            >
              <BarChart2 size={20} color="#1B5E20" />
              <span>{t('viewAllComparison')}</span>
            </button>
          </div>
        )}
      </main>
    </div>
  );
}
