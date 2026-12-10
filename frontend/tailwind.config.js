/** @type {import('tailwindcss').Config} */
const tw = require("tailwindcss/colors");
const plugin = require("tailwindcss/plugin");

// ── Light / dark theme ──────────────────────────────────────────────────────
// The site was built dark-first with literal classes (text-white, text-slate-400,
// bg-slate-950/80, border-white/10 …). Rather than rewrite every component, each
// palette used for surfaces and text is routed through a CSS variable. Dark is
// the default; `html.light` swaps the variables, so every existing class —
// opacity modifiers, hover states and gradients included — follows the theme.
// Wrap anything that must keep its dark-theme colours (white text on a gradient
// button, a logo on a white plate) in `.theme-fixed`.
const SHADES = ["50", "100", "200", "300", "400", "500", "600", "700", "800", "900", "950"];
const ACCENTS = [
  "red", "orange", "amber", "yellow", "lime", "green", "emerald", "teal", "cyan",
  "sky", "blue", "indigo", "violet", "purple", "fuchsia", "pink", "rose",
];

// Which colour a shade shows in the light theme.
// Slate flips: the deepest background becomes the page, raised surfaces go
// white, and light text turns dark.
const SLATE_LIGHT = {
  50: tw.slate[950], 100: tw.slate[900], 200: tw.slate[800], 300: tw.slate[700],
  400: tw.slate[600], 500: tw.slate[500], 600: tw.slate[400], 700: tw.slate[300],
  800: tw.slate[200], 900: "#ffffff", 950: tw.slate[50],
};
// Accents keep their mid tones; pale text shades darken to stay readable on a
// light page, and the near-black tints lighten.
const ACCENT_LIGHT = {
  50: "900", 100: "800", 200: "800", 300: "700", 400: "600", 500: "500",
  600: "600", 700: "700", 800: "200", 900: "100", 950: "50",
};
const TOKENS = {
  page: { dark: "#030712", light: tw.slate[50] },
  panel: { dark: "#0b1120", light: "#ffffff" },
  white: { dark: "#ffffff", light: tw.slate[900] },
};

const rgb = (hex) => {
  const n = parseInt(hex.slice(1), 16);
  return `${(n >> 16) & 255} ${(n >> 8) & 255} ${n & 255}`;
};
const ref = (name) => `rgb(var(--c-${name}) / <alpha-value>)`;

const themeColors = {};
const darkVars = {};
const lightVars = {};
for (const [name, { dark, light }] of Object.entries(TOKENS)) {
  themeColors[name] = ref(name);
  darkVars[`--c-${name}`] = rgb(dark);
  lightVars[`--c-${name}`] = rgb(light);
}
for (const family of ["slate", ...ACCENTS]) {
  themeColors[family] = {};
  for (const shade of SHADES) {
    const name = `${family}-${shade}`;
    themeColors[family][shade] = ref(name);
    darkVars[`--c-${name}`] = rgb(tw[family][shade]);
    lightVars[`--c-${name}`] = rgb(
      family === "slate" ? SLATE_LIGHT[shade] : tw[family][ACCENT_LIGHT[shade]],
    );
  }
}

const themePlugin = plugin(({ addBase }) => {
  addBase({
    ":root, .theme-fixed": darkVars,
    "html.light": lightVars,
  });
});

module.exports = {
    darkMode: ["class"],
    content: [
    "./src/**/*.{js,jsx,ts,tsx}",
    "./public/index.html"
  ],
  theme: {
  	extend: {
  		borderRadius: {
  			lg: 'var(--radius)',
  			md: 'calc(var(--radius) - 2px)',
  			sm: 'calc(var(--radius) - 4px)'
  		},
  		colors: {
  			...themeColors,
  			background: 'hsl(var(--background))',
  			foreground: 'hsl(var(--foreground))',
  			card: {
  				DEFAULT: 'hsl(var(--card))',
  				foreground: 'hsl(var(--card-foreground))'
  			},
  			popover: {
  				DEFAULT: 'hsl(var(--popover))',
  				foreground: 'hsl(var(--popover-foreground))'
  			},
  			primary: {
  				DEFAULT: 'hsl(var(--primary))',
  				foreground: 'hsl(var(--primary-foreground))'
  			},
  			secondary: {
  				DEFAULT: 'hsl(var(--secondary))',
  				foreground: 'hsl(var(--secondary-foreground))'
  			},
  			muted: {
  				DEFAULT: 'hsl(var(--muted))',
  				foreground: 'hsl(var(--muted-foreground))'
  			},
  			accent: {
  				DEFAULT: 'hsl(var(--accent))',
  				foreground: 'hsl(var(--accent-foreground))'
  			},
  			destructive: {
  				DEFAULT: 'hsl(var(--destructive))',
  				foreground: 'hsl(var(--destructive-foreground))'
  			},
  			border: 'hsl(var(--border))',
  			input: 'hsl(var(--input))',
  			ring: 'hsl(var(--ring))',
  			chart: {
  				'1': 'hsl(var(--chart-1))',
  				'2': 'hsl(var(--chart-2))',
  				'3': 'hsl(var(--chart-3))',
  				'4': 'hsl(var(--chart-4))',
  				'5': 'hsl(var(--chart-5))'
  			}
  		},
  		keyframes: {
  			'accordion-down': {
  				from: {
  					height: '0'
  				},
  				to: {
  					height: 'var(--radix-accordion-content-height)'
  				}
  			},
  			'accordion-up': {
  				from: {
  					height: 'var(--radix-accordion-content-height)'
  				},
  				to: {
  					height: '0'
  				}
  			}
  		},
  		animation: {
  			'accordion-down': 'accordion-down 0.2s ease-out',
  			'accordion-up': 'accordion-up 0.2s ease-out'
  		}
  	}
  },
  plugins: [require("tailwindcss-animate"), themePlugin],
};