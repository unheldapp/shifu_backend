import React from 'react';
import { motion } from 'motion/react';
import { Layers, Zap, FileText } from 'lucide-react';

const steps = [
    { 
        num: "01", 
        title: "Choose a category", 
        desc: "One product, one market. We focus the lens to get specific.",
        icon: Layers 
    },
    { 
        num: "02", 
        title: "We run the AI sampling", 
        desc: "Hundreds to thousands of real prompts across ChatGPT, Claude, and Gemini.",
        icon: Zap 
    },
    { 
        num: "03", 
        title: "You get clarity", 
        desc: "See exactly where you are winning, losing, or invisible.",
        icon: FileText 
    }
];

export const Steps = () => {
  return (
    <section className="py-24 bg-slate-900 border-t border-slate-800">
      
      {/* Social Proof Mini-Section */}
      <div className="max-w-7xl mx-auto px-6 mb-32">
        <div className="text-center mb-12">
            <h3 className="text-2xl font-serif text-white mb-2">Built for brands where trust matters.</h3>
        </div>
        <div className="flex flex-wrap justify-center gap-12 md:gap-20 opacity-50 grayscale hover:grayscale-0 transition-all duration-500">
            {/* Placeholder Logos */}
            {['MedTech', 'FinSecure', 'PureLife', 'DocuTrust'].map((logo, i) => (
                <span key={i} className="text-xl md:text-2xl font-bold font-serif text-white">{logo}</span>
            ))}
        </div>
        <div className="mt-12 text-center max-w-2xl mx-auto">
            <p className="text-xl text-slate-300 italic font-serif">
                “We finally understood why we were being mentioned but not chosen.”
            </p>
        </div>
      </div>

      {/* Steps Section */}
      <div className="max-w-7xl mx-auto px-6">
        <div className="text-center mb-16">
            <h2 className="text-3xl md:text-5xl font-serif text-white mb-4">Start with a diagnostic.</h2>
        </div>

        <div className="grid md:grid-cols-3 gap-8">
            {steps.map((step, i) => (
                <motion.div 
                    key={i}
                    initial={{ opacity: 0, y: 20 }}
                    whileInView={{ opacity: 1, y: 0 }}
                    viewport={{ once: true }}
                    transition={{ delay: i * 0.2 }}
                    className="bg-slate-950 border border-slate-800 p-8 rounded-2xl hover:border-blue-500/50 transition-colors group relative overflow-hidden"
                >
                    <div className="absolute top-0 right-0 p-8 opacity-10 group-hover:opacity-20 transition-opacity">
                        <step.icon size={100} className="text-blue-500 rotate-12" />
                    </div>

                    <div className="text-blue-500 font-mono text-sm mb-4">STEP {step.num}</div>
                    <h3 className="text-2xl font-serif text-white mb-4">{step.title}</h3>
                    <p className="text-slate-400 leading-relaxed">{step.desc}</p>
                </motion.div>
            ))}
        </div>
      </div>
    </section>
  );
};
