import { motion } from "motion/react";
import { ResponsiveContainer, RadarChart, PolarGrid, PolarAngleAxis, PolarRadiusAxis, Radar, Tooltip } from "recharts";

const data = [
  { subject: 'Trust', A: 90, B: 120, fullMark: 150 },
  { subject: 'Safety', A: 98, B: 110, fullMark: 150 },
  { subject: 'Value', A: 86, B: 130, fullMark: 150 },
  { subject: 'Innovation', A: 130, B: 100, fullMark: 150 },
  { subject: 'Reliability', A: 85, B: 100, fullMark: 150 },
];

export function FeaturePerceptionDNA() {
  return (
    <section id="features" className="py-24 bg-[#0a0f1c] text-white">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 grid lg:grid-cols-2 gap-16 items-center">
        <div className="order-2 lg:order-1 relative h-[400px] lg:h-[500px] w-full bg-[#0f172a] rounded-2xl border border-white/10 p-4">
             <ResponsiveContainer width="100%" height="100%">
                <RadarChart cx="50%" cy="50%" outerRadius="70%" data={data}>
                  <PolarGrid stroke="#334155" />
                  <PolarAngleAxis dataKey="subject" tick={{ fill: '#94a3b8', fontSize: 13 }} />
                  <PolarRadiusAxis angle={30} domain={[0, 150]} tick={false} axisLine={false} />
                  <Radar
                    name="Category Average"
                    dataKey="B"
                    stroke="#64748b"
                    strokeWidth={2}
                    strokeDasharray="4 4"
                    fill="#64748b"
                    fillOpacity={0.1}
                  />
                  <Radar
                    name="Your Brand"
                    dataKey="A"
                    stroke="#3b82f6"
                    strokeWidth={3}
                    fill="#3b82f6"
                    fillOpacity={0.5}
                  />
                  <Tooltip 
                    contentStyle={{ backgroundColor: '#1e293b', borderColor: '#334155', color: '#f8fafc' }}
                    itemStyle={{ color: '#F3F4F6' }}
                  />
                </RadarChart>
            </ResponsiveContainer>
            
            <div className="absolute bottom-6 left-6 bg-[#1e293b]/90 backdrop-blur border border-white/10 p-3 rounded-lg text-xs max-w-[200px]">
                <div className="text-blue-400 font-bold mb-1">Gap Analysis</div>
                <div className="text-gray-400">Trust scores 20% lower than category average.</div>
            </div>
        </div>

        <div className="order-1 lg:order-2">
            <div className="text-blue-500 font-bold uppercase tracking-wider text-sm mb-4">Feature 01</div>
            <h2 className="text-3xl md:text-5xl font-serif mb-6">AI Perception DNA™<br/>Who does AI think you are?</h2>
            <p className="text-lg text-gray-400 mb-8">
                This radar chart shows how AI systems perceive your brand — compared to your category average.
            </p>
            
            <div className="grid grid-cols-2 gap-8">
                <div>
                    <h4 className="text-white font-medium mb-3 border-b border-white/10 pb-2">You believe you're:</h4>
                    <ul className="space-y-2 text-gray-400">
                        <li className="flex items-center gap-2"><div className="w-1.5 h-1.5 bg-gray-500 rounded-full"/>Safe</li>
                        <li className="flex items-center gap-2"><div className="w-1.5 h-1.5 bg-gray-500 rounded-full"/>Science-backed</li>
                        <li className="flex items-center gap-2"><div className="w-1.5 h-1.5 bg-gray-500 rounded-full"/>High quality</li>
                    </ul>
                </div>
                <div>
                    <h4 className="text-white font-medium mb-3 border-b border-white/10 pb-2">AI sees you as:</h4>
                    <ul className="space-y-2 text-gray-400">
                        <li className="flex items-center gap-2"><div className="w-1.5 h-1.5 bg-blue-500 rounded-full"/>Premium, but unclear</li>
                        <li className="flex items-center gap-2"><div className="w-1.5 h-1.5 bg-blue-500 rounded-full"/>Popular, but risky</li>
                        <li className="flex items-center gap-2"><div className="w-1.5 h-1.5 bg-blue-500 rounded-full"/>Affordable, but not trusted</li>
                    </ul>
                </div>
            </div>
            
            <p className="mt-8 text-red-400 italic font-medium">That gap is lost conversion.</p>
        </div>
      </div>
    </section>
  );
}
