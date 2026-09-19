/** @type {import('tailwindcss').Config} */
export default {
  darkMode: "class",
  content: [
    "./app/**/*.{js,ts,jsx,tsx,mdx}",
    "./components/**/*.{js,ts,jsx,tsx,mdx}",
    "./lib/**/*.{js,ts,jsx,tsx,mdx}",
    "./hooks/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        "background": "#08090d",
        "surface": "#0c0e14",
        "surface-dim": "#08090d",
        "surface-container-lowest": "#06070a",
        "surface-container-low": "#10121a",
        "surface-container": "#151821",
        "surface-container-high": "#1b202c",
        "surface-container-highest": "#242938",
        "primary": "#ffffff",
        "primary-fixed": "#d4ff00",
        "primary-container": "#d4ff00",
        "on-primary-fixed": "#121700",
        "on-primary": "#121700",
        "secondary": "#aeb7c7",
        "secondary-fixed": "#cfd6e4",
        "secondary-fixed-dim": "#8f99ab",
        "secondary-container": "#2c3342",
        "on-surface": "#e5e7eb",
        "on-surface-variant": "#9ca3af",
        "outline": "#4b5563",
        "outline-variant": "#222736",
        "error": "#ff5252",
        "error-container": "#450a0a"
      },
      fontFamily: {
        "display-xl": ["Syne", "sans-serif"],
        "headline-lg": ["Syne", "sans-serif"],
        "headline-md": ["Syne", "sans-serif"],
        "body-lg": ["Geist", "sans-serif"],
        "body-md": ["Geist", "sans-serif"],
        "label-code": ["'JetBrains Mono'", "monospace"],
        "label-meta": ["'JetBrains Mono'", "monospace"]
      },
      spacing: {
        "gutter": "1.25rem",
        "gutter-desktop": "3.5rem",
        "space-xs": "0.25rem",
        "space-sm": "0.5rem",
        "space-md": "1rem",
        "space-lg": "2rem",
        "space-xl": "4rem",
        "space-2xl": "8rem"
      }
    }
  },
  plugins: [],
}
