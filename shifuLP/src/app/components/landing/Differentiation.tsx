import React from 'react';
import { Check, X } from 'lucide-react';

export const Differentiation = () => {
  return (
    <section className="py-24 bg-slate-950">
      <div className="max-w-4xl mx-auto px-6">
        <div className="text-center mb-16 space-y-4">
            <h2 className="text-3xl md:text-5xl font-serif text-white">
                This isn’t SEO. <br/>
                This isn’t sentiment analysis. <br/>
                <span className="text-blue-500">This is AI decision intelligence.</span>
            </h2>
        </div>

        <div className="bg-slate-900 rounded-3xl overflow-hidden border border-slate-800 shadow-2xl">
            <div className="grid grid-cols-3 bg-slate-800/50 p-6 border-b border-slate-800 text-sm font-medium text-slate-400">
                <div className="col-span-1">Feature</div>
                <div className="col-span-1 text-center">Traditional Tools</div>
                <div className="col-span-1 text-center text-blue-400">Our System</div>
            </div>
            
            {[
                { label: "Measurement", old: "Tracks clicks", new: "Tracks recommendations" },
                { label: "Metric", old: "Traffic Volume", new: "Influence Score" },
                { label: "Direction", old: "Looks backward (Analytics)", new: "Predicts risk" },
                { label: "Goal", old: "Optimize pages", new: "Optimize perception" },
            ].map((row, i) => (
                <div key={i} className="grid grid-cols-3 p-6 border-b border-slate-800 last:border-0 hover:bg-slate-800/30 transition-colors">
                    <div className="col-span-1 text-white font-medium">{row.label}</div>
                    <div className="col-span-1 text-center text-slate-500">{row.old}</div>
                    <div className="col-span-1 text-center text-blue-400 font-medium flex items-center justify-center gap-2">
                        {row.new}
                    </div>
                </div>
            ))}
        </div>
      </div>
    </section>
  );
};
