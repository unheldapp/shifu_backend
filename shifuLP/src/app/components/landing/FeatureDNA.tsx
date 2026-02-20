import React from 'react';
import { motion } from 'motion/react';
import { ResponsiveContainer, RadarChart, PolarGrid, PolarAngleAxis, PolarRadiusAxis, Radar, Tooltip } from 'recharts';

const data = [
  { subject: 'Premium', A: 120, B: 110, fullMark: 150 },
  { subject: 'Popular', A: 98, B: 130, fullMark: 150 },
  { subject: 'Risky', A: 86, B: 40, fullMark: 150 },
  { subject: 'Trusted', A: 60, B: 120, fullMark: 150 },
  { subject: 'Affordable', A: 85, B: 90, fullMark: 150 },
  { subject: 'Clear', A: 65, B: 100, fullMark: 150 },
];

export const FeatureDNA = () => {
  return (
    <section className="py-24 bg-slate-950">
      <div className="max-w-7xl mx-auto px-6 grid lg:grid-cols-2 gap-16 items-center">
        
        <div className="space-y-8 order-2 lg:order-1">
            <h2 className="text-3xl md:text-4xl font-serif text-white">
                AI Perception DNA™ <br/>
                <span className="text-slate-400">Who does AI think you are?</span>
            </h2>
            
            <div className="space-y-6 text-lg text-slate-300">
                <p>
                    This radar chart shows how AI systems perceive your brand — compared to your category average.
                </p>
                
                <div className="grid grid-cols-2 gap-8 pt-4">
                    <div>
                        <h4 className="text-sm font-semibold text-slate-500 uppercase tracking-wider mb-3">You believe you are</h4>
                        <ul className="space-y-2 text-white">
                            <li className="flex items-center gap-2">✅ Safe</li>
                            <li className="flex items-center gap-2">✅ Science-backed</li>
                            <li className="flex items-center gap-2">✅ High quality</li>
                        </ul>
                    </div>
                    <div>
                        <h4 className="text-sm font-semibold text-red-400 uppercase tracking-wider mb-3">AI sees you as</h4>
                        <ul className="space-y-2 text-slate-300">
                            <li className="flex items-center gap-2">⚠️ Premium, but unclear</li>
                            <li className="flex items-center gap-2">⚠️ Popular, but risky</li>
                            <li className="flex items-center gap-2">⚠️ Affordable, but not trusted</li>
                        </ul>
                    </div>
                </div>

                <div className="pt-6 border-t border-slate-800">
                    <p className="text-white font-medium">That gap is lost conversion.</p>
                </div>
            </div>
        </div>

        <motion.div 
            initial={{ opacity: 0, x: 20 }}
            whileInView={{ opacity: 1, x: 0 }}
            viewport={{ once: true }}
            className="order-1 lg:order-2 h-[500px] bg-slate-900 rounded-3xl p-6 border border-slate-800 relative"
        >
            <div className="absolute top-6 right-6 flex flex-col gap-2 text-xs">
                 <div className="flex items-center gap-2">
                    <div className="w-3 h-3 bg-blue-500 rounded-full" />
                    <span className="text-slate-300">Your Brand</span>
                </div>
                <div className="flex items-center gap-2">
                    <div className="w-3 h-3 bg-slate-700 rounded-full" />
                    <span className="text-slate-500">Category Avg</span>
                </div>
            </div>

            <ResponsiveContainer width="100%" height="100%">
              <RadarChart cx="50%" cy="50%" outerRadius="70%" data={data}>
                <PolarGrid stroke="#334155" />
                <PolarAngleAxis dataKey="subject" tick={{ fill: '#e2e8f0', fontSize: 13, fontWeight: 500 }} />
                <PolarRadiusAxis angle={30} domain={[0, 150]} tick={false} axisLine={false} />
                <Radar
                  name="Category Avg"
                  dataKey="B"
                  stroke="#475569"
                  strokeWidth={2}
                  fill="#475569"
                  fillOpacity={0.2}
                />
                <Radar
                  name="Your Brand"
                  dataKey="A"
                  stroke="#3b82f6"
                  strokeWidth={3}
                  fill="#3b82f6"
                  fillOpacity={0.4}
                />
                <Tooltip 
                    contentStyle={{ backgroundColor: '#0f172a', borderColor: '#1e293b', color: '#f8fafc' }}
                    itemStyle={{ color: '#e2e8f0' }}
                />
              </RadarChart>
            </ResponsiveContainer>
        </motion.div>

      </div>
    </section>
  );
};
