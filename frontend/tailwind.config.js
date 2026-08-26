/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        slate: {
          ground: '#12161C', // deep slate ground
          panel: '#1A2029',  // panel
          hairline: '#2A3341', // hairline
        },
        primary: {
          DEFAULT: '#E4E8EE', // primary text
          muted: '#7D8899',   // muted
        },
        accent: {
          cyan: '#4FD1C5', // active/running state only
        },
        semantic: {
          error: '#E0685A', // errors
          amber: '#F59E0B', // repair step (added reasonable amber)
        }
      },
      fontFamily: {
        sans: ['Inter', 'sans-serif'], // human content
        mono: ['"IBM Plex Mono"', 'monospace'], // machine content
      },
      keyframes: {
        'fade-slide-in': {
          '0%': { opacity: '0', transform: 'translateY(-4px)' },
          '100%': { opacity: '1', transform: 'translateY(0)' },
        },
        'draw-down': {
          '0%': { height: '0' },
          '100%': { height: '100%' },
        }
      },
      animation: {
        'fade-slide-in': 'fade-slide-in 120ms ease-out forwards',
        'draw-down': 'draw-down 300ms ease-out forwards',
      }
    },
  },
  plugins: [],
}
