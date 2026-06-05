"""Processor configuration.

Read from Catalyst environment variables (set per function in the console).
Plain os.environ per the runbook — no pydantic-settings. See design note §2a.
"""
import os

# Source / destination routing
SOURCE = os.environ.get("SOURCE", "retell")          # "retell" | "stub"
DESTINATION = os.environ.get("DESTINATION", "zoho")  # "zoho" | "stub"

# Zoho CRM
ZOHO_CLIENT_ID = os.environ.get("ZOHO_CLIENT_ID", "")
ZOHO_CLIENT_SECRET = os.environ.get("ZOHO_CLIENT_SECRET", "")
ZOHO_REFRESH_TOKEN = os.environ.get("ZOHO_REFRESH_TOKEN", "")
ZOHO_BASE_URL = os.environ.get("ZOHO_BASE_URL", "https://www.zohoapis.com")
ZOHO_ACCOUNTS_URL = os.environ.get("ZOHO_ACCOUNTS_URL", "https://accounts.zoho.com")
ZOHO_MODULE = os.environ.get("ZOHO_MODULE", "Intake_Calls")

# Dead-letter — numeric Catalyst File Store folder id (empty -> log fallback)
FILESTORE_FOLDER_ID = os.environ.get("FILESTORE_FOLDER_ID", "")

# Runtime
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")
