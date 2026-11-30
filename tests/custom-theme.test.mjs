import { test } from 'node:test';
import assert from 'node:assert/strict';
import { normalizeCustomTheme, customThemeVars, DEFAULT_CUSTOM_THEME } from '../static/custom-theme.js';

test('normalizeCustomTheme fills missing and invalid colors from the default', () => {
  assert.deepEqual(normalizeCustomTheme({ bg: '#FFFFFF', tx: 'red', ac: '#12345' }), { ...DEFAULT_CUSTOM_THEME, bg: '#ffffff' });
});

test('normalizeCustomTheme rejects values without a valid color', () => {
  for (const bad of [null, 'x', [], {}, { bg: 'nope' }]) assert.equal(normalizeCustomTheme(bad), null);
});

test('customThemeVars derives header colors and light shadows', () => {
  const light = customThemeVars({ ...DEFAULT_CUSTOM_THEME, bg: '#fafafa' });
  assert.equal(light['--hdr-bg'], 'rgba(250,250,250,.92)');
  assert.ok(light['--shadow-card']);
  assert.equal(customThemeVars(DEFAULT_CUSTOM_THEME)['--shadow-card'], undefined);
});
