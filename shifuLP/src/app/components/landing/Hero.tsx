import React from 'react';
import { motion } from 'motion/react';
import { ResponsiveContainer, RadarChart, PolarGrid, PolarAngleAxis, PolarRadiusAxis, Radar, Tooltip } from 'recharts';
import { ArrowRight } from 'lucide-react';

const data = [
  { subject: 'Trust', A: 120, B: 70, fullMark: 150 },
  { subject: 'Safety', A: 98, B: 130, fullMark: 150 },
  { subject: 'Value', A: 86, B: 130, fullMark: 150 },
  { subject: 'Innovation', A: 99, B: 100, fullMark: 150 },
  { subject: 'Reliability', A: 85, B: 90, fullMark: 150 },
];

export const Hero = () => {
  return (
    <section className="relative min-h-screen flex items-center bg-slate-950 overflow-hidden pt-20 pb-12 px-6">
      {/* Background Elements */}
      <div className="absolute inset-0 overflow-hidden pointer-events-none">
        <div className="absolute top-[-20%] left-[-10%] w-[50%] h-[50%] rounded-full bg-blue-900/10 blur-[120px]" />
        <div className="absolute bottom-[-20%] right-[-10%] w-[50%] h-[50%] rounded-full bg-indigo-900/10 blur-[120px]" />
      </div>

      <div className="max-w-7xl mx-auto w-full grid lg:grid-cols-2 gap-12 items-center relative z-10">
        
        {/* Left Content */}
        <div className="space-y-8 max-w-2xl">
          <motion.h1 
            initial={{ opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.8, ease: "easeOut" }}
            className="text-4xl md:text-5xl lg:text-6xl font-serif font-medium leading-tight text-white"
          >
            AI is already talking about your brand. <br />
            <span className="text-slate-400">The question is — do you know what it’s saying?</span>
          </motion.h1>

          <motion.p 
            initial={{ opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.8, delay: 0.2, ease: "easeOut" }}
            className="text-xl text-slate-300 leading-relaxed max-w-lg"
          >
            We measure how AI systems perceive, compare, and recommend your brand — and show you exactly where you’re winning, losing, or invisible.
          </motion.p>

          <motion.div 
            initial={{ opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.8, delay: 0.4, ease: "easeOut" }}
            className="flex flex-col sm:flex-row gap-4"
          >
            <button className="px-8 py-4 bg-blue-600 hover:bg-blue-500 text-white rounded-full font-medium transition-all shadow-[0_0_20px_rgba(37,99,235,0.3)] hover:shadow-[0_0_30px_rgba(37,99,235,0.5)] flex items-center justify-center gap-2 group">
              See How AI Sees Your Brand
              <ArrowRight className="w-4 h-4 group-hover:translate-x-1 transition-transform" />
            </button>
            <button className="px-8 py-4 bg-transparent border border-slate-700 hover:border-slate-500 text-slate-300 hover:text-white rounded-full font-medium transition-all">
              View a sample report
            </button>
          </motion.div>
        </div>

        {/* Right Visual - Radar Chart */}
        <motion.div 
          initial={{ opacity: 0, scale: 0.9 }}
          animate={{ opacity: 1, scale: 1 }}
          transition={{ duration: 1, delay: 0.3 }}
          className="relative h-[400px] md:h-[500px] w-full flex items-center justify-center bg-slate-900/50 rounded-2xl border border-slate-800 backdrop-blur-sm"
        >
            <div className="absolute top-4 left-6 flex gap-4 text-sm">
                <div className="flex items-center gap-2">
                    <div className="w-3 h-3 bg-blue-500/50 border border-blue-400 rounded-full" />
                    <span className="text-slate-300">Your Brand</span>
                </div>
                <div className="flex items-center gap-2">
                    <div className="w-3 h-3 bg-slate-600/30 border border-slate-500 border-dashed rounded-full" />
                    <span className="text-slate-500">Category Avg</span>
                </div>
            </div>

            <ResponsiveContainer width="100%" height="100%">
              <RadarChart cx="50%" cy="50%" outerRadius="70%" data={data}>
                <PolarGrid stroke="#334155" />
                <PolarAngleAxis dataKey="subject" tick={{ fill: '#94a3b8', fontSize: 12 }} />
                <PolarRadiusAxis angle={30} domain={[0, 150]} tick={false} axisLine={false} />
                <Radar
                  name="Category Average"
                  dataKey="B"
                  stroke="#64748b"
                  strokeDasharray="4 4"
                  fill="#64748b"
                  fillOpacity={0.1}
                />
                <Radar
                  name="Your Brand"
                  dataKey="A"
                  stroke="#3b82f6"
                  fill="#3b82f6"
                  fillOpacity={0.3}
                />
                <Tooltip 
                    contentStyle={{ backgroundColor: '#0f172a', borderColor: '#1e293b', color: '#f8fafc' }}
                    itemStyle={{ color: '#e2e8f0' }}
                />
              </RadarChart>
            </ResponsiveContainer>

            {/* Micro-detail overlay for "Trust" gap */}
            <motion.div 
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                transition={{ delay: 1.5, duration: 1 }}
                className="absolute bottom-[20%] right-[20%] bg-red-500/10 border border-red-500/30 px-3 py-1 rounded text-xs text-red-300"
            >
                ⚠️ Trust Gap Detected
            </motion.div>
        </motion.div>

      </div>
    </section>
  );
};
