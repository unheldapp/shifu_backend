import React from 'react';
import { motion } from 'motion/react';
import { HelpCircle, BarChart3, MessageCircle } from 'lucide-react';

export const RealProblem = () => {
  return (
    <section className="py-32 bg-slate-950 relative overflow-hidden">
        {/* Background Overlay - Blurred Dashboard Effect */}
        <div className="absolute inset-0 opacity-20 pointer-events-none select-none overflow-hidden">
            <div className="grid grid-cols-3 gap-4 transform scale-110 blur-[8px] rotate-1">
                <div className="h-64 bg-slate-800 rounded-lg animate-pulse" />
                <div className="h-64 bg-slate-800 rounded-lg" />
                <div className="h-64 bg-slate-800 rounded-lg animate-pulse delay-700" />
                <div className="h-40 bg-slate-800 rounded-lg col-span-2" />
                <div className="h-40 bg-slate-800 rounded-lg" />
            </div>
        </div>

        <div className="max-w-4xl mx-auto px-6 relative z-10 text-center space-y-12">
            <motion.div
                initial={{ opacity: 0, scale: 0.95 }}
                whileInView={{ opacity: 1, scale: 1 }}
                viewport={{ once: true }}
                className="inline-flex items-center gap-2 px-4 py-2 rounded-full bg-red-900/20 border border-red-500/20 text-red-300 text-sm font-medium"
            >
                <HelpCircle size={16} />
                <span>The Blind Spot</span>
            </motion.div>

            <motion.h2 
                initial={{ opacity: 0, y: 20 }}
                whileInView={{ opacity: 1, y: 0 }}
                viewport={{ once: true }}
                className="text-4xl md:text-5xl font-serif text-white leading-tight"
            >
                Most brands are flying blind in the AI era.
            </motion.h2>

            <div className="grid sm:grid-cols-2 md:grid-cols-4 gap-6 text-left">
                {[
                    { icon: MessageCircle, title: "No Control", desc: "You don't control AI answers" },
                    { icon: BarChart3, title: "Unknown Signals", desc: "You don't know what training data matters" },
                    { icon: HelpCircle, title: "Competitor Mystery", desc: "Why do they get recommended?" },
                    { icon: BarChart3, title: "Lagging Metrics", desc: "Sales drop before you know why" },
                ].map((item, i) => (
                    <motion.div 
                        key={i}
                        initial={{ opacity: 0, y: 20 }}
                        whileInView={{ opacity: 1, y: 0 }}
                        viewport={{ once: true }}
                        transition={{ delay: i * 0.1 }}
                        className="bg-slate-900/80 backdrop-blur border border-slate-800 p-6 rounded-xl hover:border-slate-700 transition-colors"
                    >
                        <item.icon className="w-8 h-8 text-slate-500 mb-4" />
                        <h3 className="text-white font-medium mb-2">{item.title}</h3>
                        <p className="text-sm text-slate-400">{item.desc}</p>
                    </motion.div>
                ))}
            </div>

            <motion.p 
                initial={{ opacity: 0 }}
                whileInView={{ opacity: 1 }}
                viewport={{ once: true }}
                className="text-slate-400 italic"
            >
                By the time numbers move, AI opinions are already formed.
            </motion.p>
        </div>
    </section>
  );
};
