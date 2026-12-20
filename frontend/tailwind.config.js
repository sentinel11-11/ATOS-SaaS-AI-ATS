export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        bg0: '#051524',
        bg1: '#0a2133',
        p1: 'rgba(16,29,50,0.72)',
        p2: 'rgba(10,20,35,0.88)',
        line: 'rgba(122,163,220,0.16)',
        line2: 'rgba(122,163,220,0.30)',
        acc: '#19e3d4',
        acc2: '#42e3d6',
        muted: '#abc1d3',
        dim: '#8eabc2',
        ok: '#34d399',
        warn: '#ffc857',
        bad: '#ff6476',
        cy: '#53c8ef',
      },
      fontFamily: {
        sans: ['Onest', 'Arial', 'sans-serif'],
      },
    },
  },
  plugins: [],
}
