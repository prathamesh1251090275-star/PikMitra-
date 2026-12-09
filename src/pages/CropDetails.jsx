import React, { useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useFarm } from '../context/FarmContext';
import {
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
  Store,
  Search,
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
    district,
    districtName,
    districtMandi,
    fetchMarketHistory,
    bookmarks,
    toggleBookmark,
    speakText,
    stopAudio,
    isPlayingAudio,
    soilLabData,
    recommendationError,
    recommendationState,
    isOfflineDemoActive,
    refreshRecommendations,
    backendMeta,
  } = useFarm();

  const [activeTab, setActiveTab] = useState('general'); // 'general' | 'technical' | 'market'
  const [lookupDate, setLookupDate] = useState('');
  const [dateLookupResult, setDateLookupResult] = useState(null);
  const [dateLookupLoading, setDateLookupLoading] = useState(false);

  const crop = crops.find(c => c.id === name) || catalogCrops.find(c => c.id === name) || catalogCrops[0];
  const isInsufficient = crop.recommendation_status === 'insufficient_data';
  const isUnsuitable = crop.recommendation_status === 'unsuitable' || Boolean(crop.notSuitable);
  const statusMeta = getStatusMeta(crop, t);
  const soilProv = extractSoilProvenance(crop, backendMeta, t);
  const mandi = crop.marketInfo?.avgModal !== null && crop.marketInfo?.avgModal !== undefined
    ? crop.marketInfo
    : districtMandi[crop.id];
  const cropName = lang === 'mr' ? crop.name_mr : crop.name_en;
  const isBookmarked = bookmarks.includes(crop.id);

  const handleDateLookup = async (selectedDate) => {
    setLookupDate(selectedDate);
    if (!selectedDate) {
      setDateLookupResult(null);
      return;
    }
    setDateLookupLoading(true);
    try {
      const res = await fetchMarketHistory({
        targetDistrict: district,
        cropId: crop.id,
        date: selectedDate,
      });
      setDateLookupResult(res);
    } catch (err) {
      setDateLookupResult({ dateStatus: 'error', message: err.message, records: [] });
    } finally {
      setDateLookupLoading(false);
    }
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
            className={`tab-item ${activeTab === 'market' ? 'active' : ''}`}
            onClick={() => setActiveTab('market')}
          >
            {t('tabMarket')}
          </button>
        </div>

        {/* TAB 1: General & Economics (Screen 4 View) */}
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
                    {crop.areaYieldMin} - {crop.areaYieldMax} {t('quintals')}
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
                    {crop.economic_score !== null && crop.economic_score !== undefined ? `${formatScoreValue(crop.economic_score)}` : t('unavailableLabel')}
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
                    {crop.costBreakdown?.scaledForArea?.sowing?.available
                      ? `₹ ${crop.costBreakdown.scaledForArea.sowing.min.toLocaleString()} - ${crop.costBreakdown.scaledForArea.sowing.max.toLocaleString()}`
                      : t('notRecordedLabel')}
                  </span>
                </div>

                <div className="kv-row">
                  <span>{t('maintenanceCost')}</span>
                  <span className="kv-cost">
                    {crop.costBreakdown?.scaledForArea?.maintenance?.available
                      ? `₹ ${crop.costBreakdown.scaledForArea.maintenance.min.toLocaleString()} - ${crop.costBreakdown.scaledForArea.maintenance.max.toLocaleString()}`
                      : t('notRecordedLabel')}
                  </span>
                </div>

                <div className="kv-row divider-row">
                  <strong>{t('totalCost')}</strong>
                  <strong className="kv-cost-total">
                    ₹ {crop.areaCostMin?.toLocaleString()} - {crop.areaCostMax?.toLocaleString()}
                  </strong>
                </div>

                <div className="kv-row">
                  <span>{t('approxRevenue')}</span>
                  <span className="kv-revenue">
                    ₹ {crop.areaRevenueMin?.toLocaleString()} - {crop.areaRevenueMax?.toLocaleString()}
                  </span>
                </div>
              </div>

              <p style={{ marginTop: '0.5rem', fontSize: '0.68rem', color: '#546E7A', lineHeight: 1.35 }}>
                {t('measuredVsEstimatedNote')}. {crop.costBreakdown?.perAcre?.itemizedNote}
              </p>

              {/* Profit Highlight Box */}
              <div className="profit-highlight-card" style={{ marginTop: '0.8rem' }}>
                <span className="profit-label">{lang === 'mr' ? `अंदाजे निव्वळ नफा (${landArea} ${getUnitName()})` : `Estimated Net Profit (${landArea} ${getUnitName()})`}</span>
                <span className="profit-amount">
                  ₹ {crop.areaProfitMin?.toLocaleString()} - {crop.areaProfitMax?.toLocaleString()}
                </span>
              </div>
            </div>

            {/* 3 Profitability Scenarios */}
            {crop.profitabilityScenarios?.available && (
              <div className="info-box-card" style={{ marginTop: '1rem' }}>
                <h4 className="info-box-title">{t('profitScenariosTitle')}</h4>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr', gap: '0.5rem' }}>
                  {[
                    { key: 'conservative', title: t('scenarioConservative'), bg: '#FFF8E1', border: '#FFE082', color: '#E65100' },
                    { key: 'average', title: t('scenarioAverage'), bg: '#E8F5E9', border: '#A5D6A7', color: '#1B5E20' },
                    { key: 'optimistic', title: t('scenarioOptimistic'), bg: '#E3F2FD', border: '#90CAF9', color: '#1565C0' },
                  ].map((item) => {
                    const sc = crop.profitabilityScenarios[item.key];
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

        {/* TAB 3: Mandi Market Rates */}
        {activeTab === 'market' && (
          <div className="tab-content-area">
            <div className="info-box-card">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem', marginBottom: '0.6rem', flexWrap: 'wrap' }}>
                <h4 className="info-box-title" style={{ margin: 0 }}>
                  {cropName} - {t('tabMarket')}
                </h4>
                {mandi && (
                  <div style={{ display: 'flex', gap: '0.3rem', flexWrap: 'wrap' }}>
                    <span style={{
                      fontSize: '0.66rem',
                      fontWeight: 700,
                      padding: '0.15rem 0.45rem',
                      borderRadius: '6px',
                      background: mandi.isSeeded || mandi.originType === 'seeded'
                        ? '#FFF3E0'
                        : mandi.provenanceType === 'live_api'
                          ? '#E8F5E9'
                          : '#ECEFF1',
                      color: mandi.isSeeded || mandi.originType === 'seeded'
                        ? '#BF360C'
                        : mandi.provenanceType === 'live_api'
                          ? '#1B5E20'
                          : '#37474F',
                      border: mandi.isSeeded || mandi.originType === 'seeded' ? '1px solid #FFCC80' : 'none',
                    }}>
                      {mandi.isSeeded || mandi.originType === 'seeded'
                        ? t('provenanceSeeded')
                        : mandi.provenanceType === 'live_api'
                          ? t('provenanceLiveApi')
                          : mandi.provenanceType === 'cached_api'
                            ? t('provenanceCachedApi')
                            : t('provenanceCachedDb')}
                    </span>
                    {mandi.freshnessStatus && mandi.freshnessStatus !== 'unavailable' && (
                      <span style={{
                        fontSize: '0.66rem',
                        fontWeight: 700,
                        padding: '0.15rem 0.45rem',
                        borderRadius: '6px',
                        background: mandi.freshnessStatus === 'fresh' ? '#E8F5E9' : mandi.freshnessStatus === 'aging' ? '#FFF8E1' : '#FFEBEE',
                        color: mandi.freshnessStatus === 'fresh' ? '#1B5E20' : mandi.freshnessStatus === 'aging' ? '#E65100' : '#C62828',
                      }}>
                        {mandi.freshnessStatus === 'fresh'
                          ? t('freshnessFresh')
                          : mandi.freshnessStatus === 'aging'
                            ? t('freshnessAging')
                            : t('freshnessStale')}
                        {mandi.priceAgeDays !== null && mandi.priceAgeDays !== undefined
                          ? ` • ${t('priceAgeDaysLabel', { days: mandi.priceAgeDays })}`
                          : ''}
                      </span>
                    )}
                  </div>
                )}
              </div>

              <div className="key-value-list">
                {mandi && mandi.avgModal !== null && mandi.avgModal !== undefined ? (
                  <>
                    <div className="kv-row">
                      <span>{t('apmcSectionTitle')} ({districtName})</span>
                      <strong className="kv-val-green">
                        ₹ {Math.round(mandi.avgModal).toLocaleString()} / {t('quintals')}
                      </strong>
                    </div>

                    <div className="kv-row">
                      <span>{t('priceRange')}</span>
                      <strong>
                        ₹ {Math.round(mandi.minModal)?.toLocaleString()} - {Math.round(mandi.maxModal)?.toLocaleString()}
                      </strong>
                    </div>

                    <div className="kv-row">
                      <span>{t('observationDateLabel')}</span>
                      <strong>{mandi.observationDate || mandi.latestDate || t('unavailableLabel')}</strong>
                    </div>

                    {mandi.retrievedAt && (
                      <div className="kv-row">
                        <span>{t('retrievedAtLabel')}</span>
                        <span style={{ fontSize: '0.75rem', color: '#546E7A' }}>{mandi.retrievedAt}</span>
                      </div>
                    )}

                    <div className="kv-row">
                      <span>{t('dataSourceLabel')}</span>
                      <span style={{ fontSize: '0.78rem', fontWeight: 600 }}>{mandi.dataSource || 'Agmarknet APMC'}</span>
                    </div>

                    <div className="kv-row">
                      <span>{t('aggregationLabel')}</span>
                      <span style={{ fontSize: '0.75rem', color: '#37474F' }}>
                        {mandi.aggregationMethod === 'arrival_weighted'
                          ? `${t('aggregationWeighted')} (${mandi.arrivalQuantityTotal})`
                          : t('aggregationUnweighted')}
                      </span>
                    </div>

                    <div className="kv-row">
                      <span>{t('trend90dLabel')}</span>
                      <strong style={{ color: mandi.priceTrendPct === null || mandi.priceTrendPct === undefined ? '#607D8B' : mandi.priceTrendPct >= 0 ? '#1B5E20' : '#C62828' }}>
                        {mandi.priceTrendPct !== null && mandi.priceTrendPct !== undefined
                          ? `${mandi.priceTrendPct >= 0 ? '+' : ''}${mandi.priceTrendPct}%`
                          : t('trendUnavailable')}
                      </strong>
                    </div>
                    {(mandi.priceTrendPct === null || mandi.priceTrendPct === undefined) && (
                      <p style={{ margin: '0.2rem 0 0.4rem 0', fontSize: '0.7rem', color: '#607D8B', lineHeight: 1.35 }}>
                        {t('trendRequirementHint')}
                      </p>
                    )}
                  </>
                ) : (
                  <div className="kv-row">
                    <span>{t('apmcSectionTitle')} ({districtName})</span>
                    <strong style={{ color: '#607D8B' }}>
                      {t('unavailableLabel')}
                    </strong>
                  </div>
                )}

                {crop.mspPrice !== null && crop.mspPrice !== undefined && (
                  <div className="kv-row">
                    <span>{t('mspGovt')} ({t('provenanceMsp')})</span>
                    <strong>
                      ₹ {crop.mspPrice.toLocaleString()} / {t('quintals')}
                      {mandi?.priceVsMspPct !== null && mandi?.priceVsMspPct !== undefined
                        ? ` (${mandi.priceVsMspPct >= 0 ? '+' : ''}${mandi.priceVsMspPct}%)`
                        : ''}
                    </strong>
                  </div>
                )}

                <div className="kv-row">
                  <span>{t('peakArrivals')}</span>
                  <strong>
                    {lang === 'mr' ? crop.peakArrival_mr : crop.peakArrival_en}
                  </strong>
                </div>
              </div>

              {mandi && mandi.markets && mandi.markets.length > 0 && (
                <div className="mandi-market-list" style={{ marginTop: '0.75rem' }}>
                  <strong className="mandi-list-title">{t('topMandis')}</strong>
                  {mandi.markets.map((m) => (
                    <div key={`${m.market}-${m.observationDate || ''}`} className="mandi-market-row">
                      <span>{m.market}</span>
                      <strong>₹ {Math.round(m.modal).toLocaleString()} / {t('quintals')}</strong>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Historical Exact-Date Lookup Card */}
            <div className="info-box-card" style={{ marginTop: '1rem' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.5rem' }}>
                <h4 className="info-box-title" style={{ margin: 0 }}>{t('checkDateLabel')}</h4>
                <button
                  type="button"
                  onClick={() => navigate(`/market?crop=${crop.id}`)}
                  style={{ fontSize: '0.72rem', fontWeight: 700, color: '#1B5E20', background: '#E8F5E9', border: '1px solid #A5D6A7', borderRadius: '6px', padding: '0.2rem 0.5rem', cursor: 'pointer' }}
                >
                  {t('marketExplorerTitle')} →
                </button>
              </div>
              <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
                <input
                  type="date"
                  value={lookupDate}
                  onChange={(e) => handleDateLookup(e.target.value)}
                  style={{ flex: 1, padding: '0.45rem 0.6rem', borderRadius: '8px', border: '1px solid #CFD8DC', fontSize: '0.82rem' }}
                />
                {lookupDate && (
                  <button
                    type="button"
                    onClick={() => handleDateLookup('')}
                    style={{ padding: '0.45rem 0.65rem', borderRadius: '8px', border: '1px solid #CFD8DC', background: '#FFF', fontSize: '0.75rem', cursor: 'pointer' }}
                  >
                    {t('clearDateFilter')}
                  </button>
                )}
              </div>

              {dateLookupLoading && (
                <p style={{ marginTop: '0.5rem', fontSize: '0.75rem', color: '#1B5E20' }}>{t('loadingRecs')}</p>
              )}

              {!dateLookupLoading && dateLookupResult && dateLookupResult.dateStatus === 'unavailable_for_date' && (
                <div style={{ marginTop: '0.6rem', padding: '0.55rem 0.7rem', background: '#FFF3E0', border: '1px solid #FFE082', borderRadius: '8px', fontSize: '0.76rem', color: '#E65100', fontWeight: 600 }}>
                  {dateLookupResult.message || t('noPriceForDateMsg')}
                </div>
              )}

              {!dateLookupLoading && dateLookupResult && dateLookupResult.records?.length > 0 && (
                <div style={{ marginTop: '0.6rem', display: 'flex', flexDirection: 'column', gap: '0.45rem' }}>
                  {dateLookupResult.records.map((rec, i) => (
                    <div key={i} className="mandi-market-row" style={{ fontSize: '0.76rem', flexDirection: 'column', alignItems: 'flex-start', gap: '0.2rem', paddingBottom: '0.35rem', borderBottom: '1px solid #ECEFF1' }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', width: '100%' }}>
                        <span><strong>{rec.market}</strong> ({rec.observationDate})</span>
                        <strong>₹ {Math.round(rec.modalPrice).toLocaleString()}</strong>
                      </div>
                      <div style={{ fontSize: '0.66rem', color: '#607D8B' }}>
                        {rec.isSeeded || rec.originType === 'seeded' ? t('provenanceSeeded') : rec.provenanceType === 'live_api' ? t('provenanceLiveApi') : t('provenanceCachedDb')}
                        {rec.minPrice !== null && rec.minPrice !== undefined && rec.maxPrice !== null && rec.maxPrice !== undefined
                          ? ` • ${t('minPriceLabel')} ₹${Math.round(rec.minPrice).toLocaleString()} – ${t('maxPriceLabel')} ₹${Math.round(rec.maxPrice).toLocaleString()}`
                          : ''}
                        {rec.retrievedAt ? ` • ${t('retrievedAtLabel')}: ${String(rec.retrievedAt).slice(0, 10)}` : ''}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="guidance-banner" style={{ marginTop: '1rem' }}>
              <AlertCircle size={22} color="#1565C0" />
              <p className="guidance-text">
                {t('marketNote')}
              </p>
            </div>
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
            onClick={() => setActiveTab(activeTab === 'technical' ? 'general' : 'technical')}
          >
            <FileText size={18} color="#FFF" />
            <span>{activeTab === 'technical' ? t('tabGeneral') : t('detailedInfo')}</span>
          </button>
        </div>
      </main>

      </div>
  );
}
