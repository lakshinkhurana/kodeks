"use client";

import { Code2 } from "lucide-react";

const GithubIcon = ({ size = 18 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor">
    <path d="M12 2C6.477 2 2 6.477 2 12c0 4.418 2.865 8.166 6.839 9.489.5.092.682-.217.682-.482 0-.237-.009-.868-.013-1.703-2.782.604-3.369-1.342-3.369-1.342-.454-1.154-1.11-1.462-1.11-1.462-.908-.62.069-.608.069-.608 1.003.07 1.531 1.03 1.531 1.03.892 1.529 2.341 1.087 2.91.832.092-.647.35-1.088.636-1.338-2.22-.253-4.555-1.11-4.555-4.943 0-1.091.39-1.984 1.029-2.683-.103-.253-.446-1.27.098-2.647 0 0 .84-.269 2.75 1.025A9.578 9.578 0 0 1 12 6.836a9.59 9.59 0 0 1 2.504.337c1.909-1.294 2.747-1.025 2.747-1.025.546 1.377.203 2.394.1 2.647.64.699 1.028 1.592 1.028 2.683 0 3.842-2.339 4.687-4.566 4.935.359.309.678.919.678 1.852 0 1.336-.012 2.415-.012 2.743 0 .267.18.578.688.48C19.138 20.163 22 16.418 22 12c0-5.523-4.477-10-10-10z" />
  </svg>
);

export default function Navbar() {
  return (
    <nav className="fixed top-0 left-0 right-0 z-50 bg-[var(--bg-primary)]/80 backdrop-blur-sm border-b border-[var(--border-subtle)]">
      <div className="max-w-[var(--container-max)] mx-auto px-6 h-16 flex items-center justify-between">
        {/* Logo */}
        <a href="/" className="flex items-center gap-2.5 hover:opacity-80 transition-opacity">
          <div className="w-8 h-8 rounded-md bg-[var(--text-primary)] flex items-center justify-center">
            <Code2 size={18} className="text-[var(--bg-primary)]" />
          </div>
          <span className="font-semibold text-[15px] tracking-tight">codin-cool</span>
        </a>

        {/* Navigation */}
        <div className="hidden md:flex items-center gap-8">
          <a href="#problem" className="text-[13px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] transition-colors">Problem</a>
          <a href="#how-it-works" className="text-[13px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] transition-colors">How it works</a>
          <a href="#features" className="text-[13px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] transition-colors">Features</a>
          <a href="#example" className="text-[13px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] transition-colors">Example</a>
        </div>

        {/* CTA */}
        <a
          href="https://github.com/apps/codin-cool"
          target="_blank"
          rel="noopener noreferrer"
          className="flex items-center gap-2 bg-[var(--text-primary)] text-[var(--bg-primary)] text-[13px] font-medium px-4 py-2 rounded-md hover:bg-[var(--accent-muted)] transition-colors"
        >
          <GithubIcon size={14} />
          <span>Install</span>
        </a>
      </div>
    </nav>
  );
}