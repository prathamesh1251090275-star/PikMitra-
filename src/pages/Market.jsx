import React, { useEffect, useMemo, useRef, useState } from 'react';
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
  Database,
  Info,
  Clock,
} from 'lucide-react';

function getProvenanceBadge(item, t) {
  if (!item) return { label: t('provenanceCachedDb'), bg: '#ECEFF1', color: '#37474F', border: '#CFD8DC' };
  if (item.isSeeded || item.originType === 'seeded') {
    return { label: t('provenanceSeeded'), bg: '#FFF3E0', color: '#BF360C', border: '#FFCC80' };
  }
  if (item.originType === 'historical_import') {
    return { label: t('provenanceHistoricalImport'), bg: '#E3F2FD', color: '#1565C0', border: '#90CAF9' };
  }
  if (item.provenanceType === 'live_api') {
    return { label: t('provenanceLiveApi'), bg: '#E8F5E9', color: '#1B5E20', border: '#A5D6A7' };
  }
  if (item.provenanceType === 'cached_api') {
    return { label: t('provenanceCachedApi'), bg: '#E0F2F1', color: '#00695C', border: '#80CBC4' };
  }
  return { label: t('provenanceCachedDb'), bg: '#ECEFF1', color: '#37474F', border: '#CFD8DC' };
}

function getFreshnessBadge(item, t) {
  const status = item?.freshnessStatus;
  if (!status || status === 'unavailable') return null;
  const ageSuffix = item.priceAgeDays !== null && item.priceAgeDays !== undefined
    ? ` • ${t('priceAgeDaysLabel', { days: item.priceAgeDays })}`
    : '';
  if (status === 'fresh') {
    return { label: `${t('freshnessFresh')}${ageSuffix}`, bg: '#E8F5E9', color: '#1B5E20' };
  }
  if (status === 'aging') {
    return { label: `${t('freshnessAging')}${ageSuffix}`, bg: '#FFF8E1', color: '#E65100' };
  }
  return { label: `${t('freshnessStale')}${ageSuffix}`, bg: '#FFEBEE', color: '#C62828' };
}

function formatDateIso(d) {
  const yyyy = d.getFullYear();
  const mm = String(d.getMonth() + 1).padStart(2, '0');
  const dd = String(d.getDate()).padStart(2, '0');
  return `${yyyy}-${mm}-${dd}`;
}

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
  const [activePreset, setActivePreset] = useState('all'); // 'all' | '30d' | '90d' | '180d' | 'custom'
  const [historyData, setHistoryData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [errorMsg, setErrorMsg] = useState(null);

  const historySeqRef = useRef(0);
  const historyAbortRef = useRef(null);

  const loadHistory = async (overrides = {}) => {
    if (!district || !String(district).trim()) {
      setErrorMsg(t('missingDistrictError'));
      return;
    }

    if (historyAbortRef.current) {
      historyAbortRef.current.abort();
    }
    const controller = new AbortController();
    historyAbortRef.current = controller;
    const reqId = ++historySeqRef.current;

    setLoading(true);
    setErrorMsg(null);
    try {
      const data = await fetchMarketHistory({
        targetDistrict: district,
        cropId: (overrides.cropId !== undefined ? overrides.cropId : selectedCrop) || null,
        date: (overrides.date !== undefined ? overrides.date : targetDate) || null,
        startDate: (overrides.startDate !== undefined ? overrides.startDate : startDate) || null,
        endDate: (overrides.endDate !== undefined ? overrides.endDate : endDate) || null,
        signal: controller.signal,
      });
      if (reqId !== historySeqRef.current || controller.signal.aborted) return;
      setHistoryData(data);
    } catch (err) {
      if (err?.name === 'AbortError' || controller.signal.aborted) return;
      if (reqId !== historySeqRef.current) return;
      setErrorMsg(err?.message || 'Unable to load mandi history');
    } finally {
      if (reqId === historySeqRef.current) {
        setLoading(false);
      }
    }
  };

  useEffect(() => {
    loadHistory();
    return () => {
      if (historyAbortRef.current) {
        historyAbortRef.current.abort();
      }
    };
  }, [district, selectedCrop, targetDate, startDate, endDate]);

  const applyRangePreset = (presetKey) => {
    setTargetDate('');
    setActivePreset(presetKey);
    if (presetKey === 'all') {
      setStartDate('');
      setEndDate('');
      return;
    }
    const days = presetKey === '30d' ? 30 : presetKey === '90d' ? 90 : 180;
    const today = new Date();
    const fromDate = new Date(today.getTime() - days * 86400000);
    setStartDate(formatDateIso(fromDate));
    setEndDate(formatDateIso(today));
  };

  const handleRefresh = async () => {
    if (!district || !String(district).trim()) {
      setErrorMsg(t('missingDistrictError'));
      return;
    }
    setRefreshing(true);
    setErrorMsg(null);
    try {
      await refreshMandiPrices({
        targetDistrict: district,
        cropId: selectedCrop || null,
        date: targetDate || null,
        startDate: startDate || null,
        endDate: endDate || null,
      });
      await loadHistory();
    } catch (err) {
      setErrorMsg(err?.message || 'Refresh failed');
    } finally {
      setRefreshing(false);
    }
  };

  const cropLookup = useMemo(
    () => Object.fromEntries(catalogCrops.map((c) => [c.id, c])),
    [catalogCrops]
  );

  const summaryCards = useMemo(
    () => Object.values(districtMandi || {}).filter((m) => !selectedCrop || m.cropId === selectedCrop),
    [districtMandi, selectedCrop]
  );

  const selectedCropObj = selectedCrop ? cropLookup[selectedCrop] : null;
  const selectedCropTitle = selectedCropObj
    ? (lang === 'mr' ? selectedCropObj.name_mr : selectedCropObj.name_en)
    : selectedCrop;
  const storedCropSummary = selectedCrop ? districtMandi?.[selectedCrop] : null;

  const activeSync = historyData?.sync || marketMeta?.sync;
  const activeApiStatus = historyData?.apiStatus || marketMeta?.apiStatus;

  const distinctDatesCount = useMemo(() => {
    const tDetails = historyData?.trend;
    if (tDetails && (tDetails.recentWindowDates || tDetails.precedingWindowDates)) {
      return (tDetails.recentWindowDates || 0) + (tDetails.precedingWindowDates || 0);
    }
    const recs = historyData?.records || [];
    if (recs.length > 0) {
      return new Set(recs.map((r) => r.observationDate).filter(Boolean)).size;
    }
    return storedCropSummary?.observationDate ? 1 : 0;
  }, [historyData, storedCropSummary]);

  // Build daily points for inline SVG price chart when single crop is selected & >= 2 distinct dates exist
  const chartPoints = useMemo(() => {
    if (!selectedCrop || !Array.isArray(historyData?.records) || historyData.records.length === 0) {
      return [];
    }
    const byDate = new Map();
    for (const r of historyData.records) {
      if (!r.observationDate || typeof r.modalPrice !== 'number' || !Number.isFinite(r.modalPrice)) continue;
      if (!byDate.has(r.observationDate)) {
        byDate.set(r.observationDate, { modals: [], mins: [], maxs: [] });
      }
      const bucket = byDate.get(r.observationDate);
      bucket.modals.push(r.modalPrice);
      if (typeof r.minPrice === 'number' && Number.isFinite(r.minPrice)) bucket.mins.push(r.minPrice);
      if (typeof r.maxPrice === 'number' && Number.isFinite(r.maxPrice)) bucket.maxs.push(r.maxPrice);
    }
    const points = Array.from(byDate.entries())
      .sort(([d1], [d2]) => d1.localeCompare(d2))
      .map(([dateStr, b]) => {
        const modalAvg = b.modals.reduce((a, v) => a + v, 0) / b.modals.length;
        const minVal = b.mins.length ? Math.min(...b.mins) : modalAvg;
        const maxVal = b.maxs.length ? Math.max(...b.maxs) : modalAvg;
        return { date: dateStr, modal: modalAvg, min: minVal, max: maxVal };
      });
    return points.length >= 2 ? points : [];
  }, [selectedCrop, historyData]);

  const renderApiStatusBanner = () => {
    if (!activeSync && !activeApiStatus) return null;
    const statusCode = activeSync?.status || activeApiStatus?.status;
    const errorCode = activeSync?.error_code;
    const isConnected = Boolean(activeApiStatus?.isConnected || activeSync?.source_used === 'live_api' || activeSync?.source_used === 'cached_api');

    if (isConnected) {
      return (
        <div
          data-testid="market-api-status-banner"
          style={{
            marginTop: '0.65rem',
            padding: '0.5rem 0.65rem',
            borderRadius: '8px',
            background: '#E8F5E9',
            border: '1px solid #A5D6A7',
            fontSize: '0.72rem',
            color: '#1B5E20',
            display: 'flex',
            alignItems: 'center',
            gap: '0.4rem',
          }}
        >
          <CheckCircle2 size={15} color="#1B5E20" />
          <span>
            <strong>{t('apiConnectedBadge')}</strong>
            {activeSync?.provider ? ` (${activeSync.provider})` : ''}
          </span>
        </div>
      );
    }

    if (statusCode === 'historical_api_not_configured' || errorCode === 'historical_api_not_configured') {
      return (
        <div
          data-testid="market-api-status-banner"
          style={{
            marginTop: '0.65rem',
            padding: '0.55rem 0.65rem',
            borderRadius: '8px',
            background: '#FFF8E1',
            border: '1px solid #FFE082',
            fontSize: '0.72rem',
            color: '#8D4E00',
            display: 'flex',
            alignItems: 'flex-start',
            gap: '0.4rem',
          }}
        >
          <Info size={15} color="#E65100" style={{ flexShrink: 0, marginTop: '1px' }} />
          <span>{t('apiHistoricalRangeNotConfiguredNote')}</span>
        </div>
      );
    }

    if (statusCode === 'api_not_configured' || statusCode === 'not_configured' || errorCode === 'api_not_configured') {
      return (
        <div
          data-testid="market-api-status-banner"
          style={{
            marginTop: '0.65rem',
            padding: '0.55rem 0.65rem',
            borderRadius: '8px',
            background: '#ECEFF1',
            border: '1px solid #CFD8DC',
            fontSize: '0.72rem',
            color: '#37474F',
            display: 'flex',
            alignItems: 'flex-start',
            gap: '0.4rem',
          }}
        >
          <Database size={15} color="#455A64" style={{ flexShrink: 0, marginTop: '1px' }} />
          <div>
            <strong style={{ display: 'block' }}>{t('apiNotConfiguredBadge')}</strong>
            <span>{t('apiNotConfiguredNote')}</span>
          </div>
        </div>
      );
    }

    const friendlyMessage = errorCode === 'rate_limited'
      ? t('apiRateLimitedNote')
      : errorCode === 'upstream_unreachable'
        ? t('apiUnreachableNote')
        : t('apiUnavailableFallbackNote');

    return (
      <div
        data-testid="market-api-status-banner"
        style={{
          marginTop: '0.65rem',
          padding: '0.55rem 0.65rem',
          borderRadius: '8px',
          background: '#FFF8E1',
          border: '1px solid #FFE082',
          fontSize: '0.72rem',
          color: '#8D4E00',
          display: 'flex',
          alignItems: 'flex-start',
          gap: '0.4rem',
        }}
      >
        <AlertCircle size={15} color="#E65100" style={{ flexShrink: 0, marginTop: '1px' }} />
        <span>
          {friendlyMessage}
          {activeSync?.retry_after_seconds ? ` (~${activeSync.retry_after_seconds}s)` : ''}
        </span>
      </div>
    );
  };

  const renderSummaryCard = (m) => {
    const cObj = cropLookup[m.cropId];
    const title = cObj ? (lang === 'mr' ? cObj.name_mr : cObj.name_en) : m.cropId;
    const provBadge = getProvenanceBadge(m, t);
    const freshBadge = getFreshnessBadge(m, t);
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
          <span style={{ fontSize: '0.66rem', fontWeight: 700, padding: '0.12rem 0.4rem', borderRadius: '6px', background: provBadge.bg, color: provBadge.color, border: `1px solid ${provBadge.border}` }}>
            {provBadge.label}
          </span>
          {freshBadge && (
            <span style={{ fontSize: '0.66rem', fontWeight: 700, padding: '0.12rem 0.4rem', borderRadius: '6px', background: freshBadge.bg, color: freshBadge.color }}>
              {freshBadge.label}
            </span>
          )}
          <span style={{ fontSize: '0.66rem', color: '#546E7A', padding: '0.12rem 0.4rem', background: '#F5F5F5', borderRadius: '6px' }}>
            {t('observationDateLabel')}: {m.observationDate || m.latestDate}
          </span>
          {m.retrievedAt && (
            <span style={{ fontSize: '0.66rem', color: '#607D8B', padding: '0.12rem 0.4rem', background: '#FAFAFA', borderRadius: '6px' }}>
              {t('retrievedAtLabel')}: {String(m.retrievedAt).slice(0, 10)}
            </span>
          )}
        </div>

        <div style={{ marginTop: '0.45rem', fontSize: '0.75rem', color: '#455A64', display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: '0.3rem' }}>
          <span>{t('priceRange')}: ₹{m.minModal?.toLocaleString()} - ₹{m.maxModal?.toLocaleString()}</span>
          {m.mspPrice && <span>{t('mspGovt')}: ₹{m.mspPrice.toLocaleString()}</span>}
        </div>
      </div>
    );
  };

  const hasZeroHistoryRecords = !loading
    && historyData
    && historyData.dateStatus !== 'unavailable_for_date'
    && (!historyData.records || historyData.records.length === 0);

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
        {/* Controls Card: Crop, Date, Quick Range Presets, Live Refresh */}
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

            {/* Quick Historical Range Presets */}
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: '0.35rem' }}>
              {[
                { key: 'all', label: t('rangeAll') },
                { key: '30d', label: t('range30d') },
                { key: '90d', label: t('range90d') },
                { key: '180d', label: t('range180d') },
              ].map((preset) => {
                const isActive = activePreset === preset.key && !targetDate;
                return (
                  <button
                    key={preset.key}
                    type="button"
                    onClick={() => applyRangePreset(preset.key)}
                    style={{
                      padding: '0.35rem 0.25rem',
                      borderRadius: '8px',
                      border: `1px solid ${isActive ? '#1B5E20' : '#CFD8DC'}`,
                      background: isActive ? '#E8F5E9' : '#FAFAFA',
                      color: isActive ? '#1B5E20' : '#455A64',
                      fontSize: '0.72rem',
                      fontWeight: 700,
                      cursor: 'pointer',
                    }}
                  >
                    {preset.label}
                  </button>
                );
              })}
            </div>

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
                      setActivePreset('custom');
                    } else {
                      setActivePreset('all');
                    }
                  }}
                  style={{ width: '100%', padding: '0.42rem', borderRadius: '8px', border: '1px solid #CFD8DC', fontSize: '0.78rem' }}
                />
              </div>
              <div style={{ display: 'flex', alignItems: 'flex-end' }}>
                <button
                  type="button"
                  onClick={() => applyRangePreset('all')}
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
                    setActivePreset('custom');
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
                    setActivePreset('custom');
                  }}
                  style={{ width: '100%', padding: '0.42rem', borderRadius: '8px', border: '1px solid #CFD8DC', fontSize: '0.78rem' }}
                />
              </div>
            </div>
          </div>

          {renderApiStatusBanner()}
        </div>

        {errorMsg && (
          <div className="warning-banner" style={{ marginTop: '0.8rem' }}>
            <AlertCircle size={18} color="#C62828" />
            <span style={{ fontSize: '0.78rem' }}>{errorMsg}</span>
          </div>
        )}

        {loading && (
          <div className="info-box-card" style={{ marginTop: '0.85rem', display: 'flex', alignItems: 'center', gap: '0.5rem', color: '#1B5E20' }} data-testid="market-loading-card">
            <Clock size={16} />
            <span style={{ fontSize: '0.8rem', fontWeight: 600 }}>{t('loadingMarketHistory')}</span>
          </div>
        )}

        {/* Historical 90d Trend Card when single crop selected */}
        {selectedCrop && historyData?.trend && (
          <div className="info-box-card" style={{ marginTop: '0.85rem' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '0.5rem' }}>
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
            {historyData.trend.trendStatus === 'computed' ? (
              <p style={{ margin: '0.35rem 0 0 0', fontSize: '0.72rem', color: '#455A64' }}>
                90d avg: ₹{Math.round(historyData.trend.recentWindowAvg).toLocaleString()} ({historyData.trend.recentWindowDates} dates) vs preceding 90d avg: ₹{Math.round(historyData.trend.precedingWindowAvg).toLocaleString()} ({historyData.trend.precedingWindowDates} dates)
              </p>
            ) : (
              <div style={{ margin: '0.35rem 0 0 0', fontSize: '0.71rem', color: '#607D8B', lineHeight: 1.35 }}>
                <div><strong>{t('storedDatesCountLabel', { count: distinctDatesCount })}</strong></div>
                <div>{t('trendRequirementHint')}</div>
              </div>
            )}
          </div>
        )}

        {/* Lightweight SVG Price History Chart when single crop has >= 2 distinct dates */}
        {chartPoints.length >= 2 && (() => {
          const allPrices = chartPoints.flatMap((p) => [p.min, p.max, p.modal]);
          const minY = Math.min(...allPrices);
          const maxY = Math.max(...allPrices);
          const spanY = Math.max(100, maxY - minY);
          const padLeft = 42;
          const padRight = 12;
          const padTop = 14;
          const padBottom = 22;
          const width = 320;
          const height = 125;
          const plotW = width - padLeft - padRight;
          const plotH = height - padTop - padBottom;
          const xFor = (idx) => padLeft + (idx / Math.max(1, chartPoints.length - 1)) * plotW;
          const yFor = (val) => padTop + (1 - (val - minY) / spanY) * plotH;
          const polylinePoints = chartPoints.map((p, idx) => `${xFor(idx).toFixed(1)},${yFor(p.modal).toFixed(1)}`).join(' ');

          return (
            <div className="info-box-card" style={{ marginTop: '0.85rem' }} data-testid="price-history-chart">
              <h4 className="info-box-title" style={{ marginBottom: '0.35rem' }}>{t('priceHistoryChartTitle')}</h4>
              <svg viewBox={`0 0 ${width} ${height}`} style={{ width: '100%', height: 'auto', display: 'block' }} role="img" aria-label={t('priceHistoryChartTitle')}>
                <line x1={padLeft} y1={padTop} x2={width - padRight} y2={padTop} stroke="#ECEFF1" strokeDasharray="3,3" />
                <line x1={padLeft} y1={padTop + plotH} x2={width - padRight} y2={padTop + plotH} stroke="#CFD8DC" />
                <text x={padLeft - 4} y={padTop + 4} textAnchor="end" fontSize="9" fill="#607D8B">
                  ₹{Math.round(maxY).toLocaleString()}
                </text>
                <text x={padLeft - 4} y={padTop + plotH} textAnchor="end" fontSize="9" fill="#607D8B">
                  ₹{Math.round(minY).toLocaleString()}
                </text>
                {chartPoints.map((p, idx) => (
                  <line
                    key={`bar-${p.date}`}
                    x1={xFor(idx)}
                    x2={xFor(idx)}
                    y1={yFor(p.max)}
                    y2={yFor(p.min)}
                    stroke="#A5D6A7"
                    strokeWidth="4"
                    strokeLinecap="round"
                  />
                ))}
                <polyline fill="none" stroke="#1B5E20" strokeWidth="2.2" points={polylinePoints} />
                {chartPoints.map((p, idx) => (
                  <circle key={`dot-${p.date}`} cx={xFor(idx)} cy={yFor(p.modal)} r="3.2" fill="#1B5E20" />
                ))}
                <text x={padLeft} y={height - 5} textAnchor="start" fontSize="9" fill="#607D8B">
                  {chartPoints[0].date}
                </text>
                <text x={width - padRight} y={height - 5} textAnchor="end" fontSize="9" fill="#607D8B">
                  {chartPoints[chartPoints.length - 1].date}
                </text>
              </svg>
            </div>
          );
        })()}

        {/* Exact-date unavailability banner */}
        {!loading && historyData?.dateStatus === 'unavailable_for_date' && (
          <div className="info-box-card" style={{ marginTop: '0.85rem', background: '#FFF8E1', border: '1px solid #FFE082' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '0.45rem', color: '#E65100' }}>
              <Calendar size={18} />
              <strong>{historyData.message || t('noPriceForDateMsg')}</strong>
            </div>
          </div>
        )}

        {/* Informative Empty-Window Card + Latest Snapshot / MSP Baseline whenever records list is empty */}
        {hasZeroHistoryRecords && (
          <div style={{ marginTop: '0.85rem', display: 'flex', flexDirection: 'column', gap: '0.65rem' }} data-testid="empty-history-card">
            <div className="info-box-card" style={{ background: '#FFF8E1', border: '1px solid #FFE082' }}>
              <strong style={{ display: 'block', fontSize: '0.84rem', color: '#8D4E00', marginBottom: '0.3rem' }}>
                {t('noRecordsInWindowTitle')}
              </strong>
              {storedCropSummary && (startDate || endDate) ? (
                <>
                  <p style={{ margin: 0, fontSize: '0.74rem', color: '#5D4037', lineHeight: 1.4 }}>
                    {t('noRecordsInWindowWithLatest', {
                      from: startDate || '—',
                      to: endDate || '—',
                      latestDate: storedCropSummary.observationDate || storedCropSummary.latestDate || '—',
                      days: storedCropSummary.priceAgeDays ?? '—',
                    })}
                  </p>
                  <button
                    type="button"
                    onClick={() => applyRangePreset('all')}
                    style={{
                      marginTop: '0.55rem',
                      padding: '0.4rem 0.7rem',
                      borderRadius: '8px',
                      border: '1px solid #1B5E20',
                      background: '#E8F5E9',
                      color: '#1B5E20',
                      fontSize: '0.74rem',
                      fontWeight: 700,
                      cursor: 'pointer',
                    }}
                  >
                    {t('showAllStoredBtn', { date: storedCropSummary.observationDate || storedCropSummary.latestDate || '' })}
                  </button>
                </>
              ) : (
                <p style={{ margin: 0, fontSize: '0.74rem', color: '#5D4037', lineHeight: 1.4 }}>
                  {selectedCrop
                    ? t('noRecordsForCropInDistrict', { crop: selectedCropTitle, district: districtName })
                    : t('marketUnavailableNote')}
                </p>
              )}
            </div>

            {storedCropSummary && renderSummaryCard(storedCropSummary)}

            {selectedCropObj && (
              <div className="info-box-card" data-testid="msp-reference-fallback">
                <h4 className="info-box-title" style={{ marginBottom: '0.4rem' }}>{t('mspFallbackCardTitle')}</h4>
                <div className="key-value-list">
                  <div className="kv-row">
                    <span>{t('mspGovt')}</span>
                    <strong>
                      {selectedCropObj.mspPrice
                        ? `₹ ${Number(selectedCropObj.mspPrice).toLocaleString()} / ${t('quintals')}`
                        : t('notRecordedLabel')}
                    </strong>
                  </div>
                  <div className="kv-row">
                    <span>{t('approxYield')}</span>
                    <strong>
                      {selectedCropObj.yieldPerAcreMin} - {selectedCropObj.yieldPerAcreMax} {t('quintalPerAcre')}
                    </strong>
                  </div>
                  <div className="kv-row">
                    <span>{t('peakArrivals')}</span>
                    <strong>{lang === 'mr' ? selectedCropObj.peakArrival_mr : selectedCropObj.peakArrival_en}</strong>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => navigate(`/crop/${selectedCropObj.id}`)}
                  style={{
                    marginTop: '0.55rem',
                    width: '100%',
                    padding: '0.45rem',
                    borderRadius: '8px',
                    border: '1px solid #1B5E20',
                    background: '#E8F5E9',
                    color: '#1B5E20',
                    fontSize: '0.76rem',
                    fontWeight: 700,
                    cursor: 'pointer',
                  }}
                >
                  {t('viewCropFullGuide')}
                </button>
              </div>
            )}

            {Object.keys(districtMandi || {}).length > 0 && (
              <div className="info-box-card">
                <div style={{ fontSize: '0.74rem', fontWeight: 700, color: '#37474F', marginBottom: '0.4rem' }}>
                  {t('availableDistrictCropsLabel', { district: districtName })}
                </div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.35rem' }}>
                  {Object.keys(districtMandi).map((cid) => {
                    const cObj = cropLookup[cid];
                    const label = cObj ? (lang === 'mr' ? cObj.name_mr : cObj.name_en) : cid;
                    return (
                      <button
                        key={cid}
                        type="button"
                        onClick={() => {
                          setSelectedCrop(cid);
                          applyRangePreset('all');
                        }}
                        style={{
                          padding: '0.28rem 0.55rem',
                          borderRadius: '6px',
                          border: '1px solid #A5D6A7',
                          background: cid === selectedCrop ? '#1B5E20' : '#F1F8E9',
                          color: cid === selectedCrop ? '#FFF' : '#1B5E20',
                          fontSize: '0.72rem',
                          fontWeight: 600,
                          cursor: 'pointer',
                        }}
                      >
                        {label}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        )}

        {/* Latest District Summary Cards (when not filtering to a missing exact date or range) */}
        {historyData?.dateStatus !== 'unavailable_for_date' && !targetDate && !startDate && !endDate && summaryCards.length > 0 && (
          <div style={{ marginTop: '0.85rem', display: 'flex', flexDirection: 'column', gap: '0.65rem' }}>
            {summaryCards.map(renderSummaryCard)}
          </div>
        )}

        {/* Dated Records List */}
        {!loading && historyData?.records?.length > 0 && (
          <div className="info-box-card" style={{ marginTop: '0.85rem' }}>
            <h4 className="info-box-title">
              {lang === 'mr' ? `ऐतिहासिक बाजार नोंदी (${historyData.count})` : `Dated Market Records (${historyData.count})`}
            </h4>
            <div style={{ display: 'flex', flexDirection: 'column', gap: '0.55rem' }}>
              {historyData.records.slice(0, 30).map((rec, idx) => {
                const cObj = cropLookup[rec.cropId];
                const title = cObj ? (lang === 'mr' ? cObj.name_mr : cObj.name_en) : rec.cropId;
                const provBadge = getProvenanceBadge(rec, t);
                const freshBadge = getFreshnessBadge(rec, t);
                return (
                  <div key={`${rec.market}-${rec.cropId}-${rec.observationDate}-${idx}`} className="mandi-market-row" style={{ fontSize: '0.76rem', alignItems: 'flex-start', flexDirection: 'column', gap: '0.28rem', paddingBottom: '0.45rem', borderBottom: '1px solid #ECEFF1' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', width: '100%', alignItems: 'center', gap: '0.4rem' }}>
                      <div>
                        <strong>{title}</strong> • {rec.market}
                      </div>
                      <strong style={{ color: '#1B5E20' }}>₹ {Math.round(rec.modalPrice).toLocaleString()}</strong>
                    </div>
                    <div style={{ fontSize: '0.67rem', color: '#546E7A', display: 'flex', flexWrap: 'wrap', gap: '0.35rem', alignItems: 'center' }}>
                      <span>{t('observationDateLabel')}: {rec.observationDate || t('notRecordedLabel')}</span>
                      {rec.retrievedAt && <span>• {t('retrievedAtLabel')}: {String(rec.retrievedAt).slice(0, 10)}</span>}
                      {rec.minPrice !== null && rec.minPrice !== undefined && rec.maxPrice !== null && rec.maxPrice !== undefined && (
                        <span>• {t('minPriceLabel')} ₹{Math.round(rec.minPrice).toLocaleString()} – {t('maxPriceLabel')} ₹{Math.round(rec.maxPrice).toLocaleString()}</span>
                      )}
                      {rec.arrivalQuantity ? <span>• {rec.arrivalQuantity} qtl</span> : null}
                    </div>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.3rem', alignItems: 'center' }}>
                      <span style={{ fontSize: '0.63rem', fontWeight: 700, padding: '0.1rem 0.35rem', borderRadius: '5px', background: provBadge.bg, color: provBadge.color, border: `1px solid ${provBadge.border}` }}>
                        {provBadge.label}
                      </span>
                      {freshBadge && (
                        <span style={{ fontSize: '0.63rem', fontWeight: 700, padding: '0.1rem 0.35rem', borderRadius: '5px', background: freshBadge.bg, color: freshBadge.color }}>
                          {freshBadge.label}
                        </span>
                      )}
                      <span style={{ fontSize: '0.64rem', color: '#607D8B' }}>{rec.dataSource}</span>
                    </div>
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