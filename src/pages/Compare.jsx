import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useFarm } from '../context/FarmContext';
import {
  extractSoilProvenance,
  formatFactorValue,
  formatScoreValue,
  getStatusMeta,
} from '../utils/recommendationState';
import {
  ChevronLeft,
  Download,
  CheckCircle,
  Sprout,
  CloudRain,
  Thermometer,
  Droplets,
  Store,
  ArrowLeft,
  AlertCircle,
  RefreshCw,
  Clock,
} from 'lucide-react';

export default function Compare() {
  const navigate = useNavigate();
  const {
    lang,
    t,
    crops,
    confirmedCrops,
    loadingRecommendations,
    recommendationError,
    recommendationState,
    isOfflineDemoActive,
    enableOfflineDemo,
    disableOfflineDemo,
    refreshRecommendations,
    backendMeta,
  } = useFarm();
  const [downloadMsg, setDownloadMsg] = useState(false);

  // Prioritize confirmed suitable/moderately_suitable crops; pad with remaining only if fewer than 4 confirmed
  const compareCrops = (confirmedCrops.length >= 4
    ? confirmedCrops
    : [...confirmedCrops, ...crops.filter((c) => !confirmedCrops.some((cc) => cc.id === c.id))]
  ).slice(0, 4);

  const handleDownload = () => {
    if (compareCrops.length === 0) return;
    setDownloadMsg(true);
    setTimeout(() => setDownloadMsg(false), 3000);
    try {
      const rows = [
        ['Factor', ...compareCrops.map(c => lang === 'mr' ? c.name_mr : c.name_en)].join(','),
        ['Status', ...compareCrops.map(c => getStatusMeta(c, t).label)].join(','),
        ['Soil', ...compareCrops.map(c => formatFactorValue(c.factors?.soil, 'Unavailable'))].join(','),
        ['Rain', ...compareCrops.map(c => formatFactorValue(c.factors?.rain, 'Unavailable'))].join(','),
        ['Temp', ...compareCrops.map(c => formatFactorValue(c.factors?.temp, 'Unavailable'))].join(','),
        ['Irrigation', ...compareCrops.map(c => formatFactorValue(c.factors?.irrigation, 'Unavailable'))].join(','),
        ['Market', ...compareCrops.map(c => formatFactorValue(c.factors?.market, 'Unavailable'))].join(','),
        ['Agronomic Score', ...compareCrops.map(c => formatScoreValue(c.agronomic_score ?? c.score))].join(','),
        ['Economic Score', ...compareCrops.map(c => formatScoreValue(c.economic_score))].join(','),
        ['Total', ...compareCrops.map(c => formatScoreValue(c.score))].join(','),
        ['Soil Source', ...compareCrops.map(c => extractSoilProvenance(c, backendMeta, t).sourceLabel)].join(','),
      ];
      const csvContent = 'data:text/csv;charset=utf-8,' + rows.join('\n');
      const encodedUri = encodeURI(csvContent);
      const link = document.createElement('a');
      link.setAttribute('href', encodedUri);
      link.setAttribute('download', 'peek_mitra_comparison.csv');
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
    } catch {
      // fallback
    }
  };

  return (
    <div className="mobile-screen compare-screen">
      {/* Top Navbar */}
      <div className="screen-header-bar">
        <button type="button" className="back-btn" onClick={() => navigate(-1)}>
          <ChevronLeft size={24} />
        </button>
        <div className="screen-header-text">
          <h2 className="screen-header-title">{t('cropComparisonTitle')}</h2>
          <p className="screen-header-sub">{t('cropComparisonSub')}</p>
        </div>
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

        {compareCrops.length > 0 && (
          <>
            {/* Comparison Matrix Table */}
            <div className="matrix-table-card">
              <table className="comparison-table">
                <thead>
                  <tr>
                    <th className="th-factor">{t('factorHeader')}</th>
                    {compareCrops.map((c) => (
                      <th key={c.id} className="th-crop">
                        {lang === 'mr' ? c.name_mr : c.name_en}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {/* Row 1: Soil */}
                  <tr>
                    <td className="td-factor">
                      <div className="factor-cell">
                        <Sprout size={16} color="#2E7D32" />
                        <span>{t('factorSoil')}</span>
                      </div>
                    </td>
                    {compareCrops.map(c => (
                      <td key={c.id} className="td-val">{formatFactorValue(c.factors?.soil, t('unavailableLabel'))}</td>
                    ))}
                  </tr>

                  {/* Row 2: Rain */}
                  <tr>
                    <td className="td-factor">
                      <div className="factor-cell">
                        <CloudRain size={16} color="#1565C0" />
                        <span>{t('factorRain')}</span>
                      </div>
                    </td>
                    {compareCrops.map(c => (
                      <td key={c.id} className="td-val">{formatFactorValue(c.factors?.rain, t('unavailableLabel'))}</td>
                    ))}
                  </tr>

                  {/* Row 3: Temperature */}
                  <tr>
                    <td className="td-factor">
                      <div className="factor-cell">
                        <Thermometer size={16} color="#D84315" />
                        <span>{t('factorTemp')}</span>
                      </div>
                    </td>
                    {compareCrops.map(c => (
                      <td key={c.id} className="td-val">{formatFactorValue(c.factors?.temp, t('unavailableLabel'))}</td>
                    ))}
                  </tr>

                  {/* Row 4: Irrigation */}
                  <tr>
                    <td className="td-factor">
                      <div className="factor-cell">
                        <Droplets size={16} color="#0288D1" />
                        <span>{t('factorIrrigation')}</span>
                      </div>
                    </td>
                    {compareCrops.map(c => (
                      <td key={c.id} className="td-val">{formatFactorValue(c.factors?.irrigation, t('unavailableLabel'))}</td>
                    ))}
                  </tr>

                  {/* Row 5: Market */}
                  <tr>
                    <td className="td-factor">
                      <div className="factor-cell">
                        <Store size={16} color="#7B1FA2" />
                        <span>{t('factorMarket')}</span>
                      </div>
                    </td>
                    {compareCrops.map(c => (
                      <td key={c.id} className="td-val">
                        {formatFactorValue(c.factors?.market, t('unavailableLabel'))}
                      </td>
                    ))}
                  </tr>

                  {/* Row 6: Agronomic Score */}
                  <tr>
                    <td className="td-factor font-bold">{lang === 'mr' ? 'कृषी योग्यता' : 'Agronomic'}</td>
                    {compareCrops.map(c => (
                      <td key={c.id} className="td-val font-bold text-green">
                        {formatScoreValue(c.agronomic_score ?? c.score)}
                      </td>
                    ))}
                  </tr>

                  {/* Row 7: Economic Score */}
                  <tr>
                    <td className="td-factor font-bold">{lang === 'mr' ? 'आर्थिक क्षमता' : 'Economic'}</td>
                    {compareCrops.map(c => (
                      <td key={c.id} className="td-val">
                        {c.economic_score !== null && c.economic_score !== undefined
                          ? `${formatScoreValue(c.economic_score)}${c.economic_potential?.isIndicativeEstimate ? ` (${lang === 'mr' ? 'अंदाज' : 'Est.'})` : ''}`
                          : t('unavailableLabel')}
                      </td>
                    ))}
                  </tr>

                  {/* Row 8: Total Score / Status */}
                  <tr className="tr-highlight-score">
                    <td className="td-factor font-bold">{t('totalScore')}</td>
                    {compareCrops.map(c => {
                      const isInsuff = c.recommendation_status === 'insufficient_data';
                      return (
                        <td key={c.id} className="td-val font-bold text-green">
                          {isInsuff ? `${t('provisionalScoreLabel')}: ${formatScoreValue(c.provisional_score)}` : formatScoreValue(c.score)}
                        </td>
                      );
                    })}
                  </tr>

                  {/* Row 9: Confidence */}
                  <tr>
                    <td className="td-factor font-bold">{t('confidenceLabel')}</td>
                    {compareCrops.map(c => (
                      <td key={c.id} className="td-val" style={{ fontSize: '0.72rem' }}>
                        {(c.confidence || 'low').toUpperCase()} ({c.data_coverage_percent ?? 0}%)
                      </td>
                    ))}
                  </tr>

                  {/* Row 10: Soil Source */}
                  <tr>
                    <td className="td-factor font-bold">{t('soilSourceLabel')}</td>
                    {compareCrops.map(c => (
                      <td key={c.id} className="td-val" style={{ fontSize: '0.68rem' }}>
                        {extractSoilProvenance(c, backendMeta, t).sourceLabel}
                      </td>
                    ))}
                  </tr>

                  {/* Row 11: Rank Medals */}
                  <tr className="tr-rank-medals">
                    <td className="td-factor font-bold">{t('rank')}</td>
                    {compareCrops.map((c, idx) => {
                      const medals = ['🥇 1', '🥈 2', '🥉 3', '4'];
                      return (
                        <td key={c.id} className="td-val font-bold">{medals[idx]}</td>
                      );
                    })}
                  </tr>
                </tbody>
              </table>
            </div>

            {/* Note Banner */}
            <div className="guidance-banner" style={{ marginTop: '1.2rem' }}>
              <CheckCircle size={20} color="#2E7D32" />
              <p className="guidance-text">{t('comparisonNote')}</p>
            </div>

            {downloadMsg && (
              <div className="success-toast">
                {t('downloadSuccess')}
              </div>
            )}

            {/* Actions */}
            <div className="compare-actions-stack">
              <button
                type="button"
                className="btn-outline-action"
                onClick={handleDownload}
              >
                <Download size={18} color="#1B5E20" />
                <span>{t('downloadComparison')}</span>
              </button>

              <button
                type="button"
                className="btn-primary-action"
                onClick={() => navigate(-1)}
              >
                <ArrowLeft size={18} color="#FFF" />
                <span>{t('goBack')}</span>
              </button>
            </div>
          </>
        )}
      </main>
    </div>
  );
}
