import json
import os
from pathlib import Path
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

def upload_to_youtube():
    meta = json.loads(Path("output/metadata.json").read_text(encoding="utf-8"))
    video_file = "output/final_short.mp4"

    creds = Credentials(
        token=None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"],
        token_uri="https://googleapis.com",
        client_id=os.environ["YT_CLIENT_ID"],
        client_secret=os.environ["YT_CLIENT_SECRET"],
        scopes=["https://googleapis.com"],
    )

    youtube = build("youtube", "v3", credentials=creds)

    body = {
        "snippet": {
            "title": meta["youtube_title"][:100],
            "description": meta["youtube_description"],
            "tags": meta["youtube_tags"],
            "categoryId": "19" if meta["channel_mode"] == "travel" else "1", # 19 = Travel & Events, 1 = Film & Animation
        },
        "status": {
            "privacyStatus": "private",  # Change to "public" when ready for 100% hands-free publishing
            "selfDeclaredMadeForKids": meta["made_for_kids"],
        },
    }

    media = MediaFileUpload(video_file, chunksize=-1, resumable=True, mimetype="video/mp4")
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    response = None
    while response is None:
        _, response = request.next_chunk()

    print(f"Uploaded successfully! Video ID: https://youtube.com{response['id']}")

if __name__ == "__main__":
    upload_to_youtube()
