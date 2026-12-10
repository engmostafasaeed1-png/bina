# Hero background footage

The welcome page hero loop (`hero-1280.*`, `hero-640.*`, `hero-poster.webp`) is cut from three
stock clips from Pexels. All three are under the
[Pexels License](https://www.pexels.com/license/): free for commercial use, may be modified,
and no attribution is required. None shows a brand or logo.

| Order | Clip | Author | Source | Cut used |
| ----- | ---- | ------ | ------ | -------- |
| 1 | Aerial view of a high-rise going up, with tower cranes | Norman Rodriguez | https://www.pexels.com/video/aerial-view-of-high-rise-building-construction-37698042/ | 1–7 s (and 0–1 s to close the loop) |
| 2 | Two site engineers in hard hats reviewing a tablet | Mikael Blomkvist | https://www.pexels.com/video/a-man-and-woman-having-conversation-while-looking-at-the-construction-site-8964771/ | 1.5–7.5 s |
| 3 | Two workers tying a rebar cage | This Vikto | https://www.pexels.com/video/two-construction-workers-working-with-rebars-10294764/ | 0.5–6.5 s |

Downloaded 2026-12-09.

## How the loop was made

1-second cross-fades join the clips; the last fade runs into the first second of clip 1, which
is where the loop starts, so it repeats without a jump. 16 s, 25 fps, no audio, colours lowered
and warmed a little to sit under the dark/gold scrim.

```sh
N="scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,fps=25,setsar=1,format=yuv420p"
ffmpeg -i aerial.mp4 -i engineers.mp4 -i rebar.mp4 -filter_complex "\
[0:v]trim=1:7,setpts=PTS-STARTPTS,$N[a];[0:v]trim=0:1,setpts=PTS-STARTPTS,$N[h];\
[1:v]trim=1.5:7.5,setpts=PTS-STARTPTS,$N[b];[2:v]trim=0.5:6.5,setpts=PTS-STARTPTS,$N[c];\
[a][b]xfade=transition=fade:duration=1:offset=5[ab];[ab][c]xfade=transition=fade:duration=1:offset=10[abc];\
[abc][h]xfade=transition=fade:duration=1:offset=15,eq=saturation=0.7:brightness=-0.04:contrast=1.05,\
colorbalance=rs=0.04:gs=0.01:bs=-0.06:rm=0.03:bm=-0.04[out]" -map "[out]" -an -c:v libx264 -crf 12 master.mp4
```

| File | Encode | Size |
| ---- | ------ | ---- |
| hero-1280.webm | VP9, 2-pass, 1300 kb/s | 2.6 MB |
| hero-1280.mp4 | H.264 High, CRF 30, veryslow, faststart | 3.3 MB |
| hero-640.webm | VP9, 2-pass, 380 kb/s | 0.8 MB |
| hero-640.mp4 | H.264 High, CRF 31, veryslow, faststart | 0.9 MB |
| hero-poster.webp | first frame, WebP q55 | 0.16 MB |

## Site stills (`../site/`)

`plan.webp`, `coordinate.webp` and `build.webp` are single frames from `hero-1280.mp4` (at 2.5 s,
7.5 s and 13 s), one from each of the three clips above, scaled to 960 px wide (WebP q70). Same
Pexels License.
