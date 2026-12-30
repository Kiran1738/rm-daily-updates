# 📋 RM Daily Update Portal

Automated Streamlit web application replacing manual Excel entry + screenshot forwarding for daily RM updates.

## Key Features
- **Personalized Chrome Shortcut (`?rm=Devi`)**: Pre-selects each RM's name automatically from their browser bookmark.
- **1-Click Auto-Fill from Yesterday's Plan**: Pulls an RM's previous *Plan for the Next Day* directly into today's *Key Priorities*.
- **Automatic Last-Person Trigger**: The moment the final active RM submits (or marks Leave), the app automatically generates:
  1. An executive **CEO-ready PNG Snapshot** (replacing manual Excel screenshots)
  2. A formatted **Excel (`.xlsx`)** export matching the classic RM Daily Update layout
  3. An HTML summary email (and optional **Google Chat** message) sent straight to the Associate Manager.
- **Idempotent & Race-Condition Safe**: Atomic database locking guarantees the automatic email sends once per day even if two RMs click Save simultaneously.

## Quick Local Run
```bash
pip install -r requirements.txt
streamlit run app.py
```
