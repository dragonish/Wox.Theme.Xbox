from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

I18N_PREFIX = "i18n:"
PLACEHOLDER_PATTERN = re.compile(r"\{\{\.[A-Za-z]+\}\}")
GITHUB_REPO_PATTERN = re.compile(
    r"^(?:https?://|git@)?(?:www\.)?github\.com[:/]+([^/]+)/([^/]+?)(?:\.git)?/?$"
)
THEME_ASSET_PATTERN = re.compile(r"-c\s+(\S+\.wox-theme)")
THEME_ASSET_EXTENSION = ".wox-theme"
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
SCREENSHOT_DIRECTORIES = ("", "assets", "images")
SCREENSHOT_ALL_DIRECTORY = "screenshots"
DEFAULT_MIN_WOX_VERSION = "2.4.5"
DEFAULT_OUTLINE_WIDTH = 2
TEMPLATE_ASSET_NAME = "template.wox-theme"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate the Wox theme store entry and pull request body in docs/.",
    )
    parser.add_argument("--root", default=".", help="Theme project root directory (default: current directory)")
    parser.add_argument("--output-dir", default="docs", help="Output directory relative to root (default: docs)")
    parser.add_argument("--branch", default="main", help="Default branch used for raw URLs (default: main)")
    parser.add_argument(
        "--screenshot",
        action="append",
        default=[],
        metavar="PATH_OR_URL",
        help="Screenshot path or URL. Repeat for multiple screenshots; overrides auto-detection.",
    )
    parser.add_argument("--repo", metavar="URL", help="Repository URL; overrides the git remote")
    parser.add_argument(
        "--asset",
        metavar="NAME",
        help="Release asset file name; overrides the name parsed from the Makefile",
    )
    parser.add_argument(
        "--date",
        metavar="YYYY-MM-DD HH:MM:SS",
        help="Timestamp for DateCreated and DateUpdated (default: current local time)",
    )
    parser.add_argument(
        "--no-image-theme",
        action="store_true",
        help="Write ImageTheme as false; defaults to true because packaged themes ship image assets",
    )
    parser.add_argument(
        "--minimal-icon-colors",
        action="store_true",
        help="Only emit Background, Query and Selected in IconColors",
    )
    return parser.parse_args()


def print_message(text: str, file=sys.stdout) -> None:
    try:
        print(text, file=file)
    except UnicodeEncodeError:
        encoding = getattr(file, "encoding", None) or "utf-8"
        print(text.encode(encoding, errors="replace").decode(encoding), file=file)


def load_json(path: Path) -> dict[str, object]:
    return json.loads(path.read_text(encoding="utf-8"))


def is_placeholder(value: object) -> bool:
    return isinstance(value, str) and bool(PLACEHOLDER_PATTERN.fullmatch(value.strip()))


def normalize_repo_url(value: str) -> str | None:
    value = value.strip()
    if not value:
        return None
    match = GITHUB_REPO_PATTERN.match(value)
    if match:
        return f"https://github.com/{match.group(1)}/{match.group(2)}"
    if value.startswith(("http://", "https://")):
        return value.rstrip("/")
    return None


def read_git_remotes(root: Path) -> list[tuple[str, str]]:
    try:
        result = subprocess.run(
            ["git", "remote", "-v"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return []
    if result.returncode != 0:
        return []

    remotes: list[tuple[str, str]] = []
    seen: set[str] = set()
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        name, url = parts[0], parts[1]
        if name in seen:
            continue
        seen.add(name)
        remotes.append((name, url))
    return remotes


def resolve_repo_url(root: Path, override: str | None) -> str:
    if override:
        normalized = normalize_repo_url(override)
        if not normalized or not parse_github_repo(normalized):
            raise SystemExit(f"--repo is not a usable GitHub repository URL: {override}")
        return normalized

    remotes = read_git_remotes(root)
    ordered = [url for name, url in remotes if name == "origin"]
    ordered += [url for name, url in remotes if name == "github"]
    ordered += [url for name, url in remotes if name not in ("origin", "github")]

    for url in ordered:
        normalized = normalize_repo_url(url)
        if normalized and parse_github_repo(normalized):
            return normalized

    raise SystemExit(
        "Could not determine the GitHub repository URL from the git remotes. "
        "Add a github.com remote or pass --repo https://github.com/<owner>/<repo>."
    )


def asset_name_from_makefile(root: Path) -> str | None:
    makefile = root / "Makefile"
    if not makefile.exists():
        return None
    match = THEME_ASSET_PATTERN.search(makefile.read_text(encoding="utf-8"))
    if not match:
        return None
    name = match.group(1).strip()
    if not name or is_placeholder(name):
        return None
    return name


def resolve_asset_name(root: Path, override: str | None) -> str:
    if override:
        name = override.strip()
        if not name:
            raise SystemExit("--asset must not be empty.")
        return name if name.lower().endswith(THEME_ASSET_EXTENSION) else f"{name}{THEME_ASSET_EXTENSION}"

    name = asset_name_from_makefile(root)
    if name:
        if name == TEMPLATE_ASSET_NAME:
            print_message(
                f"Warning: the Makefile still packages {TEMPLATE_ASSET_NAME}. "
                "Rename it to '<your-theme>.wox-theme' or pass --asset.",
                file=sys.stderr,
            )
        return name

    packaged = sorted(root.glob(f"*{THEME_ASSET_EXTENSION}"))
    if len(packaged) == 1:
        return packaged[0].name

    raise SystemExit(
        "Could not determine the release asset name. "
        "Package the theme as <your-theme>.wox-theme in the Makefile or pass --asset."
    )


def parse_color(value: object) -> tuple[float, float, float, float] | None:
    """Parse a Wox theme color into RGBA with alpha in the 0..1 range."""
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if not text:
        return None
    if text == "transparent":
        return (0.0, 0.0, 0.0, 0.0)
    if text.startswith("#"):
        digits = text[1:]
        if len(digits) == 3:
            digits = "".join(ch * 2 for ch in digits) + "ff"
        elif len(digits) == 4:
            digits = "".join(ch * 2 for ch in digits)
        elif len(digits) == 6:
            digits += "ff"
        elif len(digits) != 8:
            return None
        try:
            red, green, blue, alpha = (int(digits[index : index + 2], 16) for index in (0, 2, 4, 6))
        except ValueError:
            return None
        return (float(red), float(green), float(blue), alpha / 255)
    match = re.fullmatch(r"rgba?\(([^)]*)\)", text)
    if not match:
        return None
    parts = [part.strip() for part in match.group(1).split(",")]
    if len(parts) not in (3, 4):
        return None
    try:
        red, green, blue = (float(part) for part in parts[:3])
    except ValueError:
        return None
    alpha = 1.0
    if len(parts) == 4:
        try:
            alpha = float(parts[3])
        except ValueError:
            return None
        if alpha > 1:
            alpha /= 255
    return (red, green, blue, max(0.0, min(1.0, alpha)))


def visible_color(value: object) -> str | None:
    """Return the color when it is non-empty and not fully transparent."""
    parsed = parse_color(value)
    if parsed is None or parsed[3] <= 0:
        return None
    return str(value).strip()


def with_opacity(value: object, opacity: float) -> str | None:
    """Blend a color onto its own alpha, mirroring themeColorOpacity."""
    parsed = parse_color(value)
    if parsed is None:
        return None
    red, green, blue, alpha = parsed
    blended = round(max(0.0, min(1.0, alpha * opacity)) * 255)
    return f"#{round(red):02X}{round(green):02X}{round(blue):02X}{blended:02X}"


def int_value(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def first_visible(theme: dict[str, object], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        color = visible_color(theme.get(key))
        if color:
            return color
    return None


def resolve_outline(theme: dict[str, object]) -> tuple[str, int] | None:
    """Mirror themeSwatchOutline: only authored visible window chrome becomes an outline."""
    width = int_value(theme.get("AppBorderWidth"))
    if width is not None and width <= 0:
        return None

    color = visible_color(theme.get("AppBorderColor"))
    if color:
        return color, width if width is not None and width > 0 else DEFAULT_OUTLINE_WIDTH
    if width is None:
        return None

    # No authored border color: the runtime falls back to the 16% text divider.
    divider = with_opacity(theme.get("BaseTextColor"), 0.16)
    color = visible_color(divider)
    if not color:
        return None
    return color, width


def build_icon_colors(theme: dict[str, object], minimal: bool) -> dict[str, object]:
    background = first_visible(
        theme,
        ("AppContentBackgroundColor", "AppBackgroundColor", "BaseBackgroundColor"),
    )
    query = first_visible(
        theme,
        ("QueryBoxBackgroundColor", "ActionQueryBoxBackgroundColor", "BaseBackgroundColor"),
    )
    selected = first_visible(
        theme,
        ("ResultItemActiveBackgroundColor", "ActionItemActiveBackgroundColor", "BaseAccentColor"),
    )

    missing = [
        name
        for name, value in (("Background", background), ("Query", query), ("Selected", selected))
        if not value
    ]
    if missing:
        raise SystemExit(
            "theme.json is missing colors for IconColors: "
            + ", ".join(missing)
            + ". Author the matching AppContentBackgroundColor/QueryBoxBackgroundColor/"
            "ResultItemActiveBackgroundColor or Base* colors first."
        )

    colors: dict[str, object] = {
        "Background": background,
        "Query": query,
        "Selected": selected,
    }
    if minimal:
        return colors

    outline = resolve_outline(theme)
    if outline:
        colors["Outline"], colors["OutlineWidth"] = outline

    thickness = int_value(theme.get("QuerySeparatorThickness"))
    separator = visible_color(theme.get("QuerySeparatorColor"))
    if thickness is not None and thickness > 0 and separator:
        colors["Separator"] = separator

    indicator_width = int_value(theme.get("ResultItemActiveIndicatorWidth"))
    if indicator_width is not None and indicator_width > 0:
        indicator = first_visible(
            theme,
            (
                "ResultItemActiveIndicatorColor",
                "ResultItemActiveBorderLeftColor",
                "QueryBoxCursorColor",
                "BaseAccentColor",
            ),
        )
        if indicator:
            colors["Indicator"] = indicator

    return colors


def i18n_key(value: object) -> str | None:
    if not isinstance(value, str) or not value.startswith(I18N_PREFIX):
        return None
    key = value[len(I18N_PREFIX) :].strip()
    return key or None


def build_i18n(theme: dict[str, object]) -> dict[str, dict[str, str]]:
    ordered_keys: list[str] = []
    for field in ("ThemeName", "Description"):
        key = i18n_key(theme.get(field))
        if key and key not in ordered_keys:
            ordered_keys.append(key)
    if not ordered_keys:
        return {}

    source = theme.get("I18n")
    if not isinstance(source, dict):
        return {}

    result: dict[str, dict[str, str]] = {}
    for locale, values in source.items():
        if not isinstance(values, dict):
            continue
        entry: dict[str, str] = {}
        for key in ordered_keys:
            value = values.get(key)
            if isinstance(value, str) and value.strip():
                entry[key] = value
        if entry:
            result[locale] = entry
    return result


def translated_text(
    i18n: dict[str, dict[str, str]],
    key: str | None,
    fallback: str,
) -> str:
    if not key:
        return fallback
    for locale in ("en_US", "zh_CN"):
        values = i18n.get(locale)
        if isinstance(values, dict) and values.get(key):
            return values[key]
    for values in i18n.values():
        if isinstance(values, dict) and values.get(key):
            return values[key]
    return fallback


def parse_github_repo(repo_url: str) -> tuple[str, str] | None:
    match = GITHUB_REPO_PATTERN.match(repo_url)
    if not match:
        return None
    return match.group(1), match.group(2)


def normalize_relative_path(path: str) -> str:
    normalized = path.strip().replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized.lstrip("/")


def raw_url(repo_url: str, branch: str, path: str) -> str | None:
    parsed = parse_github_repo(repo_url)
    if not parsed:
        return None
    owner, repo = parsed
    return f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{normalize_relative_path(path)}"


def is_remote(value: str) -> bool:
    return value.startswith(("http://", "https://"))


def resolve_asset(root: Path, value: str, repo_url: str, branch: str, label: str) -> str:
    if is_remote(value):
        return value
    relative = normalize_relative_path(value)
    if not (root / relative).exists():
        print_message(f"Warning: {label} file not found locally: {relative}", file=sys.stderr)
    url = raw_url(repo_url, branch, relative)
    if not url:
        raise SystemExit(f"Cannot build a public URL for {label}: {relative}")
    return url


def detect_screenshots(root: Path) -> list[str]:
    found: list[Path] = []
    for directory in SCREENSHOT_DIRECTORIES:
        base = root / directory if directory else root
        if not base.is_dir():
            continue
        for path in sorted(base.iterdir()):
            if not path.is_file() or path.suffix.lower() not in IMAGE_EXTENSIONS:
                continue
            if path.name.lower().startswith("screenshot"):
                found.append(path)

    gallery = root / SCREENSHOT_ALL_DIRECTORY
    if gallery.is_dir():
        for path in sorted(gallery.iterdir()):
            if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS:
                found.append(path)

    unique: list[Path] = []
    seen: set[Path] = set()
    for path in found:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(path)
    return [path.relative_to(root).as_posix() for path in unique]


def resolve_screenshots(
    root: Path,
    repo_url: str,
    branch: str,
    overrides: list[str],
) -> list[str]:
    if overrides:
        return [resolve_asset(root, value, repo_url, branch, "screenshot") for value in overrides]

    detected = detect_screenshots(root)
    if not detected:
        raise SystemExit(
            "No screenshot found. Add a public screenshot of the theme running in Wox "
            "(for example screenshot.jpg, assets/screenshot.png) "
            "or pass --screenshot <path-or-url>."
        )
    return [resolve_asset(root, path, repo_url, branch, "screenshot") for path in detected]


def timestamp(override: str | None) -> str:
    if override:
        try:
            datetime.strptime(override, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            raise SystemExit("--date must use the YYYY-MM-DD HH:MM:SS format.")
        return override
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def validate_theme_data(theme: dict[str, object]) -> None:
    for field in ("ThemeId", "ThemeName", "Version"):
        value = theme.get(field)
        if not isinstance(value, str) or not value.strip() or is_placeholder(value):
            raise SystemExit(f"theme.json has no usable {field}.")


def build_entry(
    theme: dict[str, object],
    *,
    repo_url: str,
    download_url: str,
    screenshots: list[str],
    icon_colors: dict[str, object],
    date: str,
    image_theme: bool,
) -> dict[str, object]:
    min_wox_version = theme.get("MinWoxVersion")
    if not isinstance(min_wox_version, str) or not min_wox_version.strip():
        min_wox_version = DEFAULT_MIN_WOX_VERSION

    entry: dict[str, object] = {
        "Id": theme.get("ThemeId", ""),
        "Name": theme.get("ThemeName", ""),
        "Author": theme.get("ThemeAuthor", ""),
        "Version": theme.get("Version", ""),
        "MinWoxVersion": min_wox_version,
        "Description": theme.get("Description", ""),
        "ImageTheme": image_theme,
        "IconColors": icon_colors,
        "Website": repo_url,
        "DownloadUrl": download_url,
        "ScreenshotUrls": screenshots,
        "DateCreated": date,
        "DateUpdated": date,
    }

    i18n = build_i18n(theme)
    if i18n:
        entry["I18n"] = i18n
    return entry


def build_pull_request(entry: dict[str, object], display_name: str, display_description: str) -> str:
    screenshots = entry.get("ScreenshotUrls")
    screenshot_lines: list[str] = []
    if isinstance(screenshots, list):
        if len(screenshots) == 1:
            screenshot_lines.append(f"- Screenshot: {screenshots[0]}")
        elif screenshots:
            screenshot_lines.append("- Screenshots:")
            screenshot_lines.extend(f"  - {url}" for url in screenshots)

    lines = [
        f"<!-- Suggested PR title: Add {display_name} theme to store -->",
        "",
        "## Summary",
        "",
        f"Add **{display_name}** theme to `store-theme.json`.",
        "",
        f"- Theme ID: `{entry['Id']}`",
        f"- Repository: {entry['Website']}",
        f"- Download: {entry['DownloadUrl']}",
        f"- Description: {display_description}",
        *screenshot_lines,
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    args = parse_args()

    root = Path(args.root).resolve()
    theme_json_path = root / "theme.json"
    if not theme_json_path.exists():
        raise SystemExit(f"theme.json not found under {root}")

    theme_data = load_json(theme_json_path)
    validate_theme_data(theme_data)

    repo_url = resolve_repo_url(root, args.repo)
    asset_name = resolve_asset_name(root, args.asset)
    download_url = f"{repo_url}/releases/latest/download/{asset_name}"

    icon_colors = build_icon_colors(theme_data, args.minimal_icon_colors)
    screenshots = resolve_screenshots(root, repo_url, args.branch, args.screenshot)
    date = timestamp(args.date)

    entry = build_entry(
        theme_data,
        repo_url=repo_url,
        download_url=download_url,
        screenshots=screenshots,
        icon_colors=icon_colors,
        date=date,
        image_theme=not args.no_image_theme,
    )

    i18n = entry.get("I18n")
    i18n_map = i18n if isinstance(i18n, dict) else {}
    fallback_name = str(theme_data.get("ThemeName", ""))
    fallback_description = str(theme_data.get("Description", ""))
    display_name = translated_text(i18n_map, i18n_key(fallback_name), fallback_name)
    display_description = translated_text(i18n_map, i18n_key(fallback_description), fallback_description)

    pull_request = build_pull_request(entry, display_name, display_description)

    output_dir = (root / args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    entry_path = output_dir / "store-theme-entry.json"
    pr_path = output_dir / "pull-request.md"
    entry_path.write_text(json.dumps(entry, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    pr_path.write_text(pull_request, encoding="utf-8")

    def display_path(path: Path) -> str:
        try:
            return path.relative_to(root).as_posix()
        except ValueError:
            return str(path)

    print_message("Generated:")
    print_message(f"  {display_path(entry_path)}")
    print_message(f"  {display_path(pr_path)}")
    print_message(f"Suggested PR title: Add {display_name} theme to store")
    return 0


if __name__ == "__main__":
    sys.exit(main())
