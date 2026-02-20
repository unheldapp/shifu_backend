import React, { useRef, useState, useEffect } from 'react';
import { motion, useInView } from 'motion/react';
import { BRAND_REPORT_URL } from '../../config';

const establishedBrands = [
  { name: 'Neutrogena', rec: 21.1 },
  { name: 'Nivea', rec: 25.3 },
  { name: 'Himalaya', rec: 22.8 },
  { name: 'CeraVe', rec: 20.6 },
];

const emergingBrands = [
  { name: 'Minimalist', rec: 0.9 },
  { name: 'Dot & Key', rec: 0.5 },
  { name: 'Mamaearth', rec: 6.2 },
  { name: 'Aqualogica', rec: 0 },
];

function AnimatedBar({ width, delay, color, inView, isEmpty = false }: { 
  width: number; 
  delay: number; 
  color: string; 
  inView: boolean;
  isEmpty?: boolean;
}) {
  const [currentWidth, setCurrentWidth] = useState(0);

  useEffect(() => {
    if (!inView) return;

    const timeout = setTimeout(() => {
      const duration = 2000;
      const startTime = Date.now();

      let animationFrame: number;

      const animate = () => {
        const elapsed = Date.now() - startTime;
        const progress = Math.min(elapsed / duration, 1);
        const easeOutCubic = 1 - Math.pow(1 - progress, 3);
        
        setCurrentWidth(width * easeOutCubic);

        if (progress < 1) {
          animationFrame = requestAnimationFrame(animate);
        } else {
          setCurrentWidth(width);
        }
      };

      animationFrame = requestAnimationFrame(animate);

      return () => {
        cancelAnimationFrame(animationFrame);
      };
    }, delay);

    return () => clearTimeout(timeout);
  }, [inView, width, delay]);

  if (isEmpty) {
    return (
      <div className="h-6 bg-white/[0.03] rounded border border-rose-500/20 flex items-center justify-center relative">
        <span className="text-xs text-rose-400 absolute">invisible</span>
      </div>
    );
  }

  return (
    <div className="h-6 bg-white/[0.03] rounded overflow-hidden relative">
      <div 
        className={`h-full ${color} rounded transition-all duration-300 relative overflow-hidden`} 
        style={{ width: `${currentWidth}%` }}
      >
        {/* Shimmer effect */}
        <div className="absolute inset-0 bg-gradient-to-r from-transparent via-white/20 to-transparent animate-pulse" />
      </div>
    </div>
  );
}

function BrandRow({ name, rec, accent, index, inView, maxRec }: { 
  name: string; 
  rec: number; 
  accent: 'emerald' | 'rose'; 
  index: number; 
  inView: boolean;
  maxRec: number;
}) {
  const barColor = accent === 'emerald' 
    ? 'bg-gradient-to-r from-emerald-500 to-emerald-400' 
    : 'bg-gradient-to-r from-rose-500 to-rose-400';
  
  const isEmpty = rec === 0;
  
  return (
    <motion.div 
      initial={{ opacity: 0, x: accent === 'emerald' ? -20 : 20 }}
      animate={inView ? { opacity: 1, x: 0 } : {}}
      transition={{ delay: 0.15 * index, duration: 0.5 }}
      className="space-y-3 py-4 border-b border-white/[0.04] last:border-0"
    >
      <div className="flex items-center justify-between">
        <span className="text-base font-semibold text-white">{name}</span>
        <span className={`text-lg font-mono font-bold ${
          accent === 'emerald' ? 'text-emerald-400' : 'text-rose-400'
        }`}>
          {rec}%
        </span>
      </div>
      
      {/* Visual Bar */}
      <div className="relative">
        <AnimatedBar 
          width={(rec / maxRec) * 100} 
          delay={500 + index * 200}
          color={barColor}
          inView={inView}
          isEmpty={isEmpty}
        />
      </div>
    </motion.div>
  );
}

export function TrustGap() {
  const ref = useRef(null);
  const inView = useInView(ref, { once: true, margin: '-80px' });
  const maxRec = 26; // Max value for scaling

  return (
    <section ref={ref} className="py-24 px-6 relative bg-[#0A0A0F]">
      {/* Background elements */}
      <div className="absolute inset-0 overflow-hidden">
        <div className="absolute top-1/4 left-1/4 w-40 h-40 bg-emerald-500/5 rounded-full blur-3xl" />
        <div className="absolute bottom-1/4 right-1/4 w-40 h-40 bg-rose-500/5 rounded-full blur-3xl" />
      </div>

      <div className="max-w-7xl mx-auto relative">
        <motion.div 
          initial={{ opacity: 0, y: 20 }} 
          animate={inView ? { opacity: 1, y: 0 } : {}} 
          transition={{ duration: 0.6 }} 
          className="text-center mb-16"
        >
          <h2 className="text-3xl sm:text-4xl lg:text-5xl font-bold text-white leading-tight max-w-5xl mx-auto">
            AI trusts your competitors. It doesn't trust you.
          </h2>
          <p className="text-zinc-400 mt-6 text-xl max-w-2xl mx-auto font-medium">
            Here's the proof.
          </p>
        </motion.div>

        <div className="grid md:grid-cols-2 gap-8 max-w-6xl mx-auto">
          {/* Established Brands Panel */}
          <motion.div 
            initial={{ opacity: 0, x: -30 }} 
            animate={inView ? { opacity: 1, x: 0 } : {}} 
            transition={{ duration: 0.6, delay: 0.2 }} 
            className="bg-white/[0.05] backdrop-blur-xl border border-emerald-500/20 shadow-2xl shadow-emerald-500/5 rounded-2xl p-8"
          >
            {/* Subtle noise texture overlay */}
            <div className="absolute inset-0 opacity-[0.03] pointer-events-none bg-gradient-to-br from-white/10 to-transparent rounded-2xl" />
            
            <div className="flex items-center justify-between mb-8">
              <h3 className="text-xl font-bold text-emerald-400 uppercase tracking-wide">
                Established Brands
              </h3>
              <div className="flex items-center gap-2">
                <div className="w-3 h-3 bg-emerald-500 rounded-full animate-pulse" />
                <span className="text-sm text-emerald-300 font-medium">Trusted</span>
              </div>
            </div>
            
            <div className="space-y-1">
              {establishedBrands.map((brand, i) => (
                <BrandRow 
                  key={brand.name} 
                  {...brand} 
                  accent="emerald" 
                  index={i} 
                  inView={inView}
                  maxRec={maxRec}
                />
              ))}
            </div>
            
            <div className="mt-6 p-4 bg-emerald-500/10 border border-emerald-500/20 rounded-xl">
              <p className="text-sm text-emerald-200 font-medium">
                💪 Consistently recommended across all AI models
              </p>
            </div>
          </motion.div>

          {/* Emerging/D2C Brands Panel */}
          <motion.div 
            initial={{ opacity: 0, x: 30 }} 
            animate={inView ? { opacity: 1, x: 0 } : {}} 
            transition={{ duration: 0.6, delay: 0.4 }} 
            className="bg-white/[0.05] backdrop-blur-xl border border-rose-500/20 shadow-2xl shadow-rose-500/5 rounded-2xl p-8"
          >
            {/* Subtle noise texture overlay */}
            <div className="absolute inset-0 opacity-[0.03] pointer-events-none bg-gradient-to-br from-white/10 to-transparent rounded-2xl" />
            
            <div className="flex items-center justify-between mb-8">
              <h3 className="text-xl font-bold text-rose-400 uppercase tracking-wide">
                Emerging/D2C Brands
              </h3>
              <div className="flex items-center gap-2">
                <div className="w-3 h-3 bg-rose-500 rounded-full animate-pulse" />
                <span className="text-sm text-rose-300 font-medium">Ignored</span>
              </div>
            </div>
            
            <div className="space-y-1">
              {emergingBrands.map((brand, i) => (
                <BrandRow 
                  key={brand.name} 
                  {...brand} 
                  accent="rose" 
                  index={i} 
                  inView={inView}
                  maxRec={maxRec}
                />
              ))}
            </div>
            
            <div className="mt-6 p-4 bg-rose-500/10 border border-rose-500/20 rounded-xl">
              <p className="text-sm text-rose-200 font-medium">
                ⚠️ Listed for comparison but rarely endorsed
              </p>
            </div>
          </motion.div>
        </div>

        {/* Dramatic Insight Card */}
        <motion.div
          initial={{ opacity: 0, y: 30 }} 
          animate={inView ? { opacity: 1, y: 0 } : {}} 
          transition={{ duration: 0.8, delay: 1.0 }} 
          className="mt-16 text-center"
        >
          <div className="bg-white/[0.05] backdrop-blur-xl border border-violet-500/20 shadow-2xl shadow-violet-500/5 rounded-2xl p-8 max-w-5xl mx-auto">
            {/* Subtle noise texture overlay */}
            <div className="absolute inset-0 opacity-[0.03] pointer-events-none bg-gradient-to-br from-white/10 to-transparent rounded-2xl" />
            
            <div className="flex flex-col md:flex-row items-start gap-6">
              <div className="w-16 h-16 bg-gradient-to-br from-violet-500 to-purple-600 rounded-2xl flex items-center justify-center flex-shrink-0">
                <span className="text-white font-bold text-2xl">📊</span>
              </div>
              <div className="text-left flex-1">
                <h3 className="text-2xl font-bold text-white mb-4">
                  AI recommends established brands 25x more than emerging ones.
                </h3>
                <p className="text-zinc-300 text-lg leading-relaxed mb-6">
                  This isn't bias — it's because AI trusts certain sources. And you're not in them. Yet.
                </p>
                
                <motion.a
                  href={BRAND_REPORT_URL}
                  initial={{ opacity: 0 }}
                  animate={inView ? { opacity: 1 } : {}}
                  transition={{ delay: 1.5 }}
                  className="inline-flex items-center gap-2 bg-violet-500 hover:bg-violet-400 text-white font-semibold px-6 py-3 rounded-xl transition-all hover:scale-105 shadow-lg hover:shadow-violet-500/25"
                >
                  <span>See where you stand</span>
                  <span>→</span>
                </motion.a>
              </div>
            </div>
          </div>
        </motion.div>
      </div>
    </section>
  );
}