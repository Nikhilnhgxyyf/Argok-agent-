"""Alternate entry point: ``streamlit run app1.py`` runs the real app (``app.py``).

Some hosts (and old Streamlit Cloud app settings) expect a different main-file name. This shim keeps ``app.py`` as the single
source of truth: it just executes it as ``__main__`` so Streamlit's page and session handling behave identically.
"""
from pathlib import Path
import runpy

runpy.run_path(str(Path(__file__).resolve().with_name("app.py")), run_name="__main__")
