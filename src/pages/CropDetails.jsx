import React, { useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useFarm } from '../context/FarmContext';
import {
  deriveCropEconomics,
  extractSoilProvenance,
  formatCriticalConstraint,
  formatMissingFactor,
  formatScoreValue,
  getStatusMeta,
} from '../utils/recommendationState';
import {
  ChevronLeft,
  Bookmark,
  Calendar,
  Clock,
  TrendingUp,
  Boxes,
  IndianRupee,
  Volume2,
  VolumeX,
  FileText,
  CheckCircle2,
  AlertCircle,
  FlaskConical,
  Activity,
  RefreshCw,
} from 'lucide-react';

export default function CropDetails() {
  const { name } = useParams();
  const navigate = useNavigate();
  const {
    lang,
    t,
    crops,
    catalogCrops,
    landArea,
    landUnit,
    normalizedAcres,
    districtName,
    bookmarks,
    toggleBookmark,
    speakText,
    stopAudio,
    isPlayingAudio,
    recommendationError,
    recommendationState,
    isOfflineDemoActive,
    refreshRecommendations,
    backendMeta,
    soilLabData,
  } = useFarm();

  const [activeTab, setActiveTab] = useState('general'); // 'general' | 'technical' | 'economics'

  const crop = crops.find(c => c.id === name) || catalogCrops.find(c => c.id === name) || catalogCrops[0];
  const isInsufficient = crop.recommendation_status === 'insufficient_data';
  const isUnsuitable = crop.recommendation_status === 'unsuitable' || Boolean(crop.notSuitable);
  const statusMeta = getStatusMeta(crop, t);
  const soilProv = extractSoilProvenance(crop, backendMeta, t);
  const econ = deriveCropEconomics(crop, normalizedAcres);
  const cropName = lang === 'mr' ? crop.name_mr : crop.name_en;
  const isBookmarked = bookmarks.includes(crop.id);

  const fmtCurrencyRange = (minVal, maxVal) => {
    if (minVal === null || minVal === undefined || maxVal === null || maxVal === undefined) {
      return t('unavailableLabel');
    }
    return `₹ ${Number(minVal).toLocaleString()} - ${Number(maxVal).toLocaleString()}`;
  };

  const getPriceBasisLabel = () => {
    const srcLabel = lang === 'mr' ? crop.marketInfo?.sourceLabel_mr : crop.marketInfo?.sourceLabel_en;
    if (econ.priceSourceKind === 'apmc') return srcLabel || t('provenanceCachedDb');
    if (econ.priceSourceKind === 'division_apmc') return srcLabel || t('provenanceDivisionApmc');
    if (econ.priceSourceKind === 'msp') return srcLabel || t('provenanceMsp');
    if (econ.priceSourceKind === 'frp') return srcLabel || t('provenanceFrp');
    if (econ.priceSourceKind === 'state_benchmark') return srcLabel || t('provenanceStateBenchmark');
    if (econ.priceSourceKind === 'baseline') return t('indicativeBaselineLabel');
    return t('unavailableLabel');
  };

  const getUnitName = () => {
    if (landUnit === 'guntha') return t('unitGuntha');
    if (landUnit === 'hectare') return t('unitHectare');
    return t('unitAcre');
  };

  const handleAudio = () => {
    if (isPlayingAudio) {
      stopAudio();
    } else {
      const speech = lang === 'mr' ? crop.audioText_mr : crop.advice_en;
      speakText(speech);
    }
  };

  return (
    <div className="mobile-screen crop-details-screen">
      {/* Top Navbar */}
      <div className="screen-header-bar">
        <button type="button" className="back-btn" onClick={() => navigate(-1)}>
          <ChevronLeft size={24} />
        </button>
        <h2 className="screen-header-title">{cropName}</h2>
        <button
          type="button"
          className="bookmark-btn"
          onClick={() => toggleBookmark(crop.id)}
        >
          <Bookmark
            size={22}
            color={isBookmarked ? '#1B5E20' : '#666'}
            fill={isBookmarked ? '#1B5E20' : 'none'}
          />
        </button>
      </div>

      <main className="screen-content pad-body">
        {/* API / Stale / Fallback Banners */}
        {recommendationState.isStaleResults && (
          <div style={{ background: '#FFF8E1', border: '1.5px solid #FFB300', color: '#8D4E00', padding: '0.6rem 0.75rem', borderRadius: '10px', marginBottom: '0.75rem', fontSize: '0.74rem' }}>
            <strong style={{ display: 'block' }}>{t('staleResultsTitle')}</strong>
            <span>{t('staleResultsDesc')}</span>
          </div>
        )}

        {(crop.isStaticCatalogFallback || isOfflineDemoActive) && (
          <div style={{ background: '#ECEFF1', border: '1px solid #B0BEC5', color: '#37474F', padding: '0.6rem 0.75rem', borderRadius: '10px', marginBottom: '0.75rem', fontSize: '0.74rem', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem' }}>
            <div>
              <strong style={{ display: 'block' }}>{t('offlineDemoBannerTitle')}</strong>
              <span>{recommendationError ? `${t('apiErrorDesc')} (${recommendationError})` : t('offlineDemoBannerDesc')}</span>
            </div>
            <button
              type="button"
              onClick={() => refreshRecommendations()}
              style={{ display: 'flex', alignItems: 'center', gap: '0.25rem', background: '#1B5E20', color: '#FFF', border: 'none', borderRadius: '6px', padding: '0.35rem 0.6rem', fontSize: '0.72rem', fontWeight: 700, cursor: 'pointer', flexShrink: 0 }}
            >
              <RefreshCw size={12} />
              <span>{t('retryButton')}</span>
            </button>
          </div>
        )}

        {/* Hero Crop Banner */}
        <div className="crop-hero-card">
          <img
            src={crop.image}
            alt={cropName}
            className="crop-hero-img"
            onError={(e) => {
              e.target.style.display = 'none';
            }}
          />
          <div className="crop-hero-overlay">
            <div className="hero-badge-pill" style={{
              background: isInsufficient ? '#455A64' : crop.isGISpecialty ? '#00695C' : undefined
            }}>
              <span className="hero-badge-pct">
                {isInsufficient
                  ? formatScoreValue(crop.provisional_score)
                  : formatScoreValue(crop.score)}
              </span>
              <span className="hero-badge-text">
                {isInsufficient
                  ? t('provisionalScoreLabel')
                  : crop.isGISpecialty
                    ? t('badgeGISpecialty')
                    : t('suitabilityScore')}
                {crop.data_coverage_percent ? ` • ${crop.data_coverage_percent}%` : ''}
              </span>
            </div>
          </div>
        </div>

        {/* Regional Specialty Banner */}
        {crop.isGISpecialty && (
          <div className="guidance-banner" style={{ marginTop: '0.8rem', background: '#E0F2F1', borderColor: '#80CBC4' }}>
            <CheckCircle2 size={20} color="#00695C" />
            <p className="guidance-text" style={{ color: '#004D40' }}>
              <strong>{cropName}</strong> {lang === 'mr' ? `हे ${districtName} परिसरातील प्रसिद्ध व सर्वोत्तम उत्पन्न देणारे पीक आहे.` : `is a premier regional specialty of ${districtName}.`}
            </p>
          </div>
        )}

        {/* Insufficient data warning */}
        {isInsufficient && (
          <div className="warning-banner" style={{ marginTop: '1rem', background: '#ECEFF1', borderColor: '#90A4AE', color: '#37474F' }}>
            <AlertCircle size={22} color="#455A64" />
            <div>
              <strong className="warning-title" style={{ color: '#263238' }}>{t('statusInsufficientData')}</strong>
              <p className="warning-text" style={{ color: '#455A64' }}>
                {t('insufficientBannerDesc')}
              </p>
            </div>
          </div>
        )}

        {/* Not-suitable warning for low-fit regions */}
        {isUnsuitable && !isInsufficient && (
          <div className="warning-banner" style={{ marginTop: '1rem' }}>
            <AlertCircle size={22} color="#B3261E" />
            <div>
              <strong className="warning-title">{t('notSuitableTitle')}</strong>
              <p className="warning-text">
                {t('notSuitableText', { crop: cropName, district: districtName, rank: crop.rank || '—' })}
              </p>
            </div>
          </div>
        )}

        {/* 3 Navigation Tabs */}
        <div className="tabs-bar">
          <button
            type="button"
            className={`tab-item ${activeTab === 'general' ? 'active' : ''}`}
            onClick={() => setActiveTab('general')}
          >
            {t('tabGeneral')}
          </button>
          <button
            type="button"
            className={`tab-item ${activeTab === 'technical' ? 'active' : ''}`}
            onClick={() => setActiveTab('technical')}
          >
            {t('tabTechnical')}
          </button>
          <button
            type="button"
            className={`tab-item ${activeTab === 'economics' ? 'active' : ''}`}
            onClick={() => setActiveTab('economics')}
          >
            {t('tabCostProfit')}
          </button>
        </div>

        {/* TAB 1: General & Economics Summary */}
        {activeTab === 'general' && (
          <div className="tab-content-area">
            {/* Acre Estimates Section */}
            <div className="info-box-card">
              <h4 className="info-box-title">
                {lang === 'mr' ? `${landArea} ${getUnitName()} जमिनीसाठी अंदाजे उत्पादन` : `Estimated Yield for ${landArea} ${getUnitName()}`}
              </h4>

              <div className="key-value-list">
                <div className="kv-row">
                  <div className="kv-label-group">
                    <Calendar size={18} color="#1B5E20" />
                    <span>{t('sowingTime')}</span>
                  </div>
                  <strong className="kv-value">
                    {lang === 'mr' ? crop.sowingPeriod_mr : crop.sowingPeriod_en}
                  </strong>
                </div>

                <div className="kv-row">
                  <div className="kv-label-group">
                    <Clock size={18} color="#1B5E20" />
                    <span>{t('harvestTime')}</span>
                  </div>
                  <strong className="kv-value">
                    {lang === 'mr' ? crop.harvestPeriod_mr : crop.harvestPeriod_en}
                  </strong>
                </div>

                <div className="kv-row">
                  <div className="kv-label-group">
                    <TrendingUp size={18} color="#1B5E20" />
                    <span>{t('approxYield')} ({t('perAcre')})</span>
                  </div>
                  <strong className="kv-value">
                    {crop.yieldPerAcreMin} - {crop.yieldPerAcreMax}{' '}
                    {lang === 'mr' ? crop.yieldUnit_mr : crop.yieldUnit_en}
                  </strong>
                </div>

                <div className="kv-row">
                  <div className="kv-label-group">
                    <Boxes size={18} color="#1B5E20" />
                    <span>{lang === 'mr' ? `एकूण उत्पादन (${landArea} ${getUnitName()})` : `Total Yield (${landArea} ${getUnitName()})`}</span>
                  </div>
                  <strong className="kv-value">
                    {econ.areaYieldMin !== null && econ.areaYieldMax !== null
                      ? `${econ.areaYieldMin} - ${econ.areaYieldMax} ${t('quintals')}`
                      : t('unavailableLabel')}
                  </strong>
                </div>
              </div>
            </div>

            {/* Agronomic Suitability vs Economic Potential Summary */}
            <div className="info-box-card" style={{ marginTop: '1rem', background: '#F8FBF8' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.5rem', gap: '0.4rem', flexWrap: 'wrap' }}>
                <h4 className="info-box-title" style={{ margin: 0 }}>{lang === 'mr' ? 'योग्यता आणि आर्थिक क्षमता (स्वतंत्र मूल्यमापन)' : 'Agronomic Suitability vs Economic Potential'}</h4>
                <span style={{ fontSize: '0.68rem', fontWeight: 700, padding: '0.15rem 0.45rem', borderRadius: '6px', color: statusMeta.color, background: statusMeta.bg, border: `1px solid ${statusMeta.border}` }}>
                  {statusMeta.label}
                </span>
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0.6rem' }}>
                <div style={{ padding: '0.6rem', borderRadius: '8px', background: '#E8F5E9', border: '1px solid #A5D6A7' }}>
                  <div style={{ fontSize: '0.7rem', color: '#1B5E20', fontWeight: 700 }}>{t('agronomicSuitabilityLabel')}</div>
                  <div style={{ fontSize: '1.15rem', fontWeight: 800, color: '#1B5E20', marginTop: '0.2rem' }}>
                    {formatScoreValue(crop.agronomic_score ?? crop.score)}
                  </div>
                </div>
                <div style={{ padding: '0.6rem', borderRadius: '8px', background: '#F3E5F5', border: '1px solid #CE93D8' }}>
                  <div style={{ fontSize: '0.7rem', color: '#4A148C', fontWeight: 700 }}>{t('economicPotentialLabel')}</div>
                  <div style={{ fontSize: '1.15rem', fontWeight: 800, color: '#4A148C', marginTop: '0.2rem' }}>
                    {crop.economic_score !== null && crop.economic_score !== undefined
                      ? `${formatScoreValue(crop.economic_score)}${crop.economic_potential?.isIndicativeEstimate ? ` (${lang === 'mr' ? 'अंदाज' : 'Est.'})` : ''}`
                      : t('unavailableLabel')}
                  </div>
                </div>
              </div>

              {/* Critical Constraints, Reasons, Missing Data & Soil Provenance */}
              {Array.isArray(crop.critical_constraints) && crop.critical_constraints.length > 0 && (
                <div style={{ marginTop: '0.65rem', padding: '0.55rem', background: '#FFEBEE', border: '1px solid #EF9A9A', borderRadius: '8px' }}>
                  <strong style={{ fontSize: '0.74rem', color: '#B3261E' }}>{t('criticalConstraintsLabel')}:</strong>
                  <ul style={{ margin: '0.25rem 0 0 0', paddingLeft: '1.1rem', fontSize: '0.72rem', color: '#7F0000' }}>
                    {crop.critical_constraints.map((c, idx) => (
                      <li key={idx}>{formatCriticalConstraint(c, lang)}</li>
                    ))}
                  </ul>
                </div>
              )}

              {((lang === 'mr' ? crop.reasons_mr : crop.reasons)?.length > 0) && (
                <div style={{ marginTop: '0.6rem', fontSize: '0.74rem', color: '#37474F' }}>
                  <strong>{t('reasonsLabel')}:</strong>
                  <ul style={{ margin: '0.25rem 0 0 0', paddingLeft: '1.1rem' }}>
                    {(lang === 'mr' ? crop.reasons_mr : crop.reasons).map((r, idx) => (
                      <li key={idx}>{r}</li>
                    ))}
                  </ul>
                </div>
              )}

              <div style={{ marginTop: '0.55rem', fontSize: '0.7rem', color: '#546E7A', display: 'flex', flexDirection: 'column', gap: '0.2rem' }}>
                <div>
                  <strong>{t('soilSourceLabel')}:</strong> {soilProv.sourceLabel}
                  {soilProv.date ? ` (${soilProv.date})` : ''}
                </div>
                {Array.isArray(crop.missing_data) && crop.missing_data.length > 0 && (
                  <div>
                    <strong>{t('missingDataLabel')}:</strong> {crop.missing_data.map((m) => formatMissingFactor(m, t)).join(', ')}
                  </div>
                )}
              </div>
            </div>

            {/* Economics & Cost Breakdown Section */}
            <div className="info-box-card" style={{ marginTop: '1rem' }}>
              <h4 className="info-box-title">
                {lang === 'mr' ? `${landArea} ${getUnitName()} जमिनीसाठी अंदाजे खर्च व उत्पन्न` : `Estimated Economics for ${landArea} ${getUnitName()}`}
              </h4>

              <div className="key-value-list">
                <div className="kv-row">
                  <span>{t('sowingCost')}</span>
                  <span className="kv-cost">
                    {econ.sowingArea.available
                      ? fmtCurrencyRange(econ.sowingArea.min, econ.sowingArea.max)
                      : t('notRecordedLabel')}
                  </span>
                </div>

                <div className="kv-row">
                  <span>{t('maintenanceCost')}</span>
                  <span className="kv-cost">
                    {econ.maintArea.available
                      ? fmtCurrencyRange(econ.maintArea.min, econ.maintArea.max)
                      : t('notRecordedLabel')}
                  </span>
                </div>

                <div className="kv-row divider-row">
                  <strong>{t('totalCost')}</strong>
                  <strong className="kv-cost-total">
                    {fmtCurrencyRange(econ.areaCostMin, econ.areaCostMax)}
                  </strong>
                </div>

                <div className="kv-row">
                  <span>{t('approxRevenue')}</span>
                  <span className="kv-revenue">
                    {fmtCurrencyRange(econ.areaRevenueMin, econ.areaRevenueMax)}
                  </span>
                </div>

                {crop.mspPrice !== null && crop.mspPrice !== undefined ? (
                  <div className="kv-row">
                    <span>{t('mspGovt')} ({t('provenanceMsp')})</span>
                    <strong>
                      ₹ {crop.mspPrice.toLocaleString()} / {t('quintals')}
                    </strong>
                  </div>
                ) : econ.referencePrice !== null ? (
                  <div className="kv-row">
                    <span>{t('priceUsedLabel')}</span>
                    <strong style={{ textAlign: 'right', maxWidth: '60%' }}>
                      ₹ {Math.round(econ.referencePrice).toLocaleString()} • {getPriceBasisLabel()}
                    </strong>
                  </div>
                ) : null}

                <div className="kv-row">
                  <span>{t('peakArrivals')}</span>
                  <strong>
                    {lang === 'mr' ? crop.peakArrival_mr : crop.peakArrival_en}
                  </strong>
                </div>
              </div>

              <p style={{ marginTop: '0.5rem', fontSize: '0.68rem', color: '#546E7A', lineHeight: 1.35 }}>
                {t('measuredVsEstimatedNote')}. {econ.itemizedNote}
              </p>

              {/* Profit Highlight Box */}
              <div className="profit-highlight-card" style={{ marginTop: '0.8rem' }}>
                <span className="profit-label">{lang === 'mr' ? `अंदाजे निव्वळ नफा (${landArea} ${getUnitName()})` : `Estimated Net Profit (${landArea} ${getUnitName()})`}</span>
                <span className="profit-amount">
                  {fmtCurrencyRange(econ.areaProfitMin, econ.areaProfitMax)}
                </span>
              </div>

              <button
                type="button"
                onClick={() => setActiveTab('economics')}
                style={{
                  marginTop: '0.75rem',
                  width: '100%',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: '0.4rem',
                  padding: '0.6rem 0.75rem',
                  borderRadius: '10px',
                  border: '1px solid #A5D6A7',
                  background: '#E8F5E9',
                  color: '#1B5E20',
                  fontWeight: 700,
                  fontSize: '0.8rem',
                  cursor: 'pointer',
                }}
              >
                <IndianRupee size={16} />
                <span>{t('viewFullCostProfitBtn')}</span>
              </button>
            </div>

            {/* 3 Profitability Scenarios */}
            {econ.scenarios?.available && (
              <div className="info-box-card" style={{ marginTop: '1rem' }}>
                <h4 className="info-box-title">{t('profitScenariosTitle')}</h4>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr', gap: '0.5rem' }}>
                  {[
                    { key: 'conservative', title: t('scenarioConservative'), bg: '#FFF8E1', border: '#FFE082', color: '#E65100' },
                    { key: 'average', title: t('scenarioAverage'), bg: '#E8F5E9', border: '#A5D6A7', color: '#1B5E20' },
                    { key: 'optimistic', title: t('scenarioOptimistic'), bg: '#E3F2FD', border: '#90CAF9', color: '#1565C0' },
                  ].map((item) => {
                    const sc = econ.scenarios[item.key];
                    if (!sc) return null;
                    return (
                      <div key={item.key} style={{ background: item.bg, border: `1px solid ${item.border}`, borderRadius: '8px', padding: '0.6rem 0.75rem' }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.25rem' }}>
                          <strong style={{ fontSize: '0.8rem', color: item.color }}>{item.title}</strong>
                          <span style={{ fontSize: '0.72rem', fontWeight: 700, color: item.color }}>
                            {t('scenarioRoiLabel')}: {sc.roiPercent}%
                          </span>
                        </div>
                        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.74rem', color: '#37474F' }}>
                          <span>{t('scenarioPriceLabel')}: ₹{sc.pricePerQuintal?.toLocaleString()}</span>
                          <span>{t('scenarioProfitLabel')}: <strong>₹{sc.areaNetProfit?.toLocaleString()}</strong></span>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        )}

        {/* TAB 2: Technical Agronomy & Tips (Screen 7 View) */}
        {activeTab === 'technical' && (
          <div className="tab-content-area">
            <div className="info-box-card">
              <h4 className="info-box-title">
                {cropName} - {t('tabTechnical')}
              </h4>

              <div className="key-value-list">
                <div className="kv-row">
                  <span className="tech-prop">{t('soilTypeReq')}</span>
                  <strong className="tech-val">
                    {lang === 'mr' ? crop.agronomy.soilType_mr : crop.agronomy.soilType_en}
                  </strong>
                </div>

                <div className="kv-row">
                  <span className="tech-prop">{t('rainfallReq')}</span>
                  <strong className="tech-val">
                    {lang === 'mr' ? crop.agronomy.rainfall_mr : crop.agronomy.rainfall_en}
                  </strong>
                </div>

                <div className="kv-row">
                  <span className="tech-prop">{t('tempReq')}</span>
                  <strong className="tech-val">
                    {lang === 'mr' ? crop.agronomy.temp_mr : crop.agronomy.temp_en}
                  </strong>
                </div>

                <div className="kv-row">
                  <span className="tech-prop">{t('durationReq')}</span>
                  <strong className="tech-val">
                    {lang === 'mr' ? crop.agronomy.duration_mr : crop.agronomy.duration_en}
                  </strong>
                </div>

                <div className="kv-row">
                  <span className="tech-prop">{t('waterReq')}</span>
                  <strong className="tech-val">
                    {lang === 'mr' ? crop.agronomy.waterNeed_mr : crop.agronomy.waterNeed_en}
                  </strong>
                </div>

                <div className="kv-row">
                  <span className="tech-prop">{t('seedRateReq')}</span>
                  <strong className="tech-val">
                    {lang === 'mr' ? crop.agronomy.seedRate_mr : crop.agronomy.seedRate_en}
                  </strong>
                </div>

                <div className="kv-row">
                  <span className="tech-prop">{t('fertilizerReq')}</span>
                  <strong className="tech-val">
                    {lang === 'mr' ? crop.agronomy.fertilizer_mr : crop.agronomy.fertilizer_en}
                  </strong>
                </div>
              </div>
            </div>

                        {/* Smart Soil Lab Diagnostic Card (if lab data available) */}
            {crop.soilLabMatch && (
              <div className="info-box-card" style={{ marginTop: '1rem', border: '1.5px solid #80CBC4', background: '#F2FAF9' }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '0.6rem' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
                    <FlaskConical size={18} color="#00695C" />
                    <h4 className="info-box-title" style={{ margin: 0, color: '#004D40' }}>
                      {lang === 'mr' ? 'शास्त्रोक्त माती जुळणी अहवाल' : 'Scientific Soil Lab Diagnostic'}
                    </h4>
                  </div>
                  <span style={{
                    fontSize: '0.75rem',
                    fontWeight: 700,
                    padding: '0.15rem 0.5rem',
                    borderRadius: '12px',
                    color: crop.soilLabMatch.matchColor,
                    background: crop.soilLabMatch.matchBg,
                    border: `1px solid ${crop.soilLabMatch.matchColor}`
                  }}>
                    {crop.soilLabMatch.soilLabScore}% जुळणी
                  </span>
                </div>

                <div className="key-value-list">
                  <div className="kv-row">
                    <span>{lang === 'mr' ? 'आदर्श सामू (Ideal pH)' : 'Ideal pH Range'}</span>
                    <strong>{crop.soilLabMatch.cropProfile.phOpt[0]} - {crop.soilLabMatch.cropProfile.phOpt[1]} ({lang === 'mr' ? 'तुमचा' : 'Yours'}: {soilLabData?.ph ?? t('notMeasuredLabel')})</strong>
                  </div>
                  <div className="kv-row">
                    <span>{lang === 'mr' ? 'कमाल क्षारता मर्यादा' : 'Max Salinity Limit'}</span>
                    <strong>{crop.soilLabMatch.cropProfile.ecMax} dS/m ({lang === 'mr' ? 'तुमची' : 'Yours'}: {soilLabData?.ec !== null && soilLabData?.ec !== undefined ? `${soilLabData.ec} dS/m` : t('notMeasuredLabel')})</strong>
                  </div>
                  <div className="kv-row">
                    <span>{lang === 'mr' ? 'अन्नद्रव्य भूक' : 'Nutrient Demand'}</span>
                    <strong>
                      {crop.soilLabMatch.cropProfile.isNFixer
                        ? (lang === 'mr' ? 'नत्र फिक्सर (कमी नत्र लागते)' : 'N-Fixer (Low N need)')
                        : `N: ${crop.soilLabMatch.cropProfile.nDemand}, P: ${crop.soilLabMatch.cropProfile.pDemand}, K: ${crop.soilLabMatch.cropProfile.kDemand}`}
                    </strong>
                  </div>
                </div>

                <p style={{ marginTop: '0.6rem', fontSize: '0.75rem', color: '#004D40', lineHeight: 1.35, background: '#E0F2F1', padding: '0.5rem', borderRadius: '6px' }}>
                  💡 {lang === 'mr' ? crop.soilLabMatch.cropProfile.note_mr : crop.soilLabMatch.cropProfile.note_en}
                </p>
              </div>
            )}

            {/* Important Tips */}
            <div className="info-box-card" style={{ marginTop: '1rem' }}>
              <h4 className="info-box-title">{t('keyTips')}</h4>
              <ul className="tips-list">
                {(lang === 'mr' ? crop.agronomy.tips_mr : crop.agronomy.tips_en).map((tip, i) => (
                  <li key={i} className="tip-item">
                    <span className="tip-bullet">•</span>
                    <span>{tip}</span>
                  </li>
                ))}
              </ul>
            </div>
          </div>
        )}

        {/* TAB 3: Combined Estimated Cost, Revenue & Profit */}
        {activeTab === 'economics' && (
          <div className="tab-content-area">
            {/* 1. Overall Cost, Revenue & Profit Highlight Card */}
            <div className="info-box-card">
              <h4 className="info-box-title">{t('profitabilitySummaryTitle')}</h4>

              <div className="profit-highlight-card">
                <span className="profit-label">
                  {lang === 'mr' ? `एकूण अंदाजे निव्वळ नफा (${landArea} ${getUnitName()})` : `Overall Estimated Net Profit (${landArea} ${getUnitName()})`}
                </span>
                <span className="profit-amount">
                  {fmtCurrencyRange(econ.areaProfitMin, econ.areaProfitMax)}
                </span>
                {econ.roiPercent !== null && (
                  <span style={{ fontSize: '0.78rem', fontWeight: 700, color: '#1B5E20', marginTop: '0.25rem' }}>
                    {t('expectedRoiLabel')}: {econ.roiPercent}%
                  </span>
                )}
              </div>

              <div className="key-value-list" style={{ marginTop: '0.85rem' }}>
                <div className="kv-row">
                  <span>{t('totalCost')} ({t('selectedLandLabel')})</span>
                  <strong className="kv-cost-total">{fmtCurrencyRange(econ.areaCostMin, econ.areaCostMax)}</strong>
                </div>
                <div className="kv-row">
                  <span>{t('approxRevenue')}</span>
                  <strong className="kv-revenue">{fmtCurrencyRange(econ.areaRevenueMin, econ.areaRevenueMax)}</strong>
                </div>
                <div className="kv-row">
                  <span>{lang === 'mr' ? 'अंदाजे नफा (प्रति एकर)' : 'Estimated Net Profit (Per Acre)'}</span>
                  <strong>{fmtCurrencyRange(econ.perAcreProfitMin, econ.perAcreProfitMax)}</strong>
                </div>
                <div className="kv-row">
                  <span>{t('priceUsedLabel')}</span>
                  <strong>
                    {econ.referencePrice !== null
                      ? `₹ ${Math.round(econ.referencePrice).toLocaleString()} / ${t('quintals')}`
                      : t('unavailableLabel')}
                  </strong>
                </div>
              </div>
              <p style={{ marginTop: '0.45rem', fontSize: '0.7rem', color: '#546E7A' }}>
                {getPriceBasisLabel()}
              </p>
            </div>

            {/* 2. Detailed Cost Breakdown (Selected Land + Per Acre) */}
            <div className="info-box-card" style={{ marginTop: '1rem' }}>
              <h4 className="info-box-title">
                {lang === 'mr' ? `तपशीलवार खर्च अंदाज (${landArea} ${getUnitName()} विरुद्ध प्रति एकर)` : `Detailed Cost Breakdown (${landArea} ${getUnitName()} vs Per Acre)`}
              </h4>

              <div className="key-value-list">
                <div className="kv-row">
                  <span>{t('sowingCost')} ({landArea} {getUnitName()})</span>
                  <span className="kv-cost">{fmtCurrencyRange(econ.sowingArea.min, econ.sowingArea.max)}</span>
                </div>
                <div className="kv-row">
                  <span>{t('sowingCost')} ({t('perAcreLabel')})</span>
                  <span>{fmtCurrencyRange(econ.sowingPerAcre.min, econ.sowingPerAcre.max)}</span>
                </div>
                <div className="kv-row">
                  <span>{t('maintenanceCost')} ({landArea} {getUnitName()})</span>
                  <span className="kv-cost">{fmtCurrencyRange(econ.maintArea.min, econ.maintArea.max)}</span>
                </div>
                <div className="kv-row">
                  <span>{t('maintenanceCost')} ({t('perAcreLabel')})</span>
                  <span>{fmtCurrencyRange(econ.maintPerAcre.min, econ.maintPerAcre.max)}</span>
                </div>
                <div className="kv-row divider-row">
                  <strong>{t('totalCost')} ({landArea} {getUnitName()})</strong>
                  <strong className="kv-cost-total">{fmtCurrencyRange(econ.areaCostMin, econ.areaCostMax)}</strong>
                </div>
                <div className="kv-row">
                  <strong>{t('totalCost')} ({t('perAcreLabel')})</strong>
                  <strong>{fmtCurrencyRange(econ.totalPerAcre.min, econ.totalPerAcre.max)}</strong>
                </div>
              </div>

              {econ.itemizedNote && (
                <p style={{ marginTop: '0.5rem', fontSize: '0.68rem', color: '#546E7A', lineHeight: 1.35 }}>
                  {econ.itemizedNote}
                </p>
              )}
            </div>

            {/* 3. Yield, MSP & Peak Arrival */}
            <div className="info-box-card" style={{ marginTop: '1rem' }}>
              <h4 className="info-box-title">
                {lang === 'mr' ? 'उत्पादन, हमीभाव (MSP) व आवक काळ' : 'Yield, Govt MSP & Market Arrival'}
              </h4>
              <div className="key-value-list">
                <div className="kv-row">
                  <span>{t('approxYield')} ({t('perAcreLabel')})</span>
                  <strong>{crop.yieldPerAcreMin} - {crop.yieldPerAcreMax} {lang === 'mr' ? crop.yieldUnit_mr : crop.yieldUnit_en}</strong>
                </div>
                <div className="kv-row">
                  <span>{lang === 'mr' ? `एकूण उत्पादन (${landArea} ${getUnitName()})` : `Total Yield (${landArea} ${getUnitName()})`}</span>
                  <strong>
                    {econ.areaYieldMin !== null && econ.areaYieldMax !== null
                      ? `${econ.areaYieldMin} - ${econ.areaYieldMax} ${t('quintals')}`
                      : t('unavailableLabel')}
                  </strong>
                </div>
                {crop.mspPrice !== null && crop.mspPrice !== undefined && (
                  <div className="kv-row">
                    <span>{t('mspGovt')}</span>
                    <strong>₹ {crop.mspPrice.toLocaleString()} / {t('quintals')}</strong>
                  </div>
                )}
                <div className="kv-row">
                  <span>{t('peakArrivals')}</span>
                  <strong>{lang === 'mr' ? crop.peakArrival_mr : crop.peakArrival_en}</strong>
                </div>
              </div>
            </div>

            {/* 4. 3 Profitability Scenarios */}
            {econ.scenarios?.available && (
              <div className="info-box-card" style={{ marginTop: '1rem' }}>
                <h4 className="info-box-title">{t('profitScenariosTitle')}</h4>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr', gap: '0.5rem' }}>
                  {[
                    { key: 'conservative', title: t('scenarioConservative'), bg: '#FFF8E1', border: '#FFE082', color: '#E65100' },
                    { key: 'average', title: t('scenarioAverage'), bg: '#E8F5E9', border: '#A5D6A7', color: '#1B5E20' },
                    { key: 'optimistic', title: t('scenarioOptimistic'), bg: '#E3F2FD', border: '#90CAF9', color: '#1565C0' },
                  ].map((item) => {
                    const sc = econ.scenarios[item.key];
                    if (!sc) return null;
                    return (
                      <div key={item.key} style={{ background: item.bg, border: `1px solid ${item.border}`, borderRadius: '8px', padding: '0.65rem 0.75rem' }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.25rem' }}>
                          <strong style={{ fontSize: '0.82rem', color: item.color }}>{item.title}</strong>
                          <span style={{ fontSize: '0.74rem', fontWeight: 700, color: item.color }}>
                            {t('scenarioRoiLabel')}: {sc.roiPercent}%
                          </span>
                        </div>
                        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.74rem', color: '#37474F', flexWrap: 'wrap', gap: '0.25rem' }}>
                          <span>{t('scenarioPriceLabel')}: ₹{sc.pricePerQuintal?.toLocaleString()}</span>
                          <span>{lang === 'mr' ? 'खर्च' : 'Cost'}: ₹{sc.areaCost?.toLocaleString()}</span>
                          <span>{t('scenarioProfitLabel')}: <strong>₹{sc.areaNetProfit?.toLocaleString()}</strong></span>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {/* 5. Stored APMC Markets (if already returned by recommendation engine) */}
            {Array.isArray(crop.marketInfo?.markets) && crop.marketInfo.markets.length > 0 && (
              <div className="info-box-card" style={{ marginTop: '1rem' }}>
                <h4 className="info-box-title">
                  {t('topMandis')} ({crop.marketInfo?.isRegionalFallback && crop.marketInfo?.fallbackSourceDistrict ? crop.marketInfo.fallbackSourceDistrict : districtName})
                </h4>
                <div className="mandi-market-list">
                  {crop.marketInfo.markets.map((m, idx) => (
                    <div key={idx} className="mandi-market-row">
                      <span>{m.market}</span>
                      <strong>₹ {Number(m.modal).toLocaleString()} / {t('quintals')}</strong>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {/* Bottom Floating Action Buttons */}
        <div className="crop-detail-action-buttons">
          <button
            type="button"
            className={`btn-audio-listen ${isPlayingAudio ? 'playing' : ''}`}
            onClick={handleAudio}
          >
            {isPlayingAudio ? (
              <>
                <VolumeX size={18} color="#1B5E20" />
                <span>{t('stopAudio')}</span>
              </>
            ) : (
              <>
                <Volume2 size={18} color="#1B5E20" />
                <span>{t('listenAudio')}</span>
              </>
            )}
          </button>

          <button
            type="button"
            className="btn-details-primary"
            onClick={() =>
              setActiveTab(
                activeTab === 'general'
                  ? 'technical'
                  : activeTab === 'technical'
                    ? 'economics'
                    : 'general'
              )
            }
          >
            <FileText size={18} color="#FFF" />
            <span>
              {activeTab === 'general'
                ? t('tabTechnical')
                : activeTab === 'technical'
                  ? t('tabCostProfit')
                  : t('tabGeneral')}
            </span>
          </button>
        </div>
      </main>

      </div>
  );
}
