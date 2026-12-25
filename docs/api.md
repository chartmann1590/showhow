# API

**Contents:** [Get a token](#get-a-token) · [Make a guide from a video](#make-a-guide-from-a-video) · [Files](#files)

The web and desktop apps use the same JSON API, under `/api`. The full schema is at `/api/openapi.json` on your server.

## Get a token

```bash
S=https://guides.example.com
curl -s $S/api/device/start -H 'Content-Type: application/json' -d '{"label":"My script"}'
# open $S + "path" in a browser and approve, then:
curl -s $S/api/device/token -H 'Content-Type: application/json' -d '{"device_code":"..."}'
```

Send it as `Authorization: Bearer <token>`. Revoke it under **Settings → Devices**.

## Make a guide from a video

```bash
H="Authorization: Bearer $TOKEN"
ID=$(curl -s $S/api/recordings -H "$H" -H 'Content-Type: application/json' -d '{"title":""}' | jq -r .id)

# Send pieces of up to 32 MB. "offset" is how many bytes the server already has.
curl -s -X PUT "$S/api/recordings/$ID/upload?offset=0" -H "$H" --data-binary @task.mp4

curl -s $S/api/recordings/$ID/finish -H "$H" -H 'Content-Type: application/json' -d '{}'
curl -s $S/api/recordings/$ID -H "$H" | jq '{status, stage, progress}'
curl -s $S/api/recordings/$ID/export/pdf -H "$H" -o guide.pdf
```

To make a guide from a YouTube video instead, send its address. The answer is the new recording:

```bash
curl -s $S/api/recordings/link -H "$H" -H 'Content-Type: application/json' -d '{"url":"https://youtu.be/VIDEO_ID"}'
```

A wrong offset returns `409` with the right one in `detail.offset`, so uploads can resume.

`finish` also accepts:

| Field | Meaning |
| --- | --- |
| `duration` | Length in seconds as timed by the recorder |
| `crop` | `{x, y, w, h}` as fractions of the picture |
| `events` | `{"type":"click","t":2.3,"x":0.5,"y":0.1}` (a drag adds `x2`, `y2` and `end`, where and when it was let go), `{"type":"typing","t":4,"end":6.5}` or `{"type":"shortcut","t":8,"keys":"Ctrl+S"}`. Positions are fractions of the whole picture, before cropping. |

## Files

`/api/recordings/{id}/files/` serves `video.mp4`, `captioned.mp4`, `captions.vtt`, `captions.srt` and `poster.jpg`. Exports are `/export/pdf` and `/export/markdown`.
