import React, { useRef, useState, useEffect } from 'react';
import { motion, useInView } from 'motion/react';

const stats = [
  { value: 23382, label: 'AI recommendations monitored this month', format: (n: number) => n.toLocaleString(), icon: '📊' },
  { value: 10, label: 'Product categories tracked', format: (n: number) => n.toString(), icon: '🎯' },
  { value: 373, label: 'Brands ranked and scored', format: (n: number) => n.toString(), icon: '🏆' },
];

function AnimatedCounter({ value, format, inView, delay = 0 }: { 
  value: number; 
  format: (n: number) => string; 
  inView: boolean; 
  delay?: number;
}) {
  const [count, setCount] = useState(0);

  useEffect(() => {
    if (!inView) return;

    const timeout = setTimeout(() => {
      const duration = 2000; // 2 seconds
      const startTime = Date.now();
      const startValue = 0;
      const endValue = value;

      let animationFrame: number;

      const animate = () => {
        const now = Date.now();
        const elapsed = now - startTime;
        const progress = Math.min(elapsed / duration, 1);

        // Easing function for smooth animation (easeOut)
        const easeOutQuart = 1 - Math.pow(1 - progress, 4);
        const currentValue = Math.floor(startValue + (endValue - startValue) * easeOutQuart);

        setCount(currentValue);

        if (progress < 1) {
          animationFrame = requestAnimationFrame(animate);
        } else {
          setCount(endValue);
        }
      };

      animationFrame = requestAnimationFrame(animate);

      return () => {
        cancelAnimationFrame(animationFrame);
      };
    }, delay);

    return () => clearTimeout(timeout);
  }, [inView, value, delay]);

  return <span>{format(count)}</span>;
}

export function Scale() {
  const ref = useRef(null);
  const inView = useInView(ref, { once: true, margin: '-80px' });

  return (
    <section ref={ref} className="py-24 px-6 relative bg-[#0A0A0F]">
      {/* Subtle background grid */}
      <div className="absolute inset-0 opacity-[0.02] pointer-events-none">
        <div className="absolute inset-0 bg-gradient-to-r from-transparent via-white to-transparent" 
             style={{
               backgroundImage: `
                 linear-gradient(90deg, rgba(139,92,246,0.05) 1px, transparent 1px),
                 linear-gradient(0deg, rgba(139,92,246,0.05) 1px, transparent 1px)
               `,
               backgroundSize: '50px 50px'
             }} />
      </div>

      <div className="max-w-5xl mx-auto text-center relative">
        <motion.div
          initial={{ opacity: 0, y: 20 }}
          animate={inView ? { opacity: 1, y: 0 } : {}}
          transition={{ duration: 0.6 }}
          className="mb-4 flex items-center justify-center gap-2"
        >
          {/* LIVE indicator */}
          <div className="flex items-center gap-2 px-3 py-1 bg-white/[0.05] backdrop-blur-xl border border-violet-500/20 rounded-full">
            <div className="w-2 h-2 bg-violet-400 rounded-full animate-pulse" />
            <span className="text-xs font-medium text-violet-300 uppercase tracking-wide">LIVE</span>
          </div>
        </motion.div>

        <motion.h2
          initial={{ opacity: 0, y: 20 }}
          animate={inView ? { opacity: 1, y: 0 } : {}}
          transition={{ duration: 0.6, delay: 0.1 }}
          className="text-3xl sm:text-4xl lg:text-5xl font-bold leading-tight max-w-4xl mx-auto text-white"
        >
          The AI recommendation economy is massive. And it's invisible.
        </motion.h2>

        <motion.p
          initial={{ opacity: 0, y: 20 }}
          animate={inView ? { opacity: 1, y: 0 } : {}}
          transition={{ duration: 0.6, delay: 0.2 }}
          className="text-xl text-zinc-400 mt-6 max-w-2xl mx-auto"
        >
          Every month, millions of consumers ask AI what to buy. We track what AI says.
        </motion.p>

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-6 mt-16">
          {stats.map((s, i) => (
            <motion.div
              key={s.label}
              initial={{ opacity: 0, y: 20 }}
              animate={inView ? { opacity: 1, y: 0 } : {}}
              transition={{ duration: 0.5, delay: 0.3 + (0.15 * i) }}
              className="bg-white/[0.05] backdrop-blur-xl border border-violet-500/20 shadow-2xl shadow-violet-500/5 rounded-2xl p-6 hover:bg-white/[0.08] hover:border-violet-500/30 transition-all group relative overflow-hidden"
            >
              {/* Subtle noise texture overlay */}
              <div className="absolute inset-0 opacity-[0.03] pointer-events-none bg-gradient-to-br from-white/10 to-transparent" />
              
              {/* Icon */}
              <div className="text-2xl mb-3 opacity-60 group-hover:opacity-80 transition-opacity">
                {s.icon}
              </div>
              
              <p className="text-4xl lg:text-5xl font-bold text-white font-mono mb-2">
                <AnimatedCounter 
                  value={s.value} 
                  format={s.format} 
                  inView={inView} 
                  delay={500 + (i * 300)} 
                />
              </p>
              
              <p className="text-sm text-zinc-400 leading-relaxed group-hover:text-zinc-300 transition-colors">
                {s.label}
              </p>
              
              {/* Subtle gradient indicator */}
              <div className="absolute bottom-0 left-0 right-0 h-1 bg-gradient-to-r from-violet-500/40 via-purple-500/60 to-violet-500/40 opacity-0 group-hover:opacity-100 transition-opacity" />
            </motion.div>
          ))}
        </div>

        <motion.div
          initial={{ opacity: 0 }}
          animate={inView ? { opacity: 1 } : {}}
          transition={{ duration: 0.6, delay: 1.0 }}
          className="mt-16 max-w-3xl mx-auto"
        >
          <div className="bg-white/[0.05] backdrop-blur-xl border border-violet-500/20 shadow-2xl shadow-violet-500/5 rounded-2xl p-8">
            <p className="text-zinc-300 text-lg leading-relaxed">
              Every recommendation AI makes is a market share decision. Most brands don't even know this battleground exists.
            </p>
          </div>
        </motion.div>
      </div>
    </section>
  );
}