import React from 'react';
import { motion } from 'motion/react';

const funnelData = [
    { label: "Mentions", value: 100, color: "bg-blue-600", desc: "Brand appears in search results" },
    { label: "Consideration", value: 65, color: "bg-blue-500", desc: "AI lists brand as an option" },
    { label: "Recommendation", value: 12, color: "bg-blue-400", desc: "AI suggests buying the brand" },
];

export const FeatureFunnel = () => {
  return (
    <section className="py-24 bg-slate-950">
      <div className="max-w-7xl mx-auto px-6 grid lg:grid-cols-2 gap-16 items-center">
        
        <div className="order-2 lg:order-1 relative min-h-[400px] flex flex-col justify-center">
             <div className="space-y-6">
                {funnelData.map((stage, i) => (
                    <div key={i} className="relative group">
                        <div className="flex justify-between text-sm text-slate-400 mb-2">
                            <span>{stage.label}</span>
                            <span>{stage.value}%</span>
                        </div>
                        <div className="h-16 bg-slate-900 rounded-lg overflow-hidden relative">
                            <motion.div 
                                initial={{ width: 0 }}
                                whileInView={{ width: `${stage.value}%` }}
                                viewport={{ once: true }}
                                transition={{ duration: 1.5, ease: "easeOut", delay: i * 0.2 }}
                                className={`h-full ${stage.color} relative`}
                            >
                                {i > 0 && (
                                    <div className="absolute top-0 right-0 bottom-0 w-1 bg-white/20" />
                                )}
                            </motion.div>
                            
                            {/* Dropoff visual */}
                            {i < funnelData.length - 1 && (
                                <motion.div 
                                    initial={{ opacity: 0 }}
                                    whileInView={{ opacity: 1 }}
                                    viewport={{ once: true }}
                                    transition={{ delay: 2 }}
                                    className="absolute top-0 bottom-0 bg-red-500/10 border-l border-red-500/30 flex items-center justify-center"
                                    style={{ 
                                        left: `${funnelData[i+1].value}%`, 
                                        width: `${stage.value - funnelData[i+1].value}%` 
                                    }}
                                >
                                    <span className="text-xs text-red-400 font-medium hidden sm:block">Drop-off</span>
                                </motion.div>
                            )}
                        </div>
                        <p className="text-xs text-slate-500 mt-2">{stage.desc}</p>
                    </div>
                ))}
             </div>
        </div>

        <div className="space-y-8 order-1 lg:order-2">
            <h2 className="text-3xl md:text-4xl font-serif text-white">
                Conversion Funnel <br/>
                <span className="text-slate-400">Where are you losing the recommendation?</span>
            </h2>
            
            <p className="text-lg text-slate-300 leading-relaxed">
                Being mentioned isn’t enough. This funnel shows exactly where AI stops backing you.
            </p>

            <div className="p-6 bg-slate-900 rounded-xl border border-slate-800">
                <p className="text-slate-300 mb-4">
                    <span className="text-red-400 font-bold">88% drop-off</span> from Mention to Recommendation found in your category.
                </p>
                <div className="flex items-start gap-4 p-4 bg-slate-950 rounded-lg border border-slate-800">
                    <div className="w-8 h-8 rounded-full bg-blue-900/30 flex items-center justify-center text-blue-400 text-sm font-bold">?</div>
                    <div>
                        <h4 className="text-white font-medium text-sm">Why the drop?</h4>
                        <p className="text-sm text-slate-400 mt-1">Usually missing specific trust signals that AI models prioritize for safety.</p>
                    </div>
                </div>
            </div>
        </div>

      </div>
    </section>
  );
};
