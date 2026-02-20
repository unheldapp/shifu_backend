import React, { useRef } from 'react';
import { motion, useInView } from 'motion/react';

const stages = [
  { 
    title: 'Customer asks AI', 
    query: 'Best moisturizer for dry skin?',
    description: 'The customer starts their buying journey with AI',
    visual: 'search',
    icon: '🔍'
  },
  { 
    title: 'AI builds a shortlist', 
    query: 'Shows 5 brands. Is yours on it?',
    description: 'AI creates the consideration set. No shortlist = no consideration.',
    visual: 'pills',
    icon: '📝'
  },
  { 
    title: 'AI compares options', 
    query: 'Your competitor gets "recommended." You get "listed."',
    description: 'AI weighs options and forms preferences. Being listed isn\'t enough.',
    visual: 'comparison',
    icon: '⚖️'
  },
  { 
    title: 'AI gives a verdict', 
    query: '"Based on reviews and dermatologist recommendations, I\'d suggest Neutrogena."',
    description: 'AI makes the final recommendation. This is the moment of truth.',
    visual: 'verdict',
    icon: '🎯'
  },
  { 
    title: 'Customer buys. Not from you.', 
    query: 'You never even knew this conversation happened.',
    description: 'Sale complete. Revenue lost. You weren\'t even in the game.',
    visual: 'ghost',
    icon: '💔'
  },
];

function StageVisual({ visual, index }: { visual: string; index: number }) {
  switch (visual) {
    case 'search':
      return (
        <div className="w-full h-8 bg-white/[0.08] rounded-lg border border-violet-500/30 px-3 flex items-center gap-2 text-sm text-zinc-300">
          <span className="text-violet-400">🔍</span>
          <span className="opacity-60">Best moisturizer for dry skin?</span>
        </div>
      );
    case 'pills':
      return (
        <div className="flex flex-wrap gap-2">
          {['Neutrogena', 'CeraVe', 'Nivea', 'L\'Oreal', '???'].map((brand, i) => (
            <div key={brand} className={`px-2 py-1 rounded-full text-xs border ${
              i === 4 ? 'border-rose-500/50 bg-rose-500/10 text-rose-300' : 'border-emerald-500/50 bg-emerald-500/10 text-emerald-300'
            }`}>
              {brand}
            </div>
          ))}
        </div>
      );
    case 'comparison':
      return (
        <div className="space-y-2">
          <div className="flex items-center justify-between text-xs">
            <span className="text-emerald-300">✓ Neutrogena</span>
            <span className="text-emerald-400 font-bold">RECOMMENDED</span>
          </div>
          <div className="flex items-center justify-between text-xs">
            <span className="text-zinc-400">Your Brand</span>
            <span className="text-zinc-500">listed</span>
          </div>
        </div>
      );
    case 'verdict':
      return (
        <div className="bg-violet-500/20 border border-violet-500/40 rounded-lg p-3">
          <div className="flex items-start gap-2 text-xs">
            <div className="w-4 h-4 bg-gradient-to-br from-violet-500 to-purple-500 rounded-full flex items-center justify-center flex-shrink-0">
              <span className="text-white text-xs">AI</span>
            </div>
            <span className="text-violet-200 italic">"Based on reviews, I'd suggest Neutrogena."</span>
          </div>
        </div>
      );
    case 'ghost':
      return (
        <div className="text-center opacity-40 space-y-1">
          <div className="text-2xl">👻</div>
          <div className="text-xs text-zinc-500">Revenue: Gone</div>
          <div className="text-xs text-zinc-600">Awareness: Zero</div>
        </div>
      );
    default:
      return <div className="w-8 h-8 bg-violet-500/20 rounded" />;
  }
}

export function BuyerJourney() {
  const ref = useRef(null);
  const inView = useInView(ref, { once: true, margin: '-80px' });

  return (
    <section id="journey" ref={ref} className="py-24 px-6 bg-slate-950">
      <div className="max-w-6xl mx-auto">
        <motion.div 
          initial={{ opacity: 0, y: 20 }} 
          animate={inView ? { opacity: 1, y: 0 } : {}} 
          transition={{ duration: 0.6 }} 
          className="text-center mb-16"
        >
          <h2 className="text-3xl sm:text-4xl lg:text-5xl font-bold text-white leading-tight">
            This is how you lose a customer without knowing it
          </h2>
          <p className="text-zinc-400 mt-4 text-lg max-w-3xl mx-auto">
            The invisible sales funnel where AI decides who wins and who loses
          </p>
        </motion.div>

        {/* Visual Funnel Flow */}
        <div className="relative max-w-5xl mx-auto">
          {/* Connection lines for desktop */}
          <div className="hidden lg:block absolute top-20 left-0 right-0 h-0.5">
            <motion.div 
              initial={{ scaleX: 0 }} 
              animate={inView ? { scaleX: 1 } : {}} 
              transition={{ duration: 3, delay: 0.5 }}
              className="w-full h-full bg-gradient-to-r from-violet-500/40 via-purple-500/60 to-rose-500/40 origin-left"
            />
            
            {/* Animated flow indicators */}
            {[...Array(4)].map((_, i) => (
              <motion.div
                key={i}
                initial={{ opacity: 0, scale: 0 }}
                animate={inView ? { opacity: 1, scale: 1 } : {}}
                transition={{ delay: 1.5 + i * 0.3, duration: 0.3 }}
                className="absolute top-1/2 -translate-y-1/2 text-violet-400"
                style={{ left: `${18 + i * 16}%` }}
              >
                <div className="w-6 h-6 bg-violet-500/20 border border-violet-500/40 rounded-full flex items-center justify-center">
                  <span className="text-xs">→</span>
                </div>
              </motion.div>
            ))}
          </div>

          {/* Stages */}
          <div className="grid lg:grid-cols-5 gap-6 lg:gap-4 relative">
            {stages.map((stage, i) => (
              <motion.div
                key={stage.title}
                initial={{ opacity: 0, y: 30 }}
                animate={inView ? { opacity: 1, y: 0 } : {}}
                transition={{ duration: 0.6, delay: 0.1 * i }}
                className="relative group"
              >
                {/* Mobile connection line */}
                {i < stages.length - 1 && (
                  <div className="lg:hidden absolute left-1/2 -translate-x-1/2 -bottom-3 w-0.5 h-6 bg-gradient-to-b from-violet-500/40 to-transparent" />
                )}

                <div className={`bg-white/[0.05] backdrop-blur-xl border rounded-2xl p-6 flex flex-col relative hover:bg-white/[0.08] transition-all hover:scale-105 shadow-2xl ${
                  i === 4 
                    ? 'border-rose-500/20 shadow-rose-500/5 hover:border-rose-500/30' 
                    : i >= 2 
                      ? 'border-amber-500/20 shadow-amber-500/5 hover:border-amber-500/30'
                      : 'border-violet-500/20 shadow-violet-500/5 hover:border-violet-500/30'
                }`}>
                  {/* Subtle noise texture overlay */}
                  <div className="absolute inset-0 opacity-[0.03] pointer-events-none bg-gradient-to-br from-white/10 to-transparent rounded-2xl" />
                  
                  {/* Stage number and icon */}
                  <div className="flex items-center justify-between mb-4">
                    <div className="flex items-center gap-2">
                      <span className="text-xl">{stage.icon}</span>
                      <span className={`text-xs font-medium uppercase tracking-wide ${
                        i === 4 ? 'text-rose-400' : i >= 2 ? 'text-amber-400' : 'text-violet-400'
                      }`}>
                        Stage {i + 1}
                      </span>
                    </div>
                  </div>
                  
                  <h3 className="text-lg font-bold text-white mb-4 min-h-[3rem] flex items-center">
                    {stage.title}
                  </h3>
                  
                  {/* Visual element */}
                  <div className="mb-4 min-h-[4rem] flex items-center">
                    <StageVisual visual={stage.visual} index={i} />
                  </div>
                  
                  {/* Query/insight */}
                  <div className={`bg-white/[0.04] rounded-lg px-4 py-3 mb-4 text-sm border-l-2 ${
                    i === 4 
                      ? 'border-rose-500/40 text-rose-200' 
                      : i >= 2 
                        ? 'border-amber-500/40 text-amber-200'
                        : 'border-violet-500/40 text-violet-200'
                  } relative`}>
                    <p className="italic leading-relaxed">"{stage.query}"</p>
                  </div>
                  
                  <p className="text-sm text-zinc-400 leading-relaxed flex-1">
                    {stage.description}
                  </p>

                  {/* Progress indicator */}
                  <div className="mt-4 flex items-center gap-1">
                    {[...Array(5)].map((_, idx) => (
                      <div 
                        key={idx}
                        className={`h-1 rounded-full transition-all ${
                          idx <= i 
                            ? idx === 4 
                              ? 'bg-rose-500' 
                              : idx >= 2 
                                ? 'bg-amber-500' 
                                : 'bg-violet-500'
                            : 'bg-white/[0.1]'
                        }`}
                        style={{ width: `${100 / 5}%` }}
                      />
                    ))}
                  </div>
                </div>
              </motion.div>
            ))}
          </div>

          {/* Final insight */}
          <motion.div
            initial={{ opacity: 0, y: 20 }}
            animate={inView ? { opacity: 1, y: 0 } : {}}
            transition={{ duration: 0.6, delay: 1.5 }}
            className="mt-16 text-center"
          >
            <div className="bg-white/[0.05] backdrop-blur-xl border border-violet-500/20 shadow-2xl shadow-violet-500/5 rounded-2xl p-8 max-w-4xl mx-auto">
              <div className="flex items-start gap-4">
                <div className="w-12 h-12 bg-gradient-to-br from-violet-500 to-purple-600 rounded-2xl flex items-center justify-center flex-shrink-0">
                  <span className="text-white font-bold text-lg">💡</span>
                </div>
                <div className="text-left">
                  <p className="text-lg font-bold text-white mb-3">The entire customer journey happens without you</p>
                  <p className="text-zinc-300 leading-relaxed text-base">
                    This conversation takes 30 seconds. The customer researches, compares, decides, and buys — all through AI. 
                    <span className="text-white font-semibold"> If AI doesn't know you exist, neither do your customers.</span>
                  </p>
                </div>
              </div>
            </div>
          </motion.div>
        </div>
      </div>
    </section>
  );
}