import React from 'react';
import { motion } from 'motion/react';
import clsx from 'clsx';

const words = [
    { text: "Trusted", type: "green", size: "lg", x: 20, y: 30 },
    { text: "Marketing-heavy", type: "red", size: "xl", x: 50, y: 50 },
    { text: "Expensive", type: "neutral", size: "md", x: 70, y: 20 },
    { text: "Safe", type: "green", size: "md", x: 30, y: 70 },
    { text: "Innovative", type: "green", size: "lg", x: 80, y: 80 },
    { text: "Unclear ingredients", type: "red", size: "lg", x: 20, y: 80 },
    { text: "Popular", type: "neutral", size: "sm", x: 40, y: 40 },
    { text: "Aggressive", type: "red", size: "md", x: 60, y: 60 },
    { text: "Reliable", type: "green", size: "md", x: 85, y: 35 },
];

export const FeatureCloud = () => {
  return (
    <section className="py-24 bg-slate-900 border-t border-slate-800">
      <div className="max-w-7xl mx-auto px-6 grid lg:grid-cols-2 gap-16 items-center">
        
        <div className="space-y-8">
            <h2 className="text-3xl md:text-4xl font-serif text-white">
                Semantic Association Cloud <br/>
                <span className="text-slate-400">What words define your brand — in AI’s mind?</span>
            </h2>
            
            <p className="text-lg text-slate-300 leading-relaxed">
                We extract the adjectives and concepts AI repeatedly associates with you.
                Seeing "Trusted" and "Safe" in green tells one story. Seeing "Marketing-heavy" in red tells another.
            </p>
            
            <ul className="space-y-3">
                <li className="flex items-center gap-3">
                    <div className="w-3 h-3 rounded-full bg-green-500 shadow-[0_0_10px_rgba(34,197,94,0.5)]" />
                    <span className="text-slate-300">Green = Strengths (Reinforce these)</span>
                </li>
                <li className="flex items-center gap-3">
                    <div className="w-3 h-3 rounded-full bg-red-500 shadow-[0_0_10px_rgba(239,68,68,0.5)]" />
                    <span className="text-slate-300">Red = Friction (Fix these)</span>
                </li>
                <li className="flex items-center gap-3">
                    <div className="w-3 h-3 rounded-full bg-slate-500" />
                    <span className="text-slate-500">Grey = Neutral</span>
                </li>
            </ul>
        </div>

        <div className="h-[500px] w-full relative bg-slate-950 rounded-3xl overflow-hidden border border-slate-800">
            <div className="absolute inset-0 bg-[radial-gradient(circle_at_center,_var(--tw-gradient-stops))] from-slate-900 via-slate-950 to-slate-950" />
            
            {words.map((word, i) => (
                <motion.div
                    key={i}
                    className={clsx(
                        "absolute font-medium px-4 py-2 rounded-full backdrop-blur-md border cursor-default select-none transition-shadow duration-300 hover:scale-110",
                        word.type === "green" && "text-green-400 border-green-500/20 bg-green-900/10 shadow-[0_0_15px_rgba(34,197,94,0.1)] hover:shadow-[0_0_25px_rgba(34,197,94,0.3)]",
                        word.type === "red" && "text-red-400 border-red-500/20 bg-red-900/10 shadow-[0_0_15px_rgba(239,68,68,0.1)] hover:shadow-[0_0_25px_rgba(239,68,68,0.3)] animate-pulse",
                        word.type === "neutral" && "text-slate-400 border-slate-700 bg-slate-800/30",
                        word.size === "xl" ? "text-3xl z-30" : word.size === "lg" ? "text-2xl z-20" : "text-base z-10"
                    )}
                    style={{ left: `${word.x}%`, top: `${word.y}%` }}
                    animate={{
                        y: [0, -10, 0],
                        x: [0, 5, 0],
                    }}
                    transition={{
                        duration: 4 + Math.random() * 2,
                        repeat: Infinity,
                        ease: "easeInOut",
                        delay: Math.random() * 2,
                    }}
                >
                    {word.text}
                </motion.div>
            ))}
        </div>

      </div>
    </section>
  );
};
