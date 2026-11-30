// Theme choices in menu order; mirrors THEME_CHOICES in core/config.py. Each value is a
// body.theme-<value> class styled in style.css (dark is the :root default), except
// custom: the visitor's own colors, set by custom-theme.js.
export const THEME_CHOICES = [
  ['system', 'System default'],
  ['dark', 'Dark'],
  ['light', 'Light'],
  ['black', 'Black'],
  ['dracula', 'Dracula'],
  ['nord', 'Nord'],
  ['gruvboxdark', 'Gruvbox Dark'],
  ['gruvboxlight', 'Gruvbox Light'],
  ['tokyonight', 'Tokyo Night'],
  ['icebergdark', 'Iceberg Dark'],
  ['doomone', 'Doom One'],
  ['laserwave', 'Laserwave'],
  ['violet', 'Violet'],
  ['gold', 'Gold'],
  ['rosebox', 'Rosebox'],
  ['custom', 'Custom'],
];
export const THEMES = THEME_CHOICES.map(([value]) => value);
