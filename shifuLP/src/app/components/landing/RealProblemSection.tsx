import { motion } from "motion/react";
import { HelpCircle, MessageCircle } from "lucide-react";

export function RealProblemSection() {
  return (
    <section className="py-24 bg-[#0a0f1c] text-white overflow-hidden">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 grid lg:grid-cols-2 gap-16 items-center">
        <div className="order-2 lg:order-1">
            <h2 className="text-3xl md:text-5xl font-serif mb-6 leading-tight">Most brands are flying blind in the AI era.</h2>
            <ul className="space-y-4 text-gray-400 text-lg">
                <li className="flex items-start gap-3">
                    <div className="w-1.5 h-1.5 bg-red-500 rounded-full mt-2.5 shrink-0" />
                    You don’t control AI answers
                </li>
                <li className="flex items-start gap-3">
                    <div className="w-1.5 h-1.5 bg-red-500 rounded-full mt-2.5 shrink-0" />
                    You don’t know what training signals matter
                </li>
                <li className="flex items-start gap-3">
                    <div className="w-1.5 h-1.5 bg-red-500 rounded-full mt-2.5 shrink-0" />
                    You don’t know why competitors get recommended
                </li>
                <li className="flex items-start gap-3">
                    <div className="w-1.5 h-1.5 bg-red-500 rounded-full mt-2.5 shrink-0" />
                    You only see sales after the damage is done
                </li>
            </ul>
            <p className="mt-8 text-xl font-medium text-white italic border-l-4 border-red-500 pl-4">
                By the time numbers move, AI opinions are already formed.
            </p>
        </div>

        <div className="order-1 lg:order-2 relative h-[400px] w-full rounded-2xl overflow-hidden border border-white/10">
            {/* Blurred Background Image */}
            <div 
                className="absolute inset-0 bg-cover bg-center opacity-30 blur-sm"
                style={{ backgroundImage: 'url("https://images.unsplash.com/photo-1575388902449-6bca946ad549?crop=entropy&cs=tinysrgb&fit=max&fm=jpg&ixid=M3w3Nzg4Nzd8MHwxfHNlYXJjaHwxfHxhbmFseXRpY3MlMjBkYXNoYm9hcmQlMjBzY3JlZW4lMjBkYXJrJTIwbW9kZXxlbnwxfHx8fDE3NzA3MzE1MTR8MA&ixlib=rb-4.1.0&q=80&w=1080")' }}
            />
            
            {/* Overlay Elements */}
            <div className="absolute inset-0 flex items-center justify-center">
                <motion.div 
                    initial={{ opacity: 0, scale: 0.8 }}
                    whileInView={{ opacity: 1, scale: 1 }}
                    transition={{ delay: 0.2 }}
                    className="absolute top-1/4 left-1/4"
                >
                    <HelpCircle className="text-white/40 w-16 h-16" />
                </motion.div>
                <motion.div 
                    initial={{ opacity: 0, scale: 0.8 }}
                    whileInView={{ opacity: 1, scale: 1 }}
                    transition={{ delay: 0.4 }}
                    className="absolute bottom-1/3 right-1/4"
                >
                    <MessageCircle className="text-white/40 w-12 h-12" />
                </motion.div>
                
                <motion.div 
                    initial={{ opacity: 0, y: 20 }}
                    whileInView={{ opacity: 1, y: 0 }}
                    transition={{ delay: 0.6 }}
                    className="bg-black/60 backdrop-blur-md p-6 rounded-xl border border-white/10 text-center max-w-xs relative z-10"
                >
                    <div className="text-red-400 font-bold text-lg mb-1">Why didn’t we get recommended?</div>
                    <div className="text-gray-400 text-sm">Traffic down 40% from organic search</div>
                </motion.div>
            </div>
        </div>
      </div>
    </section>
  );
}
