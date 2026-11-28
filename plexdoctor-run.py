"""Run Plex Doctor from a checkout without installing: python plexdoctor-run.py [args]"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from plexdoctor.cli import main  # noqa: E402

raise SystemExit(main())
