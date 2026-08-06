import type { Config } from 'tailwindcss'
import forms from '@tailwindcss/forms'

/**
 * JIHAD design tokens — Linear-inspired (see DESIGN_VISION.md §14, UI_REFERENCES.md).
 *
 * Visual language:
 *   • Backgrounds + elevation hierarchy from Linear's dark theme (#08090a → #28282c)
 *   • Inter Variable + IBM Plex Sans Arabic + JetBrains Mono (all free OFL)
 *   • Linear's typographic scale (15px regular, 18px large) and weights (510/590/680)
 *   • Cyan accent kept for JIHAD aerospace identity (telemetry / status / focus)
 */
export default {
  content: ['./index.html', './src/**/*.{vue,ts,tsx}'],
  darkMode: 'class',
  theme: {
    extend: {
      colors: {
        // Backgrounds — Linear elevation hierarchy (dark theme)
        // marketing / primary / panel / tint / surface / elevated / quaternary
        graphite: {
          DEFAULT: '#08090a', // Linear --color-bg-primary
          surface: '#1c1c1f', // Linear --color-bg-secondary
          elevated: '#232326', // Linear --color-bg-tertiary
          deeper: '#010102', // Linear --color-bg-marketing (deepest)
          panel: '#0f1011', // Linear --color-bg-panel (cards / wizard pages)
          tint: '#141516', // Linear --color-bg-tint (subtle hover bg)
          quaternary: '#28282c', // Linear --color-bg-quaternary (active / pressed)
        },
        // Accent — JIHAD cyan (kept; aerospace telemetry signal)
        accent: {
          DEFAULT: '#4FB8D6',
          dim: '#2A8BA3',
          glow: '#7AC9DF',
          tint: '#0F1F25', // Linear-style accent tint for chips / badges bg
        },
        success: {
          DEFAULT: '#27a644', // Linear --color-green
          dim: '#1F8A37',
        },
        warning: {
          DEFAULT: '#f0bf00', // Linear --color-yellow
          dim: '#A07535',
        },
        danger: {
          DEFAULT: '#eb5757', // Linear --color-red
          dim: '#B04848',
        },
        info: {
          DEFAULT: '#4ea7fc', // Linear --color-blue
          dim: '#2A75BB',
        },
        ember: {
          DEFAULT: '#fc7840', // Linear --color-orange (used for warm highlights)
          dim: '#B85522',
        },
        // Text scale — Linear text hierarchy
        text: {
          primary: '#f7f8f8', // Linear --color-text-primary
          secondary: '#c2c9d8', // lifted secondary contrast for dark telemetry surfaces
          tertiary: '#a8b0bd', // readable tertiary contrast for dense operator labels
          muted: '#8f98a6', // AA-safe quiet text on elevated dark cards
          inverse: '#08090a',
        },
        // Borders — Linear's three-step border scale
        line: {
          DEFAULT: '#23252a', // Linear --color-border-primary
          dim: '#1c1c1f', // softer panel divider
          strong: '#34343a', // Linear --color-border-secondary
          accent: '#4FB8D633',
        },
      },
      fontFamily: {
        // CSS variables switch Inter/Arabic stacks from html[dir].
        display: ['var(--font-display-sans)'],
        sans: ['var(--font-ui-sans)'],
        mono: [
          '"JetBrains Mono"',
          'ui-monospace',
          'SF Mono',
          'Menlo',
          'Consolas',
          'monospace',
        ],
      },
      // Linear-tuned font weights (signature: 510 medium, 590 semibold, 680 bold)
      // Standard 500/600/700 still available; these add the variable-axis equivalents.
      fontWeight: {
        light: '300',
        normal: '400',
        medium: '510',
        semibold: '590',
        bold: '680',
      },
      // Linear-style font sizes.  Existing xs/sm/md/lg are kept for compat,
      // but their values are nudged toward Linear's compact scale.
      // New aliases (micro/mini/tiny/regular/large) match Linear 1:1.
      fontSize: {
        micro: ['0.6875rem', { lineHeight: '1rem', letterSpacing: '-0.005em' }], // 11px
        mini: ['0.75rem', { lineHeight: '1rem', letterSpacing: '-0.006em' }], // 12px
        tiny: [
          '0.8125rem',
          { lineHeight: '1.125rem', letterSpacing: '-0.008em' },
        ], // 13px
        regular: [
          '0.9375rem',
          { lineHeight: '1.4375rem', letterSpacing: '-0.011em' },
        ], // 15px (Linear body)
        large: [
          '1.125rem',
          { lineHeight: '1.5rem', letterSpacing: '-0.013em' },
        ], // 18px (Linear large)
        // Legacy aliases retained for existing components — values now Linear-tight
        '3xs': ['0.6875rem', { lineHeight: '1rem', letterSpacing: '0.04em' }], // ALL CAPS labels
        '2xs': ['0.75rem', { lineHeight: '1rem', letterSpacing: '-0.006em' }],
        xs: [
          '0.8125rem',
          { lineHeight: '1.125rem', letterSpacing: '-0.008em' },
        ],
        sm: [
          '0.9375rem',
          { lineHeight: '1.4375rem', letterSpacing: '-0.011em' },
        ],
        md: ['1.125rem', { lineHeight: '1.5rem', letterSpacing: '-0.013em' }],
        lg: ['1.5rem', { lineHeight: '1.875rem', letterSpacing: '-0.018em' }],
        xl: ['2rem', { lineHeight: '2.25rem', letterSpacing: '-0.022em' }],
        '2xl': ['2.75rem', { lineHeight: '3rem', letterSpacing: '-0.022em' }],
        '3xl': ['4rem', { lineHeight: '4.25rem', letterSpacing: '-0.025em' }],
        '4xl': ['5.5rem', { lineHeight: '5.5rem', letterSpacing: '-0.03em' }],
      },
      letterSpacing: {
        // Linear's tracking scale
        tightest: '-0.022em',
        tighter: '-0.015em',
        tight: '-0.011em',
        snug: '-0.006em',
        normal: '0',
        wide: '0.04em',
      },
      spacing: {
        // 8pt grid extension
        '0.5': '0.125rem',
        '1.5': '0.375rem',
        '2.5': '0.625rem',
        '3.5': '0.875rem',
      },
      borderRadius: {
        // Linear uses tighter radii than typical: 6px panels, 8px cards, 12px modals.
        sm: '4px',
        DEFAULT: '6px',
        md: '8px',
        lg: '10px',
        xl: '14px',
        '2xl': '20px',
      },
      boxShadow: {
        // Linear-style soft elevation: 1px hairline + soft drop, no harsh blur.
        panel:
          '0 0 0 1px rgba(255,255,255,0.04), 0 1px 0 rgba(255,255,255,0.03) inset, 0 6px 22px rgba(0,0,0,0.45)',
        elevated:
          '0 0 0 1px rgba(255,255,255,0.05), 0 4px 12px rgba(0,0,0,0.40), 0 16px 40px rgba(0,0,0,0.45)',
        glow: '0 0 0 1px rgba(79,184,214,0.22), 0 0 18px rgba(79,184,214,0.14)',
        'glow-success':
          '0 0 0 1px rgba(39,166,68,0.22), 0 0 18px rgba(39,166,68,0.14)',
        'glow-warning':
          '0 0 0 1px rgba(240,191,0,0.22), 0 0 18px rgba(240,191,0,0.14)',
        'glow-danger':
          '0 0 0 1px rgba(235,87,87,0.22), 0 0 18px rgba(235,87,87,0.14)',
      },
      transitionTimingFunction: {
        // Cubic-bezier ease-out (DESIGN_VISION §2: 200-300ms ease-out)
        aerospace: 'cubic-bezier(0.16, 1, 0.3, 1)',
      },
      transitionDuration: {
        '250': '250ms',
      },
      keyframes: {
        'pulse-soft': {
          '0%, 100%': { opacity: '1' },
          '50%': { opacity: '0.55' },
        },
        'fade-in': {
          '0%': { opacity: '0', transform: 'translateY(2px)' },
          '100%': { opacity: '1', transform: 'translateY(0)' },
        },
      },
      animation: {
        'pulse-soft': 'pulse-soft 2s ease-in-out infinite',
        'fade-in': 'fade-in 250ms cubic-bezier(0.16, 1, 0.3, 1)',
      },
    },
  },
  plugins: [forms({ strategy: 'class' })],
} satisfies Config
