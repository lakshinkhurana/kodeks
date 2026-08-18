# Frontend Landing Page Plan: "Glass & Light" (iOS 26 Inspired)

## Context
This project currently lacks a frontend. The goal is to build a modern, high-end landing page from scratch. The aesthetic is "liquid glass / glassmorphism" without gradients, aiming for an ultra-clean, minimalist feel inspired by future iOS concepts (iOS 26). The user experience must be instantaneous—no visible rendering or buffering, just immediate fluidity.

## Design System

### 1. Palette (Clean, Gradient-Free)
Since gradients are explicitly forbidden, we rely on pure colors, solid translucency, and precise shadows to create depth.

- **Background (Base):** `#FAFAFC` (iOS ultra-light gray, almost white)
- **Glass Panel (Surface):** `rgba(255, 255, 255, 0.4)` (Pure white, highly translucent)
- **Glass Panel (Dark Mode Alternative):** `rgba(28, 28, 30, 0.5)`
- **Text (Primary):** `#1D1D1F` (Apple standard deep gray/black)
- **Text (Secondary):** `#86868B`
- **Accent/Action:** `#0071E3` (A punchy, solid blue—no gradient)
- **Border/Frosting Edge:** `rgba(255, 255, 255, 0.5)` (creates the physical "cut glass" edge)

### 2. Typography
A highly legible, variable geometry sans-serif stack.
- **Display:** `Inter`, `-apple-system`, `SF Pro Display` (Tracking: tight on display sizes, negative kerning for modern feel)
- **Body:** `-apple-system`, `SF Pro Text` (Tracking: normal)
- **Hierarchy:**
  - Hero Header: 4rem (64px), Weight: 700, tight tracking.
  - Subheader: 1.5rem (24px), Weight: 400, color: Secondary.
  - Body: 1.125rem (18px), Weight: 400.

### 3. The "Liquid Glass" Mechanic (Signature Concept)
Instead of CSS gradients to fake depth, we will use actual backdrop-filters over abstract, softly blurred, solid-color shapes placed *behind* the page content.
- The glass components themselves have NO gradient. They are solid translucent white: `backdrop-filter: blur(40px) saturate(180%); background-color: rgba(255, 255, 255, 0.4);`
- Smooth, pure, solid 1px inner borders simulate the bevel of cut glass.
- **Immediate Rendering:** UI components will be statically generated or hardcoded HTML/CSS structure that paints instantly on DOM load. High-quality SVGs rather than heavy images.

---

## Component Breakdown

### 1. `Navigation` (The Dynamic Island Menu)
- **Location:** Floating top-center, avoiding the screen edges.
- **Style:** A pill-shaped glass container.
- **Interaction:** Smooth physics on scroll (shrinks slightly when scrolling down).
- **Sub-components:** Logo mark, subtle text links, minimal solid-color CTA button.

### 2. `Hero` (The Hook)
- **Layout:** Centered, expansive whitespace.
- **Visual:** A large, crisp typography lockup centered over an abstract, slow-moving blurred shape (liquid feel).
- **Style:** Extreme minimalism. A single, solid bold CTA button ("Get Started"). No unnecessary borders or illustrations.

### 3. `FeatureCards` (The Value Prop)
- **Layout:** An asymmetrical grid (e.g., Apple's bento box style).
- **Style:** Large glass panes sitting over the background.
- **Content:** Each pane houses one crisp SVG icon, a short headline, and 2 lines of text.
- **Interaction:** Micro-scale on hover (scale 1.02), physics-based spring feel.

### 4. `SectionDivider` (The Flow)
- No horizontal lines. We use generous whitespace (minimum `160px` vertical clearance between sections) to delineate content.

### 5. `Footer` (The Grounding)
- **Style:** A subtle blur bar at the absolute bottom, snapping to the edge. Very sparse—legal text and primary social links as icons.

---

## Tech Stack & Execution
- **Framework:** React + Next.js (Static Export) for immediate paint and zero jitter.
- **Styling:** Tailwind CSS (easier configuration for custom blurs and solid translucencies).
- **Motion:** Framer Motion (for physics-based, springy micro-interactions that feel native, not web).
- **Icons:** Lucide React (clean, consistent line weights).

## Verification
1. Ensure no gradient properties (`linear-gradient`, `radial-gradient`) exist in the final CSS.
2. Run Lighthouse to confirm First Contentful Paint is < 1s (ensures the "no buffering" rule).
3. Visual check on a high-res display to ensure the `backdrop-filter` creates the correct physical glass aesthetic without feeling muddy.