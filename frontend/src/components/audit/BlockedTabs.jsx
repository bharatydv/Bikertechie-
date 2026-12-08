import { Link2, Search, ShieldAlert, Sparkles, TrendingUp } from 'lucide-react';
import {
  CATEGORY_INFO, CATEGORY_LABELS, CATEGORY_ORDER, CATEGORY_TAB, Card, CardHeader, EmptyNote, Meter, STATUS, StatTile,
  scoreStatus,
} from './ui';
import { CompetitorSnapshot } from './ReportTabs';
import { AiVisibilityCard } from './SearchAeoTabs';
import { AiPromptsPanel } from './AiPromptsPanel';

const compactNum = (n) => Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 }).format(n || 0);
const sectionData = (report, name) => {
  const s = report.search?.status !== 'not_configured' ? report.search?.sections?.[name] : null;
  return s?.status === 'ok' ? s.data : null;
};

/** Explains why on-page checks are missing when the site refuses automated visitors. */
export const BlockedNotice = ({ report }) => (
  <div className="px-5 py-4 rounded-xl border border-amber-500/25 bg-amber-500/[0.06] flex items-start gap-3">
    <ShieldAlert size={18} className="shrink-0 mt-0.5" style={{ color: STATUS.warning.color }} aria-hidden="true" />
    <div className="text-sm">
      <p className="text-amber-50 font-medium">
        {report.domain} {report.status_code === 429 ? 'rate-limited' : 'blocked'} our checker (HTTP {report.status_code}), so its page
        couldn't be read.
      </p>
      <p className="text-amber-100/70 mt-1 leading-relaxed">
        On-page SEO, AEO, security and tech checks need the page itself. What's shown here comes from Google and AI search data,
        which doesn't depend on the site letting us in. If this is your site, allow the user agent{' '}
        <code className="text-amber-50">BikerTechieAuditor</code> in your firewall or bot protection, or try again in a few minutes.
      </p>
    </div>
  </div>
);

export const BlockedOverview = ({ report, onTab }) => {
  const ov = sectionData(report, 'overview');
  const ai = sectionData(report, 'ai_visibility');
  const bl = sectionData(report, 'backlinks');
  const psi = report.pagespeed?.status === 'ok' ? report.pagespeed : null;
  const cats = CATEGORY_ORDER.filter((k) => report.categories?.[k]);
  const hasCompetitors = Boolean(report.competitors?.organic?.length || report.competitors?.ai?.length);
  const nothing = !ov && !ai && !bl && !psi && !cats.length && !hasCompetitors;

  return (
    <div className="space-y-6">
      <BlockedNotice report={report} />

      {cats.length > 0 && (
        <div className="grid sm:grid-cols-2 xl:grid-cols-3 gap-4">
          {cats.map((key) => {
            const cat = report.categories[key];
            return (
              <button key={key} onClick={() => onTab(CATEGORY_TAB[key])}
                className="text-left bg-slate-900/40 border border-white/[0.06] hover:border-violet-500/40 rounded-2xl p-5 transition-colors">
                <span className="text-[11px] uppercase tracking-wider text-slate-400 font-medium">
                  {CATEGORY_LABELS[key]}
                  <span className="normal-case tracking-normal text-slate-500 font-normal"> · {CATEGORY_INFO[key]}</span>
                </span>
                <div className="flex items-baseline gap-2 mt-3 mb-3">
                  <span className="text-3xl font-bold text-white tabular-nums" style={{ fontFamily: 'Outfit, sans-serif' }}>{cat.score}</span>
                  <span className="text-sm text-slate-400">/ 100 · {cat.grade}</span>
                </div>
                <Meter value={cat.score} color={STATUS[scoreStatus(cat.score)].color} label={`${CATEGORY_LABELS[key]} score`} />
                <p className="text-[11px] text-slate-500 mt-3">From search data only: readiness checks need the page.</p>
              </button>
            );
          })}
        </div>
      )}

      {(ov || ai || bl) && (
        <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
          <button onClick={() => onTab('seo:rankings')} className="text-left"><StatTile icon={TrendingUp} label="Est. organic traffic" value={ov ? compactNum(ov.organic_traffic) : '—'} unit={ov ? '/mo' : ''} hint={ov ? `${compactNum(ov.organic_keywords)} ranking keywords` : 'unavailable'} /></button>
          <button onClick={() => onTab('seo:rankings')} className="text-left"><StatTile icon={Search} label="Top-3 rankings" value={ov ? compactNum(ov.pos_1 + ov.pos_2_3) : '—'} hint={ov ? `${compactNum(ov.pos_4_10)} more on page 1` : 'unavailable'} /></button>
          <button onClick={() => onTab('ai')} className="text-left"><StatTile icon={Sparkles} label="AI answer citations" value={ai ? compactNum(ai.mentions) : '—'} hint={ai ? 'Google AI Overviews & ChatGPT' : 'unavailable'} /></button>
          <button onClick={() => onTab('seo:rankings')} className="text-left"><StatTile icon={Link2} label="Referring domains" value={bl ? compactNum(bl.referring_domains) : '—'} hint={bl ? `domain rank ${bl.rank ?? '—'}/100` : 'unavailable'} /></button>
        </div>
      )}

      <div className="grid lg:grid-cols-2 gap-6">
        {psi && (
          <Card className="self-start">
            <CardHeader title="Google PageSpeed" subtitle="Google's own test reached the page." right={
              <button onClick={() => onTab('performance')} className="text-xs text-violet-300 hover:text-violet-200">Details</button>
            } />
            <div className="px-5 pb-5 grid grid-cols-2 gap-4">
              {[['performance', 'Performance'], ['seo', 'SEO'], ['accessibility', 'Accessibility'], ['best-practices', 'Best practices']].map(([k, label]) =>
                psi.scores[k] != null ? (
                  <div key={k}>
                    <div className="flex justify-between text-xs mb-1.5">
                      <span className="text-slate-300">{label}</span>
                      <span className="text-white font-semibold tabular-nums">{psi.scores[k]}</span>
                    </div>
                    <Meter value={psi.scores[k]} color={STATUS[psi.scores[k] >= 90 ? 'pass' : psi.scores[k] >= 50 ? 'warning' : 'fail'].color} label={`Lighthouse ${label}`} />
                  </div>
                ) : null
              )}
            </div>
          </Card>
        )}
        <CompetitorSnapshot report={report} onTab={onTab} />
      </div>

      {nothing && (
        <Card>
          <EmptyNote>
            No outside data is available for {report.domain} right now either. Try again in a few minutes.
          </EmptyNote>
        </Card>
      )}
    </div>
  );
};

/** AI Search for a blocked site: citation data and AI questions, no on-page readiness checks. */
export const BlockedAiTab = ({ report }) => {
  const configured = report.search && report.search.status !== 'not_configured';
  return (
    <div className="space-y-6">
      <BlockedNotice report={report} />
      {configured ? (
        <>
          <AiVisibilityCard report={report} />
          <AiPromptsPanel report={report} location={report.search.location || 2840} initial={report.ai_prompts} />
        </>
      ) : (
        <Card><EmptyNote>AI search data isn't connected, and the page itself couldn't be read.</EmptyNote></Card>
      )}
    </div>
  );
};
