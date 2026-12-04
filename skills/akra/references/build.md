# Mode `build`: voiceover → HyperFrames → render

## Model per step (read first)
Use the cheapest model that is still enough for each step. Most tokens go into `build` (reading code, iterating, snapshots), so that step does **not** use the most expensive model.

| Step | Model tier | Claude Code | Reason |
|---|---|---|---|
| `niche`, `ideas`, `script`, `shots`, title and description in `package` | strong | Opus | script quality, hook and facts decide the views |
| `build` (TTS, HyperFrames code, snapshot, render, QA) and `review` | medium | Sonnet | many mechanical steps; can look at snapshot images |
| mechanical commands (`validate`, `capacity`, `youtube_upload.py`, `youtube_stats.py pull`) | no subagent | — | one command, run it directly |

**In Claude Code:** the main session (the user picks the model, ideally Opus) writes the script, storyboard and package. `build` runs in subagents, with two fixed rules (user, 2026-11-30, after one Opus build agent cost ~$42 for one episode: 453 calls, ~99M tokens re-read by a context that kept growing):

1. **Every build subagent is Sonnet.** Pass `model: sonnet` on EVERY spawn, fix rounds and resumes included. Without it the subagent inherits the session model (Opus). Opus stays for script, storyboard, package and the final visual review.
2. **Short phase agents, not one long agent.** Cost grows with the context every call re-reads, so each phase is a fresh agent with a short brief and a small result; the next phase starts clean:
   - **A. voice + blocking:** TTS, voice preview for the user, `blocking` plan, `staging.py check` PASS, blocking sheet. Returns: the VO duration and the sheet path.
   - **B. scenes:** the scene code from the kit (`serieskit.py`, grips, envs), pose lab for new gestures, `hyperframes check`, snapshots at every beat, pose QA. Returns: the snapshot / pose-sheet paths and open problems.
   - **C. render + QA:** one full render, `qa_render.py`, close-up sheet, validation. Returns: the MP4 path, QA result, open problems.
   - **Fix round:** a NEW Sonnet agent with only the list of fixes and the file paths (not a resume of the long agent). Fixes are checked with snapshots first (`snapshot --range` for motion), then one render.
   The brief only needs paths, do not paste file contents: the Episode Package (`channels/<id>/episodes/<ep>.json`), the channel's `style-bible.md`, `references/build.md`, the project folder `render/<channel-id>/<ep-id>/`, and the phase's definition of done. A phase agent does not upload and does not dispatch other subagents.

Phase agents stay serial (8 GB RAM): wait for one to finish before sending the next. After each episode, measure: `python3 tools/session_cost.py <subagent .jsonl>` per phase. The main session then looks at the contact sheet or snapshots before handing the video to the user, with the checklist in `templates/visual-review.md` (frames from the final MP4: overview, 30 fps motion strips, 0.1 s face strips, every cut).

**Other agents** (Codex, Antigravity): if you can pick a model per task, follow the tiers in the table; if not, run everything on one model.

**Measure:** after an episode is done, check the session's token cost per model in your agent's usage report. Target: under $3 per video.

Claude builds the video. The user only makes the voiceover (when the TTS needs a user account) and watches the final result to approve it. No CapCut.

Before starting, **load the `hyperframes` skill** (and `hyperframes-cli`, `media-use` if needed). That skill holds the render rules; this file only holds the channel rules.

## 1. Voiceover
- Use the TTS version of the text from the `script` mode (`channels/<id>/episodes/<ep>-assets/tts.txt`) and the channel's fixed voice (Channel Profile → `voice`).
- **License first:** the voice is used on a monetized channel, so the TTS model or service must allow commercial use. Keep the license proof (model card / terms page, with the check date) in `channels/<id>/licenses/` and fill `voice.license`, `voice.license_url`, `voice.license_checked` in the Channel Profile. The ElevenLabs free plan is **not** commercially licensed.
- **Kokoro-82M (default, local, free, Apache-2.0):**
  - One-time setup from the project root: `uv venv --python 3.12 .venv-kokoro` then `uv pip install --python .venv-kokoro/bin/python "kokoro>=0.9.4" soundfile`. If a spaCy error appears, install the `en_core_web_sm` model into that venv. Needs `ffmpeg`.
  - `.venv-kokoro/bin/python skills/akra/scripts/kokoro_tts.py channels/<id>/episodes/<ep>.json --out render/<channel-id>/<ep-id>/assets --text-file <tts.txt> --voice am_fenrir --speed 0.95`
  - The result is `voiceover.mp3` + `transcript.json` with **per-word timing from Kokoro**, so whisper is not needed. Several `--voice` values at once produce one take per voice to compare.
  - The script checks that the words in the TTS text match the script exactly (so captions fit), trims Kokoro's built-in pauses, then adds varied pauses between lines (longer after long sentences, `?` or `:`). Emotion tags at the start of a line (`[tense]`, `[awe]`, …, see script.md) set the pace and pause of that line. Listen first: if a line sounds flat at an important moment, add or change a tag, do not raise `--speed` for the whole video.
  - Light (fine for an 8 GB Mac). Big models like Chatterbox need 16 GB+ RAM.
  - Play the result for the user (`open render/<channel-id>/<ep-id>/assets/voiceover.mp3`) and ask for approval before the build (see "Voice preview before the build" below).
- **ElevenLabs (fallback, paid plan only for monetized channels):**
  - Key in `.env` at the project root (`ELEVENLABS_API_KEY=...`, already in `.gitignore`). The user fills it in; never ask for the key to be pasted in chat.
  - `python3 scripts/elevenlabs_tts.py voices` / `models`, then `python3 scripts/elevenlabs_tts.py tts channels/<id>/episodes/<ep>.json --out render/<channel-id>/<ep-id>/assets --text-file <tts.txt> --takes 2`. Every take uses the user's character quota.
- **dots.tts (local, free, Apache-2.0) for non-English channels (e.g. `language: id`):**
  - Setup and commands are in the docstring of `scripts/dots_tts.py` (`.venv-dots/`, int4 weights in `.models/dots-tts-mlx/`, both in `.gitignore`).
  - `.venv-dots/bin/python skills/akra/scripts/dots_tts.py channels/<id>/episodes/<ep>.json --out render/<id>/<ep-id>/assets --ref channels/<id>/voice_ref.wav --ref-text-file channels/<id>/voice_ref.txt --text-file <tts.txt>`
  - About 1.5 minutes per line on an M1 8 GB (peak ~6 GB per line, which is why it runs per line). Close heavy apps first.
  - Word timing comes from whisper (`hyperframes transcribe`, channel language); lines whose word count does not match use an estimate and are reported, so check those captions.
- **ElevenLabs cast (channel with several characters):** one voice per character. `python3 skills/akra/scripts/elevenlabs_tts.py cast <ep.json> --out render/<channel>/<ep>/assets --text-file channels/<id>/episodes/<ep>-assets/tts.txt --speed 1.06`; lines start with `NARRATOR:`/`<CHARACTER NAME>:` (names from `voice.cast`; untagged lines go to the first cast entry), `[pause N]` for N seconds of silence (e.g. between counted reps). The transcript has a `speaker` field for per-character lip-sync. Very short lines in an Indonesian channel can sound like Malay: regenerate them with `--lang id --lang-lines <line numbers, starting at 0>`; other lines stay from the cache.
- **Pronunciation dictionary (per channel):** words the voice says wrong (abbreviations, slang, brand names) go in `channel.json` → `voice.pronunciations`, a map of written → spoken, e.g. `{"HP": "hape", "HP-nya": "hapenya"}`. `elevenlabs_tts.py` (`tts`, `cast`, `preview`) and `kokoro_tts.py` apply it to every line automatically: whole words only (a hyphenated form needs its own entry), case-sensitive, longest entry first. Captions and the word check keep the written form. For a one-off, write it inline in `tts.txt`: `HP{hape}`. With Kokoro keep the spoken form one word. `validate-channel` checks the map.
- **Voice preview before the build (required):** right after TTS and before any scene work, send the user a short voice preview and wait for their OK on the voice. This matters most when a voice, a cast member or the model changes.
  - Cast: `python3 skills/akra/scripts/elevenlabs_tts.py preview <ep.json> --out render/<channel>/<ep>/assets --text-file <tts.txt> [--lines 2]` renders the first 1–2 lines of each cast voice into `assets/voice_preview.mp3` (cached, so the full `cast` run re-uses them).
  - One voice: send the first 10–15 s of `voiceover.mp3` (`ffmpeg -i voiceover.mp3 -t 15 voice_preview.mp3`), or the full voiceover.
  - Build only after the OK. A rejected voice costs one TTS run; a rejected voice after the build costs the whole build.
- **Voice finishing (optional, cast voiceovers):** `python3 skills/akra/scripts/voice_fx.py render/<channel>/<ep>/assets --text-file <tts.txt>` runs after `cast` and before the build. It needs no downloads and makes no paid calls.
  - What it does: each speaker gets their own tone (EQ, light compression), each room gets its own small echo, and a very quiet room tone fills the pauses.
  - Rooms: put `# @room <name>` comment lines in `tts.txt`. TTS skips comments, and the room applies to the lines below the marker.
  - Settings: `channel.json` → `voice.fx` sets the speakers (`highpass`, `bass_db`, `presence_db`, `treble_db`, `lowpass`, `comp`) and maps rooms to presets (`dry`, `small`, `medium`, `tile`, `open`, optional `tone_db`).
  - Re-running: the first run saves the take as `voiceover_raw.mp3`, and every run starts again from it, so tune and re-run freely.
  - Timing: word timings never move, so captions and lip-sync stay valid.
  - Use it to make the voices sound like they are in the room. It is not a way to hide that a voice is synthetic.
  - Listen to the result before the build.
- **Other TTS / manual:** save the MP3 as `render/<channel-id>/<ep-id>/assets/voiceover.mp3`, then transcribe it to get **per-word timing** (see the `media-use` skill) and save it as `assets/transcript.json`.
- **Normalize to stereo WAV (`-ac 2`):** after TTS and optional `voice_fx.py`, normalize `voiceover.mp3` to stereo 48 kHz WAV (`ffmpeg -v error -y -i assets/voiceover.mp3 -af loudnorm=I=-14.0:TP=-1.5:LRA=11 -ar 48000 -ac 2 assets/voiceover_norm.wav`). Leaving it mono triggers a ~+3 dB mix boost in HyperFrames and can fail the `qa_render.py` loudness gate.
- Adjust `t_start`/`t_end` in `shots[]` to the real word timing, fill `vo_duration` with the MP3 duration (ffprobe), then validate again.
- Captions use the script text, not the whisper text; match words to timing by **position** (whisper can mishear, e.g. "used" → "use").

## 1b. Blocking (before build)
For a house-map env (id `house_*`, or a prefix listed in `library/house_map.json`), plan where everyone stands **before** writing scene code (schema: `references/shot-plan.md`, "Blocking plan"):
1. Write `blocking` in the Episode Package: one entry per beat, one camera variant, the cast on the env's layout row (`env.stage(variant)`) or within 60 cm of it, a reason for anyone farther, the `reach` of every limb that swings near someone or a prop, and the `interacts` pairs.
2. `python3 skills/akra/scripts/staging.py check channels/<id>/episodes/<ep>.json` must PASS.
3. `python3 skills/akra/scripts/staging.py sheet channels/<id>/episodes/<ep>.json`, then **look at** `blocking_sheet.png`: does each beat read at phone size (nobody tiny in the back, nobody cut by the frame or the caption band, the limb clear of the cat and props)?
4. Build from the plan: each character's feet at `floor_to_screen(variant, x, y)` and scale `rig_scale(variant, x, y)` of its planned spot. Pose QA (`staging` check) FAILs when a built character is more than 40 px from its planned feet or more than 8 % off its planned scale; change the plan first (check + sheet again), never only the build.

## 2. HyperFrames project
- One project per episode in `render/<channel-id>/<ep-id>/` (`render/<ep-id>/` without a channel folder is the legacy layout, `"render_layout": "flat"` in `channel.json`), copied from the template `render/_template/` (`cp -r render/_template <folder>`). Read `render/_template/README.md`. Brand (colors, font, brand text, language) is read from `brand`/`language` in the Channel Profile through `channelcfg.py`.
- Template files:
  - `hf.py` = the shared part (brand, layout, captions, audio, index). Do not change it per episode.
  - `build.py` = scenes `sNN(p, d, shot)`, `SCENES`, `SFX`. Shots not drawn yet show as storyboard cards, so the project can be built and previewed right away.
  - `scenekit.py` = shared helpers, do not copy them again per episode:
    - episode data: `load`, `timer` (`at(shot, "word")`), `abs_t` for SFX;
    - timeline: `pop`, `fade`, `shake`, `push`, `move`, `bob`, `show_now`;
    - camera grammar: `cam`, `creep`, `punch`, `kick`, `roll`, `glide`, `lead` (see "Camera grammar" below);
    - text: `t`, `BRAND`, `banner`, `pill`;
    - background: `bake_envs` (backgrounds baked to PNG) and `finish` (top band, caption band, grade, grain).

    `build.py` should only hold the scenes of that episode. Put the episode's props and environments in `envNN.py`.
  - Start from the template's `build.py`: every shot is a storyboard card until you give it a scene function.
- `build.py` reads the Episode Package (`shots[]`) and `assets/transcript.json`, then produces `index.html`.
- **Reusable items (optional):** environments and other items you registered with the library engine come from `Library` (`L = Library(HERE, channelcfg.locate(HERE)[1])`; see `references/library.md`). Everything else is drawn in the episode's scene functions.
- Each `diagram` scene = one animation block (HTML/SVG, plus a Three.js layer if the style bible asks for a 3D main object) animated with the style bible's motion engine (see "Motion engines" below), following the shot description.
- **Lighting for cartoon channels** (optional; only if `channel.json` has `"lighting"` and this installation has `references/lighting.md`): soft room + light on the characters, see that file.
- **Cinematic depth** (if the style bible asks for it): use `depth.py` from the template.
  - `depth.layers()` builds far/mid/near layers with blur, bloom and light spots.
  - `depth.hero_light()` + `depth.cast_shadow()` give a warm key light, cyan rim light, bottom shadow and a cast shadow on the main object.
  - `depth.grade()` adds color grade, vignette and grain.
  - **Bake static layers** with `depth.bake()`: the background (far + mid) becomes one PNG, the near layer becomes a separate transparent PNG in front of the main object. SVG blur is recomputed every frame, so only the main object, the diagram and small parallax are left live. PNGs are stored in `assets/bg/` and only re-rendered when the picture changes (needs Google Chrome).
  - The background covers the whole frame, so the channel brand is drawn inside the scene.
- **Real objects** (if the style bible asks for it). Helpers are in `depth.py`:
  - `material(p, eid, "steel"|"chrome"|"ceramic"|"plastic"|"glass"|"wood"|"rubber")` → material gradient. Fill it with the object's shape, then `hero_light()` on top.
  - `sheen(p, eid, d, box)` → a gloss strip GSAP can slide (`#{p}-{eid}-hl`) so the object feels like it turns or moves.
  - `texture(p, eid, d)` → fine noise for metal, paper, food. Static, so better baked.
  - `data_overlay(p, eid, d, bands)` → a thermal, pressure or flow layer clipped to the object's shape; each band (`-b0`, `-b1`, …) is switched on one at a time.
  - `soft_steam(p, eid, x, y)` → blurred steam; `perspective(points)` → far edge for a 3/4 look.
  - `plate(p, eid, x, y, w, h, fill, rot)` → rounded banner/badge plate; shadow and bevel are clipped to its shape (put the text on top).
  - Object drawing order: cast shadow → shape + material → texture → `hero_light` → small details → gloss → overlay → arrows and labels.
- **Motion engines (read the style bible, section 6 "Motion engine").** GSAP stays the HyperFrames clock: the root timeline, scene cuts and crossfades in `hf.py`, and the small `scenekit` helpers. What moves inside a scene is written with the engine the style bible names:
  - **anime.js v4** (`animekit.py`, the default for new episodes): `html, js = animekit.scene(p, d, body)`. `body` creates animations with `autoplay: false` and returns them: staggers over many parts, SVG line drawing (`svg.createDrawable`), morphs, keyframes, `outBack`/`outElastic` pops. Times are milliseconds from the scene start. To drive a character rig or anything anime.js cannot reach, animate a plain object and redraw from it: `return { anims: tl, after: (t) => redraw(state) }`.
  - **Three.js** (`three3d.py`, when the style bible says the main object is 3D): `html, js = three3d.scene(p, d, body, region=(x, y, w, h))`. `body` builds the object and returns `update(t)`, a pure function of the scene's local time (camera orbit or dolly, parts that turn, open or explode). Helpers inside: `THREE`, `scene`, `camera`, `renderer`, `rand()` (seeded), `seg`, `ease`, `lerp`, `W`, `H`, plus a warm-key/cool-rim light rig. Build the object from real parts (lathe for round bodies, capsules for handles, metal/plastic `MeshStandardMaterial` with a `RoomEnvironment` reflection) so it is recognisable in one second without a label.
  - **3D world with 2D character cards** (`env3d.py`, a town, a road, a room built from CC0 models): put `env3d.prelude(preset, view=(x, z))` in front of the `three3d.scene` body and pass `lights=False`. It gives `env`: light presets `"day"` (side sun, blue sky) and `"golden"` (low sun with a sun disc, peach sky, blue-violet shade), with the sun placed from the shot's view direction; ink outlines on the world (never on the cards); a lens blur (`env.blur` px, `env.focusOn(card)`); `env.load`/`env.put` for `.glb` models (`noink: true` for flat ground detail); `await env.card(pngs, {h, x, z})` for a character that takes the scene light, casts a shadow and has a contact shadow (`.pose(i)`, `.face()`); `env.unlit(mesh)` for painted signs; `env.creep(t, t0)` so the camera never stops dead. Credit the model pack (e.g. Kenney, CC0) in the description.
  - The scene function returns `(svg, js, html)`: the html layer sits under the scene's SVG, so labels, arrows, overlays, captions and the brand stay in SVG on top. A 3D scene with anime.js labels returns both: `html = h3d + "\n" + hanim`, `js = j3d + janim`. To pin a label to a 3D part, project it in `update(t)` (`part.getWorldPosition(v); v.project(camera)`, after `camera.updateMatrixWorld()`) and set the label group's `transform`.
  - The background environment stays a baked PNG (`depth.bake()` / `bake_envs`) behind the canvas; only the hero object is live 3D.
  - Both engines are seeked by the scene's GSAP clock, so frames render in any order. Never use `requestAnimationFrame`, timers or `Math.random`; never animate one property of one element from both GSAP and anime.js.
  - Check: `npx hyperframes snapshot --at 1,0,1 --no-end` must give two byte-identical frames at 1 s. WebGL is heavier than SVG: one hero object per 3D scene, few lights, no heavy post effects, especially on 8 GB machines.
- **Characters (optional, if a scene contains people).** No character rig ships with akra. Draw people as SVG in the scene functions (or in `envNN.py` helpers), or register your own items and rig with the library engine (`references/library.md`). Either way:
  - One fixed look per character (hair, clothes, accessories) in all of the episode's scenes, defined once and reused.
  - One clear pose or gesture per story beat, triggered on a narration word (`at(shot, "word")`); deliberate stillness beats constant motion.
  - The mouth moves only while that character speaks on screen; the narrator never moves a character's mouth.
  - **IDs must be unique:** a character's id must not equal a pill/banner id (e.g. pill `{p}-dw` + character `{p}-wr`), because `fade()` on the pill would also hide the character.
  - **GSAP + SVG `transform`:** never put a static `transform="translate(x,y) rotate(...)"` on the same `<g id="...">` targeted by a GSAP `x`/`y`/`scale` tween — GSAP overwrites the SVG `transform` attribute and shifts the element to `(0, 0)`. Put the target `id` on an outer `<g>` and the static `transform` on an inner `<g>`.
  - **Decorative prop text (`data-layout-ignore="true"`):** mark non-UI `<text>` inside SVG props (wall signs, calendars, receipts, labels) with `data-layout-ignore="true"` so `hyperframes check` does not emit false-positive layout/overlap warnings.
  - A character does not replace the object being explained: they point at, hold or react to it.
  - If `references/` holds a `rig*.md` file, follow it for the rig API.
- **Character timing "on twos" (optional, only with a rig that supports it; see its `rig*.md`).** Hand-drawn look: each character drawing holds for 2 frames at 30 fps while everything else stays smooth.
  - Turn it on per channel with `channel.json` → `brand.motion: "twos"`, or per episode with `"motion": "twos"` (or `"ones"`) in the Episode Package; the episode value wins. `hf.motion_tag()` writes the flag into `index.html`; the default `"ones"` writes nothing, so existing episodes build byte-identical.
  - On twos: the character's pose, face, blink, lip sync and the props the rig draws, plus the character's own travel when it uses `serieskit.char_move_js()` / `twos_ease()` (walking on the character wrapper, a prop overlay tweened next to a hand). Travel follows the drawings so a planted foot never slides on the odd frame.
  - Smooth at 30 fps: camera (`cam`, `creep`, `punch`, `kick`, `glide`, `push`), captions and word highlights, serieskit cards and pills, `cues.py` cues, ambient effects, Three.js. Never use `twos_ease` on a camera move.
  - `qa_render` needs no change: the flicker and pop rows only flag a frame that differs from BOTH neighbours, and a 2-frame hold always equals one of them. `serieskit.on_twos(t)` is the same snap in Python.
  - Verify with `snapshot --range <t>,<t+0.2333> --frames 8 --no-end`: the characters change only every 2nd frame, the camera and captions every frame.
- `stock` shots (if any) are added as media clips from `assets/`, with the source credit in the description.

## 3. Required layers (same in every episode)
Policy gate: YT-COPY-1, YT-COPY-2, YT-SYN-1, YT-SHORT-1 in youtube-policy.md.
- **Word-by-word captions:** from `assets/transcript.json`, at most 3–4 words shown at once, the word being spoken lights up in the accent colour. Position bottom-center, outside the YouTube button area (right side and bottom 20%).
- **Voiceover** as the main audio track.
- **Music** from `music_source` (YouTube Audio Library or licensed): save it as `assets/music.mp3`, `hf.py` adds it automatically (volume 0.1, about −20 dB below the voice). Keep the license proof if `licensed`.
- 2–4 soft sound effects at key moments (optional).
- Footer with the active channel's brand text (`brand.text`) and the brand background from the style bible.

### Camera grammar (every scene)
Measured on fast animated story shorts; viewers read a dead frame as a freeze.
- Wrap the scene art in `sk.cam(p, art)`: the outer group creeps, the inner group takes the accents.
- **Every hold creeps:** `sk.creep(p, d)` pushes in 0.15 % per frame for the whole scene (0.15-0.35 measured). A static stretch of 12+ frames fails QA (`frozen`).
- **Punch words:** `sk.punch(p, t)` adds a 5 % push-in over ~9 frames on the key word.
- **Impacts:** `sk.kick(p, t)` jumps and flips sign every frame, dying out over 7 frames. Use it for a hit, a drop or a slam, not for emphasis.
- **Drama or falls:** `sk.roll(p, t, 4.5)` tilts 4-5 degrees; roll back with `sk.roll(p, t, 0)`.
- **Moves between framings:** `sk.glide(p, eid, t, d, x=, y=, scale=)` uses smootherstep over 18-40 frames. Hard cuts are only for big jumps (another place or time).
- **Timing:** a visual reaction lands 0-3 frames before its word: `sk.lead(at(shot, "word"))`.
- Foreground props (a plant, a door frame or a shoulder in the near layer) in about 1/3 of shots add depth.
- Cartoon rooms can add an opt-in living background (dust in the window light, cloud drift, curtain / plant sway, steam on hot drinks): `brand.ambient` in `channel.json`, see `references/lighting.md` "Ambient". It stays smooth and loops with the video.
- Three.js scenes follow the same rules inside `update(t)`: the camera creeps or orbits during a hold and never stops dead.

## 4. QA before render
1. `npm run check` must pass without errors.
2. `npx hyperframes snapshot` at several points (opening, each scene change, closing), then **look at the images**: text is readable and not cut off, captions do not collide with labels, the diagram is accurate.
   - With cinematic depth, also check: the main object is the **sharpest** thing in the frame; the main object stays in the diagram area (y 250–1170) and is not covered by captions; banners/labels do not sink into the bokeh; frame edges are not dark or transparent because of blur.
   - With real objects, also check: cover the label, is the object still recognized right away? Does the overlay still show the object underneath? No plain boxes for everyday objects. Small details do not collide with labels, timers or captions.
   - **Vector cleanliness (no accidental overlaps).** Crop details of each scene (zoom ~2×) and check:
     - Shadows, highlights and bevel strips do not leave the rounded corners of their shape: clip to the same shape (`depth.plate()` for banners/badges), a cast shadow = the same shape shifted, not a rectangle.
     - Text does not cut through the lines/circles of its container (e.g. writing inside a meter: enlarge the circle or move the text).
     - Badges, icons (radiation symbol, X) and pills do not touch or cover the edge of the main object/label; keep a gap ≥ 20 px or place them clearly inside.
     - Banners/pills do not hit the channel brand (y≈228) above them; tilted banner: compute its top end (y − h/2 − w/2·sin rot).
     - Two objects side by side (lens + alarm, etc.) do not overlap each other, including glow and at the largest animation scale.
     - Sound waves/rings may be behind a banner, but the banner does not cover the object being explained.
     Fix one, then look for the same pattern in all scenes (the same helper is used in many places).
   - **Characters:** snapshot right after each pose change and in the middle of the scene, then check: joints stay connected (shoulder, elbow, neck, hip) without gaps; the hand reaches its target (chin on `think`, object on `point`); eyelids fully close on a blink and only one mouth shows; the face is not covered by a pill/banner/caption; the pose silhouette reads at phone size; the character does not disappear mid-scene (sign of an id clash).
   - **Visual cues on cartoon scenes (`render/_template/cues.py`).** Names to use in shot lists and reviews: **motion arrow** (curved arrow with a white halo showing which way a body part moves), **mark** (check or cross disc that judges a body part), **chip** (white pill: exercise name, sets × reps, a safety line), **meter** (rep icons that fill on the counts). Draw them through a `cues.Board` per scene, not with hand-typed coordinates:
     - chips and the meter go in the left **info column** (`board.chip(eid, text, lane, …)`, `board.meter_box(…)`), one cue per lane, so the information always appears in the same place;
     - motion arrows start at a rig joint (`board.arrow_at(eid, joint, toward, …)`, joints from `r34kit.joints`) and sweep over the limb that moves; the tip stays on that character's own limb, never on the other character;
     - marks sit beside the limb they judge, with a pointer (`board.mark_at(eid, joint_a, joint_b, ok, …)`), never floating in empty space;
     - after the build, call `board.assert_clean()`: it stops the build when a cue covers a face, leaves the safe area, touches the caption band, overlaps another cue on screen at the same time, floats more than 150 px from its limb, or is a motion arrow shorter than 120 px.
     The check does not see props: still snapshot each cue moment and the moments when limbs sweep past props (a cat, a table). A limb may pass behind a prop that is nearer the camera, never through it.
   - **Anti-generic pre-render checklist (required).** Run it on the snapshots, one verdict per item, **PASS or FAIL, with the snapshot times (frames) where you saw it**. Write the six lines in `REVIEW.md`. Fix every FAIL, check the fix with a snapshot, and only then render.
     1. **Swap test:** replace the channel logo and name with a competitor's. Do the background, the palette and the objects still fit them? Then the look is generic: FAIL.
     2. **Sources:** every number, date or name that appears on screen is in the episode's `sources`. One that is not: FAIL.
     3. **Purpose:** every tag, glow, callout and prop answers "what does the viewer learn from it?". No decoration. At most **2 callouts** in a shot; more: FAIL.
     4. **Calm motion:** motion is slow, **one move per beat**, and there is no fast pan or push over thin lines (they shimmer and strobe). Check with `motion_probe.py` (below).
     5. **Focus:** one focal mass per shot (one object or group the eye lands on) and no empty hook area: the first second has something to look at, not an empty frame or a lone label. Two competing masses, or a hole in the hook: FAIL.
     6. **Template tells:** identical stamped shapes repeated as filler, a generic sky or void behind the art, objects drawn in another video's style (a different outline weight, palette or perspective). Any of these: FAIL.
   - **Motion probe (before the render, for every fast camera move).** `python3 skills/akra/scripts/motion_probe.py render/<channel-id>/<ep-id> --range 12.0,15.5 [--range ...] --cuts <cut times>` takes dense snapshots of each range (or reads an MP4 with ffmpeg: `motion_probe.py <file.mp4> --range ...`) and prints the mean and maximum frame-to-frame grey difference plus **spikes** (a frame that differs more than 4 times the median of its neighbours). Exit 1 means a spike: slow the move or smooth the easing, then probe again. Shot cuts are expected to jump: list them in `--cuts` so they are ignored. A steady creep passes; a whip pan or a snap does not. Pure Python + Pillow, no numpy.
   - **Crops and push-ins keep a margin of at least 44 px inside the background art**, at the largest scale and at the end of every move, so the edge of the background never shows (it shows as a one-frame strip). Check the first and last frame of each push-in or glide.
   - **The ambience or room-tone bed runs to the last frame** of the video. A bed that stops early leaves a silent loop tail, and `qa_render.py` then fails the silence gate (no silence over 1.2 s). Check the audio length against the video length before rendering.
   - **Head and limb turns are slow: at least 1.5 s per side** (ease in-out), and the hair moves with the head (rig34 `hYaw` does this, see `references/rig34.md`). A fast turn makes the hair slide on the skull.
   - **On-screen hold counters show only while the pose is fully held.** Start the counter when the pose is reached, end it when the pose is released; never count during the move in or out.
3. **Blocking:** for a house-map env, `staging.py check` PASS on the current `blocking`, and pose QA without a `staging` FAIL (the build matches the plan).
4. Watch it muted: can it still be understood through the diagram and captions?

## 5. Render
- **Serial:** only one episode is built, snapshotted or rendered at a time (Mac 8 GB RAM). For several episodes, finish one (render + QA PASS + validation `OK`) before starting the next.
- **Render budget: at most 2 full renders per episode** (the first render and one fix render; a user revision round may add one more). A full render takes about 9 minutes on 8 GB, and trying fixes by re-rendering wastes most of the build time. So:
  - Every fix is tried and checked with snapshots first, never with a render.
  - Visual fixes (pose, overlap, prop, text, camera): `snapshot --at <times> --no-end` at the changed moments, then look at them.
  - Motion fixes and one-frame flicker or pop: dense snapshot of that window only, every frame: `snapshot --range <t-1>,<t+1> --frames 60 --no-end`. Look for the gap or blink frame by frame before rendering.
  - Cut, transition and seam fixes: `snapshot --review` (5-frame strip around every cut).
  - Duration or voice changes: rebuild the audio and check its length with ffprobe (`vo_duration` ≤ the channel's max) before rendering.
  - Facebook length: Reels have a length limit (`FB_REELS_MAX_SECONDS` in `meta_upload.py`, 90 s). Over it, `validate_episode.py` warns and the Facebook / Instagram upload needs `--fb-trim` (a trimmed copy; YouTube keeps the full video), see `references/package-qa.md`. Add the true end of the last voiceover word to the episode as `vo_end` so the cut lands after it.
  - Collect every fix from one QA pass, verify them all with snapshots, then render once.
  - If a `qa_render` FAIL remains after the second render, do not keep rendering: report it, with the timestamp, to the main session or the user.
- Render MP4 **1080×1920**, 30 fps, to `render/<channel-id>/<ep-id>/renders/`.
- QA after render, one command: `python3 skills/akra/scripts/qa_render.py render/<channel-id>/<ep-id> --strip <seconds of a moving scene>`.
  - This script checks loudness (-15.5..-12.5 LUFS, peak ≤ -0.9 dB), loop SSIM (≥ 0.95), duration against `vo_duration`, format 1080×1920 30 fps + audio, and no silence > 1.2 seconds.
  - Add-on rows: `flicker` (a limb or prop that blinks for one frame), `black/white` (an unplanned black or white frame; planned flashes go in the episode JSON as `"flash_at": [s]`), `pop frames` (the whole frame jumps for one frame and back), `frozen` (12+ frames without any visible motion: add `sk.creep` or more motion).
  - Then it copies the MP4 to `channels/<channel-id>/episodes/<ep-id>-assets/<ep-id>.mp4`.
  - The metrics block at the top of `REVIEW.md` is written or updated; the notes below it stay safe.
  - Exit 1 on any FAIL: fix, then render again.
  - The 6-frame strip (`renders/strip_<t>s.png`) must be **looked at** to check motion smoothness.
- **Close-up sheet (required before sending the video to the user):** `python3 skills/akra/scripts/closeup_sheet.py render/<channel-id>/<ep-id> --channel <id>` reads the newest MP4 in `renders/` (no re-render) and writes `renders/closeup_sheet.jpg`: 2× crops with time labels of every hand grip on a prop (at the grip change and mid-grip), shoulder/collar moments during arm or shoulder motion, body contact with furniture (seated or lying), far-side limbs, and the first and last frame. On episodes whose characters pose QA can read (a `rig*.md` rig), times and crop boxes are picked from the cast data through the scene camera; otherwise, or to add moments, pass `--times 3.2,8.7` and `--boxes x,y,w,h;...`. The reviewer **looks at every crop**: near hand shows its back, far hand's fingers in front of the prop, no prop through a hand, no skin gap at the collar, the body sits or lies ON the surface, far limbs stay behind the torso and the furniture, first frame = last frame. Write "close-up sheet: checked, <findings>" in `REVIEW.md`.
- Write below the `REVIEW.md` metrics block: creative decisions, fixes made during QA, the weakest shot and credits.
- Change the episode status to `edited`.
- **The user watches and approves** before moving on to `package`. Revisions go back to step 2.
