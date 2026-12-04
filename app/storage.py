"""Campaign-scoped local storage paths.

A new campaign gets isolated journals, raw data, audit, reports, learner state,
sync cursors and PAPER kill-switch state. Existing .quantnifty data is never
moved or deleted; it remains available as legacy evidence.
"""
import os
import re
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

DATA_ROOT = Path(os.getenv("QUANTNIFTY_DATA_ROOT", ".quantnifty")).expanduser()
CAMPAIGN_ID = os.getenv("QUANTNIFTY_CAMPAIGN_ID", "legacy").strip() or "legacy"
if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", CAMPAIGN_ID):
    raise ValueError("QUANTNIFTY_CAMPAIGN_ID must contain only letters, digits, dot, underscore or hyphen")
LEGACY_DATA_ROOT = Path(".quantnifty")


def prior_campaign_open_position_paths(
    data_root: Path | None = None,
    legacy_data_root: Path | None = None,
) -> list[Path]:
    """Find persisted PAPER positions outside the currently selected campaign.

    A fresh campaign may isolate old journals and reports, but it must never
    silently abandon an open position from the legacy root or another
    campaign. Presence is treated as a review requirement; this helper does
    not read, move, delete, or modify any position state.
    """
    current_root = Path(data_root or DATA_ROOT).expanduser()
    legacy_root = Path(legacy_data_root or LEGACY_DATA_ROOT).expanduser()
    current_position = (current_root / "open_position.json").resolve()
    candidates = [legacy_root / "open_position.json"]
    campaigns_root = legacy_root / "campaigns"

    try:
        campaign_dirs = sorted(
            (path for path in campaigns_root.iterdir() if path.is_dir()),
            key=lambda path: path.name,
        )
    except FileNotFoundError:
        campaign_dirs = []
    except OSError as exc:
        raise RuntimeError(
            f"Cannot inspect prior campaign position states under {campaigns_root}: {exc}"
        ) from exc

    candidates.extend(path / "open_position.json" for path in campaign_dirs)
    found: list[Path] = []
    seen: set[Path] = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError as exc:
            raise RuntimeError(
                f"Cannot resolve prior campaign position state {candidate}: {exc}"
            ) from exc
        if resolved == current_position or resolved in seen:
            continue
        seen.add(resolved)
        try:
            candidate.stat()
        except FileNotFoundError:
            continue
        except OSError:
            # An unreadable state path is not safe to treat as absent.
            found.append(candidate)
        else:
            found.append(candidate)
    return found
