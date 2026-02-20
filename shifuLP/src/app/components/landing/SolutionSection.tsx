import { motion } from "motion/react";
import { MessageSquare, Brain, Radar, BarChart3, CheckSquare } from "lucide-react";

const steps = [
    { icon: MessageSquare, label: "Real Buyer Questions" },
    { icon: Brain, label: "AI Responses" },
    { icon: Radar, label: "Perception Analysis" },
    { icon: BarChart3, label: "Influence Modeling" },
    { icon: CheckSquare, label: "Clear Actions" },
];

export function SolutionSection() {
  return (
    <section className="py-24 bg-[#0f172a] text-white text-center">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        <div className="max-w-3xl mx-auto mb-16">
            <h2 className="text-3xl md:text-5xl font-serif mb-6">We don’t guess what AI thinks.<br/>We measure it.</h2>
            <p className="text-lg text-gray-400">
                We simulate thousands of real buyer questions across AI systems. Then we analyze how often your brand is mentioned, considered, and recommended — and why.
            </p>
            <div className="mt-6 flex justify-center gap-4 text-sm font-semibold tracking-wide uppercase text-blue-400 flex-wrap">
                <span>Not one prompt.</span>
                <span>Not opinions.</span>
                <span>Patterns.</span>
            </div>
        </div>

        <div className="relative">
            {/* Connection Line */}
            <div className="hidden md:block absolute top-8 left-[10%] right-[10%] h-0.5 bg-gradient-to-r from-transparent via-blue-900 to-transparent" />
            
            <div className="grid grid-cols-2 md:grid-cols-5 gap-8 relative z-10">
                {steps.map((step, i) => (
                    <motion.div 
                        key={i}
                        initial={{ opacity: 0, y: 20 }}
                        whileInView={{ opacity: 1, y: 0 }}
                        transition={{ delay: i * 0.15 }}
                        className="flex flex-col items-center"
                    >
                        <div className="w-16 h-16 rounded-2xl bg-[#1e293b] border border-blue-500/20 flex items-center justify-center mb-4 shadow-lg shadow-blue-900/10">
                            <step.icon className="w-8 h-8 text-blue-400" />
                        </div>
                        <h3 className="text-sm font-medium text-gray-300">{step.label}</h3>
                    </motion.div>
                ))}
            </div>
        </div>
      </div>
    </section>
  );
}
