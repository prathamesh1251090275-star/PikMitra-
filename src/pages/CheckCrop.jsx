import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useFarm } from '../context/FarmContext';
import RadialGauge from '../components/RadialGauge';
import {
  extractSoilProvenance,
  formatCriticalConstraint,
  formatEconomicPotentialTier,
  formatFactorValue,
  formatMissingFactor,
  formatScoreValue,
  getStatusMeta,
} from '../utils/recommendationState';
import {
  ChevronLeft,
  Search,
  X,
  Volume2,
  VolumeX,
  FileText,
  Lightbulb,
  CheckCircle2,
  AlertTriangle,
  AlertCircle,
  Sprout,
  CloudRain,
  Thermometer,
  Droplets,
  Store,
  FlaskConical,
  RefreshCw,
  Clock,
  Info,
} from 'lucide-react';

export default function CheckCrop() {
  const navigate = useNavigate();
  const {
    lang,
    t,
    crops,
    districtName,
    tehsilName,
    speakText,
    stopAudio,
    isPlayingAudio,
    addToHistory,
    loadingRecommendations,
    recommendationError,
    recommendationState,
    isOfflineDemoActive,
    enableOfflineDemo,
    disableOfflineDemo,
    refreshRecommendations,
    backendMeta,
  } = useFarm();

  const [selectedCropId, setSelectedCropId] = useState('cotton');
  const [searchTerm, setSearchTerm] = useState('');

  const crop = crops.find(c => c.id === selectedCropId) || crops[1] || crops[0] || null;
  const cropName = crop ? (lang === 'mr' ? crop.name_mr : crop.name_en) : '';

  const handleAudio = () => {
    if (!crop) return;
    if (isPlayingAudio) {
      stopAudio();
    } else {
      const speech = lang === 'mr' ? crop.audioText_mr : crop.advice_en;
      speakText(speech);
    }
  };

  const handleSelectCrop = (cId) => {
    setSelectedCropId(cId);
    addToHistory(cId);
  };

  const filteredCrops = crops.filter(c => {
    const term = searchTerm.toLowerCase();
    return c.name_mr.includes(term) || c.name_en.toLowerCase().includes(term);
  });

  const renderFactorRow = (icon, label, value, statusText, isMarket = false) => {
    const isMissing = value === null || value === undefined;
    const isWarn = !isMissing && Number(value) < 65;
    return (
      <div className="factor-check-row">
        <div className="factor-name-side">
          {icon}
          <span>
            {label} ({formatFactorValue(value, t('unavailableLabel'))})
          </span>
        </div>
        <div className={`factor-status-side ${isMissing ? '' : isWarn ? 'status-warn' : 'status-good'}`}>
          {isMissing ? (
            <AlertTriangle size={16} color={isMarket ? '#607D8B' : '#90A4AE'} />
          ) : isWarn ? (
            <AlertTriangle size={16} color="#E65100" />
          ) : (
            <CheckCircle2 size={16} color="#2E7D32" />
          )}
          <span>{statusText || t('unavailableLabel')}</span>
        </div>
      </div>
    );
  };

  const statusMeta = crop ? getStatusMeta(crop, t) : null;
  const soilProv = crop ? extractSoilProvenance(crop, backendMeta, t) : null;
  const isInsufficient = crop?.recommendation_status === 'insufficient_data';

  return (
    <div className="mobile-screen check-screen">
      {/* Top Navbar */}
      <div className="screen-header-bar">
        <button type="button" className="back-btn" onClick={() => navigate(-1)}>
          <ChevronLeft size={24} />
        </button>
        <h2 className="screen-header-title">{t('checkCropHeader')}</h2>
      </div>

      <main className="screen-content pad-body">
        {recommendationState.isStaleResults && (
          <div style={{ background: '#FFF8E1', border: '1.5px solid #FFB300', color: '#8D4E00', padding: '0.65rem 0.8rem', borderRadius: '10px', marginBottom: '0.8rem', display: 'flex', gap: '0.45rem', alignItems: 'flex-start' }}>
            <Clock size={16} style={{ flexShrink: 0, marginTop: '0.1rem' }} />
            <div style={{ fontSize: '0.74rem' }}>
              <strong style={{ display: 'block' }}>{t('staleResultsTitle')}</strong>
              <span>{t('staleResultsDesc')}</span>
            </div>
          </div>
        )}

        {isOfflineDemoActive && (
          <div style={{ background: '#ECEFF1', border: '1.5px solid #607D8B', color: '#263238', padding: '0.65rem 0.8rem', borderRadius: '10px', marginBottom: '0.8rem', fontSize: '0.74rem' }}>
            <strong style={{ display: 'block' }}>{t('offlineDemoBannerTitle')}</strong>
            <span>{t('offlineDemoBannerDesc')}</span>
            <button
              type="button"
              onClick={disableOfflineDemo}
              style={{ display: 'block', marginTop: '0.45rem', background: '#1B5E20', color: '#FFF', border: 'none', borderRadius: '6px', padding: '0.3rem 0.65rem', fontSize: '0.72rem', fontWeight: 700, cursor: 'pointer' }}
            >
              {t('exitOfflineDemoButton')}
            </button>
          </div>
        )}

        {loadingRecommendations && (
          <div style={{ fontSize: '0.76rem', color: '#1B5E20', textAlign: 'center', padding: '0.5rem', marginBottom: '0.75rem', background: '#E8F5E9', border: '1px solid #A5D6A7', borderRadius: '8px', fontWeight: 600 }}>
            {t('loadingRecs')}
          </div>
        )}

        {recommendationError && !isOfflineDemoActive && (
          <div style={{ background: '#FFEBEE', border: '1.5px solid #E57373', color: '#B71C1C', padding: '0.8rem', borderRadius: '10px', marginBottom: '0.85rem' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '0.4rem', marginBottom: '0.3rem' }}>
              <AlertCircle size={17} />
              <strong style={{ fontSize: '0.84rem' }}>{t('apiErrorTitle')}</strong>
            </div>
            <p style={{ margin: '0 0 0.5rem 0', fontSize: '0.74rem' }}>{t('apiErrorDesc')} ({recommendationError})</p>
            <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
              <button
                type="button"
                onClick={() => refreshRecommendations()}
                style={{ display: 'flex', alignItems: 'center', gap: '0.3rem', background: '#C62828', color: '#FFF', border: 'none', padding: '0.4rem 0.8rem', borderRadius: '8px', fontSize: '0.74rem', fontWeight: 700, cursor: 'pointer' }}
              >
                <RefreshCw size={13} />
                <span>{t('retryButton')}</span>
              </button>
              <button
                type="button"
                onClick={enableOfflineDemo}
                style={{ background: '#FFF', color: '#455A64', border: '1px solid #B0BEC5', padding: '0.4rem 0.8rem', borderRadius: '8px', fontSize: '0.74rem', fontWeight: 600, cursor: 'pointer' }}
              >
                {t('viewOfflineDemoButton')}
              </button>
            </div>
          </div>
        )}

        {crop && (
          <>
            {/* Search / Select Bar */}
            <div className="search-input-box">
              <Search size={18} color="#666" />
              <input
                type="text"
                placeholder={t('searchCropPlaceholder')}
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
                className="search-field"
              />
              {searchTerm && (
                <button
                  type="button"
                  className="clear-search-btn"
                  onClick={() => setSearchTerm('')}
                >
                  <X size={16} />
                </button>
              )}
            </div>

            {/* Quick horizontal crop selector chips */}
            <div className="quick-crop-chips-bar">
              {(searchTerm ? filteredCrops : crops).map(c => (
                <button
                  key={c.id}
                  type="button"
                  className={`crop-chip-pill ${c.id === crop.id ? 'active' : ''}`}
                  onClick={() => handleSelectCrop(c.id)}
                >
                  <span>{c.icon}</span>
                  <span>{lang === 'mr' ? c.name_mr : c.name_en}</span>
                </button>
              ))}
            </div>

            {/* Selected Crop Card with Gauge */}
            <div className="selected-crop-card">
              <div className="selected-crop-top">
                <div className="crop-avatar-thumb">
                  <img
                    src={crop.image}
                    alt={cropName}
                    className="crop-avatar-img"
                    onError={(e) => {
                      e.target.style.display = 'none';
                    }}
                  />
                </div>
                <div className="selected-crop-titles">
                  <h3 className="crop-title-large">{cropName}</h3>
                  <p className="crop-location-sub">
                    {districtName} • {tehsilName}
                  </p>
                </div>
              </div>

              <div className="gauge-status-center">
                <RadialGauge
                  score={isInsufficient ? null : crop.score}
                  label={isInsufficient ? t('provisionalScoreLabel') : t('suitabilityScore')}
                />
                <div className="gauge-status-badge" style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '0.35rem' }}>
                  <span
                    className="crop-status-pill-large"
                    style={{ color: statusMeta.color, backgroundColor: statusMeta.bg, border: `1px solid ${statusMeta.border}` }}
                  >
                    {statusMeta.label}
                  </span>
                  {isInsufficient && crop.provisional_score !== null && crop.provisional_score !== undefined && (
                    <span style={{ fontSize: '0.74rem', fontWeight: 700, color: '#546E7A' }}>
                      {t('provisionalScoreLabel')}: {formatScoreValue(crop.provisional_score)}
                    </span>
                  )}
                  {crop.confidence && (
                    <span style={{ fontSize: '0.72rem', fontWeight: 700, color: crop.confidence === 'high' ? '#1B5E20' : crop.confidence === 'medium' ? '#E65100' : '#C62828' }}>
                      {crop.confidence === 'high' ? t('confidenceHigh') : crop.confidence === 'medium' ? t('confidenceMedium') : t('confidenceLow')} • {t('dataCoverageLabel')}: {crop.data_coverage_percent ?? 0}%
                    </span>
                  )}
                </div>
              </div>

              {/* Agronomic vs Economic Summary */}
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0.5rem', marginBottom: '0.85rem' }}>
                <div style={{ background: '#E8F5E9', border: '1px solid #A5D6A7', borderRadius: '8px', padding: '0.5rem' }}>
                  <div style={{ fontSize: '0.68rem', color: '#1B5E20', fontWeight: 700 }}>{t('agronomicSuitabilityLabel')}</div>
                  <strong style={{ fontSize: '0.95rem', color: '#1B5E20' }}>
                    {formatScoreValue(crop.agronomic_score ?? crop.score)}
                  </strong>
                </div>
                <div style={{ background: '#F3E5F5', border: '1px solid #CE93D8', borderRadius: '8px', padding: '0.5rem' }}>
                  <div style={{ fontSize: '0.68rem', color: '#4A148C', fontWeight: 700 }}>{t('economicPotentialLabel')}</div>
                  <strong style={{ fontSize: '0.95rem', color: '#4A148C' }}>
                    {crop.economic_score !== null && crop.economic_score !== undefined
                      ? `${formatScoreValue(crop.economic_score)}${formatEconomicPotentialTier(crop.economic_potential, lang, t) ? ` (${formatEconomicPotentialTier(crop.economic_potential, lang, t)})` : ''}${crop.economic_potential?.isIndicativeEstimate ? ` • ${lang === 'mr' ? 'अंदाज' : 'Est.'}` : ''}`
                      : t('unavailableLabel')}
                  </strong>
                </div>
              </div>

              {/* Critical Constraints Warning */}
              {Array.isArray(crop.critical_constraints) && crop.critical_constraints.length > 0 && (
                <div style={{ background: '#FFEBEE', border: '1px solid #EF9A9A', borderRadius: '8px', padding: '0.6rem', marginBottom: '0.8rem' }}>
                  <strong style={{ fontSize: '0.75rem', color: '#B3261E', display: 'flex', alignItems: 'center', gap: '0.3rem' }}>
                    <AlertCircle size={14} />
                    <span>{t('criticalConstraintsLabel')}</span>
                  </strong>
                  <ul style={{ margin: '0.25rem 0 0 0', paddingLeft: '1.1rem', fontSize: '0.72rem', color: '#7F0000' }}>
                    {crop.critical_constraints.map((c, idx) => (
                      <li key={idx}>{formatCriticalConstraint(c, lang)}</li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Regional Analysis Breakdown */}
              <div className="regional-analysis-box">
                <h4 className="analysis-box-title">{t('regionalAnalysis')}</h4>

                <div className="factor-checks-list">
                  {renderFactorRow(
                    <Sprout size={16} color="#2E7D32" />,
                    t('factorSoil'),
                    crop.factors?.soil,
                    lang === 'mr' ? crop.factors?.soilStatus_mr : crop.factors?.soilStatus_en
                  )}
                  {renderFactorRow(
                    <CloudRain size={16} color="#1565C0" />,
                    t('factorRain'),
                    crop.factors?.rain,
                    lang === 'mr' ? crop.factors?.rainStatus_mr : crop.factors?.rainStatus_en
                  )}
                  {renderFactorRow(
                    <Thermometer size={16} color="#D84315" />,
                    t('factorTemp'),
                    crop.factors?.temp,
                    lang === 'mr' ? crop.factors?.tempStatus_mr : crop.factors?.tempStatus_en
                  )}
                  {renderFactorRow(
                    <Droplets size={16} color="#0288D1" />,
                    t('factorIrrigation'),
                    crop.factors?.irrigation,
                    lang === 'mr' ? crop.factors?.irrigationStatus_mr : crop.factors?.irrigationStatus_en
                  )}
                  {renderFactorRow(
                    <Store size={16} color="#7B1FA2" />,
                    t('factorMarket'),
                    crop.factors?.market,
                    lang === 'mr' ? crop.factors?.marketStatus_mr : crop.factors?.marketStatus_en,
                    true
                  )}
                </div>
              </div>

              {/* Missing Factors & Provenance Metadata */}
              <div style={{ marginTop: '0.7rem', padding: '0.55rem 0.7rem', background: '#F5F7FA', borderRadius: '8px', border: '1px solid #CFD8DC', fontSize: '0.72rem', color: '#455A64' }}>
                <div>
                  <strong>{t('soilSourceLabel')}:</strong> {soilProv?.sourceLabel}
                  {soilProv?.date ? ` (${soilProv.date})` : ''}
                </div>
                {crop.marketInfo?.observationDate && (
                  <div style={{ marginTop: '0.2rem' }}>
                    <strong>{t('observationDateLabel')}:</strong> {crop.marketInfo.observationDate}
                    {crop.marketInfo.dataSource ? ` • ${crop.marketInfo.dataSource}` : ''}
                  </div>
                )}
                {Array.isArray(crop.missing_data) && crop.missing_data.length > 0 && (
                  <div style={{ marginTop: '0.2rem', color: '#546E7A' }}>
                    <strong>{t('missingDataLabel')}:</strong> {crop.missing_data.map((m) => formatMissingFactor(m, t)).join(', ')}
                  </div>
                )}
              </div>

              {/* Smart Soil Lab Match Badge */}
              {crop.soilLabMatch && (
                <div style={{ marginTop: '0.8rem', padding: '0.5rem 0.7rem', background: '#E0F2F1', borderRadius: '8px', fontSize: '0.75rem', color: '#004D40', display: 'flex', alignItems: 'center', gap: '0.4rem', border: '1px solid #80CBC4' }}>
                  <FlaskConical size={16} color="#00695C" />
                  <span><strong>{lang === 'mr' ? 'लॅब माती चाचणी जुळणी:' : 'Lab Soil Test Match:'}</strong> {crop.soilLabMatch.soilLabScore}% ({lang === 'mr' ? crop.soilLabMatch.matchDegree_mr : crop.soilLabMatch.matchDegree_en})</span>
                </div>
              )}

              {/* Advice Bulb Banner */}
              <div className="guidance-banner" style={{ marginTop: '1rem' }}>
                {isInsufficient ? (
                  <Info size={22} color="#546E7A" />
                ) : (
                  <Lightbulb size={22} color={crop.notSuitable ? '#B3261E' : '#E65100'} />
                )}
                <div className="guidance-text">
                  <p style={{ margin: 0 }}>
                    {isInsufficient
                      ? t('insufficientBannerDesc')
                      : crop.isGISpecialty
                        ? (lang === 'mr'
                          ? `🌟 ${cropName} हे ${districtName} भागातील विशेष प्रसिद्ध पीक आहे (सहाय्यक प्रादेशिक घटक).`
                          : `🌟 ${cropName} is a noted regional specialty of ${districtName} (supporting signal).`)
                        : crop.notSuitable
                          ? (lang === 'mr'
                            ? `⚠️ ${cropName} आपल्या जमिनीसाठी किंवा पाण्याच्या स्थितीसाठी कमी योग्य आहे. कृपया वरील घटकांवर लक्ष द्या.`
                            : `⚠️ ${cropName} has low suitability under your current soil/water conditions.`)
                          : (lang === 'mr' ? crop.advice_mr : crop.advice_en)
                    }
                  </p>
                  {((lang === 'mr' ? crop.reasons_mr : crop.reasons)?.length > 0) && (
                    <ul style={{ margin: '0.4rem 0 0 0', paddingLeft: '1rem', fontSize: '0.75rem', color: '#37474F' }}>
                      {(lang === 'mr' ? crop.reasons_mr : crop.reasons).slice(0, 4).map((r, i) => (
                        <li key={i}>{r}</li>
                      ))}
                    </ul>
                  )}
                </div>
              </div>

              {/* Two Action Buttons: Listen Audio & Detailed Info */}
              <div className="check-action-buttons-row">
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
                  onClick={() => navigate(`/crop/${crop.id}`)}
                >
                  <FileText size={18} color="#FFF" />
                  <span>{t('detailedInfo')}</span>
                </button>
              </div>
            </div>
          </>
        )}
      </main>
    </div>
  );
}
