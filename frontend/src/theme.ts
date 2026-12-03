/* Perennia — clean terminal palette (logo cyan accent) */

/* Backgrounds — neutral dark grays */
export const BG      = '#0a0c10';
export const SURFACE = '#12151c';
export const PANEL   = '#181c24';
export const BORDER  = '#2a2e38';
export const BORDER2 = '#363b48';
export const MUTED   = '#0e1016';

/* Text — higher contrast */
export const WHITE   = '#e8ecf4';
export const GRAY    = '#9aa3b8';
export const DIM     = '#5c6478';

/* Brand accent — logo cyan #00e5ff */
export const ACCENT      = '#00e5ff';
export const ACCENT_DIM  = '#0a2e38';
export const ACCENT_BG   = 'rgba(0,229,255,0.12)';

/* Positive / Buy */
export const GREEN       = '#00d492';
export const GREEN_DIM   = '#0a3324';
export const GREEN_BG    = 'rgba(0,212,146,0.12)';

/* Negative / Sell */
export const RED         = '#ff5068';
export const RED_DIM     = '#3a1018';
export const RED_BG      = 'rgba(255,80,104,0.12)';

/* Accent palette */
export const HIGHLIGHT   = '#4dd8f0';
export const CYAN        = '#00e5ff';
export const PURPLE      = '#9d99ff';
export const BLUE        = '#00c8e0';

/* Warm accent palette */
export const ORANGE      = '#f5a623';
export const YELLOW      = '#f0c000';
export const AMBER       = '#e08a00';

/* Typography */
export const MONO = "'JetBrains Mono', 'SFMono-Regular', 'Menlo', monospace";
export const SANS = "'Outfit', system-ui, sans-serif";

// Aevra's devnet workspace.
const darkDesk = {
  '--desk-paper': '#0b0b0c', '--desk-panel': '#151516', '--desk-inset': '#232325',
  '--desk-ink': '#f5f5f4', '--desk-muted': '#aaa9ad', '--desk-line': '#303033',
  '--desk-accent': '#f4f4f2', '--desk-wash': '#313133', '--desk-chart': '#c9cbd0',
  '--desk-gain': '#58de82', '--desk-loss': '#ff797d',
} as const;

export const deskThemes = {
  dark: darkDesk,
  light: {
    '--desk-paper': '#f4f5f6', '--desk-panel': '#ffffff', '--desk-inset': '#f0f1f3',
    '--desk-ink': '#191c20', '--desk-muted': '#575f69', '--desk-line': '#d8dce1',
    '--desk-accent': '#20262d', '--desk-wash': '#e3e7eb', '--desk-chart': '#47576a',
    '--desk-gain': '#137144', '--desk-loss': '#b63346',
  },
} as const;
