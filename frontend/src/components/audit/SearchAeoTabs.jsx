import { useState } from 'react';
import {
  AlertTriangle, Download, ExternalLink, FileText, Link2, MessageSquareQuote, Search, Smartphone,
  Sparkles, Swords, TrendingUp, Users,
} from 'lucide-react';
import {
  BoolMark, CATEGORY_INFO, CATEGORY_LABELS, Card, CardHeader, CheckList, EmptyNote, Meter, SERIES, STATUS, StatTile, StatusBadge,
  crawlNote, downloadFile, scoreStatus, toCsv,
} from './ui';
import { AiPromptsPanel } from './AiPromptsPanel';

const fmt = (n) => (n == null ? '—' : Number(n).toLocaleString());
const compact = (n) =>
  n == null ? '—' : Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 }).format(n);

const STATUS_ORDER = { fail: 0, warning: 1, info: 2, pass: 3 };
const sortChecks = (checks) =>
  [...checks].sort((a, b) => STATUS_ORDER[a.status] - STATUS_ORDER[b.status] || b.weight - a.weight);

const PLATFORM_LABELS = { google: 'Google AI Overviews', chat_gpt: 'ChatGPT' };

/** Shown when an optional data source is unavailable. Hidden entirely when it isn't configured. */
// Account problems (unverified, no balance, bad login) are logged for the owner, not shown to visitors.
const OWNER_ONLY = new Set(['not_configured', 'account_unverified', 'no_funds', 'auth']);

export const SourceNotice = ({ source, what }) => {
  if (!source || source.status === 'ok' || OWNER_ONLY.has(source.status)) return null;
  return (
    <div className="px-4 py-3 rounded-xl border border-amber-500/20 bg-amber-500/5 text-sm text-amber-100 flex items-start gap-2">
      <AlertTriangle size={16} className="shrink-0 mt-0.5" style={{ color: STATUS.warning.color }} />
      <span>
        {source.message || `${what} is temporarily unavailable.`}
      </span>
    </div>
  );
};

const section = (search, name) => (search?.status !== 'not_configured' ? search?.sections?.[name] : null);
const sectionData = (search, name) => {
  const s = section(search, name);
  return s?.status === 'ok' ? s.data : null;
};

/* ------------------------------------------------------------------ */
/* Search traffic (DataForSEO)                                          */
/* ------------------------------------------------------------------ */

export const SearchTab = ({ report, onCompare }) => {
  const search = report.search;
  const ov = sectionData(search, 'overview');
  const kw = sectionData(search, 'keywords');
  const comp = sectionData(search, 'competitors');
  const bl = sectionData(search, 'backlinks');
  const [filter, setFilter] = useState('');

  if (!search || search.status === 'not_configured') {
    return <Card><EmptyNote>Search traffic data isn't connected yet.</EmptyNote></Card>;
  }

  const positions = ov
    ? [
        ['#1', ov.pos_1],
        ['#2–3', ov.pos_2_3],
        ['#4–10', ov.pos_4_10],
        ['#11–20', ov.pos_11_20],
      ]
    : [];
  const maxPos = Math.max(1, ...positions.map(([, v]) => v || 0));
  const rows = (kw?.items || []).filter((k) => k.keyword.includes(filter.toLowerCase().trim()));
  const maxTraffic = Math.max(1, ...(kw?.items || []).map((k) => k.traffic || 0));

  const exportCsv = () =>
    downloadFile(
      `${report.domain}-ranking-keywords.csv`,
      toCsv([
        ['Keyword', 'Position', 'Monthly searches', 'Est. traffic', 'CPC (USD)', 'Difficulty', 'Intent', 'URL'],
        ...(kw?.items || []).map((k) => [k.keyword, k.position, k.volume, k.traffic, k.cpc, k.difficulty, k.intent, k.url]),
      ]),
      'text/csv'
    );

  return (
    <div className="space-y-6">
      <SourceNotice source={search} what="Search data" />
      <p className="text-xs text-slate-400">
        Google {search.location_name} · estimates from DataForSEO
        {search.cached ? ' · cached up to 24 h' : ''}. Traffic figures are modelled estimates, not analytics data.
      </p>

      {ov && (
        <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-4">
          <StatTile icon={TrendingUp} label="Est. organic traffic" value={compact(ov.organic_traffic)} unit="/mo" hint="visits from Google" />
          <StatTile icon={Search} label="Ranking keywords" value={compact(ov.organic_keywords)} hint={`${fmt(ov.pos_1 + ov.pos_2_3)} in top 3`} />
          <StatTile icon={Sparkles} label="Traffic value" value={`$${compact(ov.organic_traffic_value)}`} unit="/mo" hint="if bought as ads" />
          <StatTile icon={FileText} label="Paid keywords" value={compact(ov.paid_keywords)} hint={ov.paid_keywords ? `≈ $${compact(ov.paid_traffic_cost)}/mo ad spend` : 'no Google Ads seen'} />
          <StatTile icon={Link2} label="Referring domains" value={bl ? compact(bl.referring_domains) : '—'} hint={bl ? `${compact(bl.backlinks)} backlinks` : 'unavailable'} />
          <StatTile icon={Users} label="Domain rank" value={bl?.rank ?? '—'} unit={bl?.rank != null ? '/100' : ''} hint="backlink authority" />
        </div>
      )}

      <div className="grid lg:grid-cols-3 gap-6">
        {ov && (
          <Card>
            <CardHeader title="Ranking positions" subtitle="How many keywords rank in each band." />
            <ul className="px-5 pb-5 space-y-3">
              {positions.map(([label, v]) => (
                <li key={label} className="group" title={`${label}: ${fmt(v)} keywords`}>
                  <div className="flex justify-between text-xs mb-1">
                    <span className="text-slate-300">{label}</span>
                    <span className="text-slate-400 tabular-nums">{fmt(v)}</span>
                  </div>
                  <div className="h-2 rounded bg-white/[0.04]">
                    <div className="h-full rounded-r group-hover:brightness-125" style={{ width: `${((v || 0) / maxPos) * 100}%`, background: SERIES.a }} />
                  </div>
                </li>
              ))}
            </ul>
            <div className="px-5 pb-5 grid grid-cols-4 gap-2 text-center text-[11px]">
              {[['New', ov.new], ['Up', ov.up], ['Down', ov.down], ['Lost', ov.lost]].map(([l, v]) => (
                <div key={l} className="rounded-lg bg-white/[0.03] py-2">
                  <div className="text-white font-semibold tabular-nums">{fmt(v)}</div>
                  <div className="text-slate-500">{l}</div>
                </div>
              ))}
            </div>
          </Card>
        )}

        <Card className={ov ? 'lg:col-span-2' : 'lg:col-span-3'}>
          <CardHeader title="Organic competitors" subtitle="Sites competing for the same Google keywords." />
          {comp?.items?.length ? (
            <table className="w-full text-xs">
              <thead>
                <tr className="text-[10px] uppercase tracking-wider text-slate-500 border-y border-white/[0.05]">
                  <th className="text-left font-medium px-5 py-2">Domain</th>
                  <th className="text-right font-medium px-3 py-2">Shared keywords</th>
                  <th className="text-right font-medium px-3 py-2">Their keywords</th>
                  <th className="text-right font-medium px-3 py-2">Their est. traffic</th>
                  {onCompare && <th className="px-5 py-2"><span className="sr-only">Action</span></th>}
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.04]">
                {comp.items.map((c) => (
                  <tr key={c.domain} className="hover:bg-white/[0.03]">
                    <td className="px-5 py-2 text-slate-200">{c.domain}</td>
                    <td className="px-3 py-2 text-right tabular-nums text-slate-300">{fmt(c.shared_keywords)}</td>
                    <td className="px-3 py-2 text-right tabular-nums text-slate-400">{compact(c.organic_keywords)}</td>
                    <td className="px-3 py-2 text-right tabular-nums text-slate-400">{compact(c.organic_traffic)}</td>
                    {onCompare && (
                      <td className="px-5 py-1.5 text-right">
                        <button onClick={() => onCompare(c.domain)} className="inline-flex items-center gap-1 text-[11px] text-orange-200 hover:text-orange-100" aria-label={`Compare with ${c.domain}`}>
                          <Swords size={12} /> Compare
                        </button>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <EmptyNote>{section(search, 'competitors')?.message || 'No organic competitors found for this market.'}</EmptyNote>
          )}
        </Card>
      </div>

      <Card>
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-3 px-5 pt-5 pb-4">
          <div>
            <h3 className="text-sm font-semibold text-white">Top ranking keywords</h3>
            <p className="text-xs text-slate-400 mt-0.5">
              {kw ? `Showing ${kw.items.length} of ${fmt(kw.total)} Google keywords, sorted by the traffic they bring.` : 'Unavailable.'}
            </p>
          </div>
          {kw?.items?.length > 0 && (
            <div className="flex items-center gap-2">
              <div className="relative">
                <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-500" />
                <input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter" aria-label="Filter keywords"
                  className="w-36 pl-7 pr-2 py-1.5 rounded-lg bg-white/[0.04] border border-white/[0.06] text-xs text-white placeholder:text-slate-500 focus:outline-none focus:border-violet-500/50" />
              </div>
              <button onClick={exportCsv} className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-white/[0.04] border border-white/[0.06] text-xs text-slate-200 hover:bg-white/[0.08]">
                <Download size={13} /> CSV
              </button>
            </div>
          )}
        </div>
        {rows.length ? (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-[11px] uppercase tracking-wider text-slate-500 border-y border-white/[0.05]">
                  <th className="text-left font-medium px-5 py-2.5">Keyword</th>
                  <th className="text-right font-medium px-3 py-2.5">Position</th>
                  <th className="text-right font-medium px-3 py-2.5">Searches/mo</th>
                  <th className="text-left font-medium px-3 py-2.5 w-[22%]">Est. traffic</th>
                  <th className="text-right font-medium px-3 py-2.5">CPC</th>
                  <th className="text-right font-medium px-3 py-2.5">Difficulty</th>
                  <th className="text-left font-medium px-5 py-2.5">Ranking page</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.04]">
                {rows.map((k) => (
                  <tr key={k.keyword} className="hover:bg-white/[0.03] group">
                    <td className="px-5 py-2.5 text-slate-100">{k.keyword}</td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-white font-medium">{k.position ?? '—'}</td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-300">{fmt(k.volume)}</td>
                    <td className="px-3 py-2.5">
                      <div className="flex items-center gap-2">
                        <div className="flex-1 h-1.5 rounded bg-white/[0.04]">
                          <div className="h-full rounded-r group-hover:brightness-125" style={{ width: `${((k.traffic || 0) / maxTraffic) * 100}%`, background: SERIES.a }} />
                        </div>
                        <span className="text-xs text-slate-300 tabular-nums w-12 text-right">{compact(k.traffic)}</span>
                      </div>
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-xs text-slate-400">{k.cpc != null ? `$${k.cpc.toFixed(2)}` : '—'}</td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-xs text-slate-400">{k.difficulty ?? '—'}</td>
                    <td className="px-5 py-2.5 text-xs text-slate-400 max-w-[260px] truncate" title={k.url}>
                      {k.url ? k.url.replace(/^https?:\/\/[^/]+/, '') || '/' : '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <EmptyNote>{section(search, 'keywords')?.message || (kw ? 'No keywords match.' : 'This domain has no Google rankings in this market yet.')}</EmptyNote>
        )}
      </Card>
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* AI Search: AEO · GEO · AIO · AI questions                            */
/* ------------------------------------------------------------------ */

const AI_VIEWS = {
  aeo: {
    title: 'Answer Engine Optimization',
    text: 'Is the content shaped so an AI can lift a clean answer from it? Question headings, short direct answers, lists, tables and FAQ markup.',
  },
  geo: {
    title: 'Generative Engine Optimization',
    text: 'Can ChatGPT, Perplexity, Claude and Copilot reach, understand and trust this site, and do they actually cite it?',
  },
  aio: {
    title: 'Google AI Overviews',
    text: 'Is the site eligible for Google\'s AI Overviews, does it rank on page one, and does Google cite it in AI answers?',
  },
};

const ViewCard = ({ active, onClick, label, info, children }) => (
  <button
    role="tab"
    aria-selected={active}
    onClick={onClick}
    className={`text-left rounded-2xl p-5 border transition-colors ${
      active ? 'bg-violet-500/10 border-violet-400/40' : 'bg-slate-900/40 border-white/[0.06] hover:border-violet-500/30'
    }`}
  >
    <div className="text-[11px] uppercase tracking-wider text-slate-400 font-medium">
      {label}
      <span className="normal-case tracking-normal text-slate-500 font-normal"> · {info}</span>
    </div>
    {children}
  </button>
);

export const AiVisibilityCard = ({ report }) => {
  const ai = sectionData(report.search, 'ai_visibility');
  const aiSection = section(report.search, 'ai_visibility');
  const maxPlatform = Math.max(1, ...(ai?.platforms || []).map((p) => p.mentions));
  return (
    <Card>
      <CardHeader
        title="Visibility in AI answers"
        subtitle={ai ? `How often AI answers cite ${report.domain} · ${report.search.location_name}` : 'Mentions of this site in AI-generated answers.'}
      />
      {ai ? (
        <div className="px-5 pb-5 grid sm:grid-cols-[auto,1fr] gap-6 items-start">
          <div className="grid grid-cols-2 sm:grid-cols-1 gap-4 min-w-[160px]">
            <div>
              <div className="text-3xl font-bold text-white tabular-nums" style={{ fontFamily: 'Outfit, sans-serif' }}>{compact(ai.mentions)}</div>
              <div className="text-xs text-slate-400">AI answers citing this site</div>
            </div>
            <div>
              <div className="text-3xl font-bold text-white tabular-nums" style={{ fontFamily: 'Outfit, sans-serif' }}>{compact(ai.ai_search_volume)}</div>
              <div className="text-xs text-slate-400">AI search volume of those questions</div>
            </div>
          </div>
          <div className="space-y-3">
            {ai.platforms.length ? ai.platforms.map((p) => (
              <div key={p.platform} title={`${PLATFORM_LABELS[p.platform] || p.platform}: ${fmt(p.mentions)} mentions`}>
                <div className="flex justify-between text-xs mb-1">
                  <span className="text-slate-200">{PLATFORM_LABELS[p.platform] || p.platform}</span>
                  <span className="text-slate-400 tabular-nums">{fmt(p.mentions)}</span>
                </div>
                <div className="h-2 rounded bg-white/[0.04]">
                  <div className="h-full rounded-r" style={{ width: `${(p.mentions / maxPlatform) * 100}%`, background: SERIES.a }} />
                </div>
              </div>
            )) : (
              <p className="text-sm text-slate-400">
                No AI answers in this market cite {report.domain} yet. The checks below show what to improve.
              </p>
            )}
            {ai.co_cited_domains?.length > 0 && (
              <div className="pt-2">
                <p className="text-[11px] uppercase tracking-wider text-slate-500 mb-1.5">Often cited alongside</p>
                <div className="flex flex-wrap gap-1.5">
                  {ai.co_cited_domains.slice(0, 8).map((d) => (
                    <span key={d.domain} className="px-2 py-0.5 rounded-md bg-white/[0.04] border border-white/[0.06] text-xs text-slate-300">{d.domain}</span>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      ) : (
        <EmptyNote>
          {aiSection?.message || (report.search?.status === 'not_configured'
            ? 'AI citation tracking isn\'t connected yet. The readiness checks below still apply.'
            : 'AI visibility data is unavailable right now.')}
        </EmptyNote>
      )}
    </Card>
  );
};

const CitedQuestions = ({ report, platform }) => {
  const ai = sectionData(report.search, 'ai_visibility');
  const rows = (ai?.questions || []).filter((q) => !platform || q.platform === platform);
  if (!rows.length) return null;
  return (
    <Card>
      <CardHeader title="Questions where AI cites this site" subtitle="Real prompts whose AI answers link to this domain, by AI search volume." />
      <ul className="divide-y divide-white/[0.05]">
        {rows.map((q, i) => (
          <li key={i} className="px-5 py-4">
            <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
              <p className="text-sm font-medium text-white flex items-start gap-2">
                <MessageSquareQuote size={15} className="text-violet-300 shrink-0 mt-0.5" />
                {q.question}
              </p>
              <span className="text-[11px] text-slate-500">
                {PLATFORM_LABELS[q.platform] || q.platform}
                {q.ai_search_volume ? ` · ${compact(q.ai_search_volume)} searches` : ''}
                {q.cited_rank ? ` · source #${q.cited_rank} of ${q.source_count}` : ''}
              </span>
            </div>
            {q.answer && <p className="text-xs text-slate-400 mt-1.5 pl-6 leading-relaxed">{q.answer}</p>}
            {q.cited_url && (
              <a href={q.cited_url} target="_blank" rel="noopener noreferrer nofollow" className="text-[11px] text-violet-300 hover:text-violet-200 mt-1 pl-6 inline-flex items-center gap-1">
                Cited page: {q.cited_url.replace(/^https?:\/\//, '')} <ExternalLink size={10} />
              </a>
            )}
          </li>
        ))}
      </ul>
    </Card>
  );
};

const CrawlerTable = ({ crawlers }) => (
  <Card>
    <CardHeader title="AI crawler access" subtitle="From this site's robots.txt." />
    <table className="w-full text-xs">
      <tbody className="divide-y divide-white/[0.04]">
        {crawlers.map((c) => (
          <tr key={c.agent}>
            <td className="px-5 py-2">
              <div className="text-slate-200 font-mono text-[11px]">{c.agent}</div>
              <div className="text-slate-500 text-[10px]">{c.owner}</div>
            </td>
            <td className="px-2 py-2 text-[10px] uppercase tracking-wider text-slate-500">{c.purpose === 'answer' ? 'AI answers' : 'Training'}</td>
            <td className="px-5 py-2 text-right">
              <span className="inline-flex items-center gap-1.5 text-slate-300">
                <StatusBadge status={c.allowed ? 'pass' : c.purpose === 'answer' ? 'fail' : 'info'} compact />
                {c.allowed ? 'Allowed' : 'Blocked'}
              </span>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  </Card>
);

const Facts = ({ title, rows }) => (
  <Card>
    <CardHeader title={title} />
    <dl className="px-5 pb-5 space-y-2 text-xs">
      {rows.map(([k, v]) => (
        <div key={k} className="grid grid-cols-[120px,1fr] gap-2">
          <dt className="text-slate-500">{k}</dt>
          <dd className="text-slate-300 break-words">{v || v === 0 ? v : <span className="text-slate-600">—</span>}</dd>
        </div>
      ))}
    </dl>
  </Card>
);

const AiCategoryView = ({ report, view }) => {
  const aeo = report.aeo;
  const cat = report.categories[view];
  const checks = sortChecks(report.checks.filter((c) => c.category === view));

  let side = null;
  if (view === 'aeo') {
    side = (
      <>
        <Card>
          <CardHeader title="Question headings" subtitle={`${aeo.question_count} found · answers of 15–90 words are ideal`} />
          {aeo.questions.length ? (
            <ul className="px-5 pb-5 space-y-3">
              {aeo.questions.map((q, i) => (
                <li key={i} className="text-xs">
                  <div className="flex items-start gap-2">
                    <BoolMark value={q.concise} label="Concise answer" />
                    <span className="text-slate-200">{q.question}</span>
                  </div>
                  <p className="text-slate-500 mt-0.5 pl-6">
                    {q.answer ? `${q.answer_words}-word answer: ${q.answer}` : 'No paragraph directly under this heading.'}
                  </p>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyNote>No headings phrased as questions.</EmptyNote>
          )}
        </Card>
        <Facts
          title="Answer formats"
          rows={[
            ['FAQ pairs', aeo.faq_count || null],
            ['Answer schema', (aeo.answer_schema || []).join(', ') || null],
            ['Lists', aeo.lists],
            ['Tables', aeo.tables],
            ['Avg. sentence', aeo.avg_sentence_words ? `${aeo.avg_sentence_words} words` : null],
          ]}
        />
      </>
    );
  } else if (view === 'geo') {
    side = (
      <>
        <CrawlerTable crawlers={aeo.crawlers} />
        <Facts
          title="Signals AI uses to trust a source"
          rows={[
            ['Schema types', aeo.schema_types.join(', ')],
            ['Official profiles', aeo.entity_same_as.length ? `${aeo.entity_same_as.length} sameAs links` : null],
            ['Author', aeo.author],
            ['Published', aeo.published],
            ['Updated', aeo.modified],
            ['llms.txt', aeo.llms_txt ? 'Published' : null],
          ]}
        />
      </>
    );
  } else {
    const ov = sectionData(report.search, 'overview');
    const googlebot = aeo.crawlers.find((c) => c.agent === 'Googlebot');
    side = (
      <Facts
        title="AI Overview eligibility"
        rows={[
          ['Googlebot', googlebot ? (googlebot.allowed ? 'Allowed' : 'Blocked') : null],
          ['Snippet limits', report.checks.find((c) => c.id === 'ai_snippets')?.status === 'pass' ? 'None' : 'Restricted'],
          ['#1 rankings', ov ? fmt(ov.pos_1) : null],
          ['Top-10 rankings', ov ? fmt((ov.pos_1 || 0) + (ov.pos_2_3 || 0) + (ov.pos_4_10 || 0)) : null],
        ]}
      />
    );
  }

  return (
    <div className="space-y-6">
      {(view === 'geo' || view === 'aio') && report.search && report.search.status !== 'not_configured' && (
        <AiVisibilityCard report={report} />
      )}
      <div className="grid lg:grid-cols-5 gap-6">
        <Card className="lg:col-span-3 self-start">
          <CardHeader
            title={`${AI_VIEWS[view].title} checks`}
            subtitle={cat ? `${cat.passed} passed · ${cat.warnings} warnings · ${cat.failed} failed${crawlNote(report, view)}` : undefined}
          />
          {checks.length ? <CheckList checks={checks} /> : <EmptyNote>No checks in this group.</EmptyNote>}
        </Card>
        <div className="lg:col-span-2 space-y-6">{side}</div>
      </div>
      {view === 'aio' && <CitedQuestions report={report} platform="google" />}
      {view === 'geo' && <CitedQuestions report={report} platform="chat_gpt" />}
    </div>
  );
};

export const AiSearchTab = ({ report, view = 'aeo', onView }) => {
  const cats = report.categories;
  const prompts = report.ai_prompts;
  const hasPrompts = report.search && report.search.status !== 'not_configured';
  const views = ['aeo', 'geo', 'aio'].filter((k) => cats[k]);
  const current = view === 'questions' ? (hasPrompts ? 'questions' : views[0]) : cats[view] ? view : views[0];

  return (
    <div className="space-y-6">
      <div className={`grid sm:grid-cols-2 ${hasPrompts ? 'xl:grid-cols-4' : 'xl:grid-cols-3'} gap-4`} role="tablist">
        {views.map((k) => (
          <ViewCard key={k} active={current === k} onClick={() => onView(k)} label={CATEGORY_LABELS[k]} info={CATEGORY_INFO[k]}>
            <div className="flex items-baseline gap-2 mt-3 mb-3">
              <span className="text-3xl font-bold text-white tabular-nums" style={{ fontFamily: 'Outfit, sans-serif' }}>{cats[k].score}</span>
              <span className="text-sm text-slate-400">/ 100 · {cats[k].grade}</span>
            </div>
            <Meter value={cats[k].score} color={STATUS[scoreStatus(cats[k].score)].color} label={`${CATEGORY_LABELS[k]} score`} />
          </ViewCard>
        ))}
        {hasPrompts && (
          <ViewCard active={current === 'questions'} onClick={() => onView('questions')} label="AI questions" info={prompts?.topic ? `“${prompts.topic}”` : 'your topic'}>
            <div className="flex items-baseline gap-2 mt-3 mb-3">
              <span className="text-3xl font-bold text-white tabular-nums" style={{ fontFamily: 'Outfit, sans-serif' }}>
                {prompts?.status === 'ok' ? `${prompts.cited_count}/${prompts.items.length}` : '—'}
              </span>
              <span className="text-sm text-slate-400">{prompts?.status === 'ok' ? 'answers cite you' : 'search a topic'}</span>
            </div>
            <p className="text-xs text-slate-500">What people ask AI, and who it cites</p>
          </ViewCard>
        )}
      </div>

      {current !== 'questions' && (
        <p className="text-sm text-slate-400 max-w-3xl">
          <span className="text-slate-200 font-medium">{AI_VIEWS[current].title}.</span> {AI_VIEWS[current].text}
        </p>
      )}

      {current === 'questions' ? (
        <AiPromptsPanel report={report} location={report.search.location || 2840} initial={prompts} />
      ) : (
        <AiCategoryView report={report} view={current} />
      )}
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Google PageSpeed panel (inside Performance tab)                      */
/* ------------------------------------------------------------------ */

const CWV_STATUS = { FAST: 'pass', AVERAGE: 'warning', SLOW: 'fail' };
const CWV_LABEL = { FAST: 'Good', AVERAGE: 'Needs improvement', SLOW: 'Poor' };
const LH_LABELS = { performance: 'Performance', accessibility: 'Accessibility', 'best-practices': 'Best practices', seo: 'SEO' };

export const PageSpeedPanel = ({ psi }) => {
  if (!psi || psi.status === 'not_configured') return null;
  if (psi.status !== 'ok') return <SourceNotice source={psi} what="Google PageSpeed" />;

  const fmtField = (m) => (m.value == null ? '—' : m.unit === 'cls' ? m.value : m.value >= 1000 ? `${(m.value / 1000).toFixed(1)} s` : `${m.value} ms`);
  const groups = [
    { key: 'speed', title: 'Speed', hint: 'Suggestions to load faster, with Google’s estimated saving.', items: psi.opportunities },
    { key: 'seo', title: 'SEO', hint: 'Search rules the page breaks.', items: psi.seo_issues },
    { key: 'a11y', title: 'Accessibility', hint: 'Problems for screen readers, keyboards and touch users. Google counts these too.', items: psi.accessibility_issues },
  ].filter((g) => g.items?.length);

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-2 text-xs text-slate-400">
        <Smartphone size={14} /> Google PageSpeed Insights · {psi.strategy} · Lighthouse {psi.lighthouse_version}
      </div>
      <div className="grid lg:grid-cols-[1fr,auto] gap-6">
        <div className="space-y-6">
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            {Object.entries(LH_LABELS).map(([k, label]) =>
              psi.scores[k] != null ? (
                <Card key={k} className="p-4">
                  <div className="text-[11px] uppercase tracking-wider text-slate-400 font-medium mb-2">{label}</div>
                  <div className="flex items-baseline gap-1 mb-2">
                    <span className="text-2xl font-bold text-white tabular-nums" style={{ fontFamily: 'Outfit, sans-serif' }}>{psi.scores[k]}</span>
                    <span className="text-xs text-slate-500">/100</span>
                  </div>
                  <Meter value={psi.scores[k]} color={STATUS[psi.scores[k] >= 90 ? 'pass' : psi.scores[k] >= 50 ? 'warning' : 'fail'].color} label={`Lighthouse ${label}`} />
                </Card>
              ) : null
            )}
          </div>

          <Card>
            <CardHeader
              title="Core Web Vitals — real users"
              subtitle={psi.field.available
                ? `Chrome users over the last 28 days${psi.field.origin_fallback ? ' (whole site; not enough data for this page)' : ''}.`
                : 'Not enough real-user traffic for Google to report field data. Lab results below.'}
            />
            {psi.field.available ? (
              <div className="px-5 pb-5 grid sm:grid-cols-2 lg:grid-cols-3 gap-3">
                {psi.field.metrics.map((m) => (
                  <div key={m.id} className="rounded-xl bg-white/[0.03] border border-white/[0.05] p-3">
                    <div className="text-[11px] text-slate-400">{m.label}</div>
                    <div className="text-lg font-semibold text-white tabular-nums mt-1">{fmtField(m)}</div>
                    <div className="mt-1 text-xs text-slate-400 inline-flex items-center gap-1.5">
                      <StatusBadge status={CWV_STATUS[m.category] || 'info'} compact />
                      {CWV_LABEL[m.category] || '—'}
                    </div>
                  </div>
                ))}
              </div>
            ) : null}
          </Card>

          <Card>
            <CardHeader title="Lab test (simulated mobile)" />
            <div className="px-5 pb-5 grid sm:grid-cols-2 lg:grid-cols-5 gap-3">
              {psi.lab.map((m) => (
                <div key={m.id} className="rounded-xl bg-white/[0.03] border border-white/[0.05] p-3">
                  <div className="text-[11px] text-slate-400">{m.label}</div>
                  <div className="text-lg font-semibold text-white tabular-nums mt-1">{m.display || '—'}</div>
                  <div className="mt-1"><StatusBadge status={m.score >= 0.9 ? 'pass' : m.score >= 0.5 ? 'warning' : 'fail'} /></div>
                </div>
              ))}
            </div>
          </Card>
        </div>

        {psi.screenshot && (
          <Card className="p-3 self-start hidden lg:block">
            <img src={psi.screenshot} alt="How the page rendered in Google's mobile test" className="w-[200px] rounded-lg border border-white/10" />
            <p className="text-[10px] text-slate-500 text-center mt-2">Rendered by Google (mobile)</p>
          </Card>
        )}
      </div>

      {groups.length > 0 && (
        <Card>
          <CardHeader title="Google's recommendations" subtitle="From Google's Lighthouse test. Click an item to see what it means and where it is." />
          {groups.map((g) => (
            <div key={g.key} className="border-t border-white/[0.05]">
              <div className="px-5 pt-4 pb-1">
                <p className="text-xs font-semibold text-slate-200">{g.title} <span className="text-slate-500 font-normal">· {g.items.length}</span></p>
                <p className="text-[11px] text-slate-500">{g.hint}</p>
              </div>
              <ul className="divide-y divide-white/[0.04]">
                {g.items.map((a) => {
                  const status = a.status || (a.score >= 0.5 ? 'warning' : 'fail');
                  return (
                    <li key={a.id}>
                      <details className="group">
                        <summary className="flex items-center justify-between gap-3 px-5 py-3 cursor-pointer list-none hover:bg-white/[0.03]">
                          <span className="flex items-center gap-3 text-sm text-slate-200 min-w-0">
                            <StatusBadge status={status} compact />
                            <span className="truncate">{a.title}</span>
                          </span>
                          <span className="flex items-center gap-3 shrink-0 text-xs text-slate-400">
                            {a.display}
                            <span className="text-[10px] uppercase tracking-wider text-slate-500 w-14 text-right">
                              {status === 'fail' ? 'Fix' : 'Improve'}
                            </span>
                          </span>
                        </summary>
                        <div className="px-5 pb-4 pl-12 space-y-2">
                          {a.description && <p className="text-xs text-slate-400 leading-relaxed">{a.description}</p>}
                          {a.targets?.length > 0 && (
                            <div>
                              <p className="text-[10px] uppercase tracking-wider text-slate-500 mb-1">Where</p>
                              <ul className="space-y-1">
                                {a.targets.map((t, i) => (
                                  <li key={i} className="text-[11px]">
                                    {t.label && <span className="text-slate-300">{t.label} </span>}
                                    {t.code && <code className="text-slate-500 break-all">{t.code}</code>}
                                  </li>
                                ))}
                              </ul>
                            </div>
                          )}
                        </div>
                      </details>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </Card>
      )}
    </div>
  );
};

