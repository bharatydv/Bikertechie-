import { useCallback, useEffect, useRef, useState } from 'react';
import { motion } from 'framer-motion';
import { useNavigate, useSearchParams } from 'react-router-dom';
import axios from 'axios';
import {
  AlertTriangle, ArrowRight, Bot, Cpu, Download, ExternalLink, Gauge, Globe, LayoutDashboard,
  Loader2, MapPin, MessageSquareQuote, Plus, RefreshCw, Search, ShieldCheck, Sparkles, Swords, TrendingUp, X,
} from 'lucide-react';
import { useSEO } from '@/hooks/useSEO';
import { Card, Favicon, SubTabs, downloadFile } from '@/components/audit/ui';
import {
  KeywordsTab, LinksTab, LocalTab, OverviewTab, PerformanceTab, SecurityTab, SeoTab, TechTab,
} from '@/components/audit/ReportTabs';
import { CompareTab } from '@/components/audit/CompareTab';
import { AiSearchTab, PageSpeedPanel, SearchTab } from '@/components/audit/SearchAeoTabs';
import { BlockedAiTab, BlockedOverview } from '@/components/audit/BlockedTabs';
import { CompetitorsTab } from '@/components/audit/CompetitorsTab';

const BACKEND_URL = process.env.REACT_APP_BACKEND_URL || '';
const API = `${BACKEND_URL}/api`;

const EXAMPLES = ['wordpress.org', 'github.com', 'stripe.com', 'shopify.com'];

const FEATURES = [
  { icon: Search, title: 'SEO audit', text: '70+ checks across several pages: indexing, duplicate titles, thin content, canonicals, internal links, schema and local signals, each with a fix.' },
  { icon: MessageSquareQuote, title: 'AEO: answer-ready content', text: 'Question headings, short direct answers, lists, tables and FAQ markup that AI tools can quote.' },
  { icon: Bot, title: 'GEO: ChatGPT & co.', text: 'Can ChatGPT, Perplexity, Claude and Copilot reach and trust the site, and do they cite it?' },
  { icon: Sparkles, title: 'AIO: Google AI Overviews', text: 'Eligibility for Google\'s AI Overviews, page-one rankings, and whether Google\'s AI cites the site.' },
  { icon: Swords, title: 'Competitors, found for you', text: 'Who ranks for the same Google keywords, and who AI cites instead of you. One click for a head-to-head.' },
  { icon: TrendingUp, title: 'Google rankings', text: 'Ranking keywords, estimated traffic and backlinks, with a keyword battle in compare mode.' },
  { icon: Globe, title: 'Core Web Vitals', text: 'Google\'s own PageSpeed test: real-user speed data, Lighthouse scores and prioritised fixes.' },
  { icon: ShieldCheck, title: 'Security scan', text: 'Real SSL certificate data, TLS version, HTTPS redirects and all six key security headers.' },
  { icon: Cpu, title: 'Tech stack', text: 'CMS, framework, hosting, CDN, analytics and marketing tools, fingerprinted from the live site.' },
];

const LOADING_STEPS = [
  'Resolving domain',
  'Reading the SSL certificate',
  'Downloading the page',
  'Crawling key pages',
  'Running SEO checks',
  'Checking AI crawler access (GEO)',
  'Scoring answer-ready content (AEO)',
  'Checking local search signals',
  'Fingerprinting technology',
  'Fetching Google rankings',
  'Finding competitors',
  'Detecting the site\'s topic',
  'Asking what people search in AI tools',
  'Checking AI Overview & ChatGPT citations (AIO)',
  'Running Google PageSpeed test',
  'Scoring results',
];

const TABS = [
  { key: 'overview', label: 'Overview', icon: LayoutDashboard },
  { key: 'competitors', label: 'Competitors', icon: Swords, needs: 'competitors' },
  { key: 'seo', label: 'SEO', icon: Search },
  { key: 'ai', label: 'AI Search', icon: Sparkles },
  { key: 'local', label: 'Local', icon: MapPin, needs: 'local' },
  { key: 'performance', label: 'Performance', icon: Gauge },
  { key: 'security', label: 'Security', icon: ShieldCheck },
  { key: 'tech', label: 'Tech stack', icon: Cpu },
];

const errorMessage = (err) => {
  const detail = err?.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) return 'Please enter a valid domain or URL.';
  if (err?.code === 'ECONNABORTED') return 'The analysis took too long. The site may be slow or blocking automated requests.';
  return 'We couldn\'t complete the analysis. Please try again in a moment.';
};

/* ------------------------------------------------------------------ */
/* Search form: big on the landing view, compact above results          */
/* ------------------------------------------------------------------ */

const SearchForm = ({ initialDomain = '', initialVs = '', initialLoc, locations = [], onSubmit, loading, size = 'hero' }) => {
  const [domain, setDomain] = useState(initialDomain);
  const [loc, setLoc] = useState(initialLoc);
  useEffect(() => { setLoc(initialLoc); }, [initialLoc]);
  const [vs, setVs] = useState(initialVs);
  const [showVs, setShowVs] = useState(Boolean(initialVs));
  const hero = size === 'hero';

  useEffect(() => { setDomain(initialDomain); }, [initialDomain]);
  useEffect(() => { setVs(initialVs); setShowVs(Boolean(initialVs)); }, [initialVs]);

  const submit = (e) => {
    e.preventDefault();
    if (!domain.trim() || loading) return;
    onSubmit(domain.trim(), showVs ? vs.trim() : '', loc);
  };

  return (
    <form onSubmit={submit} className={hero ? 'w-full max-w-3xl mx-auto' : 'w-full'}>
      <div
        className={`flex flex-col md:flex-row gap-2 bg-slate-900/70 border border-white/10 focus-within:border-violet-500/60 shadow-2xl shadow-violet-900/20 transition-colors ${
          hero ? 'rounded-2xl md:rounded-full p-2' : 'rounded-xl p-1.5'
        }`}
      >
        <label className="flex items-center gap-3 flex-1 min-w-0 px-4">
          <Globe size={hero ? 20 : 16} className="text-violet-300 shrink-0" aria-hidden="true" />
          <span className="sr-only">Domain or URL</span>
          <input
            value={domain}
            onChange={(e) => setDomain(e.target.value)}
            placeholder="Enter a domain, e.g. yourcompany.com"
            autoComplete="off"
            autoCapitalize="off"
            spellCheck="false"
            inputMode="url"
            data-testid="audit-domain-input"
            className={`w-full bg-transparent text-white placeholder:text-slate-500 focus:outline-none ${hero ? 'py-3 text-lg' : 'py-2 text-sm'}`}
          />
        </label>

        {showVs && (
          <label className="flex items-center gap-3 flex-1 min-w-0 px-4 md:border-l border-t md:border-t-0 border-white/10">
            <span className="text-[10px] font-bold tracking-widest text-orange-300/90 shrink-0">VS</span>
            <span className="sr-only">Competitor domain</span>
            <input
              value={vs}
              onChange={(e) => setVs(e.target.value)}
              placeholder="competitor.com"
              autoComplete="off"
              autoCapitalize="off"
              spellCheck="false"
              inputMode="url"
              data-testid="audit-competitor-input"
              className={`w-full bg-transparent text-white placeholder:text-slate-500 focus:outline-none ${hero ? 'py-3 text-lg' : 'py-2 text-sm'}`}
            />
            <button type="button" onClick={() => { setShowVs(false); setVs(''); }} className="text-slate-500 hover:text-white" aria-label="Remove competitor">
              <X size={16} />
            </button>
          </label>
        )}

        {locations.length > 0 && (
          <label className={`flex items-center gap-1.5 px-3 md:border-l border-t md:border-t-0 border-white/10 text-slate-300 ${hero ? 'py-2' : 'py-1.5'}`}>
            <MapPin size={14} className="text-slate-500 shrink-0" aria-hidden="true" />
            <span className="sr-only">Search market</span>
            <select
              value={loc || ''}
              onChange={(e) => setLoc(Number(e.target.value))}
              className={`bg-transparent focus:outline-none cursor-pointer ${hero ? 'text-sm' : 'text-xs'}`}
              title="Market for Google rankings and AI answer data"
            >
              {locations.map((l) => (
                <option key={l.code} value={l.code} className="bg-slate-900">{l.name}</option>
              ))}
            </select>
          </label>
        )}

        <button
          type="submit"
          disabled={loading || !domain.trim()}
          data-testid="audit-submit"
          className={`bg-gradient-to-r from-violet-600 to-blue-600 hover:from-violet-500 hover:to-blue-500 disabled:opacity-50 text-white theme-fixed font-semibold inline-flex items-center justify-center gap-2 shrink-0 transition-all ${
            hero ? 'rounded-xl md:rounded-full px-8 py-3.5 text-base' : 'rounded-lg px-5 py-2 text-sm'
          }`}
        >
          {loading ? <Loader2 size={18} className="animate-spin" /> : <Search size={hero ? 18 : 15} />}
          {loading ? 'Analyzing' : showVs && vs.trim() ? 'Compare' : 'Analyze'}
        </button>
      </div>

      {!showVs && (
        <div className={`flex ${hero ? 'justify-center mt-4' : 'mt-2'}`}>
          <button
            type="button"
            onClick={() => setShowVs(true)}
            className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-400 hover:text-orange-300 transition-colors"
          >
            <Plus size={14} /> Compare with a competitor
          </button>
        </div>
      )}
    </form>
  );
};

/* ------------------------------------------------------------------ */
/* Loading                                                              */
/* ------------------------------------------------------------------ */

const LoadingPanel = ({ domain, vs }) => {
  const [step, setStep] = useState(0);
  useEffect(() => {
    const t = setInterval(() => setStep((s) => Math.min(s + 1, LOADING_STEPS.length - 1)), 2600);
    return () => clearInterval(t);
  }, []);
  return (
    <Card className="p-8 max-w-xl mx-auto mt-10 text-center" data-testid="audit-loading">
      <Loader2 size={28} className="animate-spin text-violet-300 mx-auto mb-4" />
      <p className="text-white font-semibold">
        Analyzing {domain}
        {vs && <span className="text-slate-400"> vs {vs}</span>}
      </p>
      <p className="text-sm text-slate-400 mt-1 mb-6">Checking SEO, AEO, GEO and AIO, and finding competitors. This usually takes 20–60 seconds.</p>
      <ul className="text-left inline-block space-y-1.5">
        {LOADING_STEPS.map((s, i) => (
          <li key={s} className={`text-xs flex items-center gap-2 transition-colors ${i < step ? 'text-slate-400' : i === step ? 'text-white' : 'text-slate-600'}`}>
            <span className={`w-1.5 h-1.5 rounded-full ${i < step ? 'bg-slate-500' : i === step ? 'bg-violet-400 animate-pulse' : 'bg-slate-700'}`} />
            {s}
          </li>
        ))}
      </ul>
    </Card>
  );
};

/* ------------------------------------------------------------------ */
/* Page                                                                 */
/* ------------------------------------------------------------------ */

export const Auditor = () => {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const domainParam = params.get('domain') || '';
  const vsParam = params.get('vs') || '';
  const [config, setConfig] = useState(null);
  const locParam = Number(params.get('loc')) || config?.default_location || 2840;

  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [tab, setTab] = useState('overview');
  const [subs, setSubs] = useState({ seo: 'checks', ai: 'aeo' });
  const lastKey = useRef('');
  const tabsRef = useRef(null);

  // Keys look like "ai:geo": a main tab plus an optional sub-tab.
  const go = useCallback((key) => {
    const [t, sub] = key.split(':');
    setTab(t);
    if (sub) setSubs((x) => ({ ...x, [t]: sub }));
    const top = tabsRef.current?.getBoundingClientRect().top;
    if (top != null && top < 0) tabsRef.current.scrollIntoView({ behavior: 'smooth' });
  }, []);

  useEffect(() => {
    axios.get(`${API}/audit/config`, { timeout: 10000 }).then((r) => setConfig(r.data)).catch(() => setConfig({ locations: [] }));
  }, []);

  useSEO({
    title: data
      ? `${data.primary.domain}: SEO, AEO, GEO, AIO & Competitor Analysis | BikerTechie`
      : 'Free Website Analyzer: SEO, AEO, GEO, AIO & Competitors | BikerTechie',
    description:
      'Enter any URL to check SEO, AI search readiness (AEO, GEO, Google AI Overviews), what people ask AI about the topic, competitors on Google and in AI answers, Core Web Vitals, security and tech stack.',
    path: '/audit',
  });

  const run = useCallback(async (domain, vs, loc, force = false) => {
    const key = `${domain}|${vs}|${loc}`;
    if (!force && key === lastKey.current) return;
    lastKey.current = key;
    setLoading(true);
    setError('');
    setData(null);
    try {
      const res = await axios.post(`${API}/audit`, { url: domain, competitor: vs || null, location: loc }, { timeout: 120000 });
      if (lastKey.current !== key) return;
      setData(res.data);
      setTab(res.data.competitor ? 'compare' : 'overview');
      setSubs({ seo: 'checks', ai: 'aeo' });
    } catch (err) {
      if (lastKey.current !== key) return;
      setError(errorMessage(err));
    } finally {
      if (lastKey.current === key) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!config) return; // wait for the market list so the first request uses the right one
    if (domainParam) run(domainParam, vsParam, locParam);
    else {
      lastKey.current = '';
      setData(null);
      setError('');
      setLoading(false);
    }
  }, [domainParam, vsParam, locParam, config, run]);

  const submit = (domain, vs, loc) => {
    const next = { domain };
    if (vs) next.vs = vs;
    const market = loc || locParam;
    if (config?.search_data && market !== config.default_location) next.loc = String(market);
    if (domain === domainParam && vs === vsParam && market === locParam) run(domain, vs, market, true);
    else setParams(next);
  };

  const primary = data?.primary;
  const competitor = data?.competitor;
  // Rankings appear only when at least one search-data section actually loaded.
  const hasSearch = Object.values(primary?.search?.sections || {}).some((sec) => sec.status === 'ok');
  const comp = primary?.competitors;
  const hasCompetitors = Boolean(comp?.organic?.length || comp?.ai?.length || comp?.ai_platforms?.length);
  // A site that refused our crawler only gets the tabs that outside data can fill.
  const blocked = Boolean(primary?.blocked);
  const psiOk = primary?.pagespeed?.status === 'ok';
  const blockedTabs = { overview: true, competitors: true, seo: hasSearch, ai: true, performance: psiOk };
  const hasLocal = Boolean(primary?.categories?.local);
  const baseTabs = TABS.filter((t) => (t.needs !== 'competitors' || hasCompetitors) && (t.needs !== 'local' || hasLocal)
    && (!blocked || blockedTabs[t.key]));
  const tabs = competitor
    ? [...baseTabs.slice(0, 1), { key: 'compare', label: `vs ${competitor.domain}`, icon: Swords }, ...baseTabs.slice(1)]
    : baseTabs;
  const seoSubs = [
    ...(blocked ? [] : [{ key: 'checks', label: 'SEO checks', score: primary?.categories?.seo?.score }]),
    ...(hasSearch ? [{ key: 'rankings', label: 'Google rankings' }] : []),
    ...(blocked ? [] : [{ key: 'keywords', label: 'On-page keywords' }, { key: 'links', label: 'Links' }]),
  ];
  const seoSub = seoSubs.some((x) => x.key === subs.seo) ? subs.seo : seoSubs[0]?.key;

  const compareWith = (rival) => {
    const next = { domain: domainParam, vs: rival };
    if (params.get('loc')) next.loc = params.get('loc');
    setParams(next);
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };
  const showLanding = !domainParam;

  const exportJson = () =>
    downloadFile(`${primary.domain}-audit.json`, JSON.stringify(data, null, 2), 'application/json');

  return (
    <div className="min-h-screen bg-page pt-24 pb-20 text-white relative overflow-hidden" data-testid="auditor-page">
      <div className="absolute inset-0 bg-grid pointer-events-none" />
      <div className="bg-orb-violet -top-40 -left-40" />
      <div className="bg-orb-cyan top-20 -right-40" />

      <div className="relative max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        {/* ---------- Landing hero ---------- */}
        {showLanding ? (
          <>
            <section className="text-center pt-10 md:pt-16 pb-14">
              <motion.div initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }}>
                <span className="inline-flex items-center gap-2 px-4 py-1.5 rounded-full bg-violet-500/10 border border-violet-500/20 text-violet-200 text-xs font-semibold uppercase tracking-wider">
                  Free · No sign-up · Live data
                </span>
                <h1 className="text-4xl md:text-6xl font-bold mt-6 mb-5 leading-[1.05]">
                  See what's really behind
                  <br />
                  <span className="text-transparent bg-clip-text bg-gradient-to-r from-violet-400 via-blue-400 to-cyan-400">
                    any website
                  </span>
                </h1>
                <p className="text-slate-400 max-w-2xl mx-auto text-base md:text-lg mb-10">
                  Just enter a URL. We check SEO, AEO, GEO and Google AI Overviews, find what people ask AI about the site's topic,
                  and show who it competes with on Google and inside AI answers.
                </p>
              </motion.div>
              <motion.div initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.1 }}>
                <SearchForm onSubmit={submit} loading={loading} locations={config?.search_data ? config.locations : []} initialLoc={locParam} />
                <div className="flex flex-wrap justify-center items-center gap-2 mt-6 text-xs">
                  <span className="text-slate-500">Try:</span>
                  {EXAMPLES.map((ex) => (
                    <button
                      key={ex}
                      onClick={() => submit(ex, '')}
                      className="px-3 py-1 rounded-full bg-white/[0.04] border border-white/[0.08] text-slate-300 hover:text-white hover:border-violet-500/40 transition-colors"
                    >
                      {ex}
                    </button>
                  ))}
                  <button
                    onClick={() => submit('wordpress.org', 'ghost.org')}
                    className="px-3 py-1 rounded-full bg-orange-500/10 border border-orange-500/20 text-orange-200 hover:border-orange-400/50 transition-colors inline-flex items-center gap-1.5"
                  >
                    <Swords size={12} /> wordpress.org vs ghost.org
                  </button>
                </div>
              </motion.div>
            </section>

            <section className="grid sm:grid-cols-2 lg:grid-cols-3 gap-4 pb-16">
              {FEATURES.map((f, i) => (
                <motion.div
                  key={f.title}
                  initial={{ opacity: 0, y: 16 }}
                  whileInView={{ opacity: 1, y: 0 }}
                  viewport={{ once: true }}
                  transition={{ delay: i * 0.05 }}
                  className="p-6 rounded-2xl bg-slate-900/40 border border-white/[0.06] hover:border-violet-500/30 transition-colors"
                >
                  <div className="w-10 h-10 rounded-xl bg-violet-600/15 border border-violet-500/25 flex items-center justify-center mb-4">
                    <f.icon size={18} className="text-violet-300" />
                  </div>
                  <h3 className="text-base font-semibold mb-1.5">{f.title}</h3>
                  <p className="text-sm text-slate-400 leading-relaxed">{f.text}</p>
                </motion.div>
              ))}
            </section>

            <section className="grid md:grid-cols-3 gap-8 pb-16 border-t border-white/[0.06] pt-14">
              {[
                ['01', 'Enter a URL', 'Any public website: yours, a prospect\'s, or a competitor\'s. Nothing else to fill in.'],
                ['02', 'We check everything', 'The live site, Google rankings, AI answers and competitors, all from that one URL.'],
                ['03', 'Act on the findings', 'Every issue comes with a plain-English explanation. Compare with any competitor in one click.'],
              ].map(([n, t, d]) => (
                <div key={n}>
                  <span className="font-mono text-xs text-violet-300">{n}</span>
                  <h3 className="text-lg font-semibold mt-2 mb-1">{t}</h3>
                  <p className="text-sm text-slate-400 leading-relaxed">{d}</p>
                </div>
              ))}
            </section>

            <p className="text-center text-xs text-slate-500 max-w-2xl mx-auto">
              Every number is measured at the moment you search. Nothing is estimated or simulated. We analyze the HTML a
              site sends; content that only appears after JavaScript runs isn't counted, which is also how many crawlers see it.
            </p>
          </>
        ) : (
          <>
            {/* ---------- Results header (compact search) ---------- */}
            <div className="flex flex-col lg:flex-row lg:items-start gap-4 mb-6">
              <button
                onClick={() => setParams({})}
                className="text-sm font-semibold text-slate-300 hover:text-white inline-flex items-center gap-2 shrink-0 lg:pt-2.5"
              >
                <Globe size={16} className="text-violet-300" /> Website Analyzer
              </button>
              <div className="flex-1">
                <SearchForm size="compact" initialDomain={domainParam} initialVs={vsParam} initialLoc={locParam} locations={config?.search_data ? config.locations : []} onSubmit={submit} loading={loading} />
              </div>
            </div>

            {loading && <LoadingPanel domain={domainParam} vs={vsParam} />}

            {error && !loading && (
              <Card className="p-6 max-w-xl mx-auto mt-10 text-center" data-testid="audit-error">
                <AlertTriangle size={26} className="mx-auto mb-3" style={{ color: '#fbb315' }} />
                <p className="text-white font-semibold mb-1">Couldn't analyze {domainParam}</p>
                <p className="text-sm text-slate-400 mb-5">{error}</p>
                <button
                  onClick={() => run(domainParam, vsParam, locParam, true)}
                  className="inline-flex items-center gap-2 px-5 py-2 rounded-lg bg-white/[0.06] border border-white/10 text-sm hover:bg-white/10"
                >
                  <RefreshCw size={14} /> Try again
                </button>
              </Card>
            )}

            {primary && !loading && (
              <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} data-testid="audit-report">
                {/* Domain header */}
                <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 mb-5">
                  <div className="flex items-center gap-4 min-w-0">
                    <div className="w-12 h-12 rounded-xl bg-white/[0.06] border border-white/10 flex items-center justify-center overflow-hidden shrink-0">
                      <Favicon src={primary.favicon} domain={primary.domain} />
                    </div>
                    <div className="min-w-0">
                      <h1 className="text-2xl md:text-3xl font-bold truncate">
                        {primary.domain}
                        {competitor && <span className="text-slate-500 font-normal"> vs </span>}
                        {competitor && <span>{competitor.domain}</span>}
                      </h1>
                      <p className="text-xs text-slate-400 mt-0.5 flex flex-wrap items-center gap-x-2">
                        <a href={primary.final_url} target="_blank" rel="noopener noreferrer nofollow" className="hover:text-white inline-flex items-center gap-1">
                          {primary.final_url} <ExternalLink size={11} />
                        </a>
                        <span>·</span>
                        <span>HTTP {primary.status_code}</span>
                        <span>·</span>
                        <span>Checked {new Date(primary.audited_at).toLocaleString()}</span>
                        {primary.cached && <span className="text-slate-500">(cached, re-run to refresh after 10 min)</span>}
                      </p>
                    </div>
                  </div>
                  <div className="flex gap-2 shrink-0">
                    <button
                      onClick={() => run(domainParam, vsParam, locParam, true)}
                      className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-white/[0.04] border border-white/10 text-xs text-slate-200 hover:bg-white/[0.08]"
                    >
                      <RefreshCw size={13} /> Re-run
                    </button>
                    <button
                      onClick={exportJson}
                      className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-white/[0.04] border border-white/10 text-xs text-slate-200 hover:bg-white/[0.08]"
                    >
                      <Download size={13} /> Export
                    </button>
                  </div>
                </div>

                {data.competitor_error && (
                  <div className="mb-5 px-4 py-3 rounded-xl border border-amber-500/20 bg-amber-500/5 text-sm text-amber-100 flex items-start gap-2">
                    <AlertTriangle size={16} className="shrink-0 mt-0.5" style={{ color: '#fbb315' }} />
                    <span>Competitor couldn't be analyzed: {data.competitor_error}</span>
                  </div>
                )}

                {/* Tabs */}
                <div ref={tabsRef} className="border-b border-white/[0.08] mb-6 overflow-x-auto scroll-mt-24">
                  <nav className="flex gap-1 min-w-max" role="tablist">
                    {tabs.map((t) => (
                      <button
                        key={t.key}
                        role="tab"
                        aria-selected={tab === t.key}
                        onClick={() => setTab(t.key)}
                        className={`inline-flex items-center gap-2 px-4 py-3 text-sm font-medium border-b-2 -mb-px transition-colors ${
                          tab === t.key ? 'border-violet-400 text-white' : 'border-transparent text-slate-400 hover:text-slate-200'
                        }`}
                      >
                        <t.icon size={15} />
                        {t.label}
                      </button>
                    ))}
                  </nav>
                </div>

                <div role="tabpanel">
                  {tab === 'overview' && (blocked
                    ? <BlockedOverview report={primary} onTab={go} />
                    : <OverviewTab report={primary} onTab={go} onFix={() => navigate('/contact')} />)}
                  {tab === 'compare' && competitor && <CompareTab a={primary} b={competitor} comparison={data.comparison} />}
                  {tab === 'competitors' && <CompetitorsTab report={primary} onCompare={compareWith} />}
                  {tab === 'seo' && (
                    <>
                      <SubTabs items={seoSubs} value={seoSub} onChange={(k) => go(`seo:${k}`)} />
                      {seoSub === 'checks' && <SeoTab report={primary} />}
                      {seoSub === 'rankings' && <SearchTab report={primary} onCompare={compareWith} />}
                      {seoSub === 'keywords' && <KeywordsTab report={primary} />}
                      {seoSub === 'links' && <LinksTab report={primary} />}
                    </>
                  )}
                  {tab === 'ai' && blocked && <BlockedAiTab report={primary} />}
                  {tab === 'ai' && !blocked && <AiSearchTab report={primary} view={subs.ai} onView={(k) => go(`ai:${k}`)} />}
                  {tab === 'local' && hasLocal && <LocalTab report={primary} />}
                  {tab === 'security' && !blocked && <SecurityTab report={primary} />}
                  {tab === 'performance' && (blocked ? <PageSpeedPanel psi={primary.pagespeed} /> : <PerformanceTab report={primary} />)}
                  {tab === 'tech' && !blocked && <TechTab report={primary} />}
                </div>

                {/* CTA */}
                <div className="mt-10 rounded-2xl border border-violet-500/20 bg-gradient-to-r from-violet-600/15 via-blue-600/10 to-cyan-600/10 p-6 md:p-8 flex flex-col md:flex-row items-start md:items-center justify-between gap-5">
                  <div>
                    <h2 className="text-xl font-semibold">Want these issues fixed?</h2>
                    <p className="text-sm text-slate-300 mt-1 max-w-xl">
                      Our engineers fix SEO, security and performance problems like these as part of every web and cloud
                      engagement. Send us this report for a free review.
                    </p>
                  </div>
                  <button
                    onClick={() => navigate('/contact')}
                    className="bg-gradient-to-r from-violet-600 to-blue-600 font-semibold px-6 py-3 rounded-xl text-sm inline-flex items-center gap-2 shrink-0 shadow-lg shadow-violet-500/20 theme-fixed text-white"
                  >
                    Get a free consultation <ArrowRight size={16} />
                  </button>
                </div>
              </motion.div>
            )}
          </>
        )}
      </div>
    </div>
  );
};

export default Auditor;
