import React, { useRef, useState } from 'react';
import { motion, useInView } from 'motion/react';
import { BRAND_REPORT_URL } from '../../config';

const quickBrands = ['Minimalist', 'Neutrogena', 'Aqualogica', 'Dot & Key', 'Mamaearth', 'Plum'];

export function CTASection() {
  const ref = useRef(null);
  const inView = useInView(ref, { once: true, margin: '-80px' });
  const [brand, setBrand] = useState('');

  const go = (name: string) => { window.location.href = `${BRAND_REPORT_URL}/${encodeURIComponent(name)}`; };

  return (
    <section ref={ref} className="py-24 px-6 relative overflow-hidden">
      {/* Background ambiance */}
      <div className="absolute inset-0 pointer-events-none">
        <div className="absolute top-1/3 left-1/3 w-96 h-96 bg-violet-500/5 rounded-full blur-3xl animate-pulse" />
        <div className="absolute bottom-1/4 right-1/4 w-64 h-64 bg-purple-500/3 rounded-full blur-2xl animate-pulse" style={{ animationDelay: '1s' }} />
      </div>

      <div className="max-w-3xl mx-auto text-center relative">
        <motion.div 
          initial={{ opacity: 0, y: 20 }} 
          animate={inView ? { opacity: 1, y: 0 } : {}} 
          transition={{ duration: 0.6 }}
        >
          <h2 className="text-3xl sm:text-4xl font-bold mb-4">Find out what AI says about your brand</h2>
          <p className="text-zinc-400 mb-8 text-lg">Free. Instant. No signup required.</p>
          
          <motion.form 
            initial={{ opacity: 0, y: 10 }}
            animate={inView ? { opacity: 1, y: 0 } : {}}
            transition={{ duration: 0.6, delay: 0.2 }}
            onSubmit={e => { e.preventDefault(); if (brand.trim()) go(brand.trim()); }} 
            className="flex gap-3 max-w-lg mx-auto mb-6"
          >
            <input
              value={brand}
              onChange={e => setBrand(e.target.value)}
              placeholder="Enter your brand name..."
              className="flex-1 bg-white/[0.05] backdrop-blur-xl border border-violet-500/20 shadow-2xl shadow-violet-500/5 rounded-2xl px-6 py-4 text-white placeholder:text-zinc-500 focus:outline-none focus:border-violet-400/50 focus:shadow-violet-500/10 transition-all"
            />
            <button 
              type="submit" 
              className="bg-gradient-to-r from-violet-500 to-purple-600 hover:from-violet-400 hover:to-purple-500 text-white font-medium px-8 py-4 rounded-2xl transition-all shrink-0 shadow-2xl shadow-violet-500/20 hover:shadow-violet-500/30 hover:scale-[1.02] active:scale-[0.98]"
            >
              Check Now
            </button>
          </motion.form>

          <motion.div
            initial={{ opacity: 0, y: 10 }}
            animate={inView ? { opacity: 1, y: 0 } : {}}
            transition={{ duration: 0.6, delay: 0.4 }}
            className="flex flex-wrap justify-center gap-2"
          >
            <p className="text-zinc-500 text-sm mb-2 w-full">Try these popular brands:</p>
            {quickBrands.map((b, i) => (
              <motion.button 
                key={b} 
                initial={{ opacity: 0, scale: 0.9 }}
                animate={inView ? { opacity: 1, scale: 1 } : {}}
                transition={{ delay: 0.5 + i * 0.1 }}
                onClick={() => go(b)} 
                className="text-xs bg-white/[0.05] backdrop-blur-xl border border-violet-500/20 shadow-xl shadow-violet-500/5 hover:border-violet-400/30 hover:bg-white/[0.08] text-zinc-400 hover:text-white px-4 py-2 rounded-2xl transition-all hover:scale-105 active:scale-95"
              >
                {b}
              </motion.button>
            ))}
          </motion.div>
        </motion.div>
      </div>
    </section>
  );
}