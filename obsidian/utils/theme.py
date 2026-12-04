import fcntl
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from caelestia.utils.colour import get_dynamic_colours
from caelestia.utils.hypr import is_lua_config
from caelestia.utils.io import log_exception
from caelestia.utils.paths import (
    atomic_write,
    c_state_dir,
    config_dir,
    data_dir,
    get_config,
    scheme_data_dir,
    templates_dir,
    theme_dir,
    user_templates_dir,
)
from caelestia.utils.scheme import get_scheme, read_colours_from_file


def gen_conf(colours: dict[str, str]) -> str:
    conf = ""
    for name, colour in colours.items():
        conf += f"${name} = {colour}\n"
    return conf


def gen_lua(colours: dict[str, str]) -> str:
    lua = "return {\n"
    for name, colour in colours.items():
        lua += f'  {name} = "{colour}",\n'
    lua += "}"
    return lua


def gen_scss(colours: dict[str, str]) -> str:
    scss = ""
    for name, colour in colours.items():
        scss += f"${name}: #{colour};\n"
    return scss


def gen_replace(colours: dict[str, str], template: Path, hash: bool = False) -> str:
    new_template = template.read_text()
    for name, colour in colours.items():
        new_template = new_template.replace(f"{{{{ ${name} }}}}", f"#{colour}" if hash else colour)
    return new_template


def gen_replace_dynamic(colours: dict[str, str], template: Path, mode: str) -> str:
    def fill_colour(match: re.Match) -> str:
        data = match.group(1).strip().split(".")
        if len(data) != 2:
            return match.group()
        col, form = data
        if col not in colours_dyn or not hasattr(colours_dyn[col], form):
            return match.group()
        return getattr(colours_dyn[col], form)

    # match atomic {{ . }} pairs
    dotField = r"\{\{((?:(?!\{\{|\}\}).)*)\}\}"

    # match {{ mode }}
    modeField = r"\{\{\s*mode\s*\}\}"

    colours_dyn = get_dynamic_colours(colours)
    template_content = template.read_text()

    template_filled = re.sub(dotField, fill_colour, template_content)
    template_filled = re.sub(modeField, mode, template_filled)

    return template_filled


def hex_to_ansi(c: str, *i: int) -> str:
    """Hex to ANSI sequence (e.g. ffffff, 11 -> \x1b]11;rgb:ff/ff/ff\x1b\\)"""
    return f"\x1b]{';'.join(map(str, i))};rgb:{c[0:2]}/{c[2:4]}/{c[4:6]}\x1b\\"


def gen_sequences(colours: dict[str, str]) -> str:
    """
    10: foreground
    11: background
    12: cursor
    17: selection
    4:
        0 - 7: normal colours
        8 - 15: bright colours
        16+: 256 colours
    """
    return (
        hex_to_ansi(colours["onSurface"], 10)
        + hex_to_ansi(colours["surface"], 11)
        + hex_to_ansi(colours["secondary"], 12)
        + hex_to_ansi(colours["secondary"], 17)
        + hex_to_ansi(colours["term0"], 4, 0)
        + hex_to_ansi(colours["term1"], 4, 1)
        + hex_to_ansi(colours["term2"], 4, 2)
        + hex_to_ansi(colours["term3"], 4, 3)
        + hex_to_ansi(colours["term4"], 4, 4)
        + hex_to_ansi(colours["term5"], 4, 5)
        + hex_to_ansi(colours["term6"], 4, 6)
        + hex_to_ansi(colours["term7"], 4, 7)
        + hex_to_ansi(colours["term8"], 4, 8)
        + hex_to_ansi(colours["term9"], 4, 9)
        + hex_to_ansi(colours["term10"], 4, 10)
        + hex_to_ansi(colours["term11"], 4, 11)
        + hex_to_ansi(colours["term12"], 4, 12)
        + hex_to_ansi(colours["term13"], 4, 13)
        + hex_to_ansi(colours["term14"], 4, 14)
        + hex_to_ansi(colours["term15"], 4, 15)
        + hex_to_ansi(colours["primary"], 4, 16)
        + hex_to_ansi(colours["secondary"], 4, 17)
        + hex_to_ansi(colours["tertiary"], 4, 18)
    )


@log_exception
def apply_terms(sequences: str) -> None:
    state = c_state_dir / "sequences.txt"
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(sequences)

    pts_path = Path("/dev/pts")
    for pt in pts_path.iterdir():
        if pt.name.isdigit():
            try:
                # Use non-blocking write with timeout to prevent hangs
                import os

                fd = os.open(str(pt), os.O_WRONLY | os.O_NONBLOCK | os.O_NOCTTY)
                try:
                    os.write(fd, sequences.encode())
                finally:
                    os.close(fd)
            except (PermissionError, OSError, BlockingIOError):
                # Skip terminals that are busy, closed, or inaccessible
                pass


@log_exception
def apply_hypr(conf: str) -> None:
    ext = "lua" if is_lua_config() else "conf"
    atomic_write(config_dir / f"hypr/scheme/current.{ext}", conf)


@log_exception
def apply_discord(scss: str) -> None:
    with tempfile.TemporaryDirectory("w") as tmp_dir:
        (Path(tmp_dir) / "_colours.scss").write_text(scss)
        conf = subprocess.check_output(["sass", "-I", tmp_dir, templates_dir / "discord.scss"], text=True)

    for client in "Equicord", "Vencord", "BetterDiscord", "equibop", "vesktop", "legcord":
        atomic_write(config_dir / client / "themes/caelestia.theme.css", conf)


@log_exception
def apply_pandora(colours: dict[str, str], mode: str) -> None:
    template = gen_replace(colours, templates_dir / "pandora.json", hash=True)
    template = template.replace("{{ $mode }}", mode)
    atomic_write(data_dir / "PandoraLauncher/themes/caelestia.json", template)


@log_exception
def apply_spicetify(colours: dict[str, str], mode: str) -> None:
    template = gen_replace(colours, templates_dir / f"spicetify-{mode}.ini")
    atomic_write(config_dir / "spicetify/Themes/caelestia/color.ini", template)


@log_exception
def apply_fuzzel(colours: dict[str, str]) -> None:
    template = gen_replace(colours, templates_dir / "fuzzel.ini")
    atomic_write(config_dir / "fuzzel/fuzzel.ini", template)


@log_exception
def apply_btop(colours: dict[str, str]) -> None:
    template = gen_replace(colours, templates_dir / "btop.theme", hash=True)
    atomic_write(config_dir / "btop/themes/caelestia.theme", template)
    subprocess.run(["killall", "-USR2", "btop"], stderr=subprocess.DEVNULL)


@log_exception
def apply_nvtop(colours: dict[str, str]) -> None:
    template = gen_replace(colours, templates_dir / "nvtop.colors", hash=True)
    atomic_write(config_dir / "nvtop/nvtop.colors", template)


@log_exception
def apply_htop(colours: dict[str, str]) -> None:
    template = gen_replace(colours, templates_dir / "htop.theme", hash=True)
    atomic_write(config_dir / "htop/htoprc", template)
    subprocess.run(["killall", "-USR2", "htop"], stderr=subprocess.DEVNULL)


def sync_papirus_colors(hex_color: str) -> None:
    """Sync Papirus folder icon colors using hue/saturation analysis"""
    try:
        result = subprocess.run(["which", "papirus-folders"], capture_output=True, check=False)
        if result.returncode != 0:
            return
    except Exception:
        return

    papirus_paths = [
        Path("/usr/share/icons/Papirus"),
        Path("/usr/share/icons/Papirus-Dark"),
        Path.home() / ".local/share/icons/Papirus",
        Path.home() / ".icons/Papirus",
    ]

    if not any(p.exists() for p in papirus_paths):
        return

    r = int(hex_color[0:2], 16)
    g = int(hex_color[2:4], 16)
    b = int(hex_color[4:6], 16)

    # Brightness and saturation
    max_val = max(r, g, b)
    min_val = min(r, g, b)
    brightness = max_val
    saturation = 0 if max_val == 0 else ((max_val - min_val) * 100) // max_val

    # Low saturation = grayscale
    if saturation < 20:
        if brightness < 85:
            color = "black"
        elif brightness < 170:
            color = "grey"
        else:
            color = "white"
    # Medium-low saturation with high brightness = pale variants
    elif saturation < 60 and brightness > 180:
        use_pale = True
        color = _determine_hue_color(r, g, b, brightness, use_pale)
    else:
        color = _determine_hue_color(r, g, b, brightness, False)

    try:
        subprocess.Popen(
            ["sudo", "-n", "papirus-folders", "-C", color, "-u"],
            stderr=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:
        pass


def _determine_hue_color(r: int, g: int, b: int, brightness: int, use_pale: bool) -> str:
    if b > r and b > g:
        # Blue dominant
        r_ratio = (r * 100) // b if b > 0 else 0
        g_ratio = (g * 100) // b if b > 0 else 0
        rg_diff = abs(r - g)

        if r_ratio > 70 and g_ratio > 70:
            # Both R and G high relative to B = light blue/periwinkle
            if rg_diff < 15:
                return "blue"
            elif r > g:
                return "violet"
            else:
                return "cyan"
        elif r_ratio > 60 and r > g:
            return "violet"
        elif g_ratio > 60 and g > r:
            return "cyan"
        else:
            return "blue"
    elif r > g and r > b:
        # Red dominant
        if g > b + 30:
            # Orange/yellow-ish/brown
            rg_ratio = (g * 100) // r if r > 0 else 0
            if use_pale:
                if rg_ratio > 70 and brightness < 220:
                    return "palebrown"
                else:
                    return "paleorange"
            else:
                if rg_ratio > 70 and brightness < 180:
                    return "brown"
                else:
                    return "orange"
        elif b > g + 20:
            return "pink"
        else:
            return "pink" if use_pale else "red"
    elif g > r and g > b:
        # Green dominant
        if r > b + 30:
            return "yellow"
        else:
            return "green"
    else:
        return "grey"


@log_exception
def apply_gtk(colours: dict[str, str], mode: str, icon_theme: str | None = None) -> None:
    gtk_template = gen_replace(colours, templates_dir / "gtk.css", hash=True)
    thunar_template = gen_replace(colours, templates_dir / "thunar.css", hash=True)

    for gtk_version in ["gtk-3.0", "gtk-4.0"]:
        gtk_config_dir = config_dir / gtk_version
        atomic_write(gtk_config_dir / "gtk.css", gtk_template)
        atomic_write(gtk_config_dir / "thunar.css", thunar_template)

    subprocess.run(["dconf", "write", "/org/gnome/desktop/interface/gtk-theme", "'adw-gtk3-dark'"])
    subprocess.run(["dconf", "write", "/org/gnome/desktop/interface/color-scheme", f"'prefer-{mode}'"])
    gtk_icon_theme = icon_theme if icon_theme is not None else f"Papirus-{mode.capitalize()}"
    subprocess.run(["dconf", "write", "/org/gnome/desktop/interface/icon-theme", f"'{gtk_icon_theme}'"])

    sync_papirus_colors(colours["primary"])


@log_exception
def apply_qt(colours: dict[str, str], mode: str, icon_theme: str | None = None) -> None:
    colours = gen_replace(colours, templates_dir / f"qt{mode}.colors", hash=True)
    atomic_write(config_dir / "qtengine/caelestia.colors", colours)

    config = (templates_dir / "qtengine.json").read_text()
    config = config.replace("{{ $mode }}", mode.capitalize())
    if icon_theme is not None:
        config = config.replace(f'"iconTheme": "Papirus-{mode.capitalize()}"', f'"iconTheme": "{icon_theme}"')
    atomic_write(config_dir / "qtengine/config.json", config)


@log_exception
def apply_warp(colours: dict[str, str], mode: str) -> None:
    warp_mode = "darker" if mode == "dark" else "lighter"

    template = gen_replace(colours, templates_dir / "warp.yaml", hash=True)
    template = template.replace("{{ $warp_mode }}", warp_mode)
    atomic_write(data_dir / "warp-terminal/themes/caelestia.yaml", template)


@log_exception
def apply_chromium(colours: dict[str, str]) -> None:
    surface_hex = colours["surface"]
    theme_color = f"#{surface_hex}"
    browsers = [
        ("chromium", Path("/etc/chromium/policies/managed")),
        ("brave", Path("/etc/brave/policies/managed")),
        ("google-chrome-stable", Path("/etc/opt/chrome/policies/managed")),
    ]

    for cmd, policy_dir in browsers:
        if shutil.which(cmd) is None:
            continue
        if not policy_dir.is_dir():
            subprocess.run(["sudo", "-n", "mkdir", "-p", str(policy_dir)], stderr=subprocess.DEVNULL)
        if not policy_dir.is_dir():
            print(f"Unable to create {policy_dir} directory")
            continue

        # Use tee instead of atomic_write cause we need sudo
        subprocess.run(
            ["sudo", "-n", "tee", str(policy_dir / "caelestia.json")],
            input=json.dumps({"BrowserThemeColor": theme_color, "BrowserColorScheme": "device"}),
            text=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        subprocess.run(
            [cmd, "--refresh-platform-policy", "--no-startup-window"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def apply_zed(colours: dict[str, str], mode: str) -> None:
    theme_path = config_dir / "zed/themes/caelestia.json"
    # Zed's file watcher does not detect changes through symlinks,
    # so resolve to a regular file before writing
    if theme_path.is_symlink():
        theme_path.unlink()

    content = gen_replace_dynamic(colours, templates_dir / "zed.json", mode)
    atomic_write(theme_path, content)


@log_exception
def apply_cava(colours: dict[str, str]) -> None:
    template = gen_replace(colours, templates_dir / "cava.conf", hash=True)
    atomic_write(config_dir / "cava/config", template)
    subprocess.run(["killall", "-USR2", "cava"], stderr=subprocess.DEVNULL)


def _hex_to_hsl(hex_colour: str) -> tuple[int, int, int]:
    r = int(hex_colour[0:2], 16) / 255
    g = int(hex_colour[2:4], 16) / 255
    b = int(hex_colour[4:6], 16) / 255
    c_max, c_min = max(r, g, b), min(r, g, b)
    delta = c_max - c_min
    l = (c_max + c_min) / 2
    if delta == 0:
        h = s = 0.0
    else:
        s = delta / (1 - abs(2 * l - 1))
        if c_max == r:
            h = 60 * (((g - b) / delta) % 6)
        elif c_max == g:
            h = 60 * ((b - r) / delta + 2)
        else:
            h = 60 * ((r - g) / delta + 4)
    return round(h % 360), round(s * 100), round(l * 100)


def _rgba(hex_colour: str, alpha: float) -> str:
    r = int(hex_colour[0:2], 16)
    g = int(hex_colour[2:4], 16)
    b = int(hex_colour[4:6], 16)
    return f"rgba({r}, {g}, {b}, {alpha})"


def _obsidian_css_block(mode: str, colours: dict[str, str]) -> str:
    def c(*keys: str, fallback: str = "000000") -> str:
        for key in keys:
            value = colours.get(key)
            if value and len(value) == 6:
                return value
        return fallback

    def rgb(hex_colour: str) -> str:
        return ", ".join(str(int(hex_colour[i : i + 2], 16)) for i in (0, 2, 4))

    h, s, l = _hex_to_hsl(c("primary", fallback="7aa2f7" if mode == "dark" else "1e66f5"))
    surface = c("surface", "background")
    surface_low = c("surfaceContainerLow", "surfaceContainer", "surface")
    surface_high = c("surfaceContainerHigh", "surfaceContainer", "surface")

    return f"""/* Caelestia - {mode} */
.theme-{mode} {{
  --color-base-00: #{c("background", "surface", fallback="000000" if mode == "dark" else "ffffff")};
  --color-base-05: #{c("surfaceContainerLowest", "surfaceContainerLow", "surface")};
  --color-base-10: #{surface_low};
  --color-base-20: #{c("surfaceContainer", "surfaceContainerLow", "surface")};
  --color-base-25: #{c("surfaceContainerHigh", "surfaceContainer", "surface")};
  --color-base-30: #{surface_high};
  --color-base-35: #{c("surfaceContainerHighest", "surfaceContainerHigh", "surface")};
  --color-base-40: #{c("outlineVariant", "outline", "surfaceVariant")};
  --color-base-50: #{c("outline", "outlineVariant")};
  --color-base-60: #{c("onSurfaceVariant", "outline")};
  --color-base-70: #{c("onSurfaceVariant", "surfaceVariant")};
  --color-base-100: #{c("onSurface", "onBackground")};

  --accent-h: {h};
  --accent-s: {s}%;
  --accent-l: {l}%;

  --background-primary: #{c("background", "surface")};
  --background-primary-alt: #{surface_low};
  --background-secondary: #{surface};
  --background-secondary-alt: #{surface_low};
  --background-modifier-border: #{c("outlineVariant", "outline")};
  --background-modifier-border-hover: #{c("outline", "outlineVariant")};
  --background-modifier-border-focus: #{c("primary")};
  --background-modifier-error: #{c("error")};
  --background-modifier-error-hover: #{c("error", "maroon")};
  --background-modifier-error-rgb: {rgb(c("error"))};
  --background-modifier-success: #{c("success")};
  --background-modifier-success-rgb: {rgb(c("success"))};
  --background-modifier-message: #{surface_high};
  --background-modifier-box-shadow: rgba(0, 0, 0, 0.3);

  --text-normal: #{c("onSurface", "onBackground")};
  --text-muted: #{c("onSurfaceVariant")};
  --text-faint: #{c("outline")};
  --text-accent: #{c("primary")};
  --text-accent-hover: #{c("primaryFixedDim", "primary")};
  --text-error: #{c("error")};
  --text-error-hover: #{c("error", "maroon")};
  --text-highlight-bg: {_rgba(c("primaryContainer", "primary"), 0.5)};
  --text-highlight-bg-active: {_rgba(c("primaryContainer", "primary"), 0.7)};
  --text-selection: {_rgba(c("primaryContainer", "primary"), 0.3)};
  --text-on-accent: #{c("onPrimary")};

  --interactive-normal: #{surface_high};
  --interactive-hover: #{c("surfaceContainerHighest", "surfaceContainerHigh", "surface")};
  --interactive-accent: #{c("primary")};
  --interactive-accent-hover: #{c("primaryFixedDim", "primaryDim", "primary")};
  --interactive-success: #{c("success")};

  --scrollbar-bg: {_rgba(c("background", "surface"), 0.0)};
  --scrollbar-thumb-bg: {_rgba(c("outlineVariant"), 0.35)};
  --scrollbar-active-thumb-bg: {_rgba(c("outline"), 0.55)};

  --inline-title-color: #{c("onSurface", "onBackground")};
  --h1-color: #{c("onSurface", "onBackground")};
  --h2-color: #{c("onSurface", "onBackground")};
  --h3-color: #{c("onSurfaceVariant")};
  --h4-color: #{c("onSurfaceVariant")};
  --h5-color: #{c("onSurfaceVariant")};
  --h6-color: #{c("onSurfaceVariant")};

  --link-color: #{c("primary")};
  --link-color-hover: #{c("primaryFixedDim", "primary")};
  --link-external-color: #{c("tertiary", "primary")};
  --link-external-color-hover: #{c("tertiaryContainer", "primary")};
  --link-unresolved-color: {_rgba(c("primary"), 0.4)};

  --code-background: #{surface_low};
  --code-normal: #{c("onSurface", "onBackground")};
  --code-comment: #{c("subtext0", "outline")};
  --code-keyword: #{c("mauve", "pink", "primary")};
  --code-operator: #{c("blue", "sky", "onSurfaceVariant")};
  --code-string: #{c("green", "onSurfaceVariant")};
  --code-number: #{c("peach", "onSurfaceVariant")};
  --code-property: #{c("teal", "sky", "onSurfaceVariant")};

  --graph-node: #{c("onSurfaceVariant")};
  --graph-node-focused: #{c("primary")};
  --graph-node-attachment: #{c("tertiary")};
  --graph-node-unresolved: {_rgba(c("outline"), 0.5)};
  --graph-node-tag: #{c("secondary")};
  --graph-line: #{c("outlineVariant")};

  --titlebar-background: #{c("surfaceDim", "background", "surface")};
  --titlebar-background-focused: #{c("background", "surface")};

  --nav-item-color: #{c("onSurfaceVariant")};
  --nav-item-color-hover: #{c("onSurface")};
  --nav-item-color-active: #{c("onSurface")};
  --nav-item-color-selected: #{c("onPrimary")};
  --nav-item-background-hover: {_rgba(c("onSurface"), 0.08)};
  --nav-item-background-active: {_rgba(c("secondaryContainer", "primaryContainer"), 0.4)};
  --nav-item-background-selected: {_rgba(c("secondaryContainer", "primaryContainer"), 0.5)};

  --tag-color: #{c("primary")};
  --tag-background: {_rgba(c("primaryContainer", "primary"), 0.25)};
  --tag-background-hover: {_rgba(c("primary"), 0.3)};

  --highlight-mix-blend-mode: lighten;
}}
"""


def _underwater_override(mode: str, colours: dict[str, str]) -> str:
    """Colour-only override for the bundled Underwater Obsidian theme.

    The Underwater stylesheet is copied verbatim; only the palette variables
    below are redefined so switching Caelestia schemes never changes fonts,
    spacing, radii or any other part of the theme.
    """

    def c(*keys: str, fallback: str = "000000") -> str:
        for key in keys:
            value = colours.get(key)
            if value and len(value) >= 6:
                return value[:6]
        return fallback

    def rgb(hex_colour: str) -> str:
        return ", ".join(str(int(hex_colour[i : i + 2], 16)) for i in (0, 2, 4))

    h, s, l = _hex_to_hsl(c("primary"))
    return f"""
/* Caelestia palette - {mode} (colour overrides for Underwater) */
.theme-{mode} {{
  --love-rgb: {rgb(c("error"))};
  --gold-rgb: {rgb(c("tertiary"))};
  --rose-rgb: {rgb(c("primary"))};
  --pine-rgb: {rgb(c("secondary"))};
  --foam-rgb: {rgb(c("primaryFixedDim", "secondary"))};
  --iris-rgb: {rgb(c("secondaryFixedDim", "tertiary"))};

  --base: #{c("background", "surface")};
  --surface-rgb: {rgb(c("surface", "surfaceContainerLow"))};
  --overlay: #{c("surfaceContainer", "surfaceVariant", "surface")};

  /* Note/pane backgrounds ("tiles") follow the active scheme in both modes */
  --background-primary: #{c("surface", "background")};
  --background-primary-alt: #{c("surfaceContainer", "surfaceVariant", "surface")};
  --background-secondary: #{c("surface", "background")};
  --background-secondary-alt: #{c("surfaceContainer", "surfaceVariant", "surface")};
  --background-modifier-form-field: #{c("surfaceContainer", "surface")};

  --muted: #{c("onSurfaceVariant")};
  --subtle: #{c("outline", "onSurfaceVariant")};
  --text: #{c("onSurface", "onBackground")};
  --bold-color: #{c("primary")};

  /* Headings (and their underline) use the scheme's accent colours */
  --h1-color: #{c("primary")};
  --h2-color: #{c("primaryFixedDim", "primary")};
  --h3-color: #{c("primary")};
  --h4-color: #{c("primaryFixedDim", "primary")};
  --h5-color: #{c("secondary")};
  --h6-color: #{c("tertiary", "primary")};

  /* Code blocks: a slightly lighter tile with high-contrast text */
  --code-background: #{c(
      "surfaceContainerHigh" if mode == "dark" else "surfaceContainerLowest",
      "surfaceContainer",
      "surface",
  )};
  --code-normal: #{c("onSurface", "onBackground")};
  --code-comment: #{c("onSurfaceVariant")};

  --highlight-low: #{c("surfaceContainerLow", "surface")};
  --highlight-med-rgb: {rgb(c("surfaceContainer", "surfaceContainerLow", "surface"))};
  --highlight-high: #{c("surfaceContainerHigh", "surfaceContainer", "surface")};

  --accent-h: {h};
  --accent-s: {s}%;
  --accent-l: {l}%;
  --color-accent-hsl: {h}, {s}%, {l}%;
}}
"""


def _underwater_css(dark: dict[str, str], light: dict[str, str]) -> str:
    template = config_dir / "caelestia" / "underwater.css"
    if not template.is_file():
        raise FileNotFoundError(template)
    with template.open("r", newline="") as fh:
        base = fh.read()
    newline = "\r\n" if "\r\n" in base else "\n"
    overrides = "\n".join(
        (
            _underwater_override("dark", dark),
            _underwater_override("light", light),
            "/* One blank line between the h1 text and its underline */\n"
            ".HyperMD-header.HyperMD-header-1, h1 {\n"
            "  padding-bottom: 1em !important;\n"
            "}\n",
        )
    ).replace("\n", newline)
    return base + newline + overrides


@log_exception
def apply_obsidian(colours: dict[str, str], mode: str) -> None:
    scheme = get_scheme()
    other_mode = "light" if mode == "dark" else "dark"

    other: dict[str, str] | None = None
    if scheme.name != "dynamic":
        path = (scheme_data_dir / scheme.name / scheme.flavour / other_mode).with_suffix(".txt")
        if path.is_file():
            try:
                other = read_colours_from_file(path)
            except OSError:
                other = None

    if other is None:
        from caelestia.utils.material.generator import gen_scheme, hex_to_hct

        class _Mode:
            pass

        other_scheme = _Mode()
        other_scheme.mode = other_mode
        other_scheme.variant = scheme.variant
        other_scheme.flavour = scheme.flavour
        try:
            other = gen_scheme(other_scheme, hex_to_hct(colours["primary"]))
        except KeyError:
            other = colours

    dark = colours if mode == "dark" else other
    light = colours if mode == "light" else other
    try:
        css = _underwater_css(dark, light)
    except (OSError, ValueError):
        # Fall back to the self-contained theme if the Underwater template is missing.
        css = "/* Generated by caelestia. Do not edit manually. */\n" + "\n".join(
            (_obsidian_css_block("dark", dark), _obsidian_css_block("light", light))
        )

    obsidian_config = Path("~/.config/obsidian/obsidian.json").expanduser()
    try:
        vaults = json.loads(obsidian_config.read_text()).get("vaults", {})
    except (OSError, json.JSONDecodeError):
        vaults = {}

    for meta in vaults.values():
        vault = Path(meta["path"]) / ".obsidian"
        theme_dir = vault / "themes" / "Caelestia"
        theme_dir.mkdir(parents=True, exist_ok=True)
        atomic_write(
            theme_dir / "manifest.json",
            json.dumps(
                {
                    "name": "Caelestia",
                    "version": "1.0.0",
                    "minAppVersion": "1.0.0",
                    "author": "Caelestia",
                    "authorUrl": "https://github.com/caelestia-dots/cli",
                }
            ),
        )
        atomic_write(theme_dir / "theme.css", css)

        appearance_path = vault / "appearance.json"
        try:
            appearance = json.loads(appearance_path.read_text())
        except (OSError, json.JSONDecodeError):
            appearance = {}
        appearance["cssTheme"] = "Caelestia"
        appearance["theme"] = "obsidian" if mode == "dark" else "moonstone"
        appearance["accentColor"] = f"#{colours['primary']}"
        atomic_write(appearance_path, json.dumps(appearance))


def _vscode_hex(key: str, c: dict[str, str], fallback: str = "000000") -> str:
    return f"#{c.get(key, fallback)}"


def _vscode_alpha(key: str, alpha: str, c: dict[str, str], fallback: str = "000000") -> str:
    return f"#{c.get(key, fallback)}{alpha}"


@log_exception
def apply_vscode(colours: dict[str, str], mode: str) -> None:
    vscode_settings = Path("~/.config/Code/User/settings.json").expanduser()
    try:
        settings = json.loads(vscode_settings.read_text())
    except (OSError, json.JSONDecodeError):
        settings = {}

    c = colours

    def h(key: str, fb: str = "000000") -> str:
        return _vscode_hex(key, c, fb)

    def ha(key: str, a: str, fb: str = "000000") -> str:
        return _vscode_alpha(key, a, c, fb)

    settings["workbench.colorCustomizations"] = {
        "editor.background": h("surface"),
        "editor.foreground": h("onSurface"),
        "editor.lineHighlightBackground": ha("surfaceContainerHigh", "60"),
        "editor.selectionBackground": ha("primary", "30"),
        "editor.selectionHighlightBackground": ha("primary", "15"),
        "editor.wordHighlightBackground": ha("primary", "20"),
        "editor.wordHighlightStrongBackground": ha("primary", "30"),
        "editor.findMatchBackground": ha("yellow", "40"),
        "editor.findMatchHighlightBackground": ha("yellow", "20"),
        "editor.findMatchBorder": h("yellow"),
        "editorCursor.foreground": h("primary"),
        "editorWhitespace.foreground": ha("outlineVariant", "40"),
        "editorIndentGuide.background": ha("outlineVariant", "30"),
        "editorIndentGuide.activeBackground": ha("outlineVariant", "60"),
        "editorLineNumber.foreground": h("onSurfaceVariant"),
        "editorLineNumber.activeForeground": h("onSurface"),
        "editorBracketMatch.background": ha("primary", "20"),
        "editorBracketMatch.border": ha("primary", "50"),
        "editorGutter.background": h("surface"),
        "editorWidget.background": h("surfaceContainerHigh"),
        "editorWidget.foreground": h("onSurface"),
        "editorWidget.border": ha("outlineVariant", "40"),
        "editorSuggestWidget.background": h("surfaceContainerHigh"),
        "editorSuggestWidget.border": ha("outlineVariant", "40"),
        "editorSuggestWidget.selectedBackground": ha("primary", "20"),
        "editorSuggestWidget.highlightForeground": h("primary"),
        "editorHoverWidget.background": h("surfaceContainerHigh"),
        "editorHoverWidget.border": ha("outlineVariant", "40"),
        "editorError.foreground": h("error"),
        "editorWarning.foreground": h("yellow"),
        "editorInfo.foreground": h("blue"),
        "editorHint.foreground": h("success"),
        "activityBar.background": h("surface"),
        "activityBar.foreground": h("onSurface"),
        "activityBar.activeBorder": h("primary"),
        "activityBar.activeBackground": ha("primary", "15"),
        "activityBar.border": ha("outlineVariant", "30"),
        "activityBarBadge.background": h("primary"),
        "activityBarBadge.foreground": h("onPrimary"),
        "sideBar.background": h("surface"),
        "sideBar.foreground": h("onSurface"),
        "sideBar.border": ha("outlineVariant", "30"),
        "sideBarTitle.foreground": h("onSurface"),
        "sideBarSectionHeader.background": h("surfaceContainer"),
        "sideBarSectionHeader.foreground": h("onSurfaceVariant"),
        "sideBarSectionHeader.border": ha("outlineVariant", "30"),
        "list.activeSelectionBackground": ha("primary", "20"),
        "list.activeSelectionForeground": h("onSurface"),
        "list.activeSelectionIconForeground": h("onSurface"),
        "list.inactiveSelectionBackground": ha("primary", "10"),
        "list.inactiveSelectionForeground": h("onSurface"),
        "list.hoverBackground": ha("outlineVariant", "20"),
        "list.hoverForeground": h("onSurface"),
        "list.focusBackground": ha("primary", "15"),
        "list.focusForeground": h("onSurface"),
        "list.highlightForeground": h("primary"),
        "listFilterMatch.background": ha("primary", "30"),
        "listFilterMatch.border": h("primary"),
        "tree.indentGuidesStroke": ha("outlineVariant", "30"),
        "menu.background": h("surfaceContainerHigh"),
        "menu.foreground": h("onSurface"),
        "menu.selectionBackground": ha("primary", "20"),
        "menu.selectionForeground": h("onSurface"),
        "menu.separatorBackground": ha("outlineVariant", "40"),
        "menu.border": ha("outlineVariant", "40"),
        "input.background": h("surfaceContainer"),
        "input.foreground": h("onSurface"),
        "input.border": ha("outlineVariant", "40"),
        "input.placeholderForeground": h("outline"),
        "inputOption.activeBorder": h("primary"),
        "inputOption.activeBackground": ha("primary", "20"),
        "inputValidation.errorBackground": ha("error", "20"),
        "inputValidation.errorBorder": h("error"),
        "inputValidation.warningBackground": ha("yellow", "20"),
        "inputValidation.warningBorder": h("yellow"),
        "dropdown.background": h("surfaceContainerHigh"),
        "dropdown.foreground": h("onSurface"),
        "dropdown.border": ha("outlineVariant", "40"),
        "button.background": h("primary"),
        "button.foreground": h("onPrimary"),
        "button.hoverBackground": h("primaryFixedDim"),
        "button.secondaryBackground": h("secondaryContainer"),
        "button.secondaryForeground": h("onSecondaryContainer"),
        "button.secondaryHoverBackground": h("secondaryFixedDim"),
        "badge.background": h("primary"),
        "badge.foreground": h("onPrimary"),
        "scrollbar.shadow": "#00000000",
        "scrollbarSlider.background": ha("outlineVariant", "30"),
        "scrollbarSlider.hoverBackground": ha("outlineVariant", "60"),
        "scrollbarSlider.activeBackground": ha("outline", "55"),
        "scrollbarSlider.border": "#00000000",
        "progressBar.background": h("primary"),
        "panels.background": h("surface"),
        "panels.border": ha("outlineVariant", "30"),
        "panelsTitle.border": ha("outlineVariant", "30"),
        "tab.activeBackground": h("surfaceContainerHigh"),
        "tab.activeForeground": h("onSurface"),
        "tab.activeBorder": h("primary"),
        "tab.activeBorderTop": "#00000000",
        "tab.inactiveBackground": h("surface"),
        "tab.inactiveForeground": h("onSurfaceVariant"),
        "tab.hoverBackground": h("surfaceContainer"),
        "tab.border": ha("outlineVariant", "30"),
        "tab.unfocusedActiveBackground": h("surfaceContainerHigh"),
        "tab.unfocusedActiveForeground": h("onSurfaceVariant"),
        "tab.unfocusedInactiveBackground": h("surface"),
        "tab.unfocusedInactiveForeground": h("onSurfaceVariant"),
        "breadcrumb.foreground": h("onSurfaceVariant"),
        "breadcrumb.focusForeground": h("onSurface"),
        "breadcrumb.activeSelectionForeground": h("primary"),
        "breadcrumbPicker.background": h("surfaceContainerHigh"),
        "titleBar.activeBackground": h("surface"),
        "titleBar.activeForeground": h("onSurface"),
        "titleBar.inactiveBackground": h("surface"),
        "titleBar.inactiveForeground": h("onSurfaceVariant"),
        "titleBar.border": ha("outlineVariant", "30"),
        "statusBar.background": h("surface"),
        "statusBar.foreground": h("onSurface"),
        "statusBar.border": ha("outlineVariant", "30"),
        "statusBar.debuggingBackground": h("yellow"),
        "statusBar.debuggingForeground": h("onSurface"),
        "statusBar.noFolderBackground": h("surfaceContainer"),
        "statusBar.noFolderForeground": h("onSurface"),
        "commandCenter.foreground": h("onSurface"),
        "commandCenter.activeForeground": h("onSurface"),
        "commandCenter.background": h("surfaceContainer"),
        "commandCenter.activeBackground": h("surfaceContainerHigh"),
        "commandCenter.border": ha("outlineVariant", "40"),
        "commandCenter.activeBorder": ha("outlineVariant", "60"),
        "notificationCenter.border": ha("outlineVariant", "40"),
        "notificationCenterHeader.background": h("surfaceContainerHigh"),
        "notificationCenterHeader.foreground": h("onSurface"),
        "notifications.background": h("surfaceContainerHigh"),
        "notifications.foreground": h("onSurface"),
        "notifications.border": ha("outlineVariant", "40"),
        "notificationLink.foreground": h("primary"),
        "notificationsErrorIcon.foreground": h("error"),
        "notificationsWarningIcon.foreground": h("yellow"),
        "notificationsInfoIcon.foreground": h("blue"),
        "pickerGroup.foreground": h("primary"),
        "pickerGroup.border": ha("outlineVariant", "40"),
        "keybindingLabel.background": h("surfaceContainer"),
        "keybindingLabel.foreground": h("onSurface"),
        "keybindingLabel.border": ha("outlineVariant", "40"),
        "keybindingLabel.bottomBorder": ha("outlineVariant", "60"),
        "keybindingTable.headerBackground": h("surfaceContainer"),
        "keybindingTable.headerForeground": h("onSurface"),
        "keybindingTable.rowBackground": h("surface"),
        "keybindingTable.rowHoverBackground": ha("outlineVariant", "20"),
        "keybindingTable.separator": ha("outlineVariant", "30"),
        "terminal.background": h("surface"),
        "terminal.foreground": h("onSurface"),
        "terminal.ansiBlack": h("term0"),
        "terminal.ansiRed": h("term1"),
        "terminal.ansiGreen": h("term2"),
        "terminal.ansiYellow": h("term3"),
        "terminal.ansiBlue": h("term4"),
        "terminal.ansiMagenta": h("term5"),
        "terminal.ansiCyan": h("term6"),
        "terminal.ansiWhite": h("term7"),
        "terminal.ansiBrightBlack": h("term8"),
        "terminal.ansiBrightRed": h("term9"),
        "terminal.ansiBrightGreen": h("term10"),
        "terminal.ansiBrightYellow": h("term11"),
        "terminal.ansiBrightBlue": h("term12"),
        "terminal.ansiBrightMagenta": h("term13"),
        "terminal.ansiBrightCyan": h("term14"),
        "terminal.ansiBrightWhite": h("term15"),
        "terminal.selectionBackground": ha("primary", "30"),
        "terminalCursor.foreground": h("primary"),
        "terminal.border": ha("outlineVariant", "30"),
        "minimap.background": h("surface"),
        "minimap.selectionHighlight": ha("primary", "30"),
        "minimap.findMatchHighlight": ha("yellow", "40"),
        "minimap.errorHighlight": ha("error", "40"),
        "minimap.warningHighlight": ha("yellow", "40"),
        "minimapSlider.background": ha("outlineVariant", "15"),
        "minimapSlider.hoverBackground": ha("outlineVariant", "25"),
        "minimapSlider.activeBackground": ha("outlineVariant", "35"),
        "minimapSlider.border": ha("outlineVariant", "30"),
        "diffEditor.insertedTextBackground": ha("green", "20"),
        "diffEditor.removedTextBackground": ha("red", "20"),
        "diffEditor.insertedLineBackground": ha("green", "10"),
        "diffEditor.removedLineBackground": ha("red", "10"),
        "diffEditor.border": ha("outlineVariant", "30"),
        "editorOverviewRuler.border": "#00000000",
        "editorOverviewRuler.findMatchForeground": ha("yellow", "60"),
        "editorOverviewRuler.errorForeground": h("error"),
        "editorOverviewRuler.warningForeground": h("yellow"),
        "editorOverviewRuler.infoForeground": h("blue"),
        "editorOverviewRuler.bracketMatchForeground": ha("primary", "40"),
        "peekView.border": h("primary"),
        "peekViewEditor.background": h("surfaceContainer"),
        "peekViewResult.background": h("surfaceContainerHigh"),
        "peekViewTitle.background": h("surfaceContainerHigh"),
        "peekViewResult.selectionBackground": ha("primary", "20"),
        "peekViewEditor.selectionBackground": ha("primary", "15"),
        "peekViewResult.fileForeground": h("onSurface"),
        "peekViewResult.lineForeground": h("onSurfaceVariant"),
        "peekViewResult.matchHighlightBackground": ha("yellow", "40"),
        "peekViewResult.selectionForeground": h("onSurface"),
        "peekViewResult.selectionLineForeground": h("onSurface"),
        "peekViewEditor.matchHighlightBackground": ha("yellow", "30"),
        "peekViewEditorGutter.background": h("surfaceContainer"),
        "peekViewTitleDescription.foreground": h("onSurfaceVariant"),
        "peekViewTitleLabel.foreground": h("onSurface"),
        "gitDecoration.addedResourceForeground": h("green"),
        "gitDecoration.modifiedResourceForeground": h("blue"),
        "gitDecoration.deletedResourceForeground": h("red"),
        "gitDecoration.renamedResourceForeground": h("teal"),
        "gitDecoration.stageModifiedResourceForeground": h("blue"),
        "gitDecoration.stageDeletedResourceForeground": h("red"),
        "gitDecoration.untrackedResourceForeground": h("green"),
        "gitDecoration.ignoredResourceForeground": h("onSurfaceVariant"),
        "gitDecoration.conflictingResourceForeground": h("yellow"),
        "gitDecoration.submoduleResourceForeground": h("onSurfaceVariant"),
        "searchEditor.findMatchBackground": ha("yellow", "20"),
        "searchEditor.findMatchBorder": h("yellow"),
        "search.resultsInfoForeground": h("onSurfaceVariant"),
        "widget.shadow": "#00000040",
        "widget.border": ha("outlineVariant", "40"),
        "widget.foreground": h("onSurface"),
        "widget.background": h("surfaceContainerHigh"),
        "widget.sortFilterToggle.background": ha("primary", "20"),
        "widget.sortFilterToggle.foreground": h("onSurface"),
        "selection.background": ha("primary", "30"),
        "textLink.foreground": h("primary"),
        "textLink.activeForeground": h("primaryFixedDim"),
        "textBlockQuote.background": h("surfaceContainer"),
        "textBlockQuote.border": h("primary"),
        "textCodeBlock.background": h("surfaceContainer"),
        "textPreformat.foreground": h("onSurface"),
        "textSeparator.foreground": h("outlineVariant"),
        "walkThrough.embeddedEditorBackground": h("surfaceContainer"),
    }

    settings["editor.tokenColorCustomizations"] = {
        "comments": {"foreground": h("subtext0"), "fontStyle": "italic"},
        "strings": {"foreground": h("green")},
        "keywords": {"foreground": h("pink")},
        "numbers": {"foreground": h("peach")},
        "regexp": {"foreground": h("sky")},
        "type": {"foreground": h("yellow")},
        "class": {"foreground": h("yellow")},
        "function": {"foreground": h("blue")},
        "function.declaration": {"foreground": h("blue")},
        "variable": {"foreground": h("onSurface")},
        "variable.parameter": {"foreground": h("teal"), "fontStyle": "italic"},
        "variable.predefined": {"foreground": h("onSurface"), "fontStyle": "italic"},
        "property": {"foreground": h("teal")},
        "constant": {"foreground": h("peach")},
        "annotation": {"foreground": h("yellow")},
        "operator": {"foreground": h("sapphire")},
        "namespace": {"foreground": h("teal")},
        "enum": {"foreground": h("yellow")},
        "enumMember": {"foreground": h("peach")},
        "struct": {"foreground": h("yellow")},
        "parameter": {"foreground": h("teal"), "fontStyle": "italic"},
        "typeParameter": {"foreground": h("teal"), "fontStyle": "italic"},
        "decorator": {"foreground": h("mauve")},
        "tag": {"foreground": h("yellow")},
        "attribute.name": {"foreground": h("yellow")},
        "attribute.value": {"foreground": h("green")},
        "metatag": {"foreground": h("mauve")},
        "metatag.content.html": {"foreground": h("green")},
        "metatag.html": {"foreground": h("mauve")},
        "metatag.php": {"foreground": h("mauve")},
        "key": {"foreground": h("blue")},
        "key.json": {"foreground": h("blue")},
        "string.key.json": {"foreground": h("blue")},
        "string.value.json": {"foreground": h("green")},
        "markup.heading": {"foreground": h("blue"), "fontStyle": "bold"},
        "markup.italic": {"fontStyle": "italic"},
        "markup.bold": {"fontStyle": "bold"},
        "markup.underline": {"fontStyle": "underline"},
        "markup.deleted": {"foreground": h("red")},
        "markup.inserted": {"foreground": h("green")},
        "markup.changed": {"foreground": h("yellow")},
        "markup.ignored": {"foreground": h("onSurfaceVariant")},
        "entity.name.tag": {"foreground": h("yellow")},
        "entity.other.attribute-name": {"foreground": h("yellow")},
        "entity.name.namespace": {"foreground": h("teal")},
        "entity.name.type": {"foreground": h("yellow")},
        "entity.other.inherited-class": {"foreground": h("yellow")},
        "entity.name.function": {"foreground": h("blue")},
        "entity.name.variable": {"foreground": h("onSurface")},
        "entity.name.constant": {"foreground": h("peach")},
        "entity.name.label": {"foreground": h("yellow")},
        "entity.name.section": {"foreground": h("blue")},
        "punctuation.definition.comment": {"foreground": h("subtext0"), "fontStyle": "italic"},
        "punctuation.definition.string": {"foreground": h("green")},
        "punctuation.definition.keyword": {"foreground": h("pink")},
        "punctuation.definition.variable": {"foreground": h("onSurface")},
        "punctuation.definition.parameters": {"foreground": h("onSurface")},
        "punctuation.separator": {"foreground": h("onSurface")},
        "punctuation.terminator": {"foreground": h("onSurface")},
    }

    settings["window.autoDetectColorScheme"] = False
    settings["window.autoDetectHighContrast"] = False

    atomic_write(vscode_settings, json.dumps(settings, indent=4))


@log_exception
def apply_user_templates(colours: dict[str, str], mode: str) -> None:
    if not user_templates_dir.is_dir():
        return

    for file in user_templates_dir.iterdir():
        if file.is_file():
            content = gen_replace_dynamic(colours, file, mode)
            atomic_write(theme_dir / file.name, content)


def apply_colours(colours: dict[str, str], mode: str) -> None:
    # Use file-based lock to prevent concurrent theme changes
    lock_file = c_state_dir / "theme.lock"
    c_state_dir.mkdir(parents=True, exist_ok=True)

    try:
        with open(lock_file, "w") as lock_fd:
            try:
                fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return

            cfg = get_config().get("theme", {})

            def check(key: str) -> bool:
                return cfg[key] if key in cfg else True

            if check("enableTerm"):
                apply_terms(gen_sequences(colours))
            if check("enableHypr"):
                apply_hypr(gen_lua(colours) if is_lua_config() else gen_conf(colours))
            if check("enableDiscord"):
                apply_discord(gen_scss(colours))
            if check("enableSpicetify"):
                apply_spicetify(colours, mode)
            if check("enablePandora"):
                apply_pandora(colours, mode)
            if check("enableFuzzel"):
                apply_fuzzel(colours)
            if check("enableBtop"):
                apply_btop(colours)
            if check("enableNvtop"):
                apply_nvtop(colours)
            if check("enableHtop"):
                apply_htop(colours)
            icon_theme = cfg.get(f"iconTheme{mode.capitalize()}") or cfg.get("iconTheme")
            if check("enableGtk"):
                apply_gtk(colours, mode, icon_theme)
            if check("enableQt"):
                apply_qt(colours, mode, icon_theme)
            if check("enableWarp"):
                apply_warp(colours, mode)
            if check("enableChromium"):
                apply_chromium(colours)
            if check("enableZed"):
                apply_zed(colours, mode)
            if check("enableCava"):
                apply_cava(colours)
            if check("enableObsidian"):
                apply_obsidian(colours, mode)
            if check("enableVscode"):
                apply_vscode(colours, mode)
            apply_user_templates(colours, mode)

            if post_hook := cfg.get("postHook"):
                scheme = get_scheme()
                subprocess.run(
                    post_hook,
                    shell=True,
                    env={
                        **os.environ,
                        "SCHEME_NAME": scheme.name,
                        "SCHEME_FLAVOUR": scheme.flavour,
                        "SCHEME_MODE": scheme.mode,
                        "SCHEME_VARIANT": scheme.variant,
                        "SCHEME_COLOURS": json.dumps(scheme.colours),
                    },
                    stderr=subprocess.DEVNULL,
                )

    finally:
        try:
            lock_file.unlink()
        except FileNotFoundError:
            pass
