export default {
  darkMode: ["class"],
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        sans: ["IBM Plex Sans", "system-ui", "-apple-system", "sans-serif"],
        mono: ["IBM Plex Mono", "ui-monospace", "SFMono-Regular", "monospace"],
      },
      colors: {
        background: "var(--surface-page)",
        foreground: "var(--text-primary)",
        surface: {
          deep: "var(--surface-deep)",
          page: "var(--surface-page)",
          card: "var(--surface-card)",
          raised: "var(--surface-raised)",
        },
        ink: {
          primary: "var(--text-primary)",
          secondary: "var(--text-secondary)",
          muted: "var(--text-muted)",
        },
        signal: {
          accent: "var(--accent)",
          positive: "var(--positive)",
          negative: "var(--negative)",
        },
        card: {
          DEFAULT: "var(--surface-card)",
          foreground: "var(--text-primary)",
        },
        primary: {
          DEFAULT: "var(--text-primary)",
          foreground: "var(--surface-page)",
        },
        secondary: {
          DEFAULT: "var(--surface-raised)",
          foreground: "var(--text-primary)",
        },
        muted: {
          DEFAULT: "var(--surface-raised)",
          foreground: "var(--text-muted)",
        },
        accent: {
          DEFAULT: "var(--surface-raised)",
          foreground: "var(--text-primary)",
        },
        destructive: {
          DEFAULT: "var(--negative)",
          foreground: "var(--text-primary)",
        },
        border: "var(--hairline)",
        input: "var(--hairline-strong)",
        ring: "var(--accent)",
      },
      transitionTimingFunction: {
        desk: "cubic-bezier(0.22, 1, 0.36, 1)",
      },
      borderRadius: {
        panel: "16px",
        card: "14px",
        control: "8px",
        tag: "6px",
      },
    },
  },
  plugins: [],
};
