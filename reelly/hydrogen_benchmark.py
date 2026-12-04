"""Apply the identical whole-clip WeMM rubric to a verified public edit."""
import json

from . import hydrogen, wemm

SCHEMA = {"type": "object", "required": ["score", "evidence"], "properties": {
    "score": {"type": "integer"},
    "evidence": {"type": "array", "items": {
        "type": "object", "required": ["start", "end", "modality", "note"],
        "properties": {"start": {"type": "number"}, "end": {"type": "number"},
                       "modality": {"type": "string"}, "note": {"type": "string"}},
    }},
}}


def review(url, duration):
    try:
        hydrogen._bounded_window(0, duration, 2)
        result = hydrogen._request(
            hydrogen._unbilled_key(),
            {"type": "video", "uri": hydrogen._youtube_url(url),
             "processing": {"type": "static", "fps": 2}},
            duration, prompt=wemm.PROMPT, schema=SCHEMA,
        )
        validated = wemm._validated_response(json.dumps(result), duration)
    except hydrogen.ReviewError as exc:
        raise ValueError("Hydrogen free-tier review unavailable") from exc
    return {"model": hydrogen.MODEL, "input_mode": "public_youtube_url",
            "duration_seconds": duration, **validated}
