import { motion } from "motion/react";
import { ResponsiveContainer, RadarChart, PolarGrid, PolarAngleAxis, PolarRadiusAxis, Radar, Tooltip } from "recharts";

const data = [
  { subject: 'Trust', A: 90, B: 120, fullMark: 150 },
  { subject: 'Safety', A: 98, B: 110, fullMark: 150 },
  { subject: 'Value', A: 86, B: 130, fullMark: 150 },
  { subject: 'Innovation', A: 130, B: 100, fullMark: 150 },
  { subject: 'Reliability', A: 85, B: 100, fullMark: 150 },
];

export function HeroSection() {
  return (
    <section className="relative pt-32 pb-20 lg:pt-48 lg:pb-32 overflow-hidden bg-[#0a0f1c]">
        {/* Background Gradients */}
        <div className="absolute top-0 left-0 w-full h-full overflow-hidden z-0 pointer-events-none">
             <div className="absolute top-[-10%] left-[-10%] w-[50%] h-[50%] bg-blue-900/10 rounded-full blur-[120px]" />
             <div className="absolute bottom-[-10%] right-[-10%] w-[50%] h-[50%] bg-indigo-900/10 rounded-full blur-[120px]" />
        </div>

      <div className="relative z-10 max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 grid lg:grid-cols-2 gap-12 items-center">
        <motion.div 
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.8 }}
        >
          <h1 className="text-4xl lg:text-6xl font-serif text-white leading-tight mb-6">
            AI is already talking about your brand.<br/>
            <span className="text-blue-400">The question is — do you know what it’s saying?</span>
          </h1>
          <p className="text-xl text-gray-400 mb-8 max-w-lg">
            We measure how AI systems perceive, compare, and recommend your brand — and show you exactly where you’re winning, losing, or invisible.
          </p>
          <div className="flex flex-col sm:flex-row gap-4">
            <button className="px-8 py-4 bg-blue-600 hover:bg-blue-700 text-white rounded-lg font-medium transition-all transform hover:scale-105 shadow-lg shadow-blue-900/20">
              See How AI Sees Your Brand
            </button>
            <button className="px-8 py-4 bg-transparent border border-gray-600 hover:border-gray-400 text-gray-300 hover:text-white rounded-lg font-medium transition-colors">
              View a sample report
            </button>
          </div>
        </motion.div>

        <motion.div
            initial={{ opacity: 0, scale: 0.95 }}
            animate={{ opacity: 1, scale: 1 }}
            transition={{ duration: 0.8, delay: 0.2 }}
            className="relative h-[400px] w-full bg-white/5 rounded-2xl border border-white/10 p-6 backdrop-blur-sm"
        >
            <div className="absolute top-4 left-6 z-10">
                <div className="flex items-center gap-2 mb-1">
                    <div className="w-3 h-3 rounded-full bg-blue-500" />
                    <span className="text-xs text-gray-300">Your Brand</span>
                </div>
                <div className="flex items-center gap-2">
                    <div className="w-3 h-3 rounded-full border border-gray-500 border-dashed" />
                    <span className="text-xs text-gray-500">Category Average</span>
                </div>
            </div>
            
            <ResponsiveContainer width="100%" height="100%">
                <RadarChart cx="50%" cy="50%" outerRadius="70%" data={data}>
                  <PolarGrid stroke="#374151" />
                  <PolarAngleAxis dataKey="subject" tick={{ fill: '#9CA3AF', fontSize: 12 }} />
                  <PolarRadiusAxis angle={30} domain={[0, 150]} tick={false} axisLine={false} />
                  <Radar
                    name="Category Average"
                    dataKey="B"
                    stroke="#6B7280"
                    strokeWidth={2}
                    strokeDasharray="4 4"
                    fill="#6B7280"
                    fillOpacity={0.1}
                  />
                  <Radar
                    name="Your Brand"
                    dataKey="A"
                    stroke="#3B82F6"
                    strokeWidth={3}
                    fill="#3B82F6"
                    fillOpacity={0.4}
                  />
                  <Tooltip 
                    contentStyle={{ backgroundColor: '#1F2937', borderColor: '#374151', color: '#F3F4F6' }}
                    itemStyle={{ color: '#F3F4F6' }}
                  />
                </RadarChart>
            </ResponsiveContainer>
            
            {/* Overlay glow for Trust gap (simulated) */}
            <motion.div 
                className="absolute top-[20%] right-[35%] w-16 h-16 bg-red-500/20 rounded-full blur-xl pointer-events-none"
                animate={{ opacity: [0.3, 0.7, 0.3] }}
                transition={{ duration: 3, repeat: Infinity }}
            />
        </motion.div>
      </div>
    </section>
  );
}
