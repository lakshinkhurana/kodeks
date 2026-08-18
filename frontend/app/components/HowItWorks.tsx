"use client";

import { motion } from "framer-motion";
import { GitPullRequest, Database, Brain, MessageSquare, ArrowRight } from "lucide-react";

const steps = [
  {
    icon: GitPullRequest,
    title: "PR arrives",
    description: "Webhook triggers when a pull request is opened or updated.",
  },
  {
    icon: Database,
    title: "Fetch context",
    description: "Retrieve changed files, function call graphs, and relevant code.",
  },
  {
    icon: Brain,
    title: "AI analysis",
    description: "LLM reviews the diff with full repository context.",
  },
  {
    icon: MessageSquare,
    title: "Post comments",
    description: "Inline review comments appear directly on the PR.",
  },
];

export default function HowItWorks() {
  return (
    <section id="how-it-works" className="py-[var(--section-py)] px-6 border-t border-[var(--border-subtle)]">
      <div className="max-w-[var(--container-max)] mx-auto">
        <motion.div
          initial={{ opacity: 0, y: 20 }}
          whileInView={{ opacity: 1, y: 0 }}
          viewport={{ once: true }}
          transition={{ duration: 0.5 }}
          className="text-center mb-16"
        >
          <h2 className="text-3xl sm:text-4xl font-bold tracking-tight mb-4">
            How it works
          </h2>
          <p className="text-lg text-[var(--text-secondary)]">
            From PR to review in seconds.
          </p>
        </motion.div>

        <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-6">
          {steps.map((step, i) => (
            <motion.div
              key={step.title}
              initial={{ opacity: 0, y: 20 }}
              whileInView={{ opacity: 1, y: 0 }}
              viewport={{ once: true }}
              transition={{ duration: 0.5, delay: i * 0.1 }}
              className="relative"
            >
              <div className="p-6 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] h-full">
                <div className="w-10 h-10 rounded-md bg-[var(--bg-surface)] border border-[var(--border-subtle)] flex items-center justify-center mb-4">
                  <step.icon size={20} className="text-[var(--text-secondary)]" />
                </div>
                <div className="text-sm font-medium text-[var(--text-primary)] mb-2">
                  {step.title}
                </div>
                <p className="text-sm text-[var(--text-secondary)] leading-relaxed">
                  {step.description}
                </p>
              </div>
              {i < steps.length - 1 && (
                <ArrowRight className="hidden lg:block absolute -right-3 top-1/2 -translate-y-1/2 text-[var(--border-default)]" size={16} />
              )}
            </motion.div>
          ))}
        </div>
      </div>
    </section>
  );
}