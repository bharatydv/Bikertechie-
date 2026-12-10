import { useCallback, useEffect, useState } from 'react';

// The class is first set by the inline script in public/index.html, before
// React renders, so a visitor who chose light never sees a dark flash.
export const THEME_KEY = 'bt_theme';
const THEME_COLOR = { dark: '#030712', light: '#f8fafc' };

const current = () =>
  document.documentElement.classList.contains('light') ? 'light' : 'dark';

export const useTheme = () => {
  const [theme, setTheme] = useState(current);

  useEffect(() => {
    document.documentElement.classList.toggle('light', theme === 'light');
    document
      .querySelector('meta[name="theme-color"]')
      ?.setAttribute('content', THEME_COLOR[theme]);
    try {
      window.localStorage.setItem(THEME_KEY, theme);
    } catch (e) {
      /* storage blocked — the choice lasts for this page view only */
    }
  }, [theme]);

  const toggle = useCallback(
    () => setTheme((t) => (t === 'light' ? 'dark' : 'light')),
    [],
  );

  return [theme, toggle];
};
