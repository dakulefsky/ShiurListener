"""Ktav and Otzar PDF workspace colors and control sizes for native widgets."""

DESK = '#F2F3F5'
PANEL = '#FFFFFF'
SUBTLE = '#F7F8FA'
INK = '#181A1F'
SECONDARY = '#5B6270'
DISABLED = '#8A92A1'
LINE = '#E2E5EA'
ACCENT = '#1F4B7A'
ACCENT_HOVER = '#173A60'
SELECTION = '#EAF0F6'
SCROLL_THUMB = '#ADB6C3'
ERROR = '#B33D50'
RADIUS = 6
HEADER_HEIGHT = 44
TOOLBAR_HEIGHT = 36
CONTROL_HEIGHT = 28
SUITE_FONT = 'Plus Jakarta Sans'
WINDOWS_FONT = 'Segoe UI'

MINI_PLAYER_THEME = {
    'primary': ACCENT,
    'onPrimary': PANEL,
    'surface': PANEL,
    'onSurface': INK,
    'surfaceContainer': SELECTION,
    'fontFamily': WINDOWS_FONT,
}

# Older launches wrote these defaults into the listener's saved profile.
_LEGACY_MINI_PLAYER_VALUES = {
    'primary': {'#6558d3', '#245c49', '#4169e1', '#214cdb', '#526bff', '#4263eb'},
    'onPrimary': {'#ffffff'},
    'surface': {'#ffffff'},
    'onSurface': {'#242332'},
    'surfaceContainer': {'#e9e7f0'},
    'fontFamily': {'rubik'},
}


def mini_player_theme(saved_theme):
    """Upgrade previous defaults and keep explicitly customized theme values."""
    return {
        key: default if saved_theme.get(key, '').lower() in _LEGACY_MINI_PLAYER_VALUES[key]
        else saved_theme.get(key, default)
        for key, default in MINI_PLAYER_THEME.items()
    }
