import { useMemo, useState } from 'react';
import axios from 'axios';
import { CheckCircle2, Download, Loader2, MessageSquareQuote, Search, Sparkles } from 'lucide-react';
import { Card, CardHeader, EmptyNote, SERIES, STATUS, downloadFile, toCsv } from './ui';

const BACKEND_URL = process.env.REACT_APP_BACKEND_URL || '';
const API = `${BACKEND_URL}/api`;

const PLATFORMS = [
  { key: '', label: 'All AI tools' },
  { key: 'google', label: 'Google AI Overviews' },
  { key: 'chat_gpt', label: 'ChatGPT' },
];
const PLATFORM_LABELS = { google: 'Google AI', chat_gpt: 'ChatGPT' };
const compact = (n) => Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 }).format(n || 0);

/** Pick a sensible starting topic from what the site already ranks for or talks about. */
export const suggestTopic = (report) => {
  const ranked = report.search?.sections?.keywords?.data?.items || [];
  const brand = report.domain.split('.')[0];
  const fromRanked = ranked.find((k) => k.keyword.includes(' ') && !k.keyword.includes(brand));
  const onPage = report.keywords.find((k) => k.keyword.includes(' ')) || report.keywords[0];
  return (fromRanked?.keyword || onPage?.keyword || brand).slice(0, 60);
};

/** 12-month trend line. Values are in the row's tooltip, so the line stays a glanceable shape. */
const Sparkline = ({ values }) => {
  if (!values || values.length < 2) return <span className="text-slate-600">—</span>;
  const w = 72;
  const h = 20;
  const max = Math.max(...values, 1);
  const pts = values.map((v, i) => `${(i / (values.length - 1)) * (w - 4) + 2},${h - 2 - (v / max) * (h - 4)}`).join(' ');
  return (
    <svg width={w} height={h} aria-hidden="true">
      <polyline points={pts} fill="none" stroke={SERIES.a} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
};

export const AiPromptsPanel = ({ report, location, initial }) => {
  // The audit already ran this lookup for the auto-detected topic; start from those results.
  const auto = initial?.status === 'ok' ? initial : null;
  const [topic, setTopic] = useState(() => auto?.topic || initial?.topic || suggestTopic(report));
  const [platform, setPlatform] = useState('');
  const [state, setState] = useState({ loading: false, error: '', data: auto });
  const [open, setOpen] = useState(null);
  const usOnly = location !== 2840;

  const run = async (e) => {
    e?.preventDefault();
    if (!topic.trim() || state.loading) return;
    setState({ loading: true, error: '', data: null });
    setOpen(null);
    try {
      const res = await axios.post(`${API}/ai-prompts`, { topic: topic.trim(), domain: report.domain, location, platform: platform || null }, { timeout: 90000 });
      if (res.data.status !== 'ok') setState({ loading: false, error: res.data.message || 'AI prompt data is temporarily unavailable.', data: null });
      else setState({ loading: false, error: '', data: res.data });
    } catch (err) {
      const d = err?.response?.data?.detail;
      setState({ loading: false, error: typeof d === 'string' ? d : 'AI prompt data is temporarily unavailable.', data: null });
    }
  };

  const data = state.data;
  const maxSource = useMemo(() => Math.max(1, ...(data?.top_sources || []).map((s) => s.answers)), [data]);
  const totalVolume = useMemo(() => (data?.items || []).reduce((a, r) => a + r.volume, 0), [data]);

  const exportCsv = () =>
    downloadFile(
      `ai-prompts-${data.topic.replace(/\s+/g, '-')}.csv`,
      toCsv([
        ['Question', 'AI tool', 'AI searches/mo', `Cites ${report.domain}`, 'Your source position', 'Sites cited'],
        ...data.items.map((r) => [r.question, PLATFORM_LABELS[r.platform] || r.platform, r.volume, r.cited ? 'yes' : 'no', r.cited_rank ?? '', r.sources.map((s) => s.domain).join(' | ')]),
      ]),
      'text/csv'
    );

  return (
    <Card>
      <CardHeader
        title="What people ask AI about your topic"
        subtitle={auto && state.data === auto
          ? `Topic detected from the site: “${auto.topic}”. Change it to research any product or topic.`
          : "Real questions asked in AI search, how often they're asked, and which sites the AI answers cite."}
      />
      <form onSubmit={run} className="px-5 pb-4 flex flex-col md:flex-row gap-2">
        <label className="flex items-center gap-2 flex-1 bg-white/[0.04] border border-white/[0.08] focus-within:border-violet-500/50 rounded-lg px-3">
          <Sparkles size={15} className="text-violet-300 shrink-0" aria-hidden="true" />
          <span className="sr-only">Topic or product</span>
          <input
            value={topic}
            onChange={(e) => setTopic(e.target.value)}
            maxLength={60}
            placeholder="Your product or topic, e.g. ai automation"
            className="w-full bg-transparent py-2 text-sm text-white placeholder:text-slate-500 focus:outline-none"
          />
        </label>
        <select
          value={platform}
          onChange={(e) => setPlatform(e.target.value)}
          aria-label="AI tool"
          className="bg-white/[0.04] border border-white/[0.08] rounded-lg px-3 py-2 text-sm text-slate-200 focus:outline-none"
        >
          {PLATFORMS.filter((p) => !(usOnly && p.key === 'chat_gpt')).map((p) => (
            <option key={p.key} value={p.key} className="bg-slate-900">{p.label}</option>
          ))}
        </select>
        <button
          type="submit"
          disabled={state.loading || !topic.trim()}
          className="bg-gradient-to-r from-violet-600 to-blue-600 disabled:opacity-50 text-white text-sm font-semibold rounded-lg px-5 py-2 inline-flex items-center justify-center gap-2 theme-fixed"
        >
          {state.loading ? <Loader2 size={15} className="animate-spin" /> : <Search size={15} />}
          {state.loading ? 'Searching AI answers' : 'Find AI questions'}
        </button>
      </form>
      {usOnly && <p className="px-5 -mt-2 pb-3 text-[11px] text-slate-500">Outside the US, only Google AI Overviews data is available.</p>}

      {state.error && <EmptyNote>{state.error}</EmptyNote>}
      {!data && !state.error && !state.loading && (
        <EmptyNote>Enter what you sell or do and click “Find AI questions”.</EmptyNote>
      )}

      {data && (
        <div className="border-t border-white/[0.05]">
          {/* Summary */}
          <div className="grid grid-cols-2 md:grid-cols-4 gap-px bg-white/[0.05]">
            {[
              ['AI questions found', compact(data.total), `containing “${data.topic}”`],
              ['AI searches / month', compact(totalVolume), `for the top ${data.items.length}`],
              [`Cite ${report.domain}`, `${data.cited_count} / ${data.items.length}`, data.cited_count ? 'of the top questions' : 'not cited yet'],
              ['Market', data.location_name, data.platform ? PLATFORM_LABELS[data.platform] : 'All AI tools'],
            ].map(([label, value, hint]) => (
              <div key={label} className="bg-panel px-5 py-4">
                <div className="text-[11px] uppercase tracking-wider text-slate-400">{label}</div>
                <div className="text-xl font-bold text-white mt-1 tabular-nums" style={{ fontFamily: 'Outfit, sans-serif' }}>{value}</div>
                <div className="text-[11px] text-slate-500 mt-0.5">{hint}</div>
              </div>
            ))}
          </div>

          <div className="grid lg:grid-cols-[1fr,300px]">
            {/* Questions */}
            <div className="lg:border-r border-white/[0.05]">
              <div className="flex items-center justify-between px-5 pt-4 pb-2">
                <p className="text-xs font-semibold text-slate-200">Top questions by AI search volume</p>
                <button onClick={exportCsv} className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-white/[0.04] border border-white/[0.06] text-[11px] text-slate-200 hover:bg-white/[0.08]">
                  <Download size={12} /> CSV
                </button>
              </div>
              {data.items.length ? (
                <ul className="divide-y divide-white/[0.04]">
                  {data.items.map((r, i) => (
                    <li key={`${r.question}-${i}`}>
                      <button
                        onClick={() => setOpen(open === i ? null : i)}
                        className="w-full text-left px-5 py-2.5 hover:bg-white/[0.03] grid grid-cols-[1fr,auto] md:grid-cols-[1fr,90px,80px,90px] gap-3 items-center"
                        title={r.trend.length ? `Last ${r.trend.length} months: ${r.trend.join(', ')}` : undefined}
                        aria-expanded={open === i}
                      >
                        <span className="text-sm text-slate-100 flex items-start gap-2 min-w-0">
                          <MessageSquareQuote size={14} className="text-violet-300/70 shrink-0 mt-0.5" aria-hidden="true" />
                          <span className="truncate">{r.question}</span>
                        </span>
                        <span className="text-xs text-slate-300 tabular-nums text-right">{compact(r.volume)}<span className="text-slate-500">/mo</span></span>
                        <span className="hidden md:block"><Sparkline values={r.trend} /></span>
                        <span className="hidden md:flex items-center gap-1.5 justify-end text-xs">
                          {r.cited ? (
                            <><CheckCircle2 size={14} style={{ color: STATUS.pass.color }} aria-hidden="true" /><span className="text-slate-200">#{r.cited_rank}</span></>
                          ) : (
                            <span className="text-slate-500">not cited</span>
                          )}
                        </span>
                      </button>
                      {open === i && (
                        <div className="px-5 pb-4 pl-11 space-y-2">
                          <p className="text-[11px] text-slate-500">{PLATFORM_LABELS[r.platform] || r.platform} answer:</p>
                          {r.answer && <p className="text-xs text-slate-400 leading-relaxed">{r.answer}…</p>}
                          <div className="flex flex-wrap gap-1.5">
                            {r.sources.map((s) => (
                              <a
                                key={s.domain}
                                href={s.url}
                                target="_blank"
                                rel="noopener noreferrer nofollow"
                                className={`px-2 py-0.5 rounded-md border text-[11px] ${s.domain === report.domain || s.domain.endsWith(`.${report.domain}`) ? 'border-blue-400/60 text-white' : 'border-white/[0.08] text-slate-400 hover:text-slate-200'}`}
                              >
                                #{s.rank} {s.domain}
                              </a>
                            ))}
                            {!r.sources.length && <span className="text-[11px] text-slate-600">No sources listed</span>}
                          </div>
                        </div>
                      )}
                    </li>
                  ))}
                </ul>
              ) : (
                <EmptyNote>No AI questions found containing “{data.topic}” in this market. Try a broader topic.</EmptyNote>
              )}
              <p className="px-5 py-3 text-[11px] text-slate-500">
                Trend line: last 12 months. Click a question to see the AI answer and every site it cites.
              </p>
            </div>

            {/* Who AI cites */}
            <div className="px-5 py-4">
              <p className="text-xs font-semibold text-slate-200">Sites AI cites most for this topic</p>
              <p className="text-[11px] text-slate-500 mb-3">Number of these answers citing each site.</p>
              <ul className="space-y-2.5">
                {data.top_sources.map((s) => (
                  <li key={s.domain} title={`${s.domain}: cited in ${s.answers} of ${data.items.length} answers`}>
                    <div className="flex justify-between text-xs mb-1">
                      <span className={s.is_you ? 'text-white font-semibold' : 'text-slate-300'}>{s.domain}{s.is_you ? ' (you)' : ''}</span>
                      <span className="text-slate-400 tabular-nums">{s.answers}</span>
                    </div>
                    <div className="h-1.5 rounded bg-white/[0.04]">
                      <div className="h-full rounded-r" style={{ width: `${(s.answers / maxSource) * 100}%`, background: s.is_you ? SERIES.a : '#64748b' }} />
                    </div>
                  </li>
                ))}
              </ul>
              {!data.top_sources.some((s) => s.is_you) && (
                <p className="text-[11px] text-slate-400 mt-4 leading-relaxed">
                  {report.domain} isn't among the most-cited sites yet. Pages that answer these exact questions clearly (see the AEO checks) are how sites get added.
                </p>
              )}
            </div>
          </div>
        </div>
      )}
    </Card>
  );
};
