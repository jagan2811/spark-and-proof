"""OAuth for the channel owner's account (upload, captions, analytics)."""
from __future__ import annotations

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from .config import CONFIG_DIR

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",       # captions.insert, thumbnails.set
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]
CLIENT_SECRET = CONFIG_DIR / "client_secret.json"
TOKEN = CONFIG_DIR / "token.json"


def credentials(interactive: bool = False) -> Credentials:
    creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES) if TOKEN.exists() else None
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except RefreshError:   # revoked or expired for good (e.g. an app in testing mode): needs a fresh login
            if not interactive:
                raise
            creds = None
    if creds and creds.valid:
        pass
    elif not interactive:
        raise RuntimeError("YouTube is not authorised yet: run `python -m ytauto auth-youtube` once.")
    else:
        if not CLIENT_SECRET.exists():
            raise RuntimeError(f"Put your OAuth desktop client file at {CLIENT_SECRET} (see README).")
        creds = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET), SCOPES).run_local_server(port=0)
    TOKEN.write_text(creds.to_json(), encoding="utf-8")
    return creds


def youtube():
    return build("youtube", "v3", credentials=credentials(), cache_discovery=False)


def analytics():
    return build("youtubeAnalytics", "v2", credentials=credentials(), cache_discovery=False)
