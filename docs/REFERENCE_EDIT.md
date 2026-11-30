# Reference edits

Use a local reference video to measure the format and timeline of a proposed edit. Render with footage you have rights to use, using an editable shot plan. Reelly returns a local comparison page, an MP4 and a verification receipt.

```sh
uv run reelly reference analyze "reference.mp4" --fps 60 --out reference.json
uv run reelly reference render reference.json plan.json --out review
```

The analysis reports the canvas, picture duration, measured loudness and proposed hard cuts in output frame numbers. It keeps weaker cut candidates with their source times and scores. A camera move or a flash can produce a candidate. Check the proposed `cuts` list against the reference, then correct it if needed. The source's nominal frame rate selects the output frame rate by default. Use `--fps` for an explicit supported rate.

## Plan the owned shots

The number of shots equals the number of cut points plus one. Reelly takes each shot for exactly the number of output frames assigned to its interval. Paths in the plan are relative to the plan file. For a square timeline with two cut points, a plan could be:

```json
{
  "schema": 1,
  "shots": [
    {
      "path": "gameplay-a.mp4",
      "start_s": 12.4,
      "crop": {"size": [600, 600], "keys": [[0, 180, 72], [24, 230, 100]]}
    },
    {
      "path": "gameplay-b.mp4",
      "start_s": 3.5,
      "crop": {"size": [640, 640], "keys": [[0, 560, 190]]}
    },
    {"type": "brand_slate", "studio": "studio"}
  ]
}
```

- Crop keys are `[frame, x, y]` in output frames and source pixels. Start at frame zero in each shot. The last key holds through that shot's end. Reelly interpolates between keys.
- Leave out `crop` to preserve the full-width picture. The source's aspect ratio must fit the output canvas. An incompatible source stops before encoding and identifies the affected shot. A continuous reference with no cuts takes one continuous owned shot.
- The optional final slate can use a local PNG (`{"type":"slate","path":"outro.png"}`) or a prebuilt PNG at `outros/<studio>-<width>x<height>.png` in the local brand kit. Prepare the canvas, logo and URL on that PNG. It gets the last interval of the measured timeline.
- The default audio setting uses the reference's measurements to normalize the owned audio. Use `"audio": "source"` in the plan to keep source levels. Silent intervals are supported. The reference audio is used for playback in the comparison only.

Use a new output directory for each render. Open `REVIEW.html` to play the pair, jump to the planned cut points and switch audio. `verification.json` records the render's frame count, dimensions, detected transitions and loudness. The editor still selects the source intervals, marks the framing and reviews the action, pace and energy. The mode does not download references or select and publish posts.

Use self-contained local MP4, MOV or M4V files with exactly one picture stream and no attached artwork. Use square pixels, bake in any display rotation and give the reference even pixel dimensions. The picture determines the timeline; measure only the first audio track up to the end of the picture. A longer soundtrack does not add frames to the edit, but remains intact in the original reference played by the review page. Use SDR footage or install FFmpeg with zscale and tonemap filters to render HDR shots. For browser playback, use a compatible reference such as an H.264 MP4.
