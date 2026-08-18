# Frontend Redesign Plan: Codin-Cool

## Phase 1: Inspection Results

**Current Stack:**
- Next.js 14+ with App Router
- Tailwind CSS v4 (via PostCSS)
- Framer Motion for animations
- Lucide React for icons

**Current Page Structure:**
- Single `page.tsx` with all components inline (~450 lines)
- Theme toggle with light/dark modes
- Animated dot grid background
- Glassmorphism cards with blur effects
- Simple navbar with 3 links

**Existing Functionality to Preserve:**
- Theme toggle functionality (will migrate to dark-only for premium aesthetic)
- All external links (GitHub, etc.)
- Responsive layout

---

## Phase 2: Design System

### Color Palette
```css
--bg-primary: #080808      /* page background */
--bg-elevated: #0F0F0F     /* cards, nav */
--bg-surface: #141414      /* code blocks, inputs */
--border-subtle: #1E1E1E   /* borders */
--border-active: #2A2A2A   /* hover states */
--text-primary: #F5F5F5    /* headings, primary */
--text-secondary: #888888  /* body, muted */
--text-tertiary: #555555   /* placeholders */
--accent: #E8E8E8          /* primary actions (monochrome) */
--accent-hover: #FFFFFF    /* hover */
--code-green: #10B981      /* additions, success */
--code-red: #EF4444        /* deletions, errors */
--code-yellow: #F59E0B     /* warnings */
--code-blue: #3B82F6       /* links, info */
```

### Typography
- Headings: Inter (existing) - bold, tight tracking
- Body: Inter - normal weight
- Code: JetBrains Mono (via Google Fonts)

### Spacing
- Base unit: 4px
- Sections: 120px vertical padding
- Card padding: 24px
- Grid gaps: 16px

### Effects
- No glassmorphism
- No shadows
- No blur effects
- Subtle 1px borders only
- Minimal transitions (150ms ease)

---

## Phase 3: Component Architecture

### New File Structure
```
app/
├── layout.tsx          → Add fonts, remove theme logic
├── globals.css         → Design system CSS variables
├── page.tsx            → Landing page only
└── components/
    ├── Navbar.tsx      → Sticky nav with logo, links, CTA
    ├── Hero.tsx        → Main hero with product preview
    ├── ProductPreview.tsx → Interactive PR review mock
    ├── Problem.tsx     → "Traditional AI vs Context-aware"
    ├── HowItWorks.tsx  → 5-step workflow
    ├── Architecture.tsx → Repository context visualization
    ├── Features.tsx    → Feature grid
    ├── ReviewExample.tsx → Realistic PR review demo
    ├── CTASection.tsx  → Final call-to-action
    └── Footer.tsx      → Links and branding
```

---

## Phase 4: Page Sections (in order)

1. **Navbar** - Logo left, nav center, GitHub CTA right, subtle bottom border
2. **Hero** - Value prop + interactive product preview (scrollable code review mock)
3. **Problem** - Two-column: what AI usually sees vs what Codin-Cool sees
4. **How It Works** - Horizontal flow diagram: PR → Context → Analysis → Comments
5. **Architecture** - Visual of function call graph, file relationships
6. **Review Example** - Realistic GitHub PR comment mock with code diff
7. **Features** - 6 feature cards in 3x2 grid
8. **CTA** - "Give your PRs a better reviewer" + GitHub install button
9. **Footer** - GitHub link, minimal

---

## Phase 5: Responsive Behavior

- **Desktop (>1024px)**: Full layout, 3-column grids
- **Tablet (768-1024px)**: 2-column grids, smaller typography
- **Mobile (<768px)**: Single column, hamburger nav, horizontally scrollable code blocks

---

## Implementation Order

1. `globals.css` - Design system variables
2. `layout.tsx` - Font setup (JetBrains Mono)
3. `Navbar.tsx` - Clean, minimal navigation
4. `Hero.tsx` + `ProductPreview.tsx` - Core visual
5. `Problem.tsx` - Context comparison
6. `HowItWorks.tsx` - Workflow visualization
7. `Architecture.tsx` - Code graph mockup
8. `ReviewExample.tsx` - Realistic PR comments
9. `Features.tsx` - Feature grid
10. `CTASection.tsx` + `Footer.tsx` - Close page
11. `page.tsx` - Assemble all components
12. Test responsive behavior

---

## Key Design Principles

- **Dark-first**: #080808 background, never fully black
- **Monochrome + 1 accent**: Mostly grayscale, accent for CTAs only
- **Code-native**: Use actual code styling for product visuals
- **Minimal borders**: 1px lines, no shadows, no blur
- **No fluff**: No gradients, no particles, no stock art
- **Professional**: Looks like a real developer tool, not a marketing site