import { Trophy } from 'lucide-react';
import { CATEGORY_LABELS, CATEGORY_ORDER, Card, CardHeader, EmptyNote, SERIES } from './ui';

const Swatch = ({ color }) => (
  <span className="inline-block w-2.5 h-2.5 rounded-sm shrink-0" style={{ background: color }} aria-hidden="true" />
);

// lowerIsBetter metrics show the winner by smaller value.
const METRICS = [
  { key: 'overall', label: 'Overall score', get: (r) => r.overall_score },
  ...CATEGORY_ORDER.map((cat) => ({ key: cat, label: `${CATEGORY_LABELS[cat]} score`, get: (r) => r.categories[cat]?.score ?? null })),
  { key: 'ttfb', label: 'Time to first byte', get: (r) => r.summary.ttfb_ms, fmt: (v) => `${v} ms`, lowerIsBetter: true },
  { key: 'html', label: 'HTML size', get: (r) => r.summary.html_kb, fmt: (v) => `${v} KB`, lowerIsBetter: true },
  { key: 'words', label: 'Words on page', get: (r) => r.summary.word_count, fmt: (v) => v.toLocaleString() },
  { key: 'internal', label: 'Internal links', get: (r) => r.summary.internal_links },
  { key: 'headers', label: 'Security headers', get: (r) => r.summary.security_headers, fmt: (v) => `${v}/6` },
  { key: 'failed', label: 'Failed checks', get: (r) => r.checks.filter((c) => c.status === 'fail').length, lowerIsBetter: true },
];

/** Two-circle overlap diagram. Circles carry a 2px surface ring where they overlap. */
const Venn = ({ a, b, shared, nameA, nameB }) => {
  const total = Math.max(a + shared, b + shared, 1);
  const rA = 52 + 38 * Math.sqrt((a + shared) / total);
  const rB = 52 + 38 * Math.sqrt((b + shared) / total);
  const union = a + b + shared || 1;
  const overlapFrac = shared / union;
  const d = (rA + rB) * (1 - Math.min(0.85, overlapFrac * 1.4 + 0.12));
  const cx = 170;
  const ax = cx - d / 2;
  const bx = cx + d / 2;
  const xOnlyA = (ax - rA + bx - rB) / 2;
  const xShared = (bx - rB + ax + rA) / 2;
  const xOnlyB = (ax + rA + bx + rB) / 2;
  return (
    <svg viewBox="0 0 340 210" className="w-full max-w-[420px] mx-auto" role="img"
      aria-label={`${a} keywords only on ${nameA}, ${shared} shared, ${b} only on ${nameB}`}>
      <circle cx={ax} cy={105} r={rA} fill={SERIES.a} fillOpacity="0.28" className="stroke-slate-900" strokeWidth="2" />
      <circle cx={bx} cy={105} r={rB} fill={SERIES.b} fillOpacity="0.28" className="stroke-slate-900" strokeWidth="2" />
      <circle cx={ax} cy={105} r={rA} fill="none" stroke={SERIES.a} strokeWidth="1.5" />
      <circle cx={bx} cy={105} r={rB} fill="none" stroke={SERIES.b} strokeWidth="1.5" />
      <text x={xOnlyA} y={110} textAnchor="middle" className="fill-white" style={{ font: '600 22px Outfit, sans-serif' }}>{a}</text>
      <text x={xShared} y={110} textAnchor="middle" className="fill-white" style={{ font: '600 22px Outfit, sans-serif' }}>{shared}</text>
      <text x={xOnlyB} y={110} textAnchor="middle" className="fill-white" style={{ font: '600 22px Outfit, sans-serif' }}>{b}</text>
    </svg>
  );
};

const KeywordColumn = ({ title, color, rows, render }) => (
  <div>
    <div className="flex items-center gap-2 mb-2">
      {color && <Swatch color={color} />}
      <p className="text-xs font-semibold text-slate-200">{title}</p>
      <span className="text-xs text-slate-500">{rows.length}</span>
    </div>
    {rows.length ? (
      <ul className="space-y-1 max-h-[320px] overflow-auto pr-1">
        {rows.map((r) => (
          <li key={r.keyword} className="flex justify-between gap-2 text-xs py-1 border-b border-white/[0.04]">
            <span className="text-slate-300 truncate">{r.keyword}</span>
            <span className="text-slate-500 tabular-nums shrink-0">{render(r)}</span>
          </li>
        ))}
      </ul>
    ) : (
      <p className="text-xs text-slate-600">None</p>
    )}
  </div>
);

const searchMetric = (r, section, field) => {
  const s = r.search?.sections?.[section];
  return s?.status === 'ok' ? s.data?.[field] ?? null : null;
};
const SEARCH_METRICS = [
  { key: 'traffic', label: 'Est. organic traffic', get: (r) => searchMetric(r, 'overview', 'organic_traffic'), fmt: (v) => v.toLocaleString() },
  { key: 'orgkw', label: 'Ranking keywords', get: (r) => searchMetric(r, 'overview', 'organic_keywords'), fmt: (v) => v.toLocaleString() },
  { key: 'refdom', label: 'Referring domains', get: (r) => searchMetric(r, 'backlinks', 'referring_domains'), fmt: (v) => v.toLocaleString() },
  { key: 'ai', label: 'AI answer citations', get: (r) => searchMetric(r, 'ai_visibility', 'mentions'), fmt: (v) => v.toLocaleString() },
];

export const CompareTab = ({ a, b, comparison }) => {
  const kw = comparison.keywords;
  const gap = comparison.keyword_gap?.status === 'ok' ? comparison.keyword_gap.data : null;
  const tech = comparison.technologies;
  let winsA = 0;
  let winsB = 0;

  const metrics = [...METRICS, ...SEARCH_METRICS].filter((m) => m.get(a) != null && m.get(b) != null);
  const cats = CATEGORY_ORDER.filter((cat) => a.categories[cat] && b.categories[cat]);
  const rows = metrics.map((m) => {
    const va = m.get(a);
    const vb = m.get(b);
    let winner = null;
    if (va !== vb) {
      winner = (m.lowerIsBetter ? va < vb : va > vb) ? 'a' : 'b';
      if (winner === 'a') winsA += 1;
      else winsB += 1;
    }
    return { ...m, va, vb, winner };
  });

  return (
    <div className="space-y-6">
      {/* Head to head */}
      <Card className="p-6">
        <div className="grid md:grid-cols-[1fr,auto,1fr] items-center gap-6">
          {[{ r: a, color: SERIES.a, wins: winsA }, null, { r: b, color: SERIES.b, wins: winsB }].map((side, i) =>
            side ? (
              <div key={i} className={`flex items-center gap-4 ${i === 2 ? 'md:flex-row-reverse md:text-right' : ''}`}>
                <div className="w-14 h-14 rounded-2xl flex items-center justify-center text-2xl font-bold text-white tabular-nums"
                  style={{ background: `${side.color}26`, border: `1.5px solid ${side.color}`, fontFamily: 'Outfit, sans-serif' }}>
                  {side.r.overall_score}
                </div>
                <div className="min-w-0">
                  <p className="text-lg font-semibold text-white truncate">{side.r.domain}</p>
                  <p className="text-xs text-slate-400">
                    Grade {side.r.overall_grade} · wins {side.wins} of {metrics.length} metrics
                  </p>
                </div>
              </div>
            ) : (
              <div key={i} className="text-center text-xs font-bold tracking-[0.3em] text-slate-500">VS</div>
            )
          )}
        </div>
      </Card>

      <div className="grid lg:grid-cols-2 gap-6">
        {/* Category scores: grouped bars, direct-labelled */}
        <Card>
          <CardHeader
            title="Score by category"
            right={
              <div className="flex gap-3 text-xs text-slate-300">
                <span className="inline-flex items-center gap-1.5"><Swatch color={SERIES.a} />{a.domain}</span>
                <span className="inline-flex items-center gap-1.5"><Swatch color={SERIES.b} />{b.domain}</span>
              </div>
            }
          />
          <div className="px-5 pb-5 space-y-4">
            {cats.map((cat) => (
              <div key={cat}>
                <p className="text-xs text-slate-400 mb-1.5">{CATEGORY_LABELS[cat]}</p>
                {[{ r: a, c: SERIES.a }, { r: b, c: SERIES.b }].map(({ r, c }) => (
                  <div key={r.domain} className="flex items-center gap-3 mb-[2px] group" title={`${r.domain}: ${r.categories[cat].score}`}>
                    <div className="flex-1 h-3 rounded bg-white/[0.03]">
                      <div className="h-full rounded-r group-hover:brightness-125" style={{ width: `${Math.max(1, r.categories[cat].score)}%`, background: c }} />
                    </div>
                    <span className="text-xs text-slate-300 tabular-nums w-7 text-right">{r.categories[cat].score}</span>
                  </div>
                ))}
              </div>
            ))}
          </div>
        </Card>

        {/* Metric table */}
        <Card>
          <CardHeader title="Head-to-head metrics" />
          <table className="w-full text-xs">
            <thead>
              <tr className="text-[10px] uppercase tracking-wider text-slate-500 border-y border-white/[0.05]">
                <th className="text-left font-medium px-5 py-2">Metric</th>
                <th className="text-right font-medium px-3 py-2"><span className="inline-flex items-center gap-1.5"><Swatch color={SERIES.a} />{a.domain}</span></th>
                <th className="text-right font-medium px-5 py-2"><span className="inline-flex items-center gap-1.5"><Swatch color={SERIES.b} />{b.domain}</span></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.04]">
              {rows.map((m) => (
                <tr key={m.key} className="hover:bg-white/[0.03]">
                  <td className="px-5 py-2 text-slate-300">{m.label}</td>
                  {['a', 'b'].map((side) => (
                    <td key={side} className={`py-2 text-right tabular-nums ${side === 'b' ? 'px-5' : 'px-3'} ${m.winner === side ? 'text-white font-semibold' : 'text-slate-400'}`}>
                      <span className="inline-flex items-center gap-1.5 justify-end">
                        {m.winner === side && <Trophy size={12} className="text-amber-300" aria-label="better" />}
                        {m.fmt ? m.fmt(side === 'a' ? m.va : m.vb) : side === 'a' ? m.va : m.vb}
                      </span>
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      </div>

      {/* Google keyword gap (DataForSEO) */}
      {gap && (
        <Card>
          <CardHeader
            title="Google keyword battle"
            subtitle={`${gap.total.toLocaleString()} Google keywords both sites rank for. Showing the ${gap.items.length} with the most searches.`}
          />
          {gap.items.length ? (
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="text-[10px] uppercase tracking-wider text-slate-500 border-y border-white/[0.05]">
                    <th className="text-left font-medium px-5 py-2">Keyword</th>
                    <th className="text-right font-medium px-3 py-2">Searches/mo</th>
                    <th className="text-right font-medium px-3 py-2"><span className="inline-flex items-center gap-1.5"><Swatch color={SERIES.a} />{a.domain}</span></th>
                    <th className="text-right font-medium px-5 py-2"><span className="inline-flex items-center gap-1.5"><Swatch color={SERIES.b} />{b.domain}</span></th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.04]">
                  {gap.items.map((k) => {
                    const winA = k.position_a != null && (k.position_b == null || k.position_a < k.position_b);
                    const winB = k.position_b != null && (k.position_a == null || k.position_b < k.position_a);
                    return (
                      <tr key={k.keyword} className="hover:bg-white/[0.03]">
                        <td className="px-5 py-2 text-slate-200">{k.keyword}</td>
                        <td className="px-3 py-2 text-right tabular-nums text-slate-400">{k.volume?.toLocaleString() ?? '—'}</td>
                        <td className={`px-3 py-2 text-right tabular-nums ${winA ? 'text-white font-semibold' : 'text-slate-400'}`}>
                          <span className="inline-flex items-center gap-1 justify-end">{winA && <Trophy size={11} className="text-amber-300" aria-label="ranks higher" />}#{k.position_a ?? '—'}</span>
                        </td>
                        <td className={`px-5 py-2 text-right tabular-nums ${winB ? 'text-white font-semibold' : 'text-slate-400'}`}>
                          <span className="inline-flex items-center gap-1 justify-end">{winB && <Trophy size={11} className="text-amber-300" aria-label="ranks higher" />}#{k.position_b ?? '—'}</span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <EmptyNote>These two sites don't rank for any of the same Google keywords in this market.</EmptyNote>
          )}
        </Card>
      )}

      {/* Keyword overlap */}
      <Card>
        <CardHeader
          title="On-page keyword overlap"
          subtitle="Which terms each homepage uses in its text, and which only one of them uses."
        />
        {kw.shared.length + kw.only_a.length + kw.only_b.length ? (
          <div className="grid lg:grid-cols-[380px,1fr] gap-6 px-5 pb-6 items-start">
            <div>
              <Venn a={kw.only_a.length} b={kw.only_b.length} shared={kw.shared.length} nameA={a.domain} nameB={b.domain} />
              <div className="flex justify-center gap-4 text-xs text-slate-300 mt-2">
                <span className="inline-flex items-center gap-1.5"><Swatch color={SERIES.a} />{a.domain}</span>
                <span className="inline-flex items-center gap-1.5"><Swatch color={SERIES.b} />{b.domain}</span>
              </div>
            </div>
            <div className="grid sm:grid-cols-3 gap-5">
              <KeywordColumn title={`Only ${a.domain}`} color={SERIES.a} rows={kw.only_a} render={(r) => r.count} />
              <KeywordColumn title="Shared" rows={kw.shared} render={(r) => `${r.a} / ${r.b}`} />
              <KeywordColumn title={`Only ${b.domain}`} color={SERIES.b} rows={kw.only_b} render={(r) => r.count} />
            </div>
          </div>
        ) : (
          <EmptyNote>Neither page had enough server-rendered text to compare keywords.</EmptyNote>
        )}
      </Card>

      {/* Tech overlap */}
      <Card>
        <CardHeader title="Technology stack" />
        <div className="grid sm:grid-cols-3 gap-5 px-5 pb-6">
          {[
            [`Only ${a.domain}`, tech.only_a, SERIES.a],
            ['Both use', tech.shared, null],
            [`Only ${b.domain}`, tech.only_b, SERIES.b],
          ].map(([title, items, color]) => (
            <div key={title}>
              <div className="flex items-center gap-2 mb-2">
                {color && <Swatch color={color} />}
                <p className="text-xs font-semibold text-slate-200">{title}</p>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {items.length ? (
                  items.map((t) => (
                    <span key={t} className="px-2 py-0.5 rounded-md bg-white/[0.04] border border-white/[0.06] text-xs text-slate-300">{t}</span>
                  ))
                ) : (
                  <span className="text-xs text-slate-600">None</span>
                )}
              </div>
            </div>
          ))}
        </div>
      </Card>
    </div>
  );
};
