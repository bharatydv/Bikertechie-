import { useMemo, useState } from 'react';
import {
  ArrowRight, Clock, Cpu, Download, ExternalLink, FileText, Gauge, KeyRound, Layers,
  Link2, Lock, Search, ShieldCheck, Sparkles, Swords, TrendingUp, Type,
} from 'lucide-react';
import {
  BoolMark, CATEGORY_INFO, CATEGORY_LABELS, CATEGORY_ORDER, CATEGORY_TAB, Card, CardHeader, CheckList, EmptyNote, Meter, STATUS, ScoreRing,
  SERIES, StatTile, StatusBadge, crawlNote, downloadFile, scoreStatus, toCsv,
} from './ui';
import { PageSpeedPanel, SourceNotice } from './SearchAeoTabs';

const STATUS_ORDER = { fail: 0, warning: 1, info: 2, pass: 3 };
const sortChecks = (checks) =>
  [...checks].sort((a, b) => STATUS_ORDER[a.status] - STATUS_ORDER[b.status] || b.weight - a.weight);

const fmtMs = (ms) => (ms >= 1000 ? `${(ms / 1000).toFixed(2)}` : `${ms}`);
const msUnit = (ms) => (ms >= 1000 ? 's' : 'ms');

/* ------------------------------------------------------------------ */
/* Overview                                                            */
/* ------------------------------------------------------------------ */

export const OverviewTab = ({ report, onTab, onFix }) => {
  const { summary, categories, checks } = report;
  const sd = report.search?.status !== 'not_configured' ? report.search?.sections : null;
  const ov = sd?.overview?.status === 'ok' ? sd.overview.data : null;
  const ai = sd?.ai_visibility?.status === 'ok' ? sd.ai_visibility.data : null;
  const bl = sd?.backlinks?.status === 'ok' ? sd.backlinks.data : null;
  const compactNum = (n) => Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 }).format(n || 0);
  const issues = sortChecks(checks.filter((c) => c.status === 'fail' || c.status === 'warning')).slice(0, 7);
  const ttfbStatus = checks.find((c) => c.id === 'ttfb')?.status;

  return (
    <div className="space-y-6">
      <SourceNotice source={report.search} what="Search data" />
      {/* Score + category breakdown */}
      <div className="grid lg:grid-cols-[auto,1fr] gap-6">
        <Card className="p-6 flex flex-col items-center justify-center min-w-[240px]">
          <ScoreRing score={report.overall_score} grade={report.overall_grade} />
          <p className="text-xs text-slate-400 mt-4 text-center max-w-[200px]">
            Combined SEO, AI search (AEO, GEO, AIO), {categories.local ? 'local, ' : ''}performance and security score.
          </p>
          {report.crawl?.ok && (
            <p className="text-[11px] text-slate-500 mt-2 text-center max-w-[200px]">
              {checks.filter((c) => c.status !== 'info').length} checks across {report.crawl.pages_crawled} page{report.crawl.pages_crawled === 1 ? '' : 's'}
            </p>
          )}
        </Card>
        <div className="grid sm:grid-cols-2 xl:grid-cols-3 gap-4">
          {CATEGORY_ORDER.filter((key) => categories[key]).map((key) => [key, categories[key]]).map(([key, cat]) => (
            <button
              key={key}
              onClick={() => onTab(CATEGORY_TAB[key])}
              className="text-left bg-slate-900/40 border border-white/[0.06] hover:border-violet-500/40 rounded-2xl p-5 transition-colors group"
            >
              <div className="flex items-center justify-between">
                <span className="text-[11px] uppercase tracking-wider text-slate-400 font-medium">
                  {CATEGORY_LABELS[key]}
                  <span className="normal-case tracking-normal text-slate-500 font-normal"> · {CATEGORY_INFO[key]}</span>
                </span>
                <ArrowRight size={14} className="text-slate-600 group-hover:text-violet-300 transition-colors" />
              </div>
              <div className="flex items-baseline gap-2 mt-3 mb-3">
                <span className="text-3xl font-bold text-white tabular-nums" style={{ fontFamily: 'Outfit, sans-serif' }}>
                  {cat.score}
                </span>
                <span className="text-sm text-slate-400">/ 100 · {cat.grade}</span>
              </div>
              <Meter value={cat.score} color={STATUS[scoreStatus(cat.score)].color} label={`${CATEGORY_LABELS[key]} score`} />
              <div className="flex gap-3 mt-3 text-xs text-slate-400">
                <span className="inline-flex items-center gap-1"><StatusBadge status="pass" compact />{cat.passed}</span>
                <span className="inline-flex items-center gap-1"><StatusBadge status="warning" compact />{cat.warnings}</span>
                <span className="inline-flex items-center gap-1"><StatusBadge status="fail" compact />{cat.failed}</span>
              </div>
            </button>
          ))}
        </div>
      </div>

      {/* Search data row (only when DataForSEO is connected) */}
      {(ov || ai || bl) && (
        <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
          <button onClick={() => onTab('seo:rankings')} className="text-left"><StatTile icon={TrendingUp} label="Est. organic traffic" value={ov ? compactNum(ov.organic_traffic) : '—'} unit={ov ? '/mo' : ''} hint={ov ? `${compactNum(ov.organic_keywords)} ranking keywords` : 'unavailable'} /></button>
          <button onClick={() => onTab('seo:rankings')} className="text-left"><StatTile icon={Search} label="Top-3 rankings" value={ov ? compactNum(ov.pos_1 + ov.pos_2_3) : '—'} hint={ov ? `${compactNum(ov.pos_4_10)} more on page 1` : 'unavailable'} /></button>
          <button onClick={() => onTab('ai:aio')} className="text-left"><StatTile icon={Sparkles} label="AI answer citations" value={ai ? compactNum(ai.mentions) : '—'} hint={ai ? 'Google AI Overviews & ChatGPT' : 'unavailable'} /></button>
          <button onClick={() => onTab('seo:rankings')} className="text-left"><StatTile icon={Link2} label="Referring domains" value={bl ? compactNum(bl.referring_domains) : '—'} hint={bl ? `domain rank ${bl.rank ?? '—'}/100` : 'unavailable'} /></button>
        </div>
      )}

      {/* KPI row */}
      <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-4">
        <StatTile icon={Clock} label="Response time" value={fmtMs(summary.ttfb_ms)} unit={msUnit(summary.ttfb_ms)} hint="time to first byte" status={ttfbStatus} />
        <StatTile icon={FileText} label="HTML size" value={summary.html_kb} unit="KB" hint={`${summary.scripts} scripts`} />
        <StatTile icon={Type} label="Words" value={summary.word_count.toLocaleString()} hint="server-rendered" />
        <StatTile icon={KeyRound} label="Keywords" value={report.keywords.length} hint="on-page terms" />
        <StatTile icon={Link2} label="Outbound" value={summary.external_domains} unit="domains" hint={`${summary.internal_links} internal links`} />
        <StatTile
          icon={ShieldCheck}
          label="Sec. headers"
          value={`${summary.security_headers}/${summary.security_headers_total}`}
          hint="present"
          status={summary.security_headers >= 5 ? 'pass' : summary.security_headers >= 3 ? 'warning' : 'fail'}
        />
      </div>

      <div className="grid lg:grid-cols-5 gap-6">
        {/* Top issues */}
        <Card className="lg:col-span-3">
          <CardHeader
            title="Top issues to fix"
            subtitle={`${checks.filter((c) => c.status === 'fail').length} failed · ${checks.filter((c) => c.status === 'warning').length} warnings`}
            right={
              <button onClick={onFix} className="text-xs font-semibold text-violet-300 hover:text-violet-200 inline-flex items-center gap-1">
                Get help fixing these <ArrowRight size={13} />
              </button>
            }
          />
          {issues.length ? <CheckList checks={issues} /> : <EmptyNote>No failed checks or warnings. Nice work.</EmptyNote>}
        </Card>

        <div className="lg:col-span-2 space-y-6">
          <CompetitorSnapshot report={report} onTab={onTab} />

          {/* Top keywords */}
          <Card>
            <CardHeader
              title="Top on-page keywords"
              right={
                <button onClick={() => onTab('seo:keywords')} className="text-xs text-violet-300 hover:text-violet-200">
                  View all
                </button>
              }
            />
            {report.keywords.length ? (
              <KeywordBars rows={report.keywords.slice(0, 6)} />
            ) : (
              <EmptyNote>No readable text in the server-rendered HTML.</EmptyNote>
            )}
          </Card>

          {/* Tech */}
          <Card>
            <CardHeader
              title="Technology detected"
              right={
                <button onClick={() => onTab('tech')} className="text-xs text-violet-300 hover:text-violet-200">
                  Details
                </button>
              }
            />
            <div className="px-5 pb-5 flex flex-wrap gap-2">
              {report.technologies.length ? (
                report.technologies.map((t) => (
                  <span key={t.name} className="px-2.5 py-1 rounded-lg bg-white/[0.04] border border-white/[0.06] text-xs text-slate-200">
                    {t.name}
                  </span>
                ))
              ) : (
                <span className="text-sm text-slate-500">No known technologies fingerprinted.</span>
              )}
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
};

/** Top three Google and AI-answer competitors, linking to the full Competitors tab. */
export const CompetitorSnapshot = ({ report, onTab }) => {
  const c = report.competitors;
  const google = (c?.organic || []).slice(0, 3);
  const ai = (c?.ai || []).slice(0, 3);
  if (!google.length && !ai.length) return null;
  const Row = ({ label, items, value }) => (
    <div>
      <p className="text-[11px] uppercase tracking-wider text-slate-500 mb-1.5">{label}</p>
      <ul className="space-y-1">
        {items.map((d) => (
          <li key={d.domain} className="flex justify-between gap-3 text-xs">
            <span className="text-slate-200 truncate">{d.domain}</span>
            <span className="text-slate-400 tabular-nums shrink-0">{value(d)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
  return (
    <Card>
      <CardHeader
        title="Main competitors"
        right={
          <button onClick={() => onTab('competitors')} className="text-xs text-violet-300 hover:text-violet-200 inline-flex items-center gap-1">
            <Swords size={12} /> All competitors
          </button>
        }
      />
      <div className="px-5 pb-5 space-y-4">
        {google.length > 0 && <Row label="On Google" items={google} value={(d) => `${(d.shared_keywords || 0).toLocaleString()} shared keywords`} />}
        {ai.length > 0 && <Row label={`In AI answers about “${c.topic}”`} items={ai} value={(d) => `cited in ${d.answers}`} />}
      </div>
    </Card>
  );
};

const KeywordBars = ({ rows }) => {
  const max = Math.max(...rows.map((r) => r.count), 1);
  return (
    <ul className="px-5 pb-5 space-y-2.5">
      {rows.map((k) => (
        <li key={k.keyword} className="group" title={`${k.keyword}: ${k.count} occurrences, ${k.density}% density`}>
          <div className="flex justify-between text-xs mb-1">
            <span className="text-slate-200 truncate">{k.keyword}</span>
            <span className="text-slate-400 tabular-nums">{k.count}</span>
          </div>
          <div className="h-1.5 rounded bg-white/[0.04]">
            <div className="h-full rounded-r group-hover:brightness-125" style={{ width: `${(k.count / max) * 100}%`, background: SERIES.a }} />
          </div>
        </li>
      ))}
    </ul>
  );
};

/* ------------------------------------------------------------------ */
/* SEO                                                                 */
/* ------------------------------------------------------------------ */

export const SeoTab = ({ report }) => {
  const { seo } = report;
  const checks = sortChecks(report.checks.filter((c) => c.category === 'seo'));
  const displayUrl = report.final_url.replace(/^https?:\/\//, '').replace(/\/$/, '');

  return (
    <div className="grid lg:grid-cols-5 gap-6">
      <div className="lg:col-span-3 space-y-6">
        <Card>
          <CardHeader title="Search result preview" subtitle="Roughly how this page's title and description appear in search results." />
          <div className="mx-5 mb-5 rounded-xl bg-white p-5 theme-fixed">
            <div className="flex items-center gap-2 mb-1">
              {report.favicon && (
                <img src={report.favicon} alt="" className="w-5 h-5 rounded-full bg-slate-100" onError={(e) => { e.currentTarget.style.display = 'none'; }} />
              )}
              <span className="text-xs text-slate-700 truncate">{displayUrl}</span>
            </div>
            <p className="text-[19px] leading-snug text-[#1a0dab] line-clamp-1">{seo.title || <em className="text-slate-400">No title tag</em>}</p>
            <p className="text-[13px] leading-relaxed text-slate-600 mt-1 line-clamp-2">
              {seo.description || <em className="text-slate-400">No meta description — a snippet would be pulled from the page.</em>}
            </p>
          </div>
        </Card>

        <Card>
          <CardHeader title="SEO checks" subtitle={`${report.categories.seo.passed} of ${checks.filter((c) => c.status !== 'info').length} passed${crawlNote(report, 'seo')}`} />
          <CheckList checks={checks} />
        </Card>
      </div>

      <div className="lg:col-span-2 space-y-6">
        <Card>
          <CardHeader title="Heading structure" subtitle={Object.entries(seo.heading_counts).filter(([, n]) => n).map(([h, n]) => `${n} ${h.toUpperCase()}`).join(' · ') || 'No headings found'} />
          {seo.headings.length ? (
            <ul className="px-5 pb-5 space-y-1.5 max-h-[380px] overflow-auto">
              {seo.headings.map((h, i) => (
                <li key={i} className="flex gap-2 text-xs" style={{ paddingLeft: `${(h.level - 1) * 12}px` }}>
                  <span className="font-mono text-[10px] text-violet-300/80 pt-px w-5 shrink-0">H{h.level}</span>
                  <span className="text-slate-300">{h.text}</span>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyNote>No headings in the server-rendered HTML.</EmptyNote>
          )}
        </Card>

        <Card>
          <CardHeader title="Social & structured data" />
          <dl className="px-5 pb-5 space-y-2 text-xs">
            {[
              ['og:title', seo.opengraph['og:title']],
              ['og:description', seo.opengraph['og:description']],
              ['og:image', seo.opengraph['og:image']],
              ['twitter:card', seo.twitter['twitter:card']],
              ['JSON-LD types', seo.structured_data.join(', ')],
              ['Canonical', seo.canonical],
              ['Sitemap', seo.sitemap],
              ['Meta robots', seo.robots],
            ].map(([k, v]) => (
              <div key={k} className="grid grid-cols-[110px,1fr] gap-2">
                <dt className="text-slate-500">{k}</dt>
                <dd className="text-slate-300 break-all">{v || <span className="text-slate-600">—</span>}</dd>
              </div>
            ))}
          </dl>
        </Card>
      </div>
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Keywords                                                            */
/* ------------------------------------------------------------------ */

/* ------------------------------------------------------------------ */
/* Local search (only for sites that look like a local business)        */
/* ------------------------------------------------------------------ */

export const LocalTab = ({ report }) => {
  const cat = report.categories.local;
  const checks = sortChecks(report.checks.filter((c) => c.category === 'local'));
  return (
    <Card>
      <CardHeader
        title="Local search checks"
        subtitle={`${cat.passed} passed · ${cat.warnings} warnings · ${cat.failed} failed${crawlNote(report, 'local')}`}
      />
      <CheckList checks={checks} />
    </Card>
  );
};

export const KeywordsTab = ({ report }) => {
  const [filter, setFilter] = useState('');
  const [kind, setKind] = useState('all');
  const rows = useMemo(
    () =>
      report.keywords.filter(
        (k) =>
          k.keyword.includes(filter.toLowerCase().trim()) &&
          (kind === 'all' || (kind === 'phrases' ? k.keyword.includes(' ') : !k.keyword.includes(' ')))
      ),
    [report.keywords, filter, kind]
  );
  const max = Math.max(...report.keywords.map((k) => k.count), 1);

  const exportCsv = () =>
    downloadFile(
      `${report.domain}-keywords.csv`,
      toCsv([
        ['Keyword', 'Occurrences', 'Density %', 'In title', 'In H1', 'In description', 'In URL'],
        ...report.keywords.map((k) => [k.keyword, k.count, k.density, k.in_title, k.in_h1, k.in_description, k.in_url]),
      ]),
      'text/csv'
    );

  return (
    <Card>
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-3 px-5 pt-5 pb-4">
        <div>
          <h3 className="text-sm font-semibold text-white">On-page keywords</h3>
          <p className="text-xs text-slate-400 mt-0.5">
            The terms this page actually uses most, from {report.summary.word_count.toLocaleString()} words of visible text, and where they're placed.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <div className="flex rounded-lg bg-white/[0.04] border border-white/[0.06] p-0.5 text-xs">
            {['all', 'words', 'phrases'].map((k) => (
              <button
                key={k}
                onClick={() => setKind(k)}
                className={`px-3 py-1.5 rounded-md capitalize ${kind === k ? 'bg-violet-600/80 text-white' : 'text-slate-400 hover:text-white'}`}
              >
                {k}
              </button>
            ))}
          </div>
          <div className="relative">
            <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-500" />
            <input
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder="Filter"
              aria-label="Filter keywords"
              className="w-32 pl-7 pr-2 py-1.5 rounded-lg bg-white/[0.04] border border-white/[0.06] text-xs text-white placeholder:text-slate-500 focus:outline-none focus:border-violet-500/50"
            />
          </div>
          <button
            onClick={exportCsv}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-white/[0.04] border border-white/[0.06] text-xs text-slate-200 hover:bg-white/[0.08]"
          >
            <Download size={13} /> CSV
          </button>
        </div>
      </div>

      {rows.length ? (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-[11px] uppercase tracking-wider text-slate-500 border-y border-white/[0.05]">
                <th className="text-left font-medium px-5 py-2.5">Keyword</th>
                <th className="text-left font-medium px-3 py-2.5 w-[34%]">Occurrences</th>
                <th className="text-right font-medium px-3 py-2.5">Density</th>
                <th className="text-center font-medium px-3 py-2.5">Title</th>
                <th className="text-center font-medium px-3 py-2.5">H1</th>
                <th className="text-center font-medium px-3 py-2.5">Description</th>
                <th className="text-center font-medium px-3 py-2.5 pr-5">URL</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.04]">
              {rows.map((k) => (
                <tr key={k.keyword} className="hover:bg-white/[0.03] group">
                  <td className="px-5 py-2.5 text-slate-100">{k.keyword}</td>
                  <td className="px-3 py-2.5">
                    <div className="flex items-center gap-3">
                      <div className="flex-1 h-1.5 rounded bg-white/[0.04]">
                        <div className="h-full rounded-r group-hover:brightness-125" style={{ width: `${(k.count / max) * 100}%`, background: SERIES.a }} />
                      </div>
                      <span className="text-xs text-slate-300 tabular-nums w-8 text-right">{k.count}</span>
                    </div>
                  </td>
                  <td className="px-3 py-2.5 text-right text-xs text-slate-400 tabular-nums">{k.density}%</td>
                  <td className="px-3 py-2.5"><div className="flex justify-center"><BoolMark value={k.in_title} label="In title" /></div></td>
                  <td className="px-3 py-2.5"><div className="flex justify-center"><BoolMark value={k.in_h1} label="In H1" /></div></td>
                  <td className="px-3 py-2.5"><div className="flex justify-center"><BoolMark value={k.in_description} label="In description" /></div></td>
                  <td className="px-3 py-2.5 pr-5"><div className="flex justify-center"><BoolMark value={k.in_url} label="In URL" /></div></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <EmptyNote>
          {report.keywords.length
            ? 'No keywords match this filter.'
            : 'No readable text was found in the server-rendered HTML. If the site builds its content with JavaScript, search crawlers that don\'t run scripts see an empty page too.'}
        </EmptyNote>
      )}
    </Card>
  );
};

/* ------------------------------------------------------------------ */
/* Links                                                               */
/* ------------------------------------------------------------------ */

export const LinksTab = ({ report }) => {
  const { links } = report;
  const max = Math.max(...links.top_external_domains.map((d) => d.links), 1);
  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <StatTile icon={Link2} label="Internal links" value={links.internal} hint="unique URLs" />
        <StatTile icon={ExternalLink} label="External links" value={links.external} hint="unique URLs" />
        <StatTile icon={Layers} label="Linked domains" value={links.top_external_domains.length} hint="outbound" />
        <StatTile icon={Lock} label="Nofollow" value={links.nofollow} hint="rel=nofollow links" />
      </div>
      <div className="grid lg:grid-cols-2 gap-6">
        <Card>
          <CardHeader title="Top outbound domains" subtitle="Who this page links out to." />
          {links.top_external_domains.length ? (
            <ul className="px-5 pb-5 space-y-2.5">
              {links.top_external_domains.map((d) => (
                <li key={d.domain} className="group" title={`${d.domain}: ${d.links} link(s)`}>
                  <div className="flex justify-between text-xs mb-1">
                    <span className="text-slate-200">{d.domain}</span>
                    <span className="text-slate-400 tabular-nums">{d.links}</span>
                  </div>
                  <div className="h-1.5 rounded bg-white/[0.04]">
                    <div className="h-full rounded-r group-hover:brightness-125" style={{ width: `${(d.links / max) * 100}%`, background: SERIES.a }} />
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyNote>No outbound links in the server-rendered HTML.</EmptyNote>
          )}
        </Card>
        <Card>
          <CardHeader title="Internal pages linked" subtitle={`Showing ${links.internal_sample.length} of ${links.internal}.`} />
          {links.internal_sample.length ? (
            <ul className="px-5 pb-5 space-y-1.5 max-h-[420px] overflow-auto">
              {links.internal_sample.map((u) => (
                <li key={u} className="text-xs text-slate-300 truncate">
                  {u.replace(/^https?:\/\/[^/]+/, '') || '/'}
                </li>
              ))}
            </ul>
          ) : (
            <EmptyNote>No internal links in the server-rendered HTML.</EmptyNote>
          )}
        </Card>
      </div>
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Security                                                            */
/* ------------------------------------------------------------------ */

export const SecurityTab = ({ report }) => {
  const { tls } = report.security;
  const checks = sortChecks(report.checks.filter((c) => c.category === 'security'));
  return (
    <div className="grid lg:grid-cols-5 gap-6">
      <div className="lg:col-span-2 space-y-6">
        <Card>
          <CardHeader title="SSL / TLS certificate" subtitle="Read directly from the server's handshake." />
          {tls.available ? (
            <dl className="px-5 pb-5 space-y-2.5 text-xs">
              {[
                ['Trusted', tls.verified ? 'Yes' : `No — ${tls.verify_error || 'verification failed'}`],
                ['Issuer', tls.issuer],
                ['Subject', tls.subject],
                ['Protocol', tls.protocol],
                ['Cipher', tls.cipher],
                ['Valid from', tls.valid_from],
                ['Valid until', tls.valid_to && `${tls.valid_to} (${tls.days_left} days left)`],
                ['Names covered', tls.san_count],
              ].map(([k, v]) => (
                <div key={k} className="grid grid-cols-[110px,1fr] gap-2">
                  <dt className="text-slate-500">{k}</dt>
                  <dd className="text-slate-200 break-all">{v ?? '—'}</dd>
                </div>
              ))}
            </dl>
          ) : (
            <EmptyNote>{tls.error || 'This site is not served over HTTPS.'}</EmptyNote>
          )}
        </Card>
        <Card>
          <CardHeader title="Security headers" subtitle="Exact values returned by the server." />
          <dl className="px-5 pb-5 space-y-2.5 text-xs">
            {Object.entries(report.security.headers).map(([k, v]) => (
              <div key={k}>
                <dt className="text-slate-400 flex items-center gap-1.5">
                  <StatusBadge status={v ? 'pass' : 'fail'} compact />
                  {k}
                </dt>
                <dd className="text-slate-500 font-mono text-[10px] break-all mt-0.5 pl-5">{v || 'not set'}</dd>
              </div>
            ))}
          </dl>
        </Card>
      </div>
      <Card className="lg:col-span-3 self-start">
        <CardHeader title="Security checks" subtitle={`${report.categories.security.passed} passed · ${report.categories.security.warnings} warnings · ${report.categories.security.failed} failed`} />
        <CheckList checks={checks} />
      </Card>
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Performance                                                         */
/* ------------------------------------------------------------------ */

export const PerformanceTab = ({ report }) => {
  const p = report.performance;
  const checks = sortChecks(report.checks.filter((c) => c.category === 'performance'));
  const statusOf = (id) => report.checks.find((c) => c.id === id)?.status;
  return (
    <div className="space-y-6">
      <PageSpeedPanel psi={report.pagespeed} />
      {report.pagespeed?.status === 'ok' && (
        <h3 className="text-sm font-semibold text-white pt-2">Server & HTML checks</h3>
      )}
      <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-5 gap-4">
        <StatTile icon={Clock} label="Time to first byte" value={fmtMs(p.ttfb_ms)} unit={msUnit(p.ttfb_ms)} status={statusOf('ttfb')} hint={statusOf('ttfb') === 'pass' ? 'fast' : 'slow'} />
        <StatTile icon={Gauge} label="HTML download" value={fmtMs(p.load_ms)} unit={msUnit(p.load_ms)} status={statusOf('download')} />
        <StatTile icon={FileText} label="HTML size" value={p.html_kb} unit="KB" status={statusOf('html_size')} />
        <StatTile icon={Layers} label="Resources" value={p.scripts + p.stylesheets + p.images} hint={`${p.scripts} JS · ${p.stylesheets} CSS · ${p.images} img`} />
        <StatTile icon={Cpu} label="Compression" value={p.compression || 'none'} status={statusOf('compression')} />
      </div>
      <div className="grid lg:grid-cols-5 gap-6">
        <Card className="lg:col-span-3">
          <CardHeader title="Performance checks" subtitle="Timings are measured from our server, so your visitors' numbers will vary by location." />
          <CheckList checks={checks} />
        </Card>
        <div className="lg:col-span-2 space-y-6">
          <Card>
            <CardHeader title="Redirect chain" />
            {p.redirect_chain.length ? (
              <ol className="px-5 pb-5 space-y-2 text-xs">
                {p.redirect_chain.map((r, i) => (
                  <li key={i} className="text-slate-300 break-all">
                    <span className="font-mono text-violet-300/80 mr-2">{r.status}</span>
                    {r.from} <span className="text-slate-500">→</span> {r.to}
                  </li>
                ))}
              </ol>
            ) : (
              <EmptyNote>No redirects. The URL loaded directly.</EmptyNote>
            )}
          </Card>
          <Card>
            <CardHeader title="Caching" />
            <p className="px-5 pb-5 text-xs text-slate-300 font-mono break-all">
              Cache-Control: {p.cache_control || <span className="text-slate-500">not set</span>}
            </p>
          </Card>
        </div>
      </div>
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Tech stack                                                          */
/* ------------------------------------------------------------------ */

export const TechTab = ({ report }) => {
  const groups = report.technologies.reduce((acc, t) => {
    (acc[t.category] = acc[t.category] || []).push(t);
    return acc;
  }, {});
  return (
    <div className="space-y-6">
      {Object.keys(groups).length ? (
        <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {Object.entries(groups).map(([cat, items]) => (
            <Card key={cat} className="p-5">
              <p className="text-[11px] uppercase tracking-wider text-slate-400 font-medium mb-3">{cat}</p>
              <ul className="space-y-2">
                {items.map((t) => (
                  <li key={t.name} className="flex items-center justify-between gap-3">
                    <span className="text-sm text-white">{t.name}</span>
                    <span className="text-[10px] text-slate-500">{t.evidence}</span>
                  </li>
                ))}
              </ul>
            </Card>
          ))}
        </div>
      ) : (
        <Card><EmptyNote>No known technologies were fingerprinted from the headers or HTML.</EmptyNote></Card>
      )}
      <Card>
        <CardHeader title="Raw response headers" subtitle="Exactly what the server sent back (cookies omitted)." />
        <dl className="px-5 pb-5 grid md:grid-cols-2 gap-x-6 gap-y-1.5 text-[11px] font-mono">
          {Object.entries(report.response_headers).map(([k, v]) => (
            <div key={k} className="grid grid-cols-[170px,1fr] gap-2">
              <dt className="text-violet-300/80 truncate">{k}</dt>
              <dd className="text-slate-400 break-all">{v}</dd>
            </div>
          ))}
        </dl>
      </Card>
    </div>
  );
};
