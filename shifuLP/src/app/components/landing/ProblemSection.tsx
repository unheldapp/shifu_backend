import { motion } from "motion/react";
import { MessageSquare } from "lucide-react";

export function ProblemSection() {
  return (
    <section className="py-24 bg-[#0f172a] text-white">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        <div className="text-center mb-16">
            <h2 className="text-3xl md:text-5xl font-serif mb-6 leading-tight">AI assistants don’t show options.<br/>They make recommendations.</h2>
            <div className="flex flex-col md:flex-row justify-center gap-4 md:gap-8 text-sm md:text-base text-gray-400">
                <span className="flex items-center justify-center gap-2"><div className="w-1.5 h-1.5 bg-gray-500 rounded-full"></div>Search engines send traffic.</span>
                <span className="flex items-center justify-center gap-2"><div className="w-1.5 h-1.5 bg-gray-500 rounded-full"></div>Ads create awareness.</span>
                <span className="flex items-center justify-center gap-2 text-blue-400 font-semibold"><div className="w-1.5 h-1.5 bg-blue-500 rounded-full"></div>AI makes decisions.</span>
            </div>
            
            <div className="mt-8 max-w-2xl mx-auto text-gray-300">
                When someone asks: 
                <span className="italic"> “What’s the best dog food?”</span> or 
                <span className="italic"> “Is this brand trustworthy?”</span>
                <br/>
                AI doesn’t say “Here are links.” It says “I would recommend…”
            </div>
        </div>

        <div className="grid md:grid-cols-2 gap-8">
            {/* Left Chat: User gets a recommendation */}
            <motion.div 
                className="bg-[#1e293b] rounded-xl p-6 border border-white/5"
                initial={{ x: -20, opacity: 0 }}
                whileInView={{ x: 0, opacity: 1 }}
                viewport={{ once: true, margin: "-100px" }}
            >
                <div className="flex gap-4 mb-6">
                    <div className="w-8 h-8 rounded-full bg-gray-600 flex items-center justify-center shrink-0 text-xs">U</div>
                    <div className="bg-gray-700 rounded-lg rounded-tl-none p-3 text-sm text-gray-200">
                        What’s the best dog food for sensitive stomachs?
                    </div>
                </div>
                <div className="flex gap-4">
                    <div className="w-8 h-8 rounded-full bg-blue-600 flex items-center justify-center shrink-0 text-xs">AI</div>
                    <div className="bg-blue-900/30 border border-blue-500/30 rounded-lg rounded-tl-none p-3 text-sm text-gray-200">
                        I would recommend <span className="text-blue-300 font-semibold">Brand X</span> because it uses hydrolyzed protein and has high safety ratings...
                    </div>
                </div>
            </motion.div>

            {/* Right Chat: User gets caution */}
            <motion.div 
                className="bg-[#1e293b] rounded-xl p-6 border border-white/5 relative overflow-hidden"
                initial={{ x: 20, opacity: 0 }}
                whileInView={{ x: 0, opacity: 1 }}
                viewport={{ once: true, margin: "-100px" }}
            >
                <div className="absolute top-0 right-0 p-2 bg-red-500/10 text-red-400 text-xs font-bold uppercase tracking-wider rounded-bl-xl">
                    Lost Opportunity
                </div>
                <div className="flex gap-4 mb-6">
                    <div className="w-8 h-8 rounded-full bg-gray-600 flex items-center justify-center shrink-0 text-xs">U</div>
                    <div className="bg-gray-700 rounded-lg rounded-tl-none p-3 text-sm text-gray-200">
                        What’s the best dog food for sensitive stomachs?
                    </div>
                </div>
                <div className="flex gap-4">
                    <div className="w-8 h-8 rounded-full bg-gray-600 flex items-center justify-center shrink-0 text-xs">AI</div>
                    <div className="bg-gray-800/50 border border-gray-700 rounded-lg rounded-tl-none p-3 text-sm text-gray-400">
                        Some brands exist, but I’d be cautious about additives in many popular options...
                    </div>
                </div>
                <div className="mt-4 pt-4 border-t border-white/5 text-center text-xs text-gray-500">
                    Same category. Very different outcomes.
                </div>
            </motion.div>
        </div>
      </div>
    </section>
  );
}
