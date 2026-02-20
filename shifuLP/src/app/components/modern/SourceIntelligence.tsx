import React, { useRef } from 'react';
import { motion, useInView } from 'motion/react';
import { PieChart, Pie, Cell, ResponsiveContainer, Tooltip } from 'recharts';

const data = [
  { name: 'Editorial (Blogs + Media)', value: 41 },
  { name: 'E-commerce', value: 11 },
  { name: 'News', value: 7 },
  { name: 'Deals/Coupon', value: 6 },
  { name: 'Other', value: 35 },
];
const COLORS = ['#8B5CF6', '#10B981', '#F59E0B', '#F43F5E', '#71717A'];

const sources = [
  { name: 'idiva.com', pct: '7.0%', badge: 'media', color: 'text-violet-400 bg-violet-400/10' },
  { name: 'clariv.in', pct: '5.1%', badge: 'aggregator', color: 'text-amber-400 bg-amber-400/10' },
  { name: 'ndtvshopping.com', pct: '3.9%', badge: 'news', color: 'text-emerald-400 bg-emerald-400/10' },
  { name: 'purplle.com', pct: '2.8%', badge: 'ecommerce', color: 'text-rose-400 bg-rose-400/10' },
  { name: 'herzindagi.com', pct: '2.5%', badge: 'media', color: 'text-violet-400 bg-violet-400/10' },
];

// Floating data particles
const particles = [
  { x: '10%', y: '20%', size: 'w-2 h-2', delay: 0 },
  { x: '85%', y: '15%', size: 'w-1 h-1', delay: 0.5 },
  { x: '15%', y: '70%', size: 'w-1.5 h-1.5', delay: 1 },
  { x: '90%', y: '60%', size: 'w-1 h-1', delay: 1.5 },
  { x: '25%', y: '85%', size: 'w-2 h-2', delay: 2 },
  { x: '75%', y: '25%', size: 'w-1 h-1', delay: 2.5 },
];

export function SourceIntelligence() {
  const ref = useRef(null);
  const inView = useInView(ref, { once: true, margin: '-80px' });

  return (
    <section id="intelligence" ref={ref} className="py-24 px-6 relative overflow-hidden">
      {/* Animated background elements */}
      <div className="absolute inset-0 pointer-events-none">
        {/* Gradient orbs */}
        <div className="absolute top-1/4 left-1/3 w-64 h-64 bg-violet-500/3 rounded-full blur-3xl animate-pulse" />
        <div className="absolute bottom-1/3 right-1/4 w-48 h-48 bg-emerald-500/3 rounded-full blur-2xl animate-pulse" style={{ animationDelay: '1s' }} />
        
        {/* Data network pattern */}
        <div className="absolute inset-0 opacity-[0.03]">
          <svg className="w-full h-full" viewBox="0 0 400 300">
            <defs>
              <pattern id="network" x="0" y="0" width="40" height="40" patternUnits="userSpaceOnUse">
                <circle cx="20" cy="20" r="1" fill="white" opacity="0.3" />
              </pattern>
            </defs>
            <rect width="100%" height="100%" fill="url(#network)" />
            
            {/* Connection lines */}
            <motion.path
              initial={{ pathLength: 0, opacity: 0 }}
              animate={inView ? { pathLength: 1, opacity: 0.1 } : {}}
              transition={{ duration: 3, delay: 1 }}
              d="M50,50 Q200,100 350,80 T300,200"
              stroke="white"
              strokeWidth="0.5"
              fill="none"
            />
            <motion.path
              initial={{ pathLength: 0, opacity: 0 }}
              animate={inView ? { pathLength: 1, opacity: 0.1 } : {}}
              transition={{ duration: 3, delay: 1.5 }}
              d="M100,150 Q250,50 380,120"
              stroke="white"
              strokeWidth="0.5"
              fill="none"
            />
          </svg>
        </div>

        {/* Floating data particles */}
        {particles.map((particle, i) => (
          <motion.div
            key={i}
            initial={{ opacity: 0, scale: 0 }}
            animate={inView ? { opacity: 0.4, scale: 1 } : {}}
            transition={{ 
              duration: 2, 
              delay: particle.delay,
              repeat: Infinity,
              repeatType: 'reverse',
              repeatDelay: 3
            }}
            className={`absolute ${particle.size} bg-violet-400/40 rounded-full`}
            style={{ left: particle.x, top: particle.y }}
          />
        ))}
      </div>

      <div className="max-w-6xl mx-auto relative">
        <motion.div 
          initial={{ opacity: 0, y: 20 }} 
          animate={inView ? { opacity: 1, y: 0 } : {}} 
          transition={{ duration: 0.6 }} 
          className="text-center mb-16"
        >
          <h2 className="text-3xl sm:text-4xl font-bold">We know exactly WHERE AI gets its opinions</h2>
          <p className="text-zinc-400 mt-3">We traced 9,754 citations. The sources that influence AI aren't what you'd expect.</p>
          
          {/* Stats bar */}
          <motion.div
            initial={{ opacity: 0, y: 10 }}
            animate={inView ? { opacity: 1, y: 0 } : {}}
            transition={{ duration: 0.6, delay: 0.3 }}
            className="flex items-center justify-center gap-8 mt-6 text-sm text-zinc-400"
          >
            <div className="flex items-center gap-2">
              <div className="w-2 h-2 bg-violet-400 rounded-full animate-pulse" />
              <span>Live tracking</span>
            </div>
            <div className="flex items-center gap-2">
              <div className="w-2 h-2 bg-emerald-400 rounded-full animate-pulse" style={{ animationDelay: '0.5s' }} />
              <span>Real-time analysis</span>
            </div>
            <div className="flex items-center gap-2">
              <div className="w-2 h-2 bg-amber-400 rounded-full animate-pulse" style={{ animationDelay: '1s' }} />
              <span>400+ sources</span>
            </div>
          </motion.div>
        </motion.div>

        <div className="grid lg:grid-cols-2 gap-12 items-center">
          <motion.div 
            initial={{ opacity: 0, y: 20 }} 
            animate={inView ? { opacity: 1, y: 0 } : {}} 
            transition={{ duration: 0.6, delay: 0.1 }}
            className="relative"
          >
            {/* Glass chart container */}
            <div className="bg-white/[0.05] backdrop-blur-xl border border-violet-500/20 shadow-2xl shadow-violet-500/5 rounded-2xl p-6">
              <ResponsiveContainer width="100%" height={300}>
                <PieChart>
                  <Pie 
                    data={data} 
                    cx="50%" 
                    cy="50%" 
                    innerRadius={70} 
                    outerRadius={120} 
                    paddingAngle={3} 
                    dataKey="value"
                  >
                    {data.map((_, i) => (
                      <Cell 
                        key={i} 
                        fill={COLORS[i]} 
                        stroke="none"
                      />
                    ))}
                  </Pie>
                  <Tooltip 
                    contentStyle={{ 
                      background: 'rgba(15, 23, 42, 0.9)', 
                      backdropFilter: 'blur(20px)',
                      border: '1px solid rgba(139, 92, 246, 0.2)', 
                      borderRadius: 12, 
                      color: '#fff',
                      boxShadow: '0 10px 25px rgba(139, 92, 246, 0.1)'
                    }} 
                  />
                </PieChart>
              </ResponsiveContainer>
              
              {/* Legend with glass styling */}
              <div className="flex flex-wrap justify-center gap-4 mt-4">
                {data.map((d, i) => (
                  <motion.div 
                    key={d.name}
                    initial={{ opacity: 0, scale: 0.8 }}
                    animate={inView ? { opacity: 1, scale: 1 } : {}}
                    transition={{ delay: 0.5 + i * 0.1 }}
                    className="flex items-center gap-2 text-xs text-zinc-400 bg-white/[0.05] backdrop-blur-xl px-3 py-1.5 rounded-2xl border border-violet-500/10 hover:bg-white/[0.08] hover:border-violet-500/20 transition-all"
                  >
                    <div 
                      className="w-2.5 h-2.5 rounded-full shadow-sm" 
                      style={{ background: COLORS[i] }} 
                    />
                    {d.name} ({d.value}%)
                  </motion.div>
                ))}
              </div>
            </div>
          </motion.div>

          <motion.div 
            initial={{ opacity: 0, y: 20 }} 
            animate={inView ? { opacity: 1, y: 0 } : {}} 
            transition={{ duration: 0.6, delay: 0.2 }}
          >
            <p className="text-sm font-medium text-zinc-400 mb-6 flex items-center gap-2">
              <span>🔍</span>
              The websites that shape AI recommendations:
            </p>
            <div className="space-y-3">
              {sources.map((s, i) => (
                <motion.div 
                  key={s.name}
                  initial={{ opacity: 0, x: 20 }}
                  animate={inView ? { opacity: 1, x: 0 } : {}}
                  transition={{ delay: 0.3 + i * 0.1 }}
                  className="flex items-center justify-between bg-white/[0.05] backdrop-blur-xl border border-violet-500/20 shadow-2xl shadow-violet-500/5 rounded-2xl px-4 py-3 hover:bg-white/[0.08] hover:border-violet-500/30 transition-all group"
                >
                  <div className="flex items-center gap-3">
                    <span className="text-white font-medium text-sm group-hover:text-violet-200 transition-colors">{s.name}</span>
                    <span className={`text-xs px-2 py-0.5 rounded-full ${s.color} transition-colors`}>{s.badge}</span>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-mono text-zinc-300 group-hover:text-white transition-colors">{s.pct}</span>
                    <div className="w-1 h-4 bg-violet-500/30 rounded group-hover:bg-violet-500/50 transition-colors" />
                  </div>
                </motion.div>
              ))}
            </div>
            <motion.p 
              initial={{ opacity: 0 }}
              animate={inView ? { opacity: 1 } : {}}
              transition={{ delay: 1 }}
              className="text-xs text-zinc-500 mt-4 flex items-center gap-2"
            >
              <span>📊</span>
              …and 395 more sources tracked in real-time
            </motion.p>
          </motion.div>
        </div>

        <motion.div
          initial={{ opacity: 0 }}
          animate={inView ? { opacity: 1 } : {}}
          transition={{ duration: 0.6, delay: 0.4 }}
          className="bg-white/[0.05] backdrop-blur-xl border border-violet-500/20 shadow-2xl shadow-violet-500/5 rounded-2xl p-8 mt-12 max-w-4xl mx-auto relative overflow-hidden"
        >
          {/* Amber accent */}
          <div className="absolute top-0 left-0 w-1 h-full bg-gradient-to-b from-amber-400 to-orange-500 rounded-l-2xl" />
          
          <div className="flex items-start gap-4">
            <div className="w-10 h-10 bg-amber-400/10 border border-amber-400/20 rounded-xl flex items-center justify-center flex-shrink-0">
              <span className="text-amber-400 font-bold">💎</span>
            </div>
            <div>
              <p className="text-amber-400 font-medium text-sm mb-2">Key insight:</p>
              <p className="text-zinc-300 leading-relaxed">
                One publication drives 7% of ALL AI skincare citations. Getting featured on 5 key websites beats a ₹10 crore Instagram campaign for AI visibility.
                <span className="text-white font-medium"> This is the new SEO — optimizing for AI, not search engines.</span>
              </p>
            </div>
          </div>
        </motion.div>
      </div>
    </section>
  );
}