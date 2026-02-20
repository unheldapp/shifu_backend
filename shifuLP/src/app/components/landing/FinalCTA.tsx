import React from 'react';
import { ArrowRight } from 'lucide-react';

export const FinalCTA = () => {
  return (
    <section className="py-32 bg-slate-950 relative overflow-hidden">
        <div className="absolute inset-0 bg-blue-900/10 blur-[100px] pointer-events-none" />
        
        <div className="max-w-4xl mx-auto px-6 text-center relative z-10 space-y-8">
            <h2 className="text-4xl md:text-6xl font-serif text-white leading-tight">
                See how AI sees your brand. <br/>
                <span className="text-slate-400 text-3xl md:text-5xl block mt-4">Before your customers decide.</span>
            </h2>

            <div className="flex flex-col sm:flex-row gap-4 justify-center pt-8">
                <button className="px-8 py-5 bg-white text-slate-900 hover:bg-slate-200 rounded-full font-bold text-lg transition-all shadow-xl flex items-center justify-center gap-2 group">
                    👉 Request a Diagnostic
                </button>
                <button className="px-8 py-5 bg-transparent border border-slate-700 hover:border-slate-500 text-slate-300 hover:text-white rounded-full font-bold text-lg transition-all flex items-center justify-center gap-2">
                    📄 View Sample Report
                </button>
            </div>
            
            <p className="text-slate-500 text-sm mt-8">
                No credit card required. Confidential analysis.
            </p>
        </div>
    </section>
  );
};
