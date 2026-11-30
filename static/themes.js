// Theme choices in menu order; mirrors THEME_CHOICES in core/config.py. Each value is a
// body.theme-<value> class styled in style.css (dark is the :root default).
export const THEME_CHOICES = [
  ['dark', 'Dark'],
  ['light', 'Light'],
  ['system', 'System default'],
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
];
export const THEMES = THEME_CHOICES.map(([value]) => value);
