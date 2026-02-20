import React from 'react';
import { motion } from 'motion/react';
import { MessageSquare, AlertCircle } from 'lucide-react';
import clsx from 'clsx';

const ChatMessage = ({ isAi, text, isBad }: { isAi: boolean, text: React.ReactNode, isBad?: boolean }) => (
  <div className={clsx("flex gap-3 mb-4", isAi ? "flex-row" : "flex-row-reverse")}>
    <div className={clsx(
      "w-8 h-8 rounded-full flex items-center justify-center shrink-0",
      isAi ? "bg-slate-800" : "bg-blue-600"
    )}>
        {isAi ? <MessageSquare size={14} className="text-slate-400" /> : <div className="w-2 h-2 bg-white rounded-full" />}
    </div>
    <div className={clsx(
      "p-3 rounded-2xl max-w-[85%] text-sm leading-relaxed",
      isAi ? "bg-slate-800 text-slate-300 rounded-tl-none" : "bg-blue-600 text-white rounded-tr-none",
      isBad && "border border-red-500/30 bg-red-900/10 text-red-200"
    )}>
      {text}
    </div>
  </div>
);

export const Problem = () => {
  return (
    <section className="py-24 bg-slate-950 border-t border-slate-900/50">
      <div className="max-w-7xl mx-auto px-6">
        
        <div className="grid lg:grid-cols-2 gap-16 items-center">
            
            {/* Visual Split Screen */}
            <div className="relative">
                <div className="absolute inset-0 bg-blue-500/5 blur-[100px] rounded-full" />
                
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 relative z-10">
                    {/* Good Outcome Mock */}
                    <motion.div 
                        initial={{ opacity: 0, y: 20 }}
                        whileInView={{ opacity: 1, y: 0 }}
                        viewport={{ once: true }}
                        className="bg-slate-900 border border-slate-800 rounded-xl p-4 shadow-xl"
                    >
                        <div className="border-b border-slate-800 pb-3 mb-4 flex items-center justify-between">
                            <span className="text-xs font-medium text-slate-500 uppercase tracking-wider">Ideal Scenario</span>
                            <div className="flex gap-1">
                                <div className="w-2 h-2 rounded-full bg-slate-700" />
                                <div className="w-2 h-2 rounded-full bg-slate-700" />
                            </div>
                        </div>
                        <ChatMessage isAi={false} text="Best dog food for sensitive stomach?" />
                        <ChatMessage isAi={true} text={<span>I recommend <strong className="text-green-400">YourBrand</strong> because it uses hydrolyzed protein...</span>} />
                    </motion.div>

                    {/* Bad Outcome Mock */}
                    <motion.div 
                        initial={{ opacity: 0, y: 20 }}
                        whileInView={{ opacity: 1, y: 0 }}
                        viewport={{ once: true }}
                        transition={{ delay: 0.2 }}
                        className="bg-slate-900 border border-slate-800 rounded-xl p-4 shadow-xl relative overflow-hidden"
                    >
                        <div className="absolute inset-0 bg-red-500/5 pointer-events-none" />
                        <div className="border-b border-slate-800 pb-3 mb-4 flex items-center justify-between">
                            <span className="text-xs font-medium text-red-400/70 uppercase tracking-wider">Current Reality</span>
                            <AlertCircle size={14} className="text-red-400/50" />
                        </div>
                        <ChatMessage isAi={false} text="Best dog food for sensitive stomach?" />
                        <ChatMessage isAi={true} isBad text="Some brands exist, but I’d be cautious about additives in popular options..." />
                        
                        <div className="mt-4 pt-3 border-t border-slate-800 text-xs text-center text-slate-500 italic">
                            Result: Your brand is invisible.
                        </div>
                    </motion.div>
                </div>
            </div>

            {/* Text Content */}
            <div className="space-y-6">
                <motion.h2 
                    initial={{ opacity: 0, x: 20 }}
                    whileInView={{ opacity: 1, x: 0 }}
                    viewport={{ once: true }}
                    className="text-3xl md:text-4xl font-serif text-white leading-tight"
                >
                    AI assistants don’t show options. <br/>
                    <span className="text-red-400">They make recommendations.</span>
                </motion.h2>

                <div className="space-y-4 text-slate-400 text-lg">
                    <p>Search engines send traffic. Ads create awareness. But AI makes decisions.</p>
                    <p>When someone asks "What's the best product?", AI doesn't give a list of links. It gives a specific recommendation.</p>
                    <p className="text-white font-medium pt-2 border-l-2 border-blue-500 pl-4">
                        If your brand isn’t trusted by AI, you don’t get recommended — even if your product is great.
                    </p>
                </div>
            </div>

        </div>
      </div>
    </section>
  );
};
