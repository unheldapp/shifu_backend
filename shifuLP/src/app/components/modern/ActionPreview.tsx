import React, { useRef } from 'react';
import { motion, useInView } from 'motion/react';

const actions = [
  { tag: 'CRITICAL', color: 'text-rose-400 bg-rose-400/10', text: 'Get featured on these 3 publications — your top competitor has 204 citations from clariv.in. You have zero.' },
  { tag: 'CRITICAL', color: 'text-rose-400 bg-rose-400/10', text: '41% of AI\'s opinions come from editorial content. You need PR, not more Instagram ads.' },
  { tag: 'HIGH', color: 'text-amber-400 bg-amber-400/10', text: 'You\'re mentioned in 4 categories but recommended in zero. We\'ll fix your positioning.' },
  { tag: 'HIGH', color: 'text-amber-400 bg-amber-400/10', text: 'AI compares you to competitors but never picks you. Trust-building content strategy needed.' },
];

export function ActionPreview() {
  const ref = useRef(null);
  const inView = useInView(ref, { once: true, margin: '-80px' });

  return (
    <section ref={ref} className="py-24 px-6 relative overflow-hidden">
      {/* Ambient background orbs */}
      <div className="absolute inset-0 pointer-events-none">
        <div className="absolute top-1/3 left-1/4 w-64 h-64 bg-violet-500/3 rounded-full blur-3xl animate-pulse" />
        <div className="absolute bottom-1/4 right-1/3 w-48 h-48 bg-purple-500/3 rounded-full blur-2xl animate-pulse" style={{ animationDelay: '1s' }} />
      </div>

      <div className="max-w-4xl mx-auto relative">
        <motion.div 
          initial={{ opacity: 0, y: 20 }} 
          animate={inView ? { opacity: 1, y: 0 } : {}} 
          transition={{ duration: 0.6 }} 
          className="text-center mb-12"
        >
          <h2 className="text-3xl sm:text-4xl font-bold">
            We don't just show you the problem.
            <br />
            <span className="text-violet-400">We hand you the fix.</span>
          </h2>
        </motion.div>

        <motion.div
          initial={{ opacity: 0, y: 20 }}
          animate={inView ? { opacity: 1, y: 0 } : {}}
          transition={{ duration: 0.6, delay: 0.15 }}
          className="bg-white/[0.05] backdrop-blur-xl border border-violet-500/20 shadow-2xl shadow-violet-500/5 rounded-2xl overflow-hidden"
        >
          {/* Header - Premium consultant report style */}
          <div className="px-6 py-4 border-b border-violet-500/10 bg-gradient-to-r from-violet-500/5 to-transparent">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-4">
                <span className="text-white font-semibold text-lg">Aqualogica</span>
                <div className="flex items-center gap-2">
                  <span className="text-zinc-500 text-sm">AI Score:</span>
                  <span className="text-rose-400 font-mono font-medium bg-rose-400/10 px-2 py-1 rounded-lg border border-rose-400/20">13/100</span>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <div className="w-2 h-2 bg-violet-400 rounded-full animate-pulse" />
                <span className="text-xs text-zinc-400 uppercase tracking-wide font-medium">Strategic Playbook</span>
              </div>
            </div>
          </div>

          {/* Action items */}
          <div className="p-2 space-y-2">
            {actions.map((a, i) => (
              <motion.div
                key={i}
                initial={{ opacity: 0, x: 20 }}
                animate={inView ? { opacity: 1, x: 0 } : {}}
                transition={{ delay: 0.2 + i * 0.1 }}
                className="bg-white/[0.03] backdrop-blur-sm border border-violet-500/10 rounded-xl p-4 hover:bg-white/[0.05] hover:border-violet-500/20 transition-all group"
              >
                <div className="flex gap-3">
                  <span className={`text-xs font-medium px-3 py-1 rounded-full shrink-0 border ${a.color} ${a.tag === 'CRITICAL' ? 'border-rose-400/20' : 'border-amber-400/20'}`}>
                    {a.tag}
                  </span>
                  <p className="text-sm text-zinc-300 leading-relaxed group-hover:text-white transition-colors">{a.text}</p>
                </div>
              </motion.div>
            ))}
          </div>

          {/* Bottom accent */}
          <div className="px-6 py-4 border-t border-violet-500/10 bg-gradient-to-r from-transparent to-violet-500/5">
            <div className="flex items-center gap-2 text-xs text-zinc-500">
              <div className="w-1.5 h-1.5 bg-violet-400/60 rounded-full" />
              <span>Data-driven recommendations updated in real-time</span>
            </div>
          </div>
        </motion.div>

        <motion.p 
          initial={{ opacity: 0 }} 
          animate={inView ? { opacity: 1 } : {}} 
          transition={{ duration: 0.6, delay: 0.3 }} 
          className="text-center text-zinc-400 mt-8"
        >
          Every recommendation is specific, actionable, and based on real data — not generic marketing advice.
        </motion.p>
      </div>
    </section>
  );
}