import React, { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useFarm } from '../context/FarmContext';
import {
  ChevronLeft,
  RefreshCw,
  Calendar,
  TrendingUp,
  Store,
  AlertCircle,
  CheckCircle2,
} from 'lucide-react';

export default function Market() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const {
    lang,
    t,
    district,
    districtName,
    catalogCrops,
    districtMandi,
    marketMeta,
    fetchMarketHistory,
    refreshMandiPrices,
    setLocationModalOpen,
  } = useFarm();

  const initialCrop = searchParams.get('crop') || '';
  const [selectedCrop, setSelectedCrop] = useState(initialCrop);
  const [targetDate, setTargetDate] = useState('');
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const [historyData, setHistoryData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [errorMsg, setErrorMsg] = useState(null);

  const loadHistory = async (overrides = {}) => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const data = await fetchMarketHistory({
        targetDistrict: district,
        cropId: (overrides.cropId !== undefined ? overrides.cropId : selectedCrop) || null,
        date: (overrides.date !== undefined ? overrides.date : targetDate) || null,
        startDate: (overrides.startDate !== undefined ? overrides.startDate : startDate) || null,
        endDate: (overrides.endDate !== undefined ? overrides.endDate : endDate) || null,
      });
      setHistoryData(data);
    } catch (err) {
      setErrorMsg(err?.message || 'Unable to load mandi history');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadHistory();
  }, [district, selectedCrop, targetDate, startDate, endDate]);

  const handleRefresh = async () => {
    setRefreshing(true);
    setErrorMsg(null);
    try {
      await refreshMandiPrices({
        targetDistrict: district,
        cropId: selectedCrop || null,
        date: targetDate || null,
      });
      await loadHistory();
    } catch (err) {
      setErrorMsg(err?.message || 'Refresh failed');
    } finally {
      setRefreshing(false);
    }
  };

  const cropLookup = Object.fromEntries(catalogCrops.map((c) => [c.id, c]));
  const summaryCards = Object.values(districtMandi || {}).filter(
    (m) => !selectedCrop || m.cropId === selectedCrop
  );

  return (
    <div className="mobile-screen market-screen">
      <div className="screen-header-bar">
        <button type="button" className="back-btn" onClick={() => navigate(-1)}>
          <ChevronLeft size={24} />
        </button>
        <div className="screen-header-text" style={{ flex: 1 }}>
          <h2 className="screen-header-title">{t('marketExplorerTitle')}</h2>
          <p className="screen-header-sub">
            {districtName} • {t('marketExplorerSub')}
          </p>
        </div>
        <button
          type="button"
          onClick={() => setLocationModalOpen(true)}
          style={{
            fontSize: '0.72rem',
            fontWeight: 700,
            color: '#1B5E20',
            background: '#E8F5E9',
            border: '1px solid #A5D6A7',
            borderRadius: '8px',
            padding: '0.3rem 0.55rem',
            cursor: 'pointer',
          }}
        >
          {t('changeLocation')}
        </button>
      </div>

      <main className="screen-content pad-body">
        {/* Controls Card: Crop, Date, Date Range, Live Refresh */}
        <div className="info-box-card">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.6rem', gap: '0.5rem' }}>
            <strong style={{ fontSize: '0.88rem', color: '#1B5E20' }}>
              {districtName} APMC
            </strong>
            <button
              type="button"
              onClick={handleRefresh}
              disabled={refreshing}
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: '0.3rem',
                fontSize: '0.74rem',
                fontWeight: 700,
                padding: '0.35rem 0.65rem',
                borderRadius: '8px',
                border: '1px solid #1B5E20',
                background: '#E8F5E9',
                color: '#1B5E20',
                cursor: 'pointer',
              }}
            >
              <RefreshCw size={14} />
              <span>{refreshing ? t('refreshingMandi') : t('refreshLiveMandi')}</span>
            </button>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr', gap: '0.55rem' }}>
            <select
              value={selectedCrop}
              onChange={(e) => setSelectedCrop(e.target.value)}
              style={{ padding: '0.5rem', borderRadius: '8px', border: '1px solid #CFD8DC', fontSize: '0.84rem', background: '#FFF' }}
            >
              <option value="">{lang === 'mr' ? 'सर्व पिके (All Crops)' : 'All Crops'}</option>
              {catalogCrops.map((c) => (
                <option key={c.id} value={c.id}>
                  {lang === 'mr' ? c.name_mr : c.name_en}
                </option>
              ))}
            </select>

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0.5rem' }}>
              <div>
                <label style={{ display: 'block', fontSize: '0.68rem', color: '#546E7A', marginBottom: '0.15rem' }}>
                  {t('checkDateLabel')}
                </label>
                <input
                  type="date"
                  value={targetDate}
                  onChange={(e) => {
                    setTargetDate(e.target.value);
                    if (e.target.value) {
                      setStartDate('');
                      setEndDate('');
                    }
                  }}
                  style={{ width: '100%', padding: '0.42rem', borderRadius: '8px', border: '1px solid #CFD8DC', fontSize: '0.78rem' }}
                />
              </div>
              <div style={{ display: 'flex', alignItems: 'flex-end' }}>
                <button
                  type="button"
                  onClick={() => {
                    setTargetDate('');
                    setStartDate('');
                    setEndDate('');
                  }}
                  style={{ width: '100%', padding: '0.45rem', borderRadius: '8px', border: '1px solid #CFD8DC', background: '#FAFAFA', fontSize: '0.76rem', fontWeight: 600, cursor: 'pointer' }}
                >
                  {t('clearDateFilter')}
                </button>
              </div>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0.5rem' }}>
              <div>
                <label style={{ display: 'block', fontSize: '0.68rem', color: '#546E7A', marginBottom: '0.15rem' }}>
                  {t('dateRangeFrom')}
                </label>
                <input
                  type="date"
                  value={startDate}
                  onChange={(e) => {
                    setTargetDate('');
                    setStartDate(e.target.value);
                  }}
                  style={{ width: '100%', padding: '0.42rem', borderRadius: '8px', border: '1px solid #CFD8DC', fontSize: '0.78rem' }}
                />
              </div>
              <div>
                <label style={{ display: 'block', fontSize: '0.68rem', color: '#546E7A', marginBottom: '0.15rem' }}>
                  {t('dateRangeTo')}
                </label>
                <input
                  type="date"
                  value={endDate}
                  onChange={(e) => {
                    setTargetDate('');
                    setEndDate(e.target.value);
                  }}
                  style={{ width: '100%', padding: '0.42rem', borderRadius: '8px', border: '1px solid #CFD8DC', fontSize: '0.78rem' }}
                />
              </div>
            </div>
          </div>

          {marketMeta?.sync && (
            <div style={{ marginTop: '0.6rem', fontSize: '0.7rem', color: '#546E7A', display: 'flex', alignItems: 'center', gap: '0.35rem' }}>
              <CheckCircle2 size={13} color={marketMeta.sync.source_used === 'live_api' ? '#1B5E20' : '#607D8B'} />
              <span>
                {marketMeta.sync.source_used === 'live_api'
                  ? `${t('provenanceLiveApi')} (${marketMeta.sync.provider})`
                  : `${t('provenanceCachedDb')}${marketMeta.sync.fallback_reason ? ` • ${marketMeta.sync.fallback_reason}` : ''}`}
              </span>
            </div>
          )}
        </div>

        {errorMsg && (
          <div className="warning-banner" style={{ marginTop: '0.8rem' }}>
            <AlertCircle size={18} color="#C62828" />
            <span style={{ fontSize: '0.78rem' }}>{errorMsg}</span>
          </div>
        )}

        {/* Historical 90d Trend Card when single crop selected */}
        {selectedCrop && historyData?.trend && (
          <div className="info-box-card" style={{ marginTop: '0.85rem' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
                <TrendingUp size={17} color="#1B5E20" />
                <strong style={{ fontSize: '0.84rem' }}>{t('trend90dLabel')}</strong>
              </div>
              <strong style={{
                fontSize: '0.88rem',
                color: historyData.trend.priceTrendPct === null ? '#607D8B' : historyData.trend.priceTrendPct >= 0 ? '#1B5E20' : '#C62828'
              }}>
                {historyData.trend.priceTrendPct !== null
                  ? `${historyData.trend.priceTrendPct >= 0 ? '+' : ''}${historyData.trend.priceTrendPct}%`
                  : t('trendUnavailable')}
              </strong>
            </div>
            {historyData.trend.trendStatus === 'computed' && (
              <p style={{ margin: '0.35rem 0 0 0', fontSize: '0.72rem', color: '#455A64' }}>
                90d avg: ₹{Math.round(historyData.trend.recentWindowAvg).toLocaleString()} ({historyData.trend.recentWindowDates} dates) vs preceding 90d avg: ₹{Math.round(historyData.trend.precedingWindowAvg).toLocaleString()} ({historyData.trend.precedingWindowDates} dates)
              </p>
            )}
          </div>
        )}

        {/* Exact-date unavailability banner */}
        {!loading && historyData?.dateStatus === 'unavailable_for_date' && (
          <div className="info-box-card" style={{ marginTop: '0.85rem', background: '#FFF8E1', border: '1px solid #FFE082' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '0.45rem', color: '#E65100' }}>
              <Calendar size={18} />
              <strong>{historyData.message || t('noPriceForDateMsg')}</strong>
            </div>
          </div>
        )}

        {/* Latest District Summary Cards (when not filtering to a missing exact date) */}
        {historyData?.dateStatus !== 'unavailable_for_date' && !targetDate && !startDate && !endDate && (
          <div style={{ marginTop: '0.85rem', display: 'flex', flexDirection: 'column', gap: '0.65rem' }}>
            {summaryCards.length === 0 ? (
              <div className="info-box-card" style={{ textAlign: 'center', color: '#607D8B' }}>
                {t('marketUnavailableNote')}
              </div>
            ) : (
              summaryCards.map((m) => {
                const cObj = cropLookup[m.cropId];
                const title = cObj ? (lang === 'mr' ? cObj.name_mr : cObj.name_en) : m.cropId;
                return (
                  <div
                    key={m.cropId}
                    className="info-box-card"
                    style={{ cursor: 'pointer' }}
                    onClick={() => navigate(`/crop/${m.cropId}`)}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.4rem' }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '0.45rem' }}>
                        <Store size={17} color="#1B5E20" />
                        <strong style={{ fontSize: '0.92rem' }}>{title}</strong>
                      </div>
                      <strong style={{ color: '#1B5E20', fontSize: '0.95rem' }}>
                        ₹ {m.avgModal?.toLocaleString()} / {t('quintals')}
                      </strong>
                    </div>

                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.35rem', marginTop: '0.4rem' }}>
                      <span style={{ fontSize: '0.66rem', fontWeight: 700, padding: '0.12rem 0.4rem', borderRadius: '6px', background: m.provenanceType === 'live_api' ? '#E8F5E9' : '#ECEFF1', color: m.provenanceType === 'live_api' ? '#1B5E20' : '#37474F' }}>
                        {m.provenanceType === 'live_api' ? t('provenanceLiveApi') : t('provenanceCachedDb')}
                      </span>
                      <span style={{ fontSize: '0.66rem', fontWeight: 700, padding: '0.12rem 0.4rem', borderRadius: '6px', background: m.isStale ? '#FFEBEE' : '#FFF8E1', color: m.isStale ? '#C62828' : '#E65100' }}>
                        {m.freshnessStatus === 'fresh' ? t('freshnessFresh') : m.freshnessStatus === 'aging' ? t('freshnessAging') : t('freshnessStale')}
                      </span>
                      <span style={{ fontSize: '0.66rem', color: '#546E7A', padding: '0.12rem 0.4rem', background: '#F5F5F5', borderRadius: '6px' }}>
                        {t('observationDateLabel')}: {m.observationDate || m.latestDate}
                      </span>
                    </div>

                    <div style={{ marginTop: '0.45rem', fontSize: '0.75rem', color: '#455A64', display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: '0.3rem' }}>
                      <span>{t('priceRange')}: ₹{m.minModal?.toLocaleString()} - ₹{m.maxModal?.toLocaleString()}</span>
                      {m.mspPrice && <span>{t('mspGovt')}: ₹{m.mspPrice.toLocaleString()}</span>}
                    </div>
                  </div>
                );
              })
            )}
          </div>
        )}

        {/* Dated Records List */}
        {!loading && historyData?.records?.length > 0 && (
          <div className="info-box-card" style={{ marginTop: '0.85rem' }}>
            <h4 className="info-box-title">
              {lang === 'mr' ? `ऐतिहासिक बाजार नोंदी (${historyData.count})` : `Dated Market Records (${historyData.count})`}
            </h4>
            <div style={{ display: 'flex', flexDirection: 'column', gap: '0.45rem' }}>
              {historyData.records.slice(0, 30).map((rec, idx) => {
                const cObj = cropLookup[rec.cropId];
                const title = cObj ? (lang === 'mr' ? cObj.name_mr : cObj.name_en) : rec.cropId;
                return (
                  <div key={`${rec.market}-${rec.cropId}-${rec.observationDate}-${idx}`} className="mandi-market-row" style={{ fontSize: '0.76rem', alignItems: 'center' }}>
                    <div>
                      <strong>{title}</strong> • {rec.market}
                      <div style={{ fontSize: '0.66rem', color: '#607D8B' }}>
                        {rec.observationDate} • {rec.dataSource}
                        {rec.arrivalQuantity ? ` • ${rec.arrivalQuantity} qtl` : ''}
                      </div>
                    </div>
                    <strong>₹ {Math.round(rec.modalPrice).toLocaleString()}</strong>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </main>
    </div>
  );
}