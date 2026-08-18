"use client";

import { motion } from "framer-motion";
import { GitPullRequest, Brain, Settings, Zap, Shield, Layers } from "lucide-react";

const features = [
  {
    icon: Brain,
    title: "Repository-aware review",
    description: "Understands your codebase's structure, patterns, and conventions before reviewing.",
  },
  {
    icon: Layers,
    title: "Function call graphs",
    description: "Traces relationships between functions to understand impact and dependencies.",
  },
  {
    icon: GitPullRequest,
    title: "GitHub native",
    description: "Installs as a GitHub App. Comments appear directly in your PRs.",
  },
  {
    icon: Zap,
    title: "Fast async processing",
    description: "Background workers process reviews in seconds without blocking your workflow.",
  },
  {
    icon: Settings,
    title: "Configurable behavior",
    description: "Adjust review depth, comment style, and focus areas to match your team.",
  },
  {
    icon: Shield,
    title: "Privacy first",
    description: "Code doesn't persist. Only identifiers and structure flow through the system.",
  },
];

export default function Features() {
  return (
    <section id="features" className="py-[var(--section-py)] px-6 border-t border-[var(--border-subtle)]">
      <div className="max-w-[var(--container-max)] mx-auto">
        <motion.div
          initial={{ opacity: 0, y: 20 }}
          whileInView={{ opacity: 1, y: 0 }}
          viewport={{ once: true }}
          transition={{ duration: 0.5 }}
          className="text-center mb-16"
        >
          <h2 className="text-3xl sm:text-4xl font-bold tracking-tight mb-4">
            Built for serious code review.
          </h2>
          <p className="text-lg text-[var(--text-secondary)]">
            Everything you need for automated, intelligent PR reviews.
          </p>
        </motion.div>

        <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-px bg-[var(--border-subtle)] rounded-lg overflow-hidden">
          {features.map((feature, i) => (
            <motion.div
              key={feature.title}
              initial={{ opacity: 0, y: 20 }}
              whileInView={{ opacity: 1, y: 0 }}
              viewport={{ once: true }}
              transition={{ duration: 0.5, delay: i * 0.05 }}
              className="p-6 bg-[var(--bg-elevated)]"
            >
              <div className="w-10 h-10 rounded-md bg-[var(--bg-surface)] border border-[var(--border-subtle)] flex items-center justify-center mb-4">
                <feature.icon size={20} className="text-[var(--text-secondary)]" />
              </div>
              <h3 className="text-[15px] font-medium mb-2">{feature.title}</h3>
              <p className="text-sm text-[var(--text-secondary)] leading-relaxed">
                {feature.description}
              </p>
            </motion.div>
          ))}
        </div>
      </div>
    </section>
  );
}