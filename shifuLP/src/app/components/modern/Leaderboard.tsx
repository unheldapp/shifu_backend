import React, { useRef, useState, useEffect } from 'react';
import { motion, useInView } from 'motion/react';
import { API_BASE, BRAND_REPORT_URL } from '../../config';

interface Category {
  id: number;
  display_name: string;
  latest_scan?: { total_mentions?: number };
}

interface BrandRow {
  brand_name: string;
  mention_rate?: number;
  share_of_voice?: number;
  recommended_count?: number;
  warned_count?: number;
  total_mentions?: number;
  average_sentiment?: string;
}

const medals = ['🥇', '🥈', '🥉'];

function sentimentBadge(s?: string) {
  if (!s) return <span className="text-xs text-slate-500">—</span>;
  const lower = s.toLowerCase();
  if (lower.includes('pos')) return <span className="text-xs text-emerald-400 bg-emerald-400/10 px-2 py-0.5 rounded-full">positive</span>;
  if (lower.includes('neg')) return <span className="text-xs text-rose-400 bg-rose-400/10 px-2 py-0.5 rounded-full">negative</span>;
  return <span className="text-xs text-slate-400 bg-white/[0.05] px-2 py-0.5 rounded-full">neutral</span>;
}

export function Leaderboard() {
  const ref = useRef(null);
  const inView = useInView(ref, { once: true, margin: '-50px' });
  const [categories, setCategories] = useState<Category[]>([]);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [rows, setRows] = useState<BrandRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    fetch(API_BASE + '/')
      .then(r => r.json())
      .then((data: Category[]) => {
        const filtered = data.filter(c => (c.latest_scan?.total_mentions ?? 0) > 0);
        setCategories(filtered);
        if (filtered.length) setActiveId(filtered[0].id);
      })
      .catch(() => setError('Failed to load categories'))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    if (!activeId) return;
    setLoading(true);
    fetch(`${API_BASE}/${activeId}/leaderboard/`)
      .then(r => r.json())
      .then(d => setRows(d))
      .catch(() => setError('Failed to load leaderboard'))
      .finally(() => setLoading(false));
  }, [activeId]);

  return (
    <section id="leaderboard" ref={ref} className="py-24 px-6">
      <div className="max-w-6xl mx-auto">
        <motion.div initial={{ opacity: 0, y: 20 }} animate={inView ? { opacity: 1, y: 0 } : {}} transition={{ duration: 0.6 }} className="text-center mb-12">
          <h2 className="text-3xl sm:text-4xl font-bold">Live AI Brand Rankings</h2>
          <p className="text-slate-400 mt-3">Updated from latest scans across Indian skincare categories</p>
        </motion.div>

        {error && <p className="text-rose-400 text-center mb-6">{error}</p>}

        {/* Category tabs */}
        <div className="flex flex-wrap gap-2 justify-center mb-8">
          {categories.map(c => (
            <button
              key={c.id}
              onClick={() => setActiveId(c.id)}
              className={`text-sm px-4 py-2 rounded-lg transition-colors ${activeId === c.id ? 'bg-blue-500 text-white' : 'bg-white/[0.04] text-slate-400 hover:text-white border border-white/[0.06]'}`}
            >
              {c.display_name}
            </button>
          ))}
        </div>

        {/* Table */}
        <div className="bg-white/[0.02] border border-white/[0.06] rounded-2xl overflow-hidden">
          {loading ? (
            <div className="py-20 text-center text-slate-500">Loading…</div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-white/[0.06] text-left text-slate-500">
                    <th className="px-4 py-3 w-12">#</th>
                    <th className="px-4 py-3">Brand</th>
                    <th className="px-4 py-3">Mention Rate</th>
                    <th className="px-4 py-3">Share of Voice</th>
                    <th className="px-4 py-3">Trust Score</th>
                    <th className="px-4 py-3">Sentiment</th>
                  </tr>
                </thead>
                <tbody className="relative">
                  {rows.slice(0, 15).map((r, i) => {
                    const trust = (r.recommended_count != null && r.warned_count != null && r.total_mentions)
                      ? (((r.recommended_count - r.warned_count) / r.total_mentions) * 100).toFixed(1)
                      : '—';
                    const faded = i >= 10;
                    return (
                      <tr key={r.brand_name} className={`border-b border-white/[0.04] ${faded ? 'opacity-40' : ''}`}>
                        <td className="px-4 py-3 font-mono text-slate-500">{i < 3 ? medals[i] : i + 1}</td>
                        <td className="px-4 py-3 font-medium text-white">{r.brand_name}</td>
                        <td className="px-4 py-3">
                          <div className="flex items-center gap-2">
                            <div className="w-24 h-2 bg-white/[0.04] rounded-full overflow-hidden">
                              <div className="h-full bg-blue-500 rounded-full" style={{ width: `${Math.min((r.mention_rate ?? 0), 100)}%` }} />
                            </div>
                            <span className="text-slate-300 font-mono">{(r.mention_rate ?? 0).toFixed(1)}%</span>
                          </div>
                        </td>
                        <td className="px-4 py-3 text-slate-300 font-mono">{(r.share_of_voice ?? 0).toFixed(1)}%</td>
                        <td className={`px-4 py-3 font-mono ${trust !== '—' && parseFloat(trust) > 0 ? 'text-emerald-400' : trust !== '—' && parseFloat(trust) < 0 ? 'text-rose-400' : 'text-slate-500'}`}>{trust !== '—' ? `${parseFloat(trust) > 0 ? '+' : ''}${trust}` : '—'}</td>
                        <td className="px-4 py-3">{sentimentBadge(r.average_sentiment)}</td>
                      </tr>
                    );
                  })}
                  {rows.length > 10 && (
                    <tr>
                      <td colSpan={6} className="px-4 py-4 text-center">
                        <a href="#" className="text-blue-400 hover:text-blue-300 text-sm">See all rankings →</a>
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <p className="text-center text-slate-500 mt-8">
          Your brand not ranked? It might be invisible to AI. <a href={BRAND_REPORT_URL} className="text-blue-400 hover:text-blue-300">Check now →</a>
        </p>
      </div>
    </section>
  );
}
