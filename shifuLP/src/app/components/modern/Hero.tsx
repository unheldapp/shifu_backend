import React, { useState, useEffect, useRef } from 'react';
import { motion, useInView } from 'motion/react';
import { BRAND_REPORT_URL } from '../../config';
import { DS } from './designSystem';

const countUp = (start: number, end: number, duration: number, callback: (value: number) => void) => {
  const startTime = Date.now();
  const animate = () => {
    const elapsed = Date.now() - startTime;
    const progress = Math.min(elapsed / duration, 1);
    const current = start + (end - start) * progress;
    callback(Math.round(current * 10) / 10);
    
    if (progress < 1) {
      requestAnimationFrame(animate);
    }
  };
  animate();
};

export function Hero() {
  const ref = useRef(null);
  const inView = useInView(ref, { once: true, margin: '-100px' });
  const [animationStarted, setAnimationStarted] = useState(false);
  const [yourBrandScore, setYourBrandScore] = useState(0);
  const [yourBrandPercent, setYourBrandPercent] = useState(0);
  const [competitorPercent, setCompetitorPercent] = useState(0);

  useEffect(() => {
    if (inView && !animationStarted) {
      setAnimationStarted(true);
      
      // Delay the animations
      setTimeout(() => {
        countUp(0, 13, 1500, setYourBrandScore);
        countUp(0, 1.5, 1500, setYourBrandPercent);
      }, 1000);
      
      setTimeout(() => {
        countUp(0, 60.4, 1200, setCompetitorPercent);
      }, 2000);
    }
  }, [inView, animationStarted]);

  return (
    <div className="min-h-screen bg-gradient-to-b from-slate-950 via-[#0A0A0F] to-slate-950 relative overflow-hidden"
         style={{ backgroundImage: DS.noise }}>
      {/* Background elements */}
      <div className="absolute inset-0">
        <div className="absolute top-1/4 right-1/4 w-96 h-96 bg-violet-500/10 rounded-full blur-3xl" />
        <div className="absolute bottom-1/3 left-1/3 w-64 h-64 bg-purple-500/8 rounded-full blur-2xl" />
      </div>

      <section ref={ref} className="relative pt-32 pb-20">
        <div className="max-w-7xl mx-auto px-6">
          
          {/* Header */}
          <motion.div
            initial={{ opacity: 0, y: 30 }}
            animate={inView ? { opacity: 1, y: 0 } : {}}
            transition={{ duration: 0.8 }}
            className="text-center mb-16 lg:mb-20"
          >
            <span className={`inline-block text-xs font-medium tracking-widest uppercase ${DS.accent} border border-violet-500/30 px-4 py-2 ${DS.card} mb-6 bg-violet-500/10 ${DS.accentGlow}`}>
              AI Brand Intelligence
            </span>
            
            <h1 className="text-5xl sm:text-6xl lg:text-7xl font-bold leading-[1.05] tracking-tight max-w-5xl mx-auto text-white mb-8">
              Your customers are asking AI what to buy.
              <br />
              <span className="text-zinc-400">AI isn't saying your name.</span>
            </h1>
            
            <p className="text-xl text-zinc-400 max-w-2xl mx-auto leading-relaxed">
              We track every brand recommendation AI makes. Yours included.
            </p>
          </motion.div>

          {/* AI Report Card Visual */}
          <motion.div
            initial={{ opacity: 0, y: 50 }}
            animate={inView ? { opacity: 1, y: 0 } : {}}
            transition={{ duration: 1, delay: 0.3 }}
            className="max-w-5xl mx-auto mb-16"
          >
            <div className="grid lg:grid-cols-2 gap-8 items-start">
              
              {/* Your Brand Report Card */}
              <motion.div
                initial={{ opacity: 0, x: -30 }}
                animate={inView ? { opacity: 1, x: 0 } : {}}
                transition={{ duration: 0.8, delay: 0.8 }}
                className={`${DS.glass} ${DS.card} p-8 relative overflow-hidden`}
                style={{ backgroundImage: DS.noise }}
              >
                <div className="absolute top-0 left-0 w-full h-2 bg-gradient-to-r from-rose-500 to-amber-500" />
                
                <div className="flex items-start justify-between mb-6">
                  <div>
                    <h3 className="text-2xl font-bold text-white mb-2">Aqualogica</h3>
                    <p className="text-sm text-zinc-400">Skincare Brand • D2C</p>
                  </div>
                  <div className="text-right">
                    <div className="text-sm text-zinc-400 mb-1">AI Score</div>
                    <motion.div
                      className="text-4xl font-bold text-rose-400"
                      animate={yourBrandScore > 0 ? { scale: [1, 1.1, 1] } : {}}
                      transition={{ duration: 0.6, delay: 1.5 }}
                    >
                      {yourBrandScore}/100
                    </motion.div>
                  </div>
                </div>

                <div className="space-y-4">
                  <div className={`p-4 ${DS.card} bg-white/[0.03] border border-rose-500/20`}>
                    <div className="flex justify-between items-center">
                      <span className="text-sm text-zinc-300">Recommended by AI</span>
                      <motion.span
                        className="font-bold text-rose-400"
                        animate={yourBrandPercent > 0 ? { color: ['#fb7185', '#f43f5e', '#fb7185'] } : {}}
                        transition={{ duration: 1, delay: 1.8, repeat: Infinity, repeatDelay: 2 }}
                      >
                        {yourBrandPercent}% of the time
                      </motion.span>
                    </div>
                  </div>

                  <div className="p-4 bg-rose-500/10 border border-rose-500/30 rounded-xl">
                    <div className="flex items-center gap-2 mb-2">
                      <span className="text-rose-400">⚠️</span>
                      <span className="text-sm font-semibold text-rose-300">Critical Gap Detected</span>
                    </div>
                    <p className="text-xs text-zinc-400">
                      Your brand appears in only 1.5% of AI recommendations while competitors dominate the category.
                    </p>
                  </div>
                </div>
              </motion.div>

              {/* Competitor Card */}
              <motion.div
                initial={{ opacity: 0, x: 30 }}
                animate={inView ? { opacity: 1, x: 0 } : {}}
                transition={{ duration: 0.8, delay: 1.2 }}
                className={`${DS.glass} ${DS.card} p-8 relative overflow-hidden`}
                style={{ backgroundImage: DS.noise }}
              >
                <div className="absolute top-0 left-0 w-full h-2 bg-gradient-to-r from-emerald-500 to-violet-500" />
                
                <div className="flex items-start justify-between mb-6">
                  <div>
                    <h3 className="text-2xl font-bold text-white mb-2">Neutrogena</h3>
                    <p className="text-sm text-zinc-400">Skincare Brand • MNC</p>
                  </div>
                  <div className="text-right">
                    <div className="text-sm text-zinc-400 mb-1">AI Score</div>
                    <div className="text-4xl font-bold text-emerald-400">87/100</div>
                  </div>
                </div>

                <div className="space-y-4">
                  <div className={`p-4 ${DS.card} bg-white/[0.03] border border-emerald-500/20`}>
                    <div className="flex justify-between items-center">
                      <span className="text-sm text-zinc-300">Recommended by AI</span>
                      <motion.span
                        className="font-bold text-emerald-400 text-xl"
                        initial={{ opacity: 0 }}
                        animate={competitorPercent > 0 ? { opacity: 1, scale: [1, 1.15, 1] } : { opacity: 0 }}
                        transition={{ duration: 0.8, delay: 2.2 }}
                      >
                        {competitorPercent}% of the time
                      </motion.span>
                    </div>
                  </div>

                  <div className="p-4 bg-emerald-500/10 border border-emerald-500/30 rounded-xl">
                    <div className="flex items-center gap-2 mb-2">
                      <span className="text-emerald-400">✅</span>
                      <span className="text-sm font-semibold text-emerald-300">Market Leader</span>
                    </div>
                    <p className="text-xs text-zinc-400">
                      Dominates AI recommendations through strategic content partnerships and SEO authority.
                    </p>
                  </div>
                </div>
              </motion.div>
            </div>
          </motion.div>

          {/* CTA Buttons */}
          <motion.div
            initial={{ opacity: 0, y: 20 }}
            animate={inView ? { opacity: 1, y: 0 } : {}}
            transition={{ duration: 0.8, delay: 1.8 }}
            className="text-center space-y-6"
          >
            <div className="flex flex-col sm:flex-row justify-center gap-4">
              <a href={BRAND_REPORT_URL} 
                 className={`bg-gradient-to-r from-violet-500 to-purple-600 hover:from-violet-400 hover:to-purple-500 text-white font-semibold px-8 py-4 ${DS.card} transition-all transform hover:scale-105 ${DS.accentGlow} shadow-2xl`}>
                See Your Brand's Score
              </a>
              <a href="#leaderboard" 
                 className={`${DS.glass} ${DS.glassHover} text-white font-semibold px-8 py-4 ${DS.card} transition-all transform hover:scale-105 border-violet-500/30`}
                 style={{ backgroundImage: DS.noise }}>
                View Live Rankings ↓
              </a>
            </div>
            
            <p className="text-sm text-zinc-500">
              Tracking 373 brands across 10 categories
            </p>
          </motion.div>
        </div>
      </section>
    </div>
  );
}