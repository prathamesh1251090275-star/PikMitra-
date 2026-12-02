import React from 'react';

export default function RadialGauge({ score = null, label = 'योग्यता', size = 130, strokeWidth = 10 }) {
  const hasNumericScore = score !== null && score !== undefined && score !== '' && Number.isFinite(Number(score));
  const clampedScore = hasNumericScore ? Math.max(0, Math.min(100, Number(score))) : 0;
  const radius = (size - strokeWidth) / 2;
  const circumference = 2 * Math.PI * radius;
  const strokeDashoffset = circumference - (clampedScore / 100) * circumference;

  let strokeColor = '#90A4AE';
  if (hasNumericScore) {
    strokeColor = '#2E7D32';
    if (clampedScore < 80 && clampedScore >= 70) strokeColor = '#F57C00';
    if (clampedScore < 70) strokeColor = '#D32F2F';
  }

  return (
    <div className="radial-gauge" style={{ width: size, height: size }}>
      <svg width={size} height={size} className="gauge-svg">
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          stroke="#E8F5E9"
          strokeWidth={strokeWidth}
          fill="transparent"
        />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          stroke={strokeColor}
          strokeWidth={strokeWidth}
          strokeDasharray={circumference}
          strokeDashoffset={strokeDashoffset}
          strokeLinecap="round"
          fill="transparent"
          transform={`rotate(-90 ${size / 2} ${size / 2})`}
          style={{ transition: 'stroke-dashoffset 0.8s ease-in-out' }}
        />
      </svg>
      <div className="gauge-text">
        <span className="gauge-number">{hasNumericScore ? `${Math.round(clampedScore)}%` : '—'}</span>
        <span className="gauge-label">{label}</span>
      </div>
    </div>
  );
}
