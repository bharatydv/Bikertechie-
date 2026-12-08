import { Bot, Globe, MessageSquareQuote, Swords } from 'lucide-react';
import { Card, CardHeader, EmptyNote, SERIES } from './ui';

const compact = (n) =>
  n == null ? '—' : Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 }).format(n);

const CompareButton = ({ domain, onCompare }) => (
  <button
    onClick={() => onCompare(domain)}
    className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-orange-500/10 border border-orange-500/25 text-[11px] font-medium text-orange-200 hover:border-orange-400/60 transition-colors"
    aria-label={`Compare with ${domain}`}
  >
    <Swords size={12} /> Compare
  </button>
);

/** Who the site competes with on Google and inside AI answers, each one a click away from a head-to-head. */
export const CompetitorsTab = ({ report, onCompare }) => {
  const c = report.competitors || {};
  const organic = c.organic || [];
  const ai = c.ai || [];
  const platforms = c.ai_platforms || [];
  const both = new Set(c.in_both || []);
  const promptCount = report.ai_prompts?.items?.length || 0;
  const maxShared = Math.max(1, ...organic.map((d) => d.shared_keywords || 0));
  const maxAnswers = Math.max(1, ...ai.map((d) => d.answers));

  return (
    <div className="space-y-6">
      <p className="text-sm text-slate-400 max-w-3xl">
        Two kinds of competitor: sites that rank for the same Google keywords as {report.domain}, and sites that AI tools cite
        instead of it when people ask about {c.topic ? <span className="text-slate-200">“{c.topic}”</span> : 'its topic'}. Click
        <span className="text-orange-200"> Compare</span> on any of them for a full head-to-head.
      </p>

      {both.size > 0 && (
        <Card className="p-5">
          <p className="text-xs font-semibold text-white mb-1">Competing everywhere</p>
          <p className="text-xs text-slate-400 mb-3">These sites compete with you on Google and are also cited in AI answers about your topic.</p>
          <div className="flex flex-wrap gap-2">
            {[...both].map((d) => (
              <span key={d} className="inline-flex items-center gap-2 pl-3 pr-1 py-1 rounded-lg bg-white/[0.04] border border-white/[0.08] text-sm text-slate-100">
                {d} <CompareButton domain={d} onCompare={onCompare} />
              </span>
            ))}
          </div>
        </Card>
      )}

      <div className="grid xl:grid-cols-2 gap-6">
        {/* Google competitors */}
        <Card className="self-start">
          <CardHeader
            title={<span className="inline-flex items-center gap-2"><Globe size={15} className="text-slate-400" /> Google competitors</span>}
            subtitle={`Sites ranking for the same keywords · ${report.search?.location_name || 'Google'}`}
          />
          {organic.length ? (
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="text-[10px] uppercase tracking-wider text-slate-500 border-y border-white/[0.05]">
                    <th className="text-left font-medium px-5 py-2">Domain</th>
                    <th className="text-left font-medium px-3 py-2 w-[30%]">Shared keywords</th>
                    <th className="text-right font-medium px-3 py-2">Their traffic</th>
                    <th className="px-5 py-2"><span className="sr-only">Action</span></th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.04]">
                  {organic.map((d) => (
                    <tr key={d.domain} className="hover:bg-white/[0.03] group">
                      <td className="px-5 py-2.5 text-slate-100">
                        {d.domain}
                        {both.has(d.domain.replace(/^www\./, '')) && <span className="ml-2 text-[10px] text-slate-500">also in AI</span>}
                      </td>
                      <td className="px-3 py-2.5" title={`${d.shared_keywords} shared keywords`}>
                        <div className="flex items-center gap-2">
                          <div className="flex-1 h-1.5 rounded bg-white/[0.04]">
                            <div className="h-full rounded-r group-hover:brightness-125" style={{ width: `${((d.shared_keywords || 0) / maxShared) * 100}%`, background: SERIES.b }} />
                          </div>
                          <span className="text-slate-300 tabular-nums w-10 text-right">{compact(d.shared_keywords)}</span>
                        </div>
                      </td>
                      <td className="px-3 py-2.5 text-right tabular-nums text-slate-400">{compact(d.organic_traffic)}<span className="text-slate-600">/mo</span></td>
                      <td className="px-5 py-2.5 text-right"><CompareButton domain={d.domain} onCompare={onCompare} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <EmptyNote>
              {c.organic_status === 'ok' || !c.organic_status
                ? `${report.domain} doesn't share enough Google rankings with other sites in this market yet.`
                : 'Google competitor data is unavailable right now.'}
            </EmptyNote>
          )}
        </Card>

        {/* AI-answer competitors */}
        <Card className="self-start">
          <CardHeader
            title={<span className="inline-flex items-center gap-2"><Bot size={15} className="text-slate-400" /> AI answer competitors</span>}
            subtitle={c.topic
              ? `Businesses AI tools cite for “${c.topic}” · top ${promptCount} questions`
              : 'Businesses AI tools cite for your topic'}
          />
          {ai.length ? (
            <ul className="divide-y divide-white/[0.04] border-t border-white/[0.05]">
              {ai.map((d) => (
                <li key={d.domain} className="px-5 py-2.5 hover:bg-white/[0.03] group">
                  <div className="grid grid-cols-[1fr,auto] gap-3 items-center">
                    <div className="min-w-0">
                      <div className="flex items-baseline justify-between gap-3 text-xs">
                        <span className="text-slate-100 truncate">{d.domain}</span>
                        <span className="text-slate-400 tabular-nums shrink-0">
                          {d.answers} of {promptCount} answers{d.volume ? ` · ${compact(d.volume)} searches/mo` : ''}
                        </span>
                      </div>
                      <div className="h-1.5 rounded bg-white/[0.04] mt-1.5">
                        <div className="h-full rounded-r group-hover:brightness-125" style={{ width: `${(d.answers / maxAnswers) * 100}%`, background: SERIES.b }} />
                      </div>
                      {d.questions?.[0] && (
                        <p className="text-[11px] text-slate-500 mt-1.5 truncate flex items-center gap-1.5" title={d.questions.join('\n')}>
                          <MessageSquareQuote size={11} className="shrink-0" /> {d.questions[0]}
                        </p>
                      )}
                    </div>
                    <CompareButton domain={d.domain} onCompare={onCompare} />
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyNote>
              {c.ai_status === 'ok'
                ? 'AI answers on this topic mostly cite big platforms rather than individual businesses.'
                : c.topic
                  ? 'AI answer data is unavailable right now.'
                  : 'We couldn\'t work out a topic for this site, so AI competitors weren\'t checked. Try the AI questions tab with your own topic.'}
            </EmptyNote>
          )}

          {platforms.length > 0 && (
            <div className="px-5 py-4 border-t border-white/[0.05]">
              <p className="text-xs font-semibold text-slate-200">Platforms AI also leans on</p>
              <p className="text-[11px] text-slate-500 mb-2.5">
                Being discussed or listed on these sites raises the chance AI tools mention you.
              </p>
              <div className="flex flex-wrap gap-1.5">
                {platforms.map((p) => (
                  <span key={p.domain} className="px-2 py-0.5 rounded-md bg-white/[0.04] border border-white/[0.06] text-xs text-slate-300">
                    {p.domain} <span className="text-slate-500 tabular-nums">· {p.answers}</span>
                  </span>
                ))}
              </div>
            </div>
          )}
        </Card>
      </div>
    </div>
  );
};
