import { useState } from 'react';
import { CheckCircle2, AlertTriangle, XCircle, Info } from 'lucide-react';

// Status colours are reserved for state and always ship with an icon + label,
// never colour alone. Validated against the dark surface.
export const STATUS = {
  pass: { color: '#0aac23', label: 'Passed', Icon: CheckCircle2 },
  warning: { color: '#fbb315', label: 'Warning', Icon: AlertTriangle },
  fail: { color: '#dc3c3d', label: 'Failed', Icon: XCircle },
  info: { color: '#94a3b8', label: 'Info', Icon: Info },
};

// Two-series categorical pair (you vs competitor), validated on #0f172a:
// CVD ΔE 27.5, normal-vision ΔE 33.3, both ≥ 3:1 contrast.
export const SERIES = { a: '#338ced', b: '#e76624' };

export const scoreStatus = (score) => (score >= 80 ? 'pass' : score >= 55 ? 'warning' : 'fail');

export const CATEGORY_ORDER = ['seo', 'aeo', 'geo', 'aio', 'performance', 'security'];

export const CATEGORY_LABELS = {
  seo: 'SEO',
  aeo: 'AEO',
  geo: 'GEO',
  aio: 'AIO',
  security: 'Security',
  performance: 'Performance',
};

export const CATEGORY_INFO = {
  seo: 'Google search basics',
  aeo: 'Answer-ready content',
  geo: 'ChatGPT, Perplexity & Claude',
  aio: 'Google AI Overviews',
  security: 'HTTPS, SSL & headers',
  performance: 'Speed & page weight',
};

/** Where each category's details live: [tab, sub-tab]. */
export const CATEGORY_TAB = {
  seo: 'seo:checks',
  aeo: 'ai:aeo',
  geo: 'ai:geo',
  aio: 'ai:aio',
  security: 'security',
  performance: 'performance',
};

/** Secondary tab row inside a main tab. */
export const SubTabs = ({ items, value, onChange }) => (
  <div className="flex flex-wrap gap-1.5 mb-6" role="tablist">
    {items.map((t) => (
      <button
        key={t.key}
        role="tab"
        aria-selected={value === t.key}
        onClick={() => onChange(t.key)}
        className={`inline-flex items-center gap-2 px-3.5 py-1.5 rounded-lg text-xs font-medium border transition-colors ${
          value === t.key
            ? 'bg-violet-500/15 border-violet-400/40 text-white'
            : 'bg-white/[0.03] border-white/[0.06] text-slate-400 hover:text-slate-200'
        }`}
      >
        {t.label}
        {t.score != null && <span className="tabular-nums text-slate-400">{t.score}</span>}
      </button>
    ))}
  </div>
);

export const Card = ({ children, className = '', ...rest }) => (
  <div className={`bg-slate-900/40 border border-white/[0.06] rounded-2xl backdrop-blur-md ${className}`} {...rest}>
    {children}
  </div>
);

export const CardHeader = ({ title, subtitle, right }) => (
  <div className="flex items-start justify-between gap-4 px-5 pt-5 pb-3">
    <div>
      <h3 className="text-sm font-semibold text-white">{title}</h3>
      {subtitle && <p className="text-xs text-slate-400 mt-0.5">{subtitle}</p>}
    </div>
    {right}
  </div>
);

export const StatusBadge = ({ status, compact = false }) => {
  const s = STATUS[status] || STATUS.info;
  const Icon = s.Icon;
  return (
    <span className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-300 whitespace-nowrap">
      <Icon size={compact ? 14 : 16} style={{ color: s.color }} aria-hidden="true" />
      {!compact && s.label}
      {compact && <span className="sr-only">{s.label}</span>}
    </span>
  );
};

/** Score ring: a single headline number with a meter. Grade + label carry meaning, not colour. */
export const ScoreRing = ({ score, grade, size = 148, label = 'Overall score' }) => {
  const stroke = 10;
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const status = scoreStatus(score);
  return (
    <div className="relative inline-flex flex-col items-center" role="img" aria-label={`${label}: ${score} out of 100, grade ${grade}`}>
      <svg width={size} height={size} className="-rotate-90">
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="rgba(255,255,255,0.07)" strokeWidth={stroke} />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke={STATUS[status].color}
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={c}
          strokeDashoffset={c * (1 - score / 100)}
          style={{ transition: 'stroke-dashoffset 900ms ease' }}
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        <span className="text-4xl font-bold text-white tabular-nums" style={{ fontFamily: 'Outfit, sans-serif' }}>
          {score}
        </span>
        <span className="text-[11px] uppercase tracking-wider text-slate-400">Grade {grade}</span>
      </div>
    </div>
  );
};

/** Horizontal meter for a 0–100 score. */
export const Meter = ({ value, color, label }) => (
  <div className="h-2 rounded-full bg-white/[0.06] overflow-hidden" role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={value} aria-label={label}>
    <div className="h-full rounded-full" style={{ width: `${Math.max(2, value)}%`, background: color, transition: 'width 700ms ease' }} />
  </div>
);

/** KPI tile: hero number + label + optional context line. */
export const StatTile = ({ icon: Icon, label, value, unit, hint, status }) => (
  <Card className="p-4">
    <div className="flex items-center justify-between mb-3">
      <span className="text-[11px] uppercase tracking-wider text-slate-400 font-medium">{label}</span>
      {Icon && <Icon size={15} className="text-slate-500" aria-hidden="true" />}
    </div>
    <div className="flex items-baseline gap-1">
      <span className="text-2xl font-bold text-white tabular-nums" style={{ fontFamily: 'Outfit, sans-serif' }}>
        {value}
      </span>
      {unit && <span className="text-sm text-slate-400">{unit}</span>}
    </div>
    {(hint || status) && (
      <div className="mt-2 flex items-center gap-2 text-xs text-slate-400">
        {status && <StatusBadge status={status} compact />}
        {hint}
      </div>
    )}
  </Card>
);

/** List of audit checks with icon + label + explanation. */
export const CheckList = ({ checks }) => (
  <ul className="divide-y divide-white/[0.05]">
    {checks.map((c) => (
      <li key={c.id} className="flex gap-3 px-5 py-3.5">
        <div className="pt-0.5">
          <StatusBadge status={c.status} compact />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-baseline justify-between gap-x-3">
            <span className="text-sm font-medium text-slate-100">{c.name}</span>
            <span className="text-[11px] uppercase tracking-wider text-slate-500">{STATUS[c.status]?.label}</span>
          </div>
          <p className="text-xs text-slate-400 mt-0.5 leading-relaxed">{c.message}</p>
          {typeof c.value === 'string' && c.value.length > 0 && c.id !== 'title' && c.id !== 'meta_description' && (
            <code className="mt-1.5 block text-[11px] text-slate-500 truncate">{c.value}</code>
          )}
        </div>
      </li>
    ))}
  </ul>
);

export const BoolMark = ({ value, label }) =>
  value ? (
    <CheckCircle2 size={15} style={{ color: STATUS.pass.color }} aria-label={`${label}: yes`} />
  ) : (
    <span className="text-slate-600" aria-label={`${label}: no`}>—</span>
  );

export const EmptyNote = ({ children }) => (
  <p className="px-5 py-6 text-sm text-slate-500 text-center">{children}</p>
);

export const downloadFile = (filename, content, type) => {
  const blob = new Blob([content], { type });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};

export const toCsv = (rows) =>
  rows
    .map((r) => r.map((v) => `"${String(v ?? '').replace(/"/g, '""')}"`).join(','))
    .join('\n');

/** Site favicon with a letter fallback when the icon can't be loaded. */
export const Favicon = ({ src, domain, className = 'w-7 h-7' }) => {
  const [failed, setFailed] = useState(false);
  if (!src || failed) return <span className="text-lg font-bold text-white">{(domain || '?')[0].toUpperCase()}</span>;
  return <img src={src} alt="" className={className} referrerPolicy="no-referrer" onError={() => setFailed(true)} />;
};
