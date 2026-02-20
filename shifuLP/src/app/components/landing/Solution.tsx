import React from 'react';
import { motion } from 'motion/react';
import { MessageSquare, Cpu, ScanSearch, Network, CheckCircle2, ArrowRight } from 'lucide-react';

const steps = [
    { icon: MessageSquare, label: "Real Buyer Questions" },
    { icon: Cpu, label: "AI Responses" },
    { icon: ScanSearch, label: "Perception Analysis" },
    { icon: Network, label: "Influence Modeling" },
    { icon: CheckCircle2, label: "Clear Actions" },
];

export const Solution = () => {
  return (
    <section className="py-24 bg-slate-900">
      <div className="max-w-7xl mx-auto px-6">
        <div className="text-center mb-20 space-y-6">
            <h2 className="text-3xl md:text-5xl font-serif text-white">
                We don’t guess what AI thinks. <br/>
                <span className="text-blue-400">We measure it.</span>
            </h2>
            <p className="text-xl text-slate-400 max-w-2xl mx-auto">
                We simulate thousands of real buyer questions across AI systems to find patterns, not just opinions.
            </p>
        </div>

        {/* Process Flow */}
        <div className="relative">
            {/* Connecting Line (Desktop) */}
            <div className="hidden md:block absolute top-12 left-0 right-0 h-0.5 bg-gradient-to-r from-transparent via-blue-900 to-transparent" />

            <div className="grid grid-cols-1 md:grid-cols-5 gap-8 relative z-10">
                {steps.map((step, i) => (
                    <motion.div 
                        key={i}
                        initial={{ opacity: 0, y: 20 }}
                        whileInView={{ opacity: 1, y: 0 }}
                        viewport={{ once: true }}
                        transition={{ delay: i * 0.15 }}
                        className="flex flex-col items-center text-center group"
                    >
                        <div className="w-24 h-24 bg-slate-800 rounded-2xl border border-slate-700 flex items-center justify-center mb-6 relative group-hover:border-blue-500/50 group-hover:bg-blue-900/10 transition-all duration-500 shadow-lg">
                            <step.icon className="w-10 h-10 text-slate-400 group-hover:text-blue-400 transition-colors" />
                            
                            {/* Mobile Arrow */}
                            {i < steps.length - 1 && (
                                <div className="md:hidden absolute -bottom-6 left-1/2 -translate-x-1/2 text-slate-700">
                                    <ArrowRight size={20} className="rotate-90" />
                                </div>
                            )}
                        </div>
                        <h3 className="text-lg font-medium text-white mb-2">{step.label}</h3>
                    </motion.div>
                ))}
            </div>
        </div>
      </div>
    </section>
  );
};
