import { motion } from "motion/react";

const words = [
    { text: "Trusted", color: "text-green-400", x: "10%", y: "20%", size: "text-2xl" },
    { text: "Safe", color: "text-green-400", x: "70%", y: "15%", size: "text-3xl" },
    { text: "Marketing-heavy", color: "text-red-400", x: "40%", y: "40%", size: "text-xl" },
    { text: "Expensive", color: "text-red-400", x: "80%", y: "60%", size: "text-lg" },
    { text: "Innovative", color: "text-gray-400", x: "20%", y: "70%", size: "text-2xl" },
    { text: "Reliable", color: "text-green-400", x: "50%", y: "80%", size: "text-xl" },
    { text: "Complex", color: "text-red-400", x: "15%", y: "40%", size: "text-lg" },
    { text: "Standard", color: "text-gray-400", x: "60%", y: "30%", size: "text-sm" },
];

export function FeatureAssociationCloud() {
  return (
    <section className="py-24 bg-[#0a0f1c] text-white overflow-hidden">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 grid lg:grid-cols-2 gap-16 items-center">
        <div className="order-1">
            <div className="text-blue-500 font-bold uppercase tracking-wider text-sm mb-4">Feature 02</div>
            <h2 className="text-3xl md:text-5xl font-serif mb-6">Semantic Association Cloud<br/>What words define your brand?</h2>
            <p className="text-lg text-gray-400 mb-8">
                We extract the adjectives and concepts AI repeatedly associates with you.
            </p>
            
            <div className="space-y-4">
                <div className="flex items-center gap-4">
                    <div className="w-3 h-3 rounded-full bg-green-400 shadow-[0_0_10px_rgba(74,222,128,0.5)]" />
                    <span className="text-gray-300">Green = Strengths (Trusted, Safe)</span>
                </div>
                <div className="flex items-center gap-4">
                    <div className="w-3 h-3 rounded-full bg-red-400 shadow-[0_0_10px_rgba(248,113,113,0.5)]" />
                    <span className="text-gray-300">Red = Friction (Marketing-heavy, Risky)</span>
                </div>
                <div className="flex items-center gap-4">
                    <div className="w-3 h-3 rounded-full bg-gray-400" />
                    <span className="text-gray-300">Grey = Neutral</span>
                </div>
            </div>
            
             <p className="mt-8 text-gray-400 italic font-medium">…tells a story no survey can.</p>
        </div>

        <div className="order-2 relative h-[400px] w-full bg-[#0f172a] rounded-2xl border border-white/10 p-4 overflow-hidden">
            {words.map((word, i) => (
                <motion.div
                    key={i}
                    className={`absolute ${word.color} ${word.size} font-bold cursor-default whitespace-nowrap`}
                    initial={{ opacity: 0, left: "50%", top: "50%" }}
                    whileInView={{ opacity: 1, left: word.x, top: word.y }}
                    transition={{ duration: 1, delay: i * 0.1 }}
                    animate={{ 
                        y: [0, -10, 0],
                        filter: word.color.includes("red") ? ["brightness(1)", "brightness(1.2)", "brightness(1)"] : "none"
                    }}
                    // @ts-ignore
                    transition={{ 
                        duration: 3 + Math.random() * 2, 
                        repeat: Infinity,
                        repeatType: "reverse",
                        delay: Math.random() * 2
                    }}
                >
                    {word.text}
                </motion.div>
            ))}
            
            {/* Background Grid Effect */}
            <div className="absolute inset-0 bg-[url('https://grainy-gradients.vercel.app/noise.svg')] opacity-20 pointer-events-none" />
        </div>
      </div>
    </section>
  );
}
